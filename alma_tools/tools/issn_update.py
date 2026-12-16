"""ISSN Update: rebuild a serial's 022 (ISSN) fields from a spreadsheet.

Rewrite of "Alma Automation/ISSN Update/ISSN_Update_github.py". The record's format
(electronic if 006/00 is 'm' or 337 $a is "computer") decides which ISSN is the main one:
  first 022:  $a main ISSN, $l linking ISSN, $2 kept from the old 022
  second 022: $a the other format's ISSN
Differences from NLM's script:
  - Records are found by MMS ID. Finding them by NLM UI (035 $9) is an option.
  - NLM's format codes (022 $9 EY/PY/PN/EN and $7 "(Electronic)"/"(Print)"), the 995 stamp and
    the "[updated]" clean-up of 260 $b are options, off by default.
  - A Linking ISSN in the spreadsheet is used for $l (NLM's script ignored it whenever the record
    already had a 022, and used it *instead of* the print/electronic ISSNs when it had none).
  - ISSNs are checked to look like ISSNs (1234-567X) before anything is changed.
"""

import re
from xml.etree import ElementTree as ET

from .. import marcedit as me
from .. import serials
from ..batch import BatchTool, Book, Column, Skip
from ..registry import Context, Field

ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dX]$")


def is_electronic(record: ET.Element) -> bool:
    if me.get_control(record, "006").startswith("m"):
        return True
    return any(v.strip().lower() == "computer" for v in me.sub_values(record, "337", "a"))


def rebuild_022(record: ET.Element, print_issn: str, e_issn: str, linking: str, nlm_codes: bool) -> None:
    electronic = is_electronic(record)
    main, other = (e_issn, print_issn) if electronic else (print_issn, e_issn)
    old = me.fields(record, "022")
    kept_l = me.sub(old[0], "l").strip() if old else ""
    kept_2 = me.sub(old[0], "2").strip() if old else ""
    if not main:
        main = (me.sub(old[0], "a").strip() if old else "") or linking
    if not main:
        raise Skip("No ISSN for this record's format, and the record has no 022 to keep.")
    for f in old:
        me.remove_field(record, f)

    first = [("a", main), ("l", linking or kept_l or main)]
    if kept_2:
        first.append(("2", kept_2))
    if nlm_codes and other and other != main:
        first += [("9", "EY" if electronic else "PY"), ("7", "(Electronic)" if electronic else "(Print)")]
    me.add_field(record, "022", subs=first)
    if other and other != main:
        second = [("a", other)]
        if nlm_codes:
            second += [("9", "PN" if electronic else "EN"), ("7", "(Print)" if electronic else "(Electronic)")]
        me.add_field(record, "022", subs=second)


def remove_updated_from_260(record: ET.Element) -> None:
    for f in me.fields(record, "260"):
        for s in me.subfields(f, "b"):
            if s.text and "[updated]" in s.text:
                s.text = " ".join(s.text.replace("[updated]", "").split())


class IssnUpdate(BatchTool):
    slug = "issn_update"
    paused = serials.SERIALS_PAUSED
    name = "ISSN Update"
    summary = "Rebuild serial records' 022 ISSN fields from a spreadsheet of print, electronic and linking ISSNs."
    description = ("For each row: works out whether the record is electronic (006/00 'm' or 337 “computer”) or "
                   "print, then replaces its 022 fields: the first has that format's ISSN in $a and the linking "
                   "ISSN in $l; the second has the other format's ISSN. You see every change before anything "
                   "is saved.")
    columns = [Column("mms_id", "MMS ID", required=False), Column("nlm_ui", "NLM UI", required=False),
               Column("print", "Print ISSN", required=False), Column("electronic", "Electronic ISSN", required=False),
               Column("linking", "Linking ISSN", required=False), Column("title", "Title", required=False)]
    template_note = "Give an MMS ID (or an NLM UI, with the NLM UI option). Title is only for your reference."
    option_fields = (
        Field("by_nlm_ui", "Find records by NLM UI (035 $9) instead of MMS ID (NLM practice)", "checkbox",
              required=False),
        Field("nlm_codes", "Add NLM's format codes to 022 ($9 EY/PY/PN/EN and $7)", "checkbox", required=False),
        Field("stamp_995", "Stamp NLM's 995 review date (adds a 995 if there is none)", "checkbox", required=False),
        Field("clean_260", "Remove “[updated]” from 260 $b (NLM clean-up)", "checkbox", required=False),
    )

    def row_ids(self, row: dict) -> str:
        return row["mms_id"] or (f"NLM UI {row['nlm_ui']}" if row["nlm_ui"] else "")

    def find_mms(self, ctx: Context, book: Book, row: dict) -> str:
        if not ctx.params.get("by_nlm_ui"):
            if not row["mms_id"]:
                raise Skip("No MMS ID.")
            return row["mms_id"]
        ui = row["nlm_ui"].strip()
        if not ui:
            raise Skip("No NLM UI.")
        found = []
        for bib in book.client.find_bibs_by_other_id(ui):
            root, record = me.parse_bib(bib)
            if ui in me.sub_values(record, "035", "9"):       # Alma's search is broader; keep exact matches
                found.append(root.findtext("mms_id"))
        if not found:
            raise Skip(f"No record has 035 $9 {ui}.")
        if len(found) > 1:
            raise Skip(f"More than one record has 035 $9 {ui}: {', '.join(found)}.")
        return found[0]

    def edit_row(self, ctx: Context, book: Book, row: dict) -> str:
        issns = {k: row[k].strip().upper() for k in ("print", "electronic", "linking")}
        bad = [v for v in issns.values() if v and not ISSN_RE.match(v)]
        if bad:
            raise Skip(f"Not an ISSN (expected 1234-567X): {', '.join(bad)}.")
        if not any(issns.values()):
            raise Skip("No ISSNs in this row.")
        mms_id = self.find_mms(ctx, book, row)
        record = book.record(mms_id)
        rebuild_022(record, issns["print"], issns["electronic"], issns["linking"], bool(ctx.params.get("nlm_codes")))
        if ctx.params.get("clean_260"):
            remove_updated_from_260(record)
        if ctx.params.get("stamp_995"):
            serials.stamp_995(record, create=True)
        kind = "electronic" if is_electronic(record) else "print"
        return f"MMS ID {mms_id}, {kind}" if ctx.params.get("by_nlm_ui") else f"{kind} record"
