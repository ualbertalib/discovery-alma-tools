"""Bib Validator: check one bib record against the cataloging rules and fix what can be fixed.

Two steps, so nothing changes in Alma without a person confirming:
  run    read the record, validate it, work out the automatic corrections, and show
         exactly which fields would change. Offers the "apply" action if there are any.
  apply  read the record again; stop if it changed in Alma since the check; otherwise
         save the corrected record and validate what Alma saved.

Rewrite of "Alma Validation/Bib Validator/bib_validator_cli.py". Unlike the old CLI,
it tags every field with an id before validating, so the corrections that target one
particular field (correct_marc_error_precise) work; the ids are removed before saving.
"""

import difflib

from ... import marc
from ...registry import Context, Field, Result, Tool, ToolError
from ...runs import audit
from .engine.bib_validator import validate_marcxml_record
from .engine.bib_xml_corrections import route_marc_error
from .engine.xml_formatters import add_id_to_each_tag

ORIGINAL = "original_bib.xml"
CORRECTED = "corrected_record.xml"


def message(error) -> str:
    return error.get("error", "Unknown error") if isinstance(error, dict) else str(error)


def unique_messages(errors) -> list[str]:
    seen, out = set(), []
    for e in errors:
        m = message(e)
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def check(record_xml: str, rules: str) -> dict:
    """Validate a namespaced MARC record and work out the corrections.

    Returns should_validate, errors (as found), auto (messages fixed automatically),
    manual (messages needing a person), corrected (the record after all automatic
    corrections, with ids), remaining (messages still found after correcting).
    """
    xml = add_id_to_each_tag(record_xml)
    should_validate, errors = validate_marcxml_record(xml, rules)
    if not should_validate:
        return {"should_validate": False, "errors": unique_messages(errors), "auto": [], "manual": [],
                "corrected": xml, "remaining": []}

    corrected, auto, manual = xml, [], []
    for err in errors:
        try:
            fixed = route_marc_error(err, corrected)
        except Exception:          # a correction that fails on this record is left for a person
            fixed = corrected
        if fixed != corrected:
            auto.append(message(err))
            corrected = fixed
        else:
            manual.append(message(err))
    _, remaining = validate_marcxml_record(corrected, rules) if auto else (True, errors)
    return {"should_validate": True, "errors": unique_messages(errors), "auto": unique_messages(auto),
            "manual": unique_messages(manual), "corrected": corrected, "remaining": unique_messages(remaining)}


def changes(before_xml: str, after_xml: str) -> list[str]:
    """The fields that differ, as "- old" / "+ new" lines."""
    diff = difflib.unified_diff(marc.field_lines(before_xml), marc.field_lines(after_xml), lineterm="", n=0)
    return [line for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---"))]


def fields_changed(diff: list[str]) -> str:
    """ "1 field" / "3 fields": how many fields a list of - / + lines touches."""
    n = max(sum(1 for d in diff if d.startswith("-")), sum(1 for d in diff if d.startswith("+")))
    return f"{n} field" + ("" if n == 1 else "s")


class BibValidator(Tool):
    slug = "bib_validator"
    name = "Bib Validator"
    category = "Validation"
    summary = "Check a bib record against cataloging rules and fix common errors."
    description = ("Reads a bib record, checks it against several hundred cataloging rules (008 bytes, "
                   "indicators, required subfields...), and sorts the problems into ones it can fix and ones "
                   "that need a cataloger. You see exactly which fields would change before anything is saved. "
                   "The rules come from NLM and some are NLM-specific; they are being reviewed for local use.")
    fields = (
        Field("mms_id", "MMS ID", "mms_id"),
        Field("rules", "Rule set", "select", default="regular", required=False,
              choices=(("regular", "Regular"), ("indexcat", "IndexCat (NLM)")),
              help="Regular unless you are working on NLM IndexCat records."),
    )
    writes_to_alma = True
    actions = ("apply",)

    def run(self, ctx: Context) -> Result:
        mms_id, rules = ctx.params["mms_id"], ctx.params.get("rules") or "regular"
        client = ctx.client()          # checks first that the key belongs to the chosen environment
        ctx.log(f"Reading bib {mms_id} from Alma {ctx.environment_label}...")
        bib = client.get_bib(mms_id)
        (ctx.run.work / ORIGINAL).write_text(bib, encoding="utf-8")
        record = marc.record_from_bib(bib)
        title = marc.first_subfield(record, "245", "a") or "(no 245 $a)"

        ctx.log("Validating...")
        c = check(record, rules)
        about = [("MMS ID", mms_id), ("Title", title), ("Environment", ctx.environment_label),
                 ("Rule set", rules)]
        if not c["should_validate"]:
            return (Result(summary="This record is skipped by the validator's rules, so it wasn't checked.")
                    .pairs("Record", about).items("Notes", c["errors"]))

        diff = changes(record, c["corrected"])
        (ctx.run.work / CORRECTED).write_text(c["corrected"], encoding="utf-8")
        ctx.log(f"Found {len(c['errors'])} issue(s); {len(c['auto'])} can be fixed automatically.")

        if not c["errors"]:
            return Result(summary="No problems found.").pairs("Record", about)
        result = Result(summary=f"Found {len(c['errors'])} issue(s): {len(c['auto'])} can be fixed automatically, "
                                f"{len(c['manual'])} need a cataloger.")
        result.pairs("Record", about)
        result.items(f"Can be fixed automatically ({len(c['auto'])})", c["auto"])
        result.items(f"Needs a cataloger ({len(c['manual'])})", c["manual"])
        if diff:
            result.text("What would change in the record", "\n".join(diff))
            still = [m for m in c["remaining"]]
            result.items("Still to review after the automatic fixes", still, empty="Nothing")
            result.action("apply", f"Save these corrections in Alma {ctx.environment_label}",
                          f"This replaces bib {mms_id} in Alma {ctx.environment_label} with the corrected record, "
                          f"changing the {fields_changed(diff)} shown above. Continue?")
        return result

    def apply(self, ctx: Context) -> Result:
        mms_id = ctx.params["mms_id"]
        original = (ctx.run.work / ORIGINAL).read_text(encoding="utf-8")
        corrected = (ctx.run.work / CORRECTED).read_text(encoding="utf-8")

        client = ctx.client()          # the key check is renewed if the key changed since the run
        ctx.log(f"Reading bib {mms_id} again to check it hasn't changed...")
        current = client.get_bib(mms_id)
        if marc.record_from_bib(current) != marc.record_from_bib(original):
            raise ToolError("The record has changed in Alma since it was checked, so nothing was saved. "
                            "Run the Bib Validator again to check the current version.")

        ctx.log(f"Saving the corrected record to Alma {ctx.environment_label}...")
        saved = client.put_bib(mms_id, marc.bib_with_record(current, corrected))
        diff = changes(marc.record_from_bib(original), corrected)
        audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="apply",
              environment=ctx.environment, event="alma_write", action="PUT bib", mms_id=mms_id, changes=diff)

        after = check(marc.record_from_bib(saved), ctx.params.get("rules") or "regular")
        ctx.log("Saved.")
        return (Result(summary=f"Saved the corrected record in Alma {ctx.environment_label}.")
                .text("What changed", "\n".join(diff))
                .items("Still needs a cataloger", after["errors"], empty="Nothing: the record now passes."))
