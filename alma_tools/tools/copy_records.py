"""Copying records between Alma Production and the Sandbox, for testing.

Rewrites of the three scripts in "Alma Testing/":
  Copy Bib to Sandbox            copy_prod_to_sandbox_github.py (bib + holdings + items + portfolios)
  Copy Authority to Sandbox      copy_authority_prod_to_sandbox_github.py
  Copy Authority to Production   copy_authority_sandbox_to_prod_github.py

They read one environment and write the other, so they use both keys and are only for the
people listed in ALMA_PRODUCTION_USERS. In two steps, like every tool that writes:
  run   reads the source record(s), saves them in the run folder and shows what would be copied
  copy  creates the copies from exactly what was shown (Alma gives them new IDs)
Copying into Production is refused if Production already has a record with the same ID, which
usually means it came from Production in the first place.
"""

import json
from xml.etree import ElementTree as ET

from ..alma import AlmaError, check_mms_id
from ..config import ENVIRONMENT_LABELS
from ..registry import Context, Field, Result, Tool, ToolError
from ..runs import audit

SNAPSHOT = "copy.json"
MAX_ITEMS = 500


def strip(xml: str, *tags: str, inside: str = "") -> str:
    """The XML without the named child elements (of <inside> if given), e.g. IDs the target assigns."""
    root = ET.fromstring(xml)
    parent = root.find(inside) if inside else root
    for tag in tags:
        for el in parent.findall(tag) if parent is not None else []:
            parent.remove(el)
    return ET.tostring(root, encoding="unicode")


def heading(xml: str, tags: tuple[str, ...]) -> str:
    root = ET.fromstring(xml)
    for tag in tags:
        for f in root.iter("datafield"):
            if f.get("tag") == tag:
                text = " ".join(s.text for s in f.findall("subfield") if s.text)
                if text:
                    return text
    return "(no heading)"


class CopyTool(Tool):
    category = "Testing"
    requires_production = True
    writes_to_alma = True
    actions = ("copy",)
    source = "production"
    target = "sandbox"
    kind = "bib"

    def labels(self) -> tuple[str, str]:
        return ENVIRONMENT_LABELS[self.source], ENVIRONMENT_LABELS[self.target]

    def run(self, ctx: Context) -> Result:
        src_label, dst_label = self.labels()
        record_id = check_mms_id(ctx.params["record_id"])
        source, target = ctx.client(self.source), ctx.client(self.target)
        ctx.log(f"Reading {self.kind} {record_id} from Alma {src_label}...")
        snap = self.read(ctx, source, record_id)
        (ctx.run.work / SNAPSHOT).write_text(json.dumps(snap), encoding="utf-8")

        already = target.exists(self.path(record_id))
        result = Result(summary=f"Ready to copy {self.kind} {record_id} from Alma {src_label} to Alma {dst_label}.")
        result.pairs("What would be copied", self.describe(snap))
        if already and self.target == "production":
            result.ok = False
            result.summary = (f"Alma Production already has {self.kind} {record_id}, so this record probably came "
                              "from Production. Nothing will be copied, to avoid a duplicate.")
            return result
        if already:
            result.items("Note", [f"Alma {dst_label} already has a {self.kind} with ID {record_id} (the Sandbox "
                                  "may have been copied from Production). The copy will be a second record "
                                  "with a new ID."])
        result.action("copy", f"Copy to Alma {dst_label}",
                      f"This creates new record(s) in Alma {dst_label} from what is shown above. Continue?")
        return result

    def copy(self, ctx: Context) -> Result:
        snap = json.loads((ctx.run.work / SNAPSHOT).read_text(encoding="utf-8"))
        target = ctx.client(self.target)
        ctx.client(self.source)          # both keys are checked again
        rows, failed = self.create(ctx, target, snap)
        _, dst_label = self.labels()
        new_id = rows[0][2] if rows and rows[0][3] == "Created" else ""
        summary = (f"Copied to Alma {dst_label}" + (f": new ID {new_id}" if new_id else "") + "."
                   if not failed else f"Copied with {failed} problem(s); see below.")
        return Result(ok=not failed, summary=summary).table("Copied", ["What", "Source ID", "New ID", "Result"], rows)

    def audit_create(self, ctx: Context, what: str, source_id: str, new_id: str) -> None:
        audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="copy",
              environment=self.target, event="alma_write", action=f"POST {what}", source_id=source_id,
              source_environment=self.source, new_id=new_id)

    # Subclasses implement these.
    def path(self, record_id: str) -> str:
        raise NotImplementedError

    def read(self, ctx: Context, client, record_id: str) -> dict:
        raise NotImplementedError

    def describe(self, snap: dict) -> list[tuple[str, str]]:
        raise NotImplementedError

    def create(self, ctx: Context, client, snap: dict) -> tuple[list[list], int]:
        raise NotImplementedError


class CopyAuthority(CopyTool):
    kind = "authority"

    def path(self, record_id: str) -> str:
        return f"bibs/authorities/{record_id}"

    def read(self, ctx, client, record_id):
        return {"id": record_id, "xml": client.get_xml(self.path(record_id), view="full")}

    def describe(self, snap):
        return [("Authority ID", snap["id"]),
                ("Heading", heading(snap["xml"], ("100", "110", "111", "130", "150", "151", "155")))]

    def create(self, ctx, client, snap):
        _, dst = self.labels()
        ctx.log(f"Creating the authority in Alma {dst}...")
        try:
            body = strip(snap["xml"], "mms_id", "linked_record_id", "nz_mms_id", "cz_mms_id")
            new_id = ET.fromstring(client.post_xml("bibs/authorities", body)).findtext("mms_id") or ""
            self.audit_create(ctx, "authority", snap["id"], new_id)
            return [["Authority", snap["id"], new_id, "Created"]], 0
        except AlmaError as e:
            return [["Authority", snap["id"], "", f"Failed: {e}"]], 1


