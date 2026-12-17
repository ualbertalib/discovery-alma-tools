"""ISSN Update: put a serial's ISSNs where UAL wants them, from a spreadsheet.

Rewrite of "Alma Automation/ISSN Update/ISSN_Update_github.py". The record's format
(electronic if 006/00 is 'm', 008/23 is 'o' or 337 $a is "computer") decides which ISSN is its own.
UAL practice (Serials cataloguer, 2026-12-17), done by ual_issns():
  022 __ $a the record's own ISSN; only one 022. Other subfields of the old first 022 are kept,
         except $l (moved to 023) and a $y holding the other format's ISSN (moved to 776).
  023 0_ $a the linking ISSN (ISSN-L), if there is one: from the spreadsheet, else from the old
         022 $l or 023.
  776 08 $i Print version: / Online version: $t title $x the other format's ISSN. If a 776 already
         has that $x nothing changes; if one has the right $i, its $x is set; otherwise one is added.
NLM's layout (two 022s, $l in the first) is rebuild_022(), kept for merges but not used.
Differences from NLM's script:
  - Records are found by MMS ID. NLM's local steps (finding records by NLM UI, the 022 $9/$7
    format codes, the 995 stamp, the "[updated]" clean-up of 260 $b) are still in the code but
    not offered: the UAL cataloger asked for none of them (2026-12-16).
  - A Linking ISSN in the spreadsheet is used (NLM's script ignored it whenever the record already
    had a 022, and used it *instead of* the print/electronic ISSNs when it had none). NLM's script
    also put the main ISSN in $l when there was no linking ISSN; UAL makes a 023 only for a real one.
  - ISSNs are checked to look like ISSNs (1234-567X) before anything is changed.
"""

import re
from xml.etree import ElementTree as ET

from .. import marcedit as me
from .. import serials
from ..batch import BatchTool, Book, Column, Skip
from ..registry import Context

ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dX]$")


def is_electronic(record: ET.Element) -> bool:
    """006/00 m, 008/23 o (form of item: online; added for UAL, 2026-12-16), or 337 $a computer."""
    if me.get_control(record, "006").startswith("m"):
        return True
    if me.get_control(record, "008")[23:24] == "o":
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


def _title(record: ET.Element) -> str:
    return re.sub(r"\s*[.:;,/=]+$", "", me.sub(me.first_field(record, "245"), "a").strip())


def ual_issns(record: ET.Element, print_issn: str, e_issn: str, linking: str) -> None:
    """One 022 with the record's own ISSN, the linking ISSN in 023 0_, the other format's in 776."""
    electronic = is_electronic(record)
    main, other = (e_issn, print_issn) if electronic else (print_issn, e_issn)
    old = me.fields(record, "022")
    old_main = me.sub(old[0], "a").strip() if old else ""
    if not main:
        main = old_main or linking
    if not main:
        raise Skip("No ISSN for this record's format, and the record has no 022 to keep.")
    if not other:                                  # an old second 022 for the other format moves to the 776
        other = next((me.sub(f, "a").strip() for f in old[1:] if me.sub(f, "a").strip() not in ("", main)), "")
    old_023 = next((f for f in me.fields(record, "023") if f.get("ind1") == "0"), None)
    linking = (linking or next((s.text.strip() for f in old for s in me.subfields(f, "l") if (s.text or "").strip()), "")
               or (me.sub(old_023, "a").strip() if old_023 is not None else ""))

    keep = [(s.get("code"), s.text or "") for s in (old[0].findall("subfield") if old else [])
            if s.get("code") not in ("a", "l") and not (s.get("code") == "y" and (s.text or "").strip() == other)]
    ind1 = old[0].get("ind1", " ") if old else " "
    for f in old:
        me.remove_field(record, f)
    me.add_field(record, "022", ind1, " ", [("a", main)] + keep)

    if linking:
        if old_023 is None:
            me.add_field(record, "023", "0", " ", [("a", linking)])
        else:
            me.set_sub(old_023, "a", linking)

    if other and other != main:
        if any((s.text or "").strip() == other for f in me.fields(record, "776") for s in me.subfields(f, "x")):
            return
        label = "Print version:" if electronic else "Online version:"
        same_kind = next((f for f in me.fields(record, "776")
                          if me.sub(f, "i").strip().lower().rstrip(":") == label.lower().rstrip(":")), None)
        if same_kind is not None:
            me.set_sub(same_kind, "x", other)
        else:
            subs = [("i", label)] + ([("t", _title(record))] if _title(record) else []) + [("x", other)]
            me.add_field(record, "776", "0", "8", subs)


def remove_updated_from_260(record: ET.Element) -> None:
    for f in me.fields(record, "260"):
        for s in me.subfields(f, "b"):
            if s.text and "[updated]" in s.text:
                s.text = " ".join(s.text.replace("[updated]", "").split())


class IssnUpdate(BatchTool):
    slug = "issn_update"
    paused = serials.SERIALS_PAUSED
    name = "ISSN Update"
    summary = "Put serial records' ISSNs in 022, 023 (linking) and 776 (other format) from a spreadsheet."
    description = ("For each row: works out whether the record is electronic (006/00 'm', 008/23 'o' or 337 "
                   "“computer”) or "
                   "print, then keeps one 022 with that format's ISSN in $a, puts the linking ISSN in a 023 "
                   "(first indicator 0), and the other format's ISSN in a 776 $x. You see every change before "
                   "anything is saved.")
    columns = [Column("mms_id", "MMS ID", required=False), Column("nlm_ui", "NLM UI", required=False),
               Column("print", "Print ISSN", required=False), Column("electronic", "Electronic ISSN", required=False),
               Column("linking", "Linking ISSN", required=False), Column("title", "Title", required=False)]
    template_note = "Give an MMS ID. Title is only for your reference."
    option_fields = ()       # NLM's local steps aren't offered (UAL cataloger, 2026-12-16)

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
        ual_issns(record, issns["print"], issns["electronic"], issns["linking"])
        if ctx.params.get("clean_260"):
            remove_updated_from_260(record)
        if ctx.params.get("stamp_995"):
            serials.stamp_995(record, create=True)
        kind = "electronic" if is_electronic(record) else "print"
        return f"MMS ID {mms_id}, {kind}" if ctx.params.get("by_nlm_ui") else f"{kind} record"
