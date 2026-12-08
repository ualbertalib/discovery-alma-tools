"""Basic Connection: check that the API key works by reading one bib record.

Rewrite of "Getting Started/Basic Connection/basic_connection_github.py". Read-only.
"""

from xml.etree import ElementTree as ET

from .. import marc
from ..registry import Context, Field, Result, Tool


class BasicConnection(Tool):
    slug = "basic_connection"
    name = "Basic Connection"
    category = "Getting Started"
    summary = "Check that Alma Tools can reach Alma, by reading one record's title."
    description = ("Reads one bib record from Alma and shows its title (245 $a). If this works, the API key "
                   "for the chosen environment is set up correctly. Nothing in Alma is changed.")
    fields = (Field("mms_id", "MMS ID", "mms_id", help="Any bib record in the chosen environment."),)

    def run(self, ctx: Context) -> Result:
        mms_id = ctx.params["mms_id"]
        client = ctx.client()          # checks first that the key belongs to the chosen environment
        ctx.log(f"Reading bib {mms_id} from Alma {ctx.environment_label}...")
        bib = client.get_bib(mms_id)
        record = marc.record_from_bib(bib)
        title = marc.first_subfield(record, "245", "a")
        root = ET.fromstring(bib)
        rows = [("Environment", ctx.environment_label), ("MMS ID", mms_id),
                ("Title (245 $a)", title or "(no 245 $a)")]
        for tag, label in (("created_date", "Created"), ("last_modified_date", "Last modified")):
            value = root.findtext(tag)
            if value:
                rows.append((label, value))
        ctx.log("Done.")
        return Result(summary=f"Connected to Alma {ctx.environment_label}.").pairs("Record", rows)
