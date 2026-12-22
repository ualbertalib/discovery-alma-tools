"""Rules that catalogers change on the Rules page, instead of in the code.

Each *area* (the Bib Validator, the OCLC tools) describes its settings (Setting below) and
its starting values. The values are kept in named *profiles*, e.g. "UAL" and one for a
special project; a tool's form lets staff choose the profile, and the area's default
profile is chosen to begin with.

Everything is kept in <runs>/rules.json, next to the run folders. Every change saves a
copy of the whole file in <runs>/rules_history/<version>.json and a line in the audit log,
so an earlier version of an area can be restored. Version 0 is the starting values in the
code. Anyone who may use Alma Tools may change the rules (decided 2026-12-15), and a
change counts at once. A run keeps a copy of the rules it used (registry.Context.rules), so
its check and its save use the same rules, and what it did can be explained later.

    python -m alma_tools rules show    --user U                      everything, as JSON (for rules.php)
    python -m alma_tools rules save    AREA PROFILE --values-file F --base-version N --user U
    python -m alma_tools rules copy    AREA PROFILE NEW_NAME        --base-version N --user U
    python -m alma_tools rules delete  AREA PROFILE                 --base-version N --user U
    python -m alma_tools rules default AREA PROFILE                 --base-version N --user U
    python -m alma_tools rules restore AREA VERSION                 --base-version N --user U
"""

import copy
import fcntl
import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import Settings
from .runs import audit

SETTING_TYPES = ("text", "codes", "number", "choice", "flag", "options", "table")
COLUMN_TYPES = ("text", "codes", "number", "choice", "flag")
PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.()-]{0,39}\Z")
MAX_ROWS = 200


class RulesError(Exception):
    """A change that can't be made. The message says why."""


