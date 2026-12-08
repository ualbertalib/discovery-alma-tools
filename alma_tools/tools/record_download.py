"""Record Download: save a bib record's XML, for looking at or testing changes on your own computer.

Rewrite of "Getting Started/Local_Testing/local_testing_github.py", which downloaded a
record and then applied a demonstration edit to it. The download is the useful part; the
demonstration edit is left out. Read-only.
"""

from xml.dom import minidom

from .. import marc
from ..registry import Context, Field, Result, Tool


def pretty(xml: str) -> str:
    text = minidom.parseString(xml.encode("utf-8")).toprettyxml(indent="  ")
    return "\n".join(line for line in text.splitlines() if line.strip()) + "\n"


class RecordDownload(Tool):
    slug = "record_download"
    name = "Record Download"
    category = "Getting Started"
    summary = "Download a bib record's XML, to look at it or test changes on your own computer."
    description = ("Reads one bib record and gives you two files: the record exactly as Alma's API sends it "
                   "(<bib> with the MARC record inside, the form tools send back to Alma), and the MARC record "
                   "on its own as MARCXML. Nothing in Alma is changed.")
    fields = (Field("mms_id", "MMS ID", "mms_id"),)

    def run(self, ctx: Context) -> Result:
        mms_id = ctx.params["mms_id"]
        client = ctx.client()
        ctx.log(f"Reading bib {mms_id} from Alma {ctx.environment_label}...")
        bib = client.get_bib(mms_id)
        record = marc.record_from_bib(bib)
        files = [f"{mms_id}_bib.xml", f"{mms_id}_marcxml.xml"]
        ctx.output_file(files[0]).write_text(pretty(bib), encoding="utf-8")
        ctx.output_file(files[1]).write_text(pretty(record), encoding="utf-8")
        lines = marc.field_lines(record)
        ctx.log("Done.")
        return (Result(summary=f"Downloaded bib {mms_id}.", files=files)
                .pairs("Record", [("MMS ID", mms_id), ("Title", marc.first_subfield(record, "245", "a") or "(no 245 $a)"),
                                  ("Environment", ctx.environment_label), ("Fields", len(lines))])
                .text("The record", "\n".join(lines)))
