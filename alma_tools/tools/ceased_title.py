"""Ceased Title: mark serial records as ceased, from a spreadsheet.

Rewrite of "Alma Automation/Ceased Title/ceasedtitle2_github.py". For each row:
008/06 'd' and 008/11-14 the ceased year, close the 260/264 date range, add "ceased with"
to the 362. NLM's MEDLINE check and 995 review stamp are options, off by default.
"""

from .. import serials
from ..batch import BatchTool, Book, Column, Skip
from ..registry import Context, Field


class CeasedTitle(BatchTool):
    slug = "ceased_title"
    paused = serials.SERIALS_PAUSED
    name = "Ceased Title"
    summary = "Mark serials as ceased (008, 260/264, 362) from a spreadsheet of MMS IDs and ceased dates."
    description = ("For each row: sets 008/06 to 'd' and 008/11-14 to the year in the ceased date, closes the "
                   "open date range in 260/264 $c and $3, and adds “ceased with <ceased date>.” to the 362 "
                   "(or adds a 362). You see every change before anything is saved.")
    columns = [Column("mms_id", "MMS ID"), Column("ceased", "Ceased date", aliases=("Ceased",))]
    template_note = "Ceased date is how the last issue is described, e.g. “v.50, no. 4 (Dec. 2024)”."
    option_fields = (
        Field("skip_medline", "Skip titles currently indexed in MEDLINE/PubMed (NLM practice)", "checkbox",
              required=False, help="Leaves records with 510 $a MEDLINE or PubMed and $9 1 alone."),
        Field("stamp_995", "Stamp NLM's 995 review date", "checkbox", required=False,
              help="Sets 995 $d to today's date in records that have a 995 (NLM local field)."),
    )

    def edit_row(self, ctx: Context, book: Book, row: dict) -> str:
        if not row["ceased"]:
            raise Skip("No ceased date.")
        year = serials.extract_year(row["ceased"])
        if not year:
            raise Skip(f"The ceased date “{row['ceased']}” has no 4-digit year.")
        record = book.record(row["mms_id"])
        if ctx.params.get("skip_medline") and serials.is_medline_indexed(record):
            raise Skip("Indexed in MEDLINE/PubMed: cease it through the MEDLINE workflow.")
        serials.cease_008(record, year)
        serials.close_260_264(record, year)
        serials.add_362_ceased(record, row["ceased"])
        if ctx.params.get("stamp_995"):
            serials.stamp_995(record)
        return f"Ceased {year}"