class RulesInvalid(Exception):
    """Values that didn't pass the checks: errors keyed "setting" or "setting.row.column"."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("Some values need fixing.")
        self.errors = errors


@dataclass(frozen=True)
class Column:
    name: str
    label: str
    type: str = "text"
    choices: tuple[tuple[str, str], ...] = ()
    help: str = ""
    width: str = ""          # a CSS width for the page, e.g. "6em"

    def manifest(self) -> dict:
        return {"name": self.name, "label": self.label, "type": self.type, "choices": [list(c) for c in self.choices],
                "help": self.help, "width": self.width}


@dataclass(frozen=True)
class Setting:
    name: str
    label: str
    type: str
    help: str = ""
    choices: tuple[tuple[str, str], ...] = ()       # choice and options
    columns: tuple[Column, ...] = ()                # table
    minimum: float | None = None
    maximum: float | None = None
    check_row: Callable[[dict], dict] | None = None  # table: problems with a row, keyed by column
    check: Callable[[object], str] | None = None      # other types: a problem with the value, or ""

    def manifest(self) -> dict:
        return {"name": self.name, "label": self.label, "type": self.type, "help": self.help,
                "choices": [list(c) for c in self.choices], "columns": [c.manifest() for c in self.columns],
                "min": self.minimum, "max": self.maximum}


@dataclass(frozen=True)
class Area:
    name: str
    label: str
    description: str
    settings: tuple[Setting, ...]
    starting: dict[str, dict]                       # profile name -> values; the first is the default
    check: Callable[[dict], dict] | None = None     # problems across settings, keyed by setting name
    used_by: str = ""

    @property
    def default_name(self) -> str:
        return next(iter(self.starting))

    def manifest(self) -> dict:
        return {"name": self.name, "label": self.label, "description": self.description, "used_by": self.used_by,
                "settings": [s.manifest() for s in self.settings]}


def areas() -> dict[str, Area]:
    # Imported here: the areas live with the tools that use them, which import this module.
    from .oclc_rules import AREA as OCLC
    from .tools.bib_validator.ual import AREA as BIB_VALIDATOR
    return {a.name: a for a in (BIB_VALIDATOR, OCLC)}


# ---------------------------------------------------------------- checking values


def _truthy(raw) -> bool:
    return raw is True or str(raw).strip().lower() in ("1", "on", "true", "yes")


def _codes(raw) -> list[str]:
    items = raw if isinstance(raw, list) else str(raw or "").split(",")
    out = [str(i).strip() for i in items if str(i).strip()]
    for i in out:
        if len(i) > 80:
            raise ValueError("Each item can be at most 80 characters.")
    return out


def _clean_simple(kind: str, raw, choices=(), minimum=None, maximum=None):
    if kind == "flag":
        return _truthy(raw)
    if kind == "codes":
        return _codes(raw)
    text = "" if raw is None else str(raw).strip()
    if kind == "number":
        if text == "":
            raise ValueError("Enter a number.")
        try:
            value = float(text)
        except ValueError:
            raise ValueError("Enter a number.") from None
        if minimum is not None and value < minimum:
            raise ValueError(f"Must be at least {minimum:g}.")
        if maximum is not None and value > maximum:
            raise ValueError(f"Must be at most {maximum:g}.")
        return int(value) if value == int(value) else value
    if kind == "choice":
        allowed = {v for v, _ in choices}
        if raw in allowed:              # e.g. " " (a blank indicator) is a value of its own
            return raw
        if text not in allowed:
            raise ValueError("Choose one of the options.")
        return text
    if len(text) > 500:
        raise ValueError("That is too long (500 characters at most).")
    return text


def _rows(raw) -> list[tuple[str, dict]]:
    """Table rows as (key, row): a list, or a dict keyed by row number (as PHP sends it)."""
    if isinstance(raw, dict):
        return sorted(((str(k), v) for k, v in raw.items() if isinstance(v, dict)),
                      key=lambda kv: int(kv[0]) if kv[0].isdigit() else 10 ** 6)
    return [(str(i), r) for i, r in enumerate(raw or []) if isinstance(r, dict)]


def _empty(row: dict, columns) -> bool:
    for c in columns:
        v = row.get(c.name)
        if c.type in ("flag", "choice"):      # a blank row on the page still has its checkboxes and menus
            continue
        if isinstance(v, list) and any(str(x).strip() for x in v) or not isinstance(v, list) and str(v or "").strip():
            return False
    return True


def clean(area: Area, raw: dict) -> dict:
    """Check submitted values for an area. Returns the values in their proper types, or raises
    RulesInvalid. Settings not given keep their starting value."""
    if not isinstance(raw, dict):
        raise RulesInvalid({"_": "Expected the settings as an object."})
    values, errors = {}, {}
    start = area.starting[area.default_name]
    for s in area.settings:
        given = raw.get(s.name, start.get(s.name) if s.type != "flag" else False)
        try:
            if s.type == "options":
                chosen = given if isinstance(given, list) else [k for k, v in (given or {}).items() if _truthy(v)]
                allowed = {v for v, _ in s.choices}
                values[s.name] = [c for c in chosen if c in allowed]
            elif s.type == "table":
                rows = []
                for key, row in _rows(given):
                    if _truthy(row.get("_delete")) or _empty(row, s.columns):
                        continue
                    clean_row = {}
                    for c in s.columns:
                        try:
                            clean_row[c.name] = _clean_simple(c.type, row.get(c.name), c.choices)
                        except ValueError as e:
                            errors[f"{s.name}.{key}.{c.name}"] = str(e)
                    if s.check_row and not any(k.startswith(f"{s.name}.{key}.") for k in errors):
                        for col, msg in s.check_row(clean_row).items():
                            errors[f"{s.name}.{key}.{col}"] = msg
                    rows.append(clean_row)
                if len(rows) > MAX_ROWS:
                    errors[s.name] = f"At most {MAX_ROWS} rows."
                values[s.name] = rows
            else:
                values[s.name] = _clean_simple(s.type, given, s.choices, s.minimum, s.maximum)
                if s.check and (problem := s.check(values[s.name])):
                    errors[s.name] = problem
        except ValueError as e:
            errors[s.name] = str(e)
    if not errors and area.check:
        errors.update(area.check(values))
    if errors:
        raise RulesInvalid(errors)
    return values


def complete(area: Area, values: dict) -> dict:
    """Stored values with any setting added since they were saved filled in from the starting values."""
    start = area.starting[area.default_name]
    return {s.name: copy.deepcopy(values[s.name] if s.name in values else start.get(s.name)) for s in area.settings}


# ---------------------------------------------------------------- storage


def _path(settings: Settings) -> Path:
    return settings.runs_dir / "rules.json"


def _history_dir(settings: Settings) -> Path:
    return settings.runs_dir / "rules_history"


def starting_document() -> dict:
    return {"version": 0, "areas": {name: {"default": a.default_name, "profiles": copy.deepcopy(a.starting)}
                                    for name, a in areas().items()}}


def _read(settings: Settings) -> dict:
    try:
        doc = json.loads(_path(settings).read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("areas"), dict):
            raise ValueError
    except (OSError, ValueError):
        return starting_document()
    start = starting_document()
    for name, area_doc in start["areas"].items():       # an area added since the file was saved
        doc["areas"].setdefault(name, area_doc)
    return doc


def _write(settings: Settings, doc: dict, user: str, what: str) -> None:
    settings.runs_dir.mkdir(parents=True, exist_ok=True)
    doc["version"] = int(doc.get("version", 0)) + 1
    doc["changed"] = datetime.now().astimezone().isoformat(timespec="seconds")
    doc["changed_by"] = user
    doc["change"] = what
    text = json.dumps(doc, indent=2, ensure_ascii=False)
    history = _history_dir(settings)
    history.mkdir(exist_ok=True)
    (history / f"{doc['version']}.json").write_text(text, encoding="utf-8")
    tmp = _path(settings).with_name("rules.json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, _path(settings))


@contextmanager
def _locked(settings: Settings):
    settings.runs_dir.mkdir(parents=True, exist_ok=True)
    with open(settings.runs_dir / "rules.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def version(settings: Settings) -> int:
    return int(_read(settings).get("version", 0))


def profile_names(settings: Settings, area: str) -> list[str]:
    """The area's profiles, the default first."""
    a = _read(settings)["areas"][area]
    names = sorted(a["profiles"], key=str.lower)
    return [a["default"]] + [n for n in names if n != a["default"]]


