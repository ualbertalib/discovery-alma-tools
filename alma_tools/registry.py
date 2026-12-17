"""The tool framework: how a tool describes its form, runs, and reports its result.

A tool is a subclass of Tool listed in TOOLS (bottom of this file). From its
`fields` the web pages build the form and the terminal command gets its options,
so a new tool needs no PHP. See docs/developer-guide.md.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from .alma import AlmaClient, check_mms_id
from .config import ENVIRONMENT_LABELS, ConfigError, Settings
from .keycheck import KeyCheck, sru_url, verified
from .runs import Run


class ToolError(Exception):
    """A problem to report to the person (bad input, Alma said no...). Shown as the run's result."""


# ---------------------------------------------------------------- form fields

FIELD_TYPES = ("text", "mms_id", "number", "select", "checkbox", "file")


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "text"
    required: bool = True
    default: str | float | bool = ""
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()      # (value, label) for "select"
    accept: str = ""                                # file extension(s) for "file", e.g. "xlsx" or "csv,xlsx"
    minimum: float | None = None
    maximum: float | None = None

    def manifest(self) -> dict:
        return {"name": self.name, "label": self.label, "type": self.type, "required": self.required,
                "default": self.default, "help": self.help, "choices": [list(c) for c in self.choices],
                "accept": self.accept, "min": self.minimum, "max": self.maximum}

    def clean(self, raw):
        """Check one submitted value and return it in its proper type. Raises ValueError with a message for the form."""
        if self.type == "checkbox":
            return str(raw).lower() in ("1", "true", "on", "yes")
        text = "" if raw is None else str(raw).strip()
        if text == "":
            if self.required:
                raise ValueError("This is required.")
            return self.default
        if self.type == "mms_id":
            return check_mms_id(text)
        if self.type == "number":
            try:
                value = float(text)
            except ValueError:
                raise ValueError("Enter a number.") from None
            if self.minimum is not None and value < self.minimum:
                raise ValueError(f"Must be at least {self.minimum:g}.")
            if self.maximum is not None and value > self.maximum:
                raise ValueError(f"Must be at most {self.maximum:g}.")
            return value
        if self.type == "select" and text not in {v for v, _ in self.choices}:
            raise ValueError("Choose one of the options.")
        if len(text) > 500:
            raise ValueError("That is too long (500 characters at most).")
        return text


# ---------------------------------------------------------------- results


@dataclass
class Result:
    """What a step reports. Saved as <step>.result.json and shown by run.php.

    Section kinds: "pairs" (label/value rows), "list", "table" (columns + rows), "text" (preformatted).
    Actions are buttons offered after the run, e.g. "Apply corrections"; each needs a confirmation.
    """
    ok: bool = True
    summary: str = ""
    sections: list[dict] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)

    def pairs(self, title: str, pairs: list[tuple[str, str]]) -> "Result":
        self.sections.append({"title": title, "kind": "pairs", "pairs": [[str(a), str(b)] for a, b in pairs]})
        return self

    def items(self, title: str, items: list[str], empty: str = "None") -> "Result":
        self.sections.append({"title": title, "kind": "list", "items": [str(i) for i in items], "empty": empty})
        return self

    def table(self, title: str, columns: list[str], rows: list[list], note: str = "") -> "Result":
        self.sections.append({"title": title, "kind": "table", "columns": columns,
                              "rows": [[str(c) for c in r] for r in rows], "note": note})
        return self

    def text(self, title: str, text: str) -> "Result":
        self.sections.append({"title": title, "kind": "text", "text": text})
        return self

    def action(self, name: str, label: str, confirm: str, danger: bool = True) -> "Result":
        self.actions.append({"name": name, "label": label, "confirm": confirm, "danger": danger})
        return self

    def to_dict(self) -> dict:
        return {"ok": self.ok, "summary": self.summary, "sections": self.sections,
                "files": self.files, "actions": self.actions}


# ---------------------------------------------------------------- running


@dataclass
class Context:
    """What a tool gets when it runs."""
    run: Run
    settings: Settings
    user: str
    environment: str | None
    params: dict
    _clients: dict = field(default_factory=dict)
    key_checks: dict = field(default_factory=dict)     # environment -> KeyCheck, for every environment used

    def log(self, message: str = "") -> None:
        print(message, flush=True)

    def client(self, environment: str | None = None) -> AlmaClient:
        """The Alma client for an environment (default: the one chosen in the form), once Alma has
        confirmed that the key really belongs to that environment (see keycheck.py; a recent check
        of the same key is reused). Raises ConfigError, stopping the run, if it doesn't."""
        env = environment or self.environment
        if env not in self._clients:
            client = AlmaClient(self.settings.api_base, self.settings.api_key(env))
            check = verified(self.settings, env, client)
            self.key_checks[env] = check
            self.log(check.message + (" (from an earlier check)" if check.cached else ""))
            if not check.ok:
                raise ConfigError(check.message)
            self._clients[env] = client
        return self._clients[env]

    @property
    def key_check(self) -> KeyCheck | None:
        """The key check for the chosen environment (or the first one used)."""
        return self.key_checks.get(self.environment) or next(iter(self.key_checks.values()), None)

    def oclc(self):
        """The WorldCat client (one per step, so its sign-in is reused). ConfigError if OCLC isn't set up."""
        from .oclc import OclcClient
        if "oclc" not in self._clients:
            self._clients["oclc"] = OclcClient(self.settings)
        return self._clients["oclc"]

    def sru_url(self, environment: str | None = None) -> str:
        """The catalog's SRU address for an environment (checks its key first)."""
        env = environment or self.environment
        self.client(env)
        return sru_url(self.settings, self.key_checks[env])

    @property
    def environment_label(self) -> str:
        return ENVIRONMENT_LABELS.get(self.environment or "", "")

    def rules(self, area: str) -> dict:
        """The rules profile this run uses for an area: {"area", "profile", "version", "values"}.

        The first call saves a copy in the run folder and later steps (e.g. "apply") use that
        copy, so a run's check and its save use the same rules even if someone changes them in
        between. The profile is the form's "profile" field, or the area's default."""
        from . import rules
        path = self.run.work / f"rules-{area}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        try:
            name, values, version = rules.profile(self.settings, area, self.params.get("profile") or None)
        except rules.RulesError as e:
            raise ToolError(str(e)) from e
        data = {"area": area, "profile": name, "version": version, "values": values}
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return data

    def input_file(self, name: str) -> Path:
        return self.run.inputs / self.run.info["files"][name]

    def output_file(self, filename: str) -> Path:
        return self.run.outputs / filename


