"""Title Change: link a serial's previous and new title records, from a spreadsheet.

Rewrite of "Alma Automation/Title Change/titlechange_github.py". For each row:
  previous title: marked ceased (as Ceased Title does) if a ceased date is given, and a 785
                  "Continued by" link to the new title
  new title:      a 780 "Continues" link to the previous title
The links get $t (245 $a), $x (022 $a), and $w (LCCN from 010 $a as "(DLC)...", the OCLC number
from 035 $a, any 035 $w). NLM-only additions are options, off by default.

Left out from NLM's script: copying 76X-78X fields from the previous record to the new one (and
the "Archive begins" column it used). As written it never ran (it matched on $a instead of $t),
and if it had, it would have copied the new 785 into the new title's own record.
"""

import re
from xml.etree import ElementTree as ET

from .. import marcedit as me
from .. import serials
from ..batch import BatchTool, Book, Column, Skip
from ..registry import Context, Field


def link_subfields(source: ET.Element, nlm_ui: bool) -> list[tuple[str, str]]:
    """$t $x $w... describing `source`, for a 780/785 pointing at it."""
    subs = []
    title = me.sub(me.first_field(source, "245"), "a").strip()
    if title:
        subs.append(("t", re.sub(r"\s*[.:;,/]+$", "", title)))
    issn = me.sub(me.first_field(source, "022"), "a").strip()
    if issn:
        subs.append(("x", issn))
    lccn = me.sub(me.first_field(source, "010"), "a").strip()
    if lccn:
        subs.append(("w", "(DLC)" + lccn))
    oclc = next((v for v in me.sub_values(source, "035", "a") if "(OCoLC)" in v), "")
    if oclc:
        subs.append(("w", oclc.strip()))
    subs += [("w", v) for v in me.sub_values(source, "035", "w")]
    if nlm_ui and serials.nlm_ui(source):
        subs.append(("w", "(DNLM)" + serials.nlm_ui(source)))
    return subs


def has_link(record: ET.Element, tag: str, subs: list[tuple[str, str]]) -> bool:
    """Whether a `tag` link to the same record is already there (same $w, or same $t if no $w)."""
    wanted_w = {v for c, v in subs if c == "w"}
    wanted_t = next((v.lower() for c, v in subs if c == "t"), "")
    for f in me.fields(record, tag):
        have_w = {s.text for s in me.subfields(f, "w") if s.text}
        if wanted_w & have_w:
            return True
        if wanted_t and re.sub(r"\s*[.:;,/]+$", "", me.sub(f, "t")).lower() == wanted_t:
            return True
    return False


class TitleChange(BatchTool):
    slug = "title_change"
    paused = serials.SERIALS_PAUSED
    name = "Title Change"
    summary = "Link a serial's previous and new title records (780/785) and cease the previous one."
    description = ("For each row: the previous title gets a 785 “Continued by” link to the new title and, if "
                   "a ceased date is given, is marked ceased (008, 260/264, 362, as Ceased Title does). The new "
                   "title gets a 780 “Continues” link back (unless it already has a 780). You see every change "
                   "before anything is saved.")
    columns = [Column("previous_mms", "Previous title MMS ID", aliases=("Previous MMS ID",)),
               Column("new_mms", "New title MMS ID", aliases=("New MMS ID",)),
               Column("ceased", "Ceased date", required=False)]
    option_fields = (
        Field("nlm_ui", "Add NLM UIs to the links: $w (DNLM)… from 035 $9 (NLM practice)", "checkbox",
              required=False),
        Field("add_988", "Add NLM's 988 (new title's NLM UI and today's date) to the previous title", "checkbox",
              required=False),
        Field("stamp_995", "Stamp NLM's 995 review date on the previous title", "checkbox", required=False),
    )

    def edit_row(self, ctx: Context, book: Book, row: dict) -> str:
        if row["previous_mms"] == row["new_mms"]:
            raise Skip("The previous and new MMS IDs are the same.")
        previous = book.record(row["previous_mms"])
        new = book.record(row["new_mms"])
        nlm = bool(ctx.params.get("nlm_ui"))
        to_new, to_previous = link_subfields(new, nlm), link_subfields(previous, nlm)
        notes = []

        if row["ceased"]:
            year = serials.extract_year(row["ceased"])
            if not year:
                raise Skip(f"The ceased date “{row['ceased']}” has no 4-digit year.")
            serials.cease_008(previous, year)
            serials.close_260_264(previous, year)
            serials.add_362_ceased(previous, row["ceased"])
            notes.append(f"ceased {year}")

        if not has_link(previous, "785", to_new):
            me.add_field(previous, "785", "0", "0", to_new)
        if me.fields(new, "780"):
            notes.append("new title already has a 780, left as is")
        else:
            me.add_field(new, "780", "0", "0", to_previous)

        if ctx.params.get("add_988"):
            ui = serials.nlm_ui(new)
            if not ui:
                notes.append("no 988: the new title has no 035 $9")
            elif ui not in me.sub_values(previous, "988", "a"):
                me.add_field(previous, "988", subs=[("a", ui), ("b", serials.today())])
        if ctx.params.get("stamp_995"):
            serials.stamp_995(previous)
        return "; ".join(notes)
