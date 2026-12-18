"""Bib Validator: check one bib record against the cataloging rules and fix what can be fixed.

Two steps, so nothing changes in Alma without a person confirming:
  run    read the record, validate it, work out the automatic corrections, and show
         exactly which fields would change. Offers the "apply" action if there are any.
  apply  read the record again; stop if it changed in Alma since the check; otherwise
         save the corrected record and validate what Alma saved.

Rewrite of "Alma Validation/Bib Validator/bib_validator_cli.py". Unlike the old CLI,
it tags every field with an id before validating, so the corrections that target one
particular field (correct_marc_error_precise) work; the ids are removed before saving.

What is checked comes from a rules profile on the Rules page (ual.py): which NLM checks
are kept, UAL's own checks, and fields to remove. "NLM (original rules)" runs NLM's
validator exactly as it was.
"""


from ... import marc
from ...marc import changes, fields_changed
from ...registry import Context, Field, Result, Tool, ToolError, profile_field
from ...runs import audit
from . import ual
from .engine.bib_validator import validate_marcxml_record
from .engine.bib_xml_corrections import route_marc_error
from .engine.xml_formatters import add_id_to_each_tag

NLM_CHOICE = ":nlm"          # not a possible profile name (rules.PROFILE_RE), so it can't clash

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


def check(record_xml: str, values: dict) -> dict:
    """Validate a namespaced MARC record with a rules profile's values and work out the corrections.

    Returns should_validate, errors (as found), auto (messages fixed automatically, including
    the fields the profile removes), manual (messages needing a person), corrected (the record
    after all automatic corrections, with ids), remaining (messages still found after correcting).
    """
    xml = add_id_to_each_tag(record_xml)

    def engine(x: str):
        should, errs = validate_marcxml_record(ual.strip_999(x) if values.get("ignore_999") else x, "regular")
        return should, [e for e in errs if not ual.dropped(message(e), values)]

    should_validate, errors = engine(xml)
    if not should_validate:
        return {"should_validate": False, "errors": unique_messages(errors), "auto": [], "manual": [],
                "corrected": xml, "remaining": []}

    corrected, auto, manual = xml, [], []
    for err in errors:
        if message(err) == ual.EB040 and not values.get("fix_040b"):
            manual.append(message(err))            # reported only (UAL cataloger, 2026-12-11)
            continue
        try:
            fixed = route_marc_error(err, corrected)
        except Exception:          # a correction that fails on this record is left for a person
            fixed = corrected
        if fixed != corrected:
            auto.append(message(err))
            corrected = fixed
        else:
            manual.append(message(err))
    corrected, removed = ual.remove_fields(corrected, values)
    own = ual.checks(corrected, values)            # on the record without the removed fields
    found = [message(e) for e in errors] + removed + own

    def still(x: str) -> list[str]:
        return [message(e) for e in engine(x)[1]] + ual.checks(x, values)
    remaining = still(corrected) if auto or removed else [message(e) for e in errors] + own
    return {"should_validate": True, "errors": unique_messages(found), "auto": unique_messages(auto + removed),
            "manual": unique_messages(manual + own), "corrected": corrected, "remaining": unique_messages(remaining)}


class BibValidator(Tool):
    slug = "bib_validator"
    name = "Bib Validator"
    category = "Validation"
    summary = "Check a bib record against cataloging rules and fix common errors."
    description = ("Reads a bib record, checks it against several hundred cataloging rules (008 bytes, "
                   "indicators, required subfields, subject headings...), and sorts the problems into ones it can "
                   "fix and ones that need a cataloger. You see exactly which fields would change before anything "
                   "is saved. What is checked and removed is set on the Rules page.")
    fields = (Field("mms_id", "MMS ID", "mms_id"),)
    writes_to_alma = True
    actions = ("apply",)

    def form_fields(self, settings):
        return self.fields + (profile_field(settings, "bib_validator",
                                            ((NLM_CHOICE, "NLM (original rules, unchanged)"),)),)

    @staticmethod
    def rules(ctx: Context) -> tuple[str, dict]:
        """(label for the page, values) of the rules this run uses."""
        if ctx.params.get("profile") == NLM_CHOICE:
            return "NLM (original rules, unchanged)", ual.NLM_PROFILE
        r = ctx.rules("bib_validator")
        return f"{r['profile']} (rules version {r['version']})", r["values"]

    def run(self, ctx: Context) -> Result:
        mms_id = ctx.params["mms_id"]
        rules_label, values = self.rules(ctx)
        client = ctx.client()          # checks first that the key belongs to the chosen environment
        ctx.log(f"Reading bib {mms_id} from Alma {ctx.environment_label}...")
        bib = client.get_bib(mms_id)
        (ctx.run.work / ORIGINAL).write_text(bib, encoding="utf-8")
        record = marc.record_from_bib(bib)
        title = marc.first_subfield(record, "245", "a") or "(no 245 $a)"

        ctx.log("Validating...")
        c = check(record, values)
        about = [("MMS ID", mms_id), ("Title", title), ("Environment", ctx.environment_label),
                 ("Rules", rules_label)]
        cz = marc.linked_zone(bib) == "CZ"
        if cz:
            about.append(("Linked to", "the Community Zone: corrections can't be saved here"))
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
        if diff and cz:
            result.summary += " The record is linked to the Community Zone, so the corrections can't be saved here."
            result.text("Corrections that would be needed", "\n".join(diff))
            result.items("Why there's no save button", [marc.CZ_LINKED])
        elif diff:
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
        if marc.linked_zone(current) == "CZ":
            raise ToolError("Nothing was saved. " + marc.CZ_LINKED)
        if marc.record_from_bib(current) != marc.record_from_bib(original):
            raise ToolError("The record has changed in Alma since it was checked, so nothing was saved. "
                            "Run the Bib Validator again to check the current version.")

        ctx.log(f"Saving the corrected record to Alma {ctx.environment_label}...")
        saved = client.put_bib(mms_id, marc.bib_with_record(current, corrected))
        diff = changes(marc.record_from_bib(original), corrected)
        unkept = marc.unkept_changes(marc.record_from_bib(original), corrected, saved)
        audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="apply",
              environment=ctx.environment, event="alma_write", action="PUT bib", mms_id=mms_id, changes=diff,
              unkept=unkept)
        if unkept:
            ctx.log("Alma answered, but its saved copy doesn't have all the changes.")
            return (Result(ok=False, summary=f"Alma accepted the save, but its copy of the record doesn't have "
                                             f"{marc.fields_changed(unkept)} of the changes. Check the record in Alma.")
                    .text("Changes Alma didn't keep", "\n".join(unkept))
                    .text("What was sent", "\n".join(diff)))

        after = check(marc.record_from_bib(saved), self.rules(ctx)[1])
        ctx.log("Saved.")
        return (Result(summary=f"Saved the corrected record in Alma {ctx.environment_label}.")
                .text("What changed", "\n".join(diff))
                .items("Still needs a cataloger", after["errors"], empty="Nothing: the record now passes."))
