"""Batch Alma Sets: split a large bib set into smaller itemized sets.

Rewrite of "Alma Set Tools/Batch_Alma_Sets/new_alma_set_for_batch_processing_github.py".
Useful when a job (e.g. a normalization rule) should run on a big set in parts.
  run     reads the source set and its members and shows the sets that would be made
  create  makes "<base name> Batch 1", "Batch 2"... and adds the members
Differences from NLM's script: if any page of members can't be read, nothing is created
(NLM's silently left those members out), and the creation step checks that the source set
still has the same members as in the preview.
The API key needs the Configuration read/write permission to create sets.
"""

import json
import re

from ..alma import AlmaError
from ..registry import Context, Field, Result, Tool, ToolError
from ..runs import audit

MEMBERS = "members.json"
ADD_CHUNK = 1000         # members per add_members call
MAX_SETS = 200


def batches(ids: list[str], size: int) -> list[list[str]]:
    return [ids[i:i + size] for i in range(0, len(ids), size)]


class BatchSets(Tool):
    slug = "batch_sets"
    name = "Batch Alma Sets"
    category = "Sets"
    summary = "Split a large bibliographic set into smaller itemized sets of a chosen size."
    description = ("Reads a bib set (logical or itemized) and its members, then creates itemized sets of at most "
                   "the batch size, named “<base name> Batch 1”, “Batch 2”, and so on. You see the sets that "
                   "would be made before any are created. The API key needs the Configuration read/write "
                   "permission.")
    fields = (
        Field("set_id", "Source set ID", "text", help="The set's ID (digits) from Alma's Manage Sets page, not an MMS ID."),
        Field("batch_size", "Records per set", "number", default=1000, minimum=1, maximum=100000),
        Field("base_name", "Name for the new sets", "text", required=False,
              help="“Batch 1”, “Batch 2”... is added. Default: the source set's name."),
    )
    writes_to_alma = True
    actions = ("create",)

    def run(self, ctx: Context) -> Result:
        set_id = str(ctx.params["set_id"]).strip()
        if not re.fullmatch(r"\d{1,25}", set_id):
            raise ToolError(f"“{set_id}” isn't a set ID (digits only).")
        size = int(ctx.params["batch_size"])
        client = ctx.client()
        ctx.log(f"Reading set {set_id}...")
        try:
            info = client.get_set(set_id)
        except AlmaError as e:
            if e.status == 400:
                raise ToolError(f"Alma has no set {set_id} in {ctx.environment_label} (check it's a set ID, "
                                f"not an MMS ID). {e}") from e
            raise
        name = info.get("name") or set_id
        content = (info.get("content") or {}).get("value", "")
        total = int((info.get("number_of_members") or {}).get("value") or 0)
        if content != "BIB_MMS":
            raise ToolError(f"Set “{name}” contains {content or 'unknown'} records; this tool only splits "
                            "bibliographic (BIB_MMS) sets.")
        if not total:
            raise ToolError(f"Set “{name}” is empty.")
        if -(-total // size) > MAX_SETS:
            raise ToolError(f"That would make {-(-total // size)} sets; the most is {MAX_SETS}. Use a bigger batch size.")

        ctx.log(f"Reading {total} member(s)...")
        ids = client.set_members(set_id)
        if len(ids) != total:
            raise ToolError(f"Alma says the set has {total} members but returned {len(ids)}; nothing was done. "
                            "Try again later.")
        base = (ctx.params.get("base_name") or "").strip() or name
        plan = [{"name": f"{base} Batch {i}", "ids": chunk} for i, chunk in enumerate(batches(ids, size), start=1)]
        (ctx.run.work / MEMBERS).write_text(json.dumps({"set_id": set_id, "content": content, "ids": ids,
                                                        "sets": plan}), encoding="utf-8")
        ctx.log(f"{len(plan)} set(s) would be made.")
        return (Result(summary=f"Set “{name}” has {total} record(s): {len(plan)} set(s) of up to {size} would be made.")
                .pairs("Source set", [("Set ID", set_id), ("Name", name), ("Members", total),
                                      ("Environment", ctx.environment_label)])
                .table("Sets that would be made", ["Name", "Records", "First MMS ID", "Last MMS ID"],
                       [[p["name"], len(p["ids"]), p["ids"][0], p["ids"][-1]] for p in plan])
                .action("create", f"Create {len(plan)} set(s) in Alma {ctx.environment_label}",
                        f"This creates {len(plan)} itemized set(s) in Alma {ctx.environment_label} and adds "
                        f"{total} record(s) to them. Continue?"))

    def create(self, ctx: Context) -> Result:
        saved = json.loads((ctx.run.work / MEMBERS).read_text(encoding="utf-8"))
        client = ctx.client()
        ctx.log("Checking the source set hasn't changed...")
        if client.set_members(saved["set_id"]) != saved["ids"]:
            raise ToolError("The source set's members have changed since the preview, so no sets were made. "
                            "Run the tool again.")
        rows, failed = [], 0
        for i, s in enumerate(saved["sets"], start=1):
            ctx.log(f"[{i}/{len(saved['sets'])}] Creating “{s['name']}” ({len(s['ids'])} records)...")
            new_id = ""
            try:
                made = client.create_itemized_set(s["name"], f"Batch {i} made from set {saved['set_id']} by Alma Tools",
                                                  saved["content"])
                new_id = str(made.get("id", ""))
                audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
                      environment=ctx.environment, event="alma_write", action="POST set", set_id=new_id,
                      name=s["name"])
                for chunk in batches(s["ids"], ADD_CHUNK):
                    client.add_set_members(new_id, chunk)
                audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
                      environment=ctx.environment, event="alma_write", action="add set members", set_id=new_id,
                      count=len(s["ids"]))
                rows.append([s["name"], new_id, len(s["ids"]), "Created"])
            except AlmaError as e:
                failed += 1
                rows.append([s["name"], new_id, len(s["ids"]), f"Failed: {e}"])
                ctx.log(f"  failed: {e}")
        made = len(rows) - failed
        return (Result(ok=not failed, summary=f"Created {made} of {len(rows)} set(s) in Alma {ctx.environment_label}."
                       + (" Sets marked Failed may exist but be incomplete: check them in Alma." if failed else ""))
                .table("Sets", ["Name", "Set ID", "Records", "Result"], rows))