def profile(settings: Settings, area: str, name: str | None = None) -> tuple[str, dict, int]:
    """(profile name, its values, rules version). The default profile if name is empty.
    Raises RulesError if there's no such profile."""
    doc = _read(settings)
    a = doc["areas"][area]
    name = name or a["default"]
    if name not in a["profiles"]:
        raise RulesError(f"There's no “{name}” rules profile any more. Choose another on the form.")
    return name, complete(areas()[area], a["profiles"][name]), int(doc.get("version", 0))


def show(settings: Settings) -> dict:
    """Everything the Rules page shows."""
    doc = _read(settings)
    out = []
    for name, area in areas().items():
        a = doc["areas"][name]
        out.append({**area.manifest(), "default": a["default"], "profile_names": profile_names(settings, name),
                    "profiles": {p: complete(area, v) for p, v in a["profiles"].items()}})
    return {"version": int(doc.get("version", 0)), "changed": doc.get("changed", ""),
            "changed_by": doc.get("changed_by", ""), "areas": out, "history": history(settings)}


def history(settings: Settings, limit: int = 50) -> list[dict]:
    entries = []
    folder = _history_dir(settings)
    files = sorted(folder.glob("*.json"), key=lambda p: int(p.stem) if p.stem.isdigit() else -1, reverse=True) \
        if folder.is_dir() else []
    for p in files[:limit]:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        entries.append({"version": int(doc.get("version", 0)), "changed": doc.get("changed", ""),
                        "changed_by": doc.get("changed_by", ""), "change": doc.get("change", "")})
    entries.append({"version": 0, "changed": "", "changed_by": "", "change": "Starting values (built in)"})
    return entries