class CopyAuthorityToSandbox(CopyAuthority):
    slug = "copy_authority_to_sandbox"
    name = "Copy Authority to Sandbox"
    summary = "Copy an authority record from Alma Production into the Sandbox, for testing."
    description = ("Reads an authority record from Production and, once you confirm, creates a copy in the "
                   "Sandbox (with a new ID). For people allowed to use Production.")
    fields = (Field("record_id", "Authority ID (in Production)", "mms_id"),)


class CopyAuthorityToProduction(CopyAuthority):
    slug = "copy_authority_to_production"
    name = "Copy Authority to Production"
    summary = "Copy an authority record created in the Sandbox into Alma Production."
    description = ("Reads an authority record from the Sandbox and, once you confirm, creates it in Production "
                   "(with a new ID). Refused if Production already has a record with that ID. For people "
                   "allowed to use Production.")
    fields = (Field("record_id", "Authority ID (in the Sandbox)", "mms_id"),)
    source, target = "sandbox", "production"


class CopyBibToSandbox(CopyTool):
    slug = "copy_bib_to_sandbox"
    name = "Copy Bib to Sandbox"
    summary = "Copy a bib record with its holdings, items and portfolios from Production into the Sandbox."
    description = ("Reads a bib record from Production with its holdings, items and electronic portfolios and, "
                   "once you confirm, creates copies of them all in the Sandbox (with new IDs). The Sandbox "
                   f"needs the same libraries and locations. At most {MAX_ITEMS} items. For people allowed "
                   "to use Production.")
    fields = (Field("record_id", "MMS ID (in Production)", "mms_id"),)

    def path(self, record_id):
        return f"bibs/{record_id}"

    def read(self, ctx, client, mms_id):
        snap = {"id": mms_id, "xml": client.get_bib(mms_id), "holdings": [], "portfolios": []}
        for h in client.get_all(f"bibs/{mms_id}/holdings", "holding", page=100):
            hid = h.findtext("holding_id")
            if not hid:
                continue
            ctx.log(f"  holding {hid}")
            items = [client.get_xml(f"bibs/{mms_id}/holdings/{hid}/items/{i.findtext('item_data/pid')}")
                     for i in client.get_all(f"bibs/{mms_id}/holdings/{hid}/items", "item")]
            snap["holdings"].append({"id": hid, "location": h.findtext("location") or "",
                                     "xml": client.get_xml(f"bibs/{mms_id}/holdings/{hid}"), "items": items})
            if sum(len(x["items"]) for x in snap["holdings"]) > MAX_ITEMS:
                raise ToolError(f"This bib has more than {MAX_ITEMS} items; that's too many to copy with this tool.")
        for p in client.get_all(f"bibs/{mms_id}/portfolios", "portfolio"):
            pid = p.findtext("id")
            if pid:
                snap["portfolios"].append({"id": pid, "xml": client.get_xml(f"bibs/{mms_id}/portfolios/{pid}")})
        return snap

    def describe(self, snap):
        title = heading(snap["xml"], ("245",))
        holdings = [f"{h['location'] or 'holding'} ({len(h['items'])} item(s))" for h in snap["holdings"]]
        return [("MMS ID", snap["id"]), ("Title", title),
                ("Holdings", "; ".join(holdings) if holdings else "none"),
                ("Portfolios", len(snap["portfolios"]))]

    def create(self, ctx, client, snap):
        rows, failed = [], 0
        ctx.log("Creating the bib in the Sandbox...")
        try:
            body = strip(snap["xml"], "mms_id", "linked_record_id", "nz_mms_id", "cz_mms_id")
            new_mms = ET.fromstring(client.post_xml("bibs", body)).findtext("mms_id") or ""
            self.audit_create(ctx, "bib", snap["id"], new_mms)
            rows.append(["Bib", snap["id"], new_mms, "Created"])
        except AlmaError as e:
            return [["Bib", snap["id"], "", f"Failed: {e}"]], 1    # nothing else can be attached

        def attempt(what, source_id, path, body, id_path):
            nonlocal failed
            try:
                new_id = ET.fromstring(client.post_xml(path, body)).findtext(id_path) or ""
                self.audit_create(ctx, what.lower(), source_id, new_id)
                rows.append([what, source_id, new_id, "Created"])
                return new_id
            except AlmaError as e:
                failed += 1
                rows.append([what, source_id, "", f"Failed: {e}"])
                ctx.log(f"  {what} {source_id} failed: {e}")
                return None

        for h in snap["holdings"]:
            new_hid = attempt("Holding", h["id"], f"bibs/{new_mms}/holdings", strip(h["xml"], "holding_id", "bib_data"),
                              "holding_id")
            for item in h["items"]:
                pid = ET.fromstring(item).findtext("item_data/pid") or ""
                if new_hid is None:
                    failed += 1
                    rows.append(["Item", pid, "", "Not copied: its holding failed"])
                    continue
                body = strip(strip(item, "bib_data", "holding_data"), "pid", inside="item_data")
                attempt("Item", pid, f"bibs/{new_mms}/holdings/{new_hid}/items", body, "item_data/pid")
        for p in snap["portfolios"]:
            attempt("Portfolio", p["id"], f"bibs/{new_mms}/portfolios", strip(p["xml"], "id"), "id")
        return rows, failed