ENVIRONMENT_FIELD_NAME = "environment"
PROFILE_FIELD_NAME = "profile"


def profile_field(settings: Settings, area: str, extra: tuple[tuple[str, str], ...] = ()) -> Field:
    """A form field to choose one of an area's rules profiles (the default first)."""
    from . import rules
    names = rules.profile_names(settings, area)
    return Field(PROFILE_FIELD_NAME, "Rules profile", "select", required=False, default=names[0],
                 choices=tuple((n, n + (" (default)" if i == 0 else "")) for i, n in enumerate(names)) + extra,
                 help="The rules on the Rules page that this run uses. The default is right unless you're "
                      "working on a project with its own rules.")


class Tool:
    slug = ""            # lowercase, used in URLs and run names
    name = ""
    category = ""        # menu heading
    summary = ""         # one line for the menu
    description = ""     # a paragraph above the form
    fields: tuple[Field, ...] = ()
    uses_alma = True     # adds the Sandbox/Production choice
    uses_oclc = False    # needs OCLC_CLIENT_ID / OCLC_CLIENT_SECRET
    requires_production = False   # offered only when both keys are set (tools that read one environment and write the other),
                                  # and no environment choice: the tool decides which environments it uses
    writes_to_alma = False
    actions: tuple[str, ...] = ()     # method names that can be offered as buttons after the run
    paused = ""          # if set, why the tool is switched off: it's hidden and refuses to run, unless
                         # ALMA_ENABLE_PAUSED_TOOLS=1 (developers trying it out). The code stays as it is.

    def available(self, settings: Settings) -> bool:
        return not self.paused or settings.enable_paused

    def run(self, ctx: Context) -> Result:
        raise NotImplementedError

    def form_fields(self, settings: Settings) -> tuple[Field, ...]:
        """The form. Usually just `fields`; a tool whose form depends on the rules (e.g. a choice
        of rules profile) builds it here."""
        return self.fields

    def manifest(self, environments: list[str], settings: Settings | None = None) -> dict:
        fields = [f.manifest() for f in (self.form_fields(settings) if settings else self.fields)]
        if self.uses_alma and not self.requires_production:
            fields.append(Field(ENVIRONMENT_FIELD_NAME, "Alma environment", "select",
                                default=environments[0] if environments else "",
                                choices=tuple((e, ENVIRONMENT_LABELS[e]) for e in environments),
                                help="Only environments with an API key are offered; Sandbox comes first "
                                     "when both are set up.").manifest())
        return {"slug": self.slug, "name": self.name, "category": self.category, "summary": self.summary,
                "description": self.description, "writes_to_alma": self.writes_to_alma,
                "requires_production": self.requires_production, "uses_oclc": self.uses_oclc, "fields": fields,
                # Cross-environment tools: [reads from, writes to], so the pages can say so.
                "copies": [self.source, self.target] if hasattr(self, "source") and hasattr(self, "target") else None}


def all_tools() -> dict[str, Tool]:
    # Imported here so that the tools can import this module.
    from .tools.basic_connection import BasicConnection
    from .tools.bib_validator.tool import BibValidator
    from .tools.batch_sets import BatchSets
    from .tools.ceased_title import CeasedTitle
    from .tools.copy_records import CopyAuthorityToProduction, CopyAuthorityToSandbox, CopyBibToSandbox
    from .tools.frequency_change import FrequencyChange
    from .tools.issn_update import IssnUpdate
    from .tools.oclc_to_alma import OclcBook, OclcEbookBatch, OclcJournal, OclcPrintBatch
    from .tools.record_download import RecordDownload
    from .tools.title_change import TitleChange
    from .tools.unique_title_search import UniqueTitleSearch
    from .tools.url_redirect import UrlRedirect
    tools = [BasicConnection(), RecordDownload(), BibValidator(), UniqueTitleSearch(), UrlRedirect(),
             CeasedTitle(), TitleChange(), IssnUpdate(), FrequencyChange(), BatchSets(),
             CopyBibToSandbox(), CopyAuthorityToSandbox(), CopyAuthorityToProduction(),
             OclcBook(), OclcJournal(), OclcEbookBatch(), OclcPrintBatch()]
    return {t.slug: t for t in tools}


CATEGORY_ORDER = ["Getting Started", "Validation", "Lookup", "Automation", "Sets", "Testing", "OCLC to Alma",
                  "Serials"]