def _change(settings: Settings, user: str, base_version, what: str, action: str, area: str, edit) -> str:
    """Apply edit(doc) under the lock, refusing if someone else saved since base_version."""
    if area not in areas():
        raise RulesError(f"There are no “{area}” rules.")
    with _locked(settings):
        doc = _read(settings)
        if base_version is not None and int(base_version) != int(doc.get("version", 0)):
            raise RulesError("Someone changed the rules since you opened this page, so nothing was saved. "
                             "Open the page again to see their change, then make yours.")
        message = edit(doc, doc["areas"][area])
        _write(settings, doc, user, what)
    audit(settings, user=user, event="rules", action=action, area=area, change=what, version=doc["version"])
    return message


def _check_name(name: str) -> str:
    name = (name or "").strip()
    if not PROFILE_RE.match(name):
        raise RulesError("A profile name can have letters, digits, spaces and . _ - ( ), up to 40 characters.")
    return name


def save_profile(settings: Settings, user: str, area: str, name: str, raw: dict, base_version=None) -> str:
    a = areas().get(area)
    if a is None:
        raise RulesError(f"There are no “{area}” rules.")
    values = clean(a, raw)

    def edit(doc, area_doc):
        if name not in area_doc["profiles"]:
            raise RulesError(f"There's no “{name}” profile.")
        area_doc["profiles"][name] = values
        return f"Saved the {a.label} rules “{name}”. They are used from now on."
    return _change(settings, user, base_version, f"{a.label}: saved “{name}”", "save", area, edit)


def copy_profile(settings: Settings, user: str, area: str, source: str, new_name: str, base_version=None) -> str:
    new_name = _check_name(new_name)

    def edit(doc, area_doc):
        if source not in area_doc["profiles"]:
            raise RulesError(f"There's no “{source}” profile.")
        if new_name.lower() in {p.lower() for p in area_doc["profiles"]}:
            raise RulesError(f"There's already a profile called “{new_name}”.")
        area_doc["profiles"][new_name] = copy.deepcopy(area_doc["profiles"][source])
        return f"Made “{new_name}”, a copy of “{source}”."
    return _change(settings, user, base_version, f"{areas()[area].label if area in areas() else area}: "
                   f"copied “{source}” to “{new_name}”", "copy", area, edit)


def delete_profile(settings: Settings, user: str, area: str, name: str, base_version=None) -> str:
    def edit(doc, area_doc):
        if name not in area_doc["profiles"]:
            raise RulesError(f"There's no “{name}” profile.")
        if name == area_doc["default"]:
            raise RulesError(f"“{name}” is the default profile. Make another profile the default first.")
        del area_doc["profiles"][name]
        return f"Deleted the profile “{name}”."
    return _change(settings, user, base_version, f"{areas()[area].label if area in areas() else area}: "
                   f"deleted “{name}”", "delete", area, edit)


def set_default(settings: Settings, user: str, area: str, name: str, base_version=None) -> str:
    def edit(doc, area_doc):
        if name not in area_doc["profiles"]:
            raise RulesError(f"There's no “{name}” profile.")
        area_doc["default"] = name
        return f"“{name}” is now the default profile."
    return _change(settings, user, base_version, f"{areas()[area].label if area in areas() else area}: "
                   f"made “{name}” the default", "default", area, edit)


def restore(settings: Settings, user: str, area: str, version_number: int, base_version=None) -> str:
    """Put an area back as it was in an earlier version (0 = the starting values)."""
    version_number = int(version_number)
    if version_number == 0:
        old_doc = starting_document()
    else:
        try:
            old_doc = json.loads((_history_dir(settings) / f"{version_number}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise RulesError(f"Version {version_number} isn't in the history.") from None
    old = old_doc.get("areas", {}).get(area) or starting_document()["areas"].get(area)

    def edit(doc, area_doc):
        doc["areas"][area] = copy.deepcopy(old)
        return f"Restored the {areas()[area].label} rules as they were in version {version_number}."
    label = areas()[area].label if area in areas() else area
    return _change(settings, user, base_version, f"{label}: restored version {version_number}", "restore", area, edit)
