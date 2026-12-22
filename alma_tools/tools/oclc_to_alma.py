"""OCLC to Alma: create Alma records from WorldCat.

Rewrites of NLM's "OCLC to Alma - Book" (book_workflow.py), "- Journal" (journal_workflow.py)
and "- Book batch" (ebook_batch_workflow.py), plus a print batch of our own. In two steps,
like every tool that writes:
  run     check whether Alma already has the ISBN/ISSN (catalog search), choose the best
          WorldCat record, prepare it and show it. Nothing is created.
  create  check Alma again, then create the bib (and a holding with an item, or a portfolio).
How a record is chosen and prepared comes from a rules profile on the Rules page
(oclc_rules.py, oclc.py): scoring, the fields removed, and the 090 call number made from the
050/055. Differences from NLM's scripts:
  - NLM's record changes (removing its list of fields, moving subject headings to 950,
    adding 041/044 and local 9XX fields) are options, off by default.
  - A holding is only made together with an item, with the library, location and barcode
    staff give (items.py); NLM made a holding in NLM / GENCOLL and no item.
  - NLM auto-accepted records scoring 100+; here a person always confirms.
  - The eBook tool doesn't change e-service parser settings (that's Alma configuration).
"""

import datetime
import json
import re
from xml.etree import ElementTree as ET

from .. import items, marc, sru
from ..alma import AlmaError
from ..batch import BatchTool, Column, read_rows
from ..config import ConfigError
from ..oclc import OclcError, bib_for_alma, choose, clean_isbn, clean_issn, normalize, parse_record
from ..registry import Context, Field, Result, Tool, ToolError, profile_field
from ..runs import audit

RECORD = "new_record.xml"
STATE = "state.json"
MAX_EBOOKS = 200
MAX_PRINT = 200

NLM_OPTIONS = (
    Field("nlm_cleanup", "Remove fields NLM doesn't keep and move subject headings to 950 (NLM practice)", "checkbox",
          required=False, help="Removes 012, 016, 029, 037, 049, 051, 060, 096, 265, 380, 386, 541, 561-563, 752, 758, "
                               "776, 850, 856, 886, 887, 891, 938, 948, 994 and changes 6XX to 950."),
    Field("nlm_fields", "Add NLM's local fields (041/044 from the 008, 992-999 cataloging stamps)", "checkbox",
          required=False),
)
CHOICE_FIELDS = (
    Field("extra_agencies", "Extra cataloguing agencies for this run", "text", required=False,
          help="Comma-separated, e.g. AEU, CaOONL. They get the same points as the agencies on the Rules page."),
    Field("keep_fields", "Don't remove the fields listed on the Rules page", "checkbox", required=False),
)
ITEM_FIELDS = (
    Field("barcode", "Item barcode", "text", required=False,
          help="With a library and location, a holding and an item are created. Leave all three empty to create "
               "the bib only (e.g. when an import profile will add the items)."),
    Field("library", "Library", "text", required=False, help="Alma library code or name (852 $b)."),
    Field("location", "Location", "text", required=False, help="Alma location code or name (852 $c)."),
    Field("material_type", "Material type", "text", required=False,
          help="Empty = the rules profile's default (UAL: Book)."),
    Field("item_policy", "Item policy", "text", required=False, help="Empty = the rules profile's default (UAL: none)."),
    Field("receiving_date", "Receiving date", "text", required=False,
          help="YYYY-MM-DD, e.g. the day the books arrived. Empty = the day the item is created."),
)
NOTE_FIELD = Field("note_590", "Local note (590 $a)", "text", required=False,
                   help="e.g. “University of Alberta copy in the Smith collection.” The rules add the 590 $5 "
                        "(UAL: CaAEU). Empty = no 590.")
CANDIDATE_COLUMNS = ["OCLC number", "Title", "Score", "Level", "Agency", "Points for fields", "Fields", "Note"]


def candidate_rows(choice) -> list[list]:
    return [[c["oclc_number"], c["title"], c["score"], c["level"].replace(" ", "blank") or "", c["agency"],
             c.get("points", ""), c["fields"], c["note"]] for c in choice.candidates]


def extra_agencies(ctx: Context) -> tuple[str, ...]:
    return tuple(a.strip() for a in (ctx.params.get("extra_agencies") or "").split(",") if a.strip())


def alma_matches(ctx: Context, index: str, number: str) -> tuple[list[str] | None, str]:
    """MMS IDs Alma's catalog has for the number, or (None, why) if the catalog couldn't be searched."""
    try:
        found = sru.search(ctx.sru_url(), index, number, limit=20)
    except (AlmaError, ConfigError) as e:
        return None, str(e)
    ids = []
    for xml in found.records:
        mms = ET.fromstring(xml).findtext("controlfield[@tag='001']") or "?"
        ids.append(mms)
    return ids, ""


def describe_matches(ids, why) -> str:
    if ids is None:
        return f"Couldn't check: {why}"
    return "Not in Alma" if not ids else f"Already in Alma: {', '.join(ids)}"


def note_field(text: str, values: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    """The local 590 for normalize's extra_fields: $a as staff gave it, $5 from the rules."""
    text = " ".join((text or "").split())
    if not text:
        return []
    code = str(values.get("local_note_code") or "").strip()
    return [("590", [("a", text)] + ([("5", code)] if code else []))]


def check_date(text: str) -> str:
    """A YYYY-MM-DD date, or "" for none. ValueError if it isn't one."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f"The receiving date “{text}” isn't a date like 2026-12-31.") from None


def prepare(ctx: Context, choice, values: dict, call_number: bool = True, note: str | None = None,
            **nlm) -> tuple[str, dict]:
    """The chosen record made ready for Alma with the rules (and any NLM options), and the report."""
    report = {}
    extra = list(nlm.pop("extra_fields", ())) + note_field(ctx.params.get("note_590") if note is None else note, values)
    record = normalize(choice.marcxml, bool(ctx.params.get("nlm_cleanup")), bool(ctx.params.get("nlm_fields")),
                       rules=values, cleanup=not ctx.params.get("keep_fields"), make_call_number=call_number,
                       report=report, extra_fields=extra, **nlm)
    return record, report


def existing_plan(client, ids: list[str], req, values: dict) -> tuple[str, str, str]:
    """What to do when Alma already has the number: ("skip", why, "") or ("add", what, holding id or "")."""
    found = ", ".join(ids)
    if values.get("existing") != "add":
        return "skip", f"Already in Alma ({found}): skipped, as the rules say.", ""
    if len(ids) != 1:
        return "skip", f"Already in Alma more than once ({found}): skipped, to add to the right one by hand.", ""
    if not req.wanted:
        return "skip", f"Already in Alma ({found}): give a barcode, library and location to add an item to it.", ""
    if req.problems:
        return "skip", f"Already in Alma ({found}): " + " ".join(req.problems), ""
    hid = items.existing_holding(client, ids[0], req.library, req.location)
    where = f"its holding {hid}" if hid else "a new holding"
    return "add", f"Add an item to existing bib {ids[0]}, on {where} in {req.library} / {req.location}.", hid


class OclcToAlma(Tool):
    category = "OCLC to Alma"
    uses_oclc = True
    writes_to_alma = True
    actions = ("create",)
    kind = "isbn"                       # or "issn"
    sru_index = "alma.isbn"

    def form_fields(self, settings):
        return self.fields[:1] + (profile_field(settings, "oclc"),) + self.fields[1:]

    def clean(self, text: str) -> str:
        return clean_isbn(text) if self.kind == "isbn" else clean_issn(text)

    def run(self, ctx: Context) -> Result:
        try:
            number = self.clean(ctx.params["number"])
        except ValueError as e:
            raise ToolError(str(e)) from e
        try:
            received = check_date(ctx.params.get("receiving_date"))
        except ValueError as e:
            raise ToolError(str(e)) from e
        rules = ctx.rules("oclc")
        values = rules["values"]
        client = ctx.client()
        req = items.request_from(values, {**ctx.params, "receiving_date": received})
        if req.wanted:
            ctx.log("Checking the holding and item details with Alma...")
            items.check(req, items.AlmaCodes(client), values)
        label = self.kind.upper()
        ctx.log(f"Searching Alma {ctx.environment_label} for {label} {number}...")
        ids, why = alma_matches(ctx, self.sru_index, number)
        ctx.log(describe_matches(ids, why))
        about = [(label, number), (f"In Alma {ctx.environment_label}", describe_matches(ids, why)),
                 ("Rules", f"{rules['profile']} (rules version {rules['version']})")]
        if ids:
            mode, what, hid = existing_plan(client, ids, req, values)
            ctx.log(what)
            result = Result(ok=mode == "add", summary=what).pairs("Search", about + [("Holding and item", req.describe())])
            if mode == "add":
                (ctx.run.work / STATE).write_text(json.dumps({"mode": "add", "number": number, "mms_id": ids[0],
                                                              "holding_id": hid, "item": req.to_dict()}),
                                                  encoding="utf-8")
                result.action("create", f"Add the item in Alma {ctx.environment_label}",
                              f"This adds an item{'' if hid else ' and a holding'} to bib {ids[0]} in Alma "
                              f"{ctx.environment_label}. Continue?")
            return result

        ctx.log(f"Searching WorldCat for {label} {number}...")
        try:
            choice = choose(ctx.oclc(), self.kind, number, values, extra_agencies(ctx), ctx.log)
        except OclcError as e:
            raise ToolError(str(e)) from e
        if not choice.chosen:
            result = Result(ok=False, summary=f"No WorldCat record in {', '.join(values.get('languages') or ['any language'])} "
                                              f"has {number} in its {'020' if self.kind == 'isbn' else '022'} $a."
                            ).pairs("Search", about)
            if choice.candidates:
                result.table("WorldCat records looked at", CANDIDATE_COLUMNS, candidate_rows(choice))
            return result

        record, report = prepare(ctx, choice, values)
        (ctx.run.work / RECORD).write_text(record, encoding="utf-8")
        (ctx.run.work / STATE).write_text(json.dumps({"number": number, "alma_ids": ids, "item": req.to_dict(),
                                                      "checks": report["callnumber_checks"]}), encoding="utf-8")
        c = choice.chosen
        call = report["callnumber"] or f"none ({report['callnumber_note']})"
        ok = not req.problems
        summary = (f"WorldCat record {c['oclc_number']} is ready to add to Alma {ctx.environment_label}." if ok else
                   "The holding and item details need fixing (below); nothing can be created until they're right.")
        result = Result(ok=ok, summary=summary)
        result.pairs("Search", about + [("Chosen WorldCat record", f"{c['oclc_number']}: {c['title']}"),
                                        ("Score", c["score"]), ("Call number", call),
                                        ("Holding and item", req.describe())])
        if report["callnumber_checks"]:
            result.items("Check in Alma afterwards", report["callnumber_checks"])
        if req.problems:
            result.items("Holding and item problems", req.problems)
        result.table("WorldCat records looked at", CANDIDATE_COLUMNS, candidate_rows(choice))
        result.items("Fields removed by the rules", report["removed"], empty="None")
        result.text("The record that would be created", "\n".join(marc.field_lines(record)))
        if ok:
            result.action("create", f"Create this record in Alma {ctx.environment_label}",
                          f"This creates a new bib record in Alma {ctx.environment_label}"
                          + (f", with a holding and an item in {req.library} / {req.location}" if req.wanted else "")
                          + ". Continue?")
        return result

    def create(self, ctx: Context) -> Result:
        state = json.loads((ctx.run.work / STATE).read_text(encoding="utf-8"))
        req = items.ItemRequest(**state.get("item", {}))
        client = ctx.client()
        if state.get("mode") == "add":
            return self.add_to_existing(ctx, client, state, req)
        record = (ctx.run.work / RECORD).read_text(encoding="utf-8")
        ids, _ = alma_matches(ctx, self.sru_index, state["number"])
        if ids and set(ids) - set(state["alma_ids"] or []):
            raise ToolError(f"Alma now has a record for {state['number']} ({', '.join(ids)}) that wasn't there when "
                            "you checked, so nothing was created.")
        if req.barcode and client.barcode_in_use(req.barcode):
            raise ToolError(f"Barcode {req.barcode} is now used by another item in Alma, so nothing was created.")
        ctx.log(f"Creating the bib in Alma {ctx.environment_label}...")
        saved = client.post_xml("bibs", bib_for_alma(record))
        mms_id = ET.fromstring(saved).findtext("mms_id") or ""
        audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
              environment=ctx.environment, event="alma_write", action="POST bib", mms_id=mms_id,
              number=state["number"])
        if not req.wanted:
            return Result(summary=f"Created bib {mms_id} in Alma {ctx.environment_label}.").table(
                "Created", ["What", "Result"], [["Bib", mms_id]])
        ctx.log("Creating the holding and the item...")
        ok, what = items.create(ctx, client, mms_id, req, ET.fromstring(record), self.slug, serial=self.kind == "issn")
        result = (Result(ok=ok, summary=(f"Created {what} in Alma {ctx.environment_label}." if ok else what))
                  .table("Created", ["What", "Result"], [["Bib", mms_id], ["Holding and item", what]]))
        if state.get("checks"):
            result.items("Check in Alma", state["checks"])
        return result

    def add_to_existing(self, ctx: Context, client, state: dict, req) -> Result:
        ok, what = add_item(ctx, client, state["mms_id"], req, self.slug, serial=self.kind == "issn")
        return (Result(ok=ok, summary=(f"Added {what} in Alma {ctx.environment_label}." if ok else what))
                .table("Added", ["What", "Result"], [["Existing bib", state["mms_id"]], ["Item", what]]))


def add_item(ctx: Context, client, mms_id: str, req, tool: str, serial: bool = False) -> tuple[bool, str]:
    """Add the item to an existing bib: on its holding for the library and location (looked up
    again now), or on a new holding with the bib's 090 as call number."""
    record = ET.fromstring(client.get_bib(mms_id)).find("record")        # Alma's own, no namespace
    if record is None:
        record = ET.Element("record")
    hid = items.existing_holding(client, mms_id, req.library, req.location)
    ctx.log(f"Adding the item to bib {mms_id}" + (f", holding {hid}..." if hid else ", on a new holding..."))
    return items.create(ctx, client, mms_id, req, record, tool, serial=serial, holding_id=hid, new_bib=False)


class OclcBook(OclcToAlma):
    slug = "oclc_book"
    name = "OCLC to Alma – Book"
    summary = "Create an Alma record for a book from the best WorldCat record for its ISBN."
    description = ("Checks whether Alma already has the ISBN, finds the best WorldCat record whose 020 $a is that "
                   "ISBN (scored by the rules on the Rules page), prepares it and shows it. Once you confirm, creates "
                   "it in Alma, with a holding and an item if you give a barcode, library and location. Needs an "
                   "OCLC WorldCat Metadata API key.")
    fields = (Field("number", "ISBN", "text"), *ITEM_FIELDS, NOTE_FIELD, *CHOICE_FIELDS, *NLM_OPTIONS)


class OclcJournal(OclcToAlma):
    slug = "oclc_journal"
    name = "OCLC to Alma – Journal"
    summary = "Create an Alma record for a journal from the best WorldCat record for its ISSN."
    description = ("Checks whether Alma already has the ISSN, finds the best WorldCat record whose 022 $a is that "
                   "ISSN (scored by the rules on the Rules page), prepares it and shows it. Once you confirm, creates "
                   "it in Alma, with a holding and an item if you give a barcode, library and location. Needs an "
                   "OCLC WorldCat Metadata API key.")
    fields = (Field("number", "ISSN", "text"), *ITEM_FIELDS, NOTE_FIELD, *CHOICE_FIELDS, *NLM_OPTIONS)
    kind, sru_index = "issn", "alma.issn"


# ---------------------------------------------------------------- eBooks, from a spreadsheet


def portfolio_xml(mms_id: str, title: str, doi: str, p: dict) -> str:
    """An electronic portfolio for the bib in the chosen collection and service (NLM's template)."""
    port = ET.Element("portfolio")
    for tag, value in (("is_local", "true"), ("is_standalone", "false"), ("material_type", "BOOK"),
                       ("library", p["library"].strip())):
        ET.SubElement(port, tag).text = value
    meta = ET.SubElement(port, "resource_metadata")
    ET.SubElement(meta, "title").text = title
    ET.SubElement(meta, "mms_id").text = mms_id
    coll = ET.SubElement(port, "electronic_collection")
    ET.SubElement(coll, "id").text = p["collection_id"].strip()
    ET.SubElement(coll, "service").text = p["service_id"].strip()
    ET.SubElement(port, "availability").text = "11"
    link = ET.SubElement(port, "linking_details")
    ET.SubElement(link, "url_type_override").text = "param"
    ET.SubElement(link, "parser_parameters_override").text = f"bkey={doi}" if doi else ""
    ET.SubElement(link, "proxy_enabled").text = "false"
    if (p.get("license") or "").strip():
        ET.SubElement(port, "license").text = p["license"].strip()
    if (p.get("activation_date") or "").strip():
        ET.SubElement(port, "activation_date").text = p["activation_date"].strip()
    return ET.tostring(port, encoding="unicode")


def doi_and_url(marcxml: str) -> tuple[str, str]:
    record = parse_record(marcxml)
    urls = [s.text.strip() for f in record.findall("datafield[@tag='856']") for s in f.findall("subfield[@code='u']")
            if s.text]
    for u in urls:
        m = re.search(r"10\.\d{4,9}/[^\s\"'<>]+", u)
        if m:
            return m.group(0), urls[0]
    return "", urls[0] if urls else ""


class OclcEbookBatch(Tool):
    slug = "oclc_ebook_batch"
    name = "OCLC to Alma – eBook batch"
    category = "OCLC to Alma"
    summary = "Create Alma records with electronic portfolios for a spreadsheet of eISBNs, from WorldCat."
    description = ("For each eISBN: skips it if Alma already has it, otherwise finds the best English-language "
                   "WorldCat record (as OCLC to Alma – Book does) and shows what would be created. Once you "
                   "confirm, creates each bib with a portfolio in the electronic collection and service you give. "
                   f"At most {MAX_EBOOKS} rows at a time. Needs an OCLC WorldCat Metadata API key.")
    columns = [Column("isbn", "eISBN", aliases=("ISBN", "E-ISBN", "EISBN")),
               Column("title", "Book Title", required=False, aliases=("Title",))]
    fields = (
        Field("spreadsheet", "Spreadsheet (.xlsx or .csv)", "file", accept="xlsx,csv",
              help="First row: eISBN, and optionally Book Title (NLM's template columns No., Book Title, Series, "
                   "Edition, eISBN work as they are)."),
        Field("collection_id", "Electronic collection ID", "text", help="Where the portfolios go."),
        Field("service_id", "Electronic service ID", "text"),
        Field("library", "Library code", "text"),
        Field("license", "License code", "text", required=False),
        Field("activation_date", "Activation date", "text", required=False, help="e.g. 2026-12-31Z"),
        NOTE_FIELD,
        *CHOICE_FIELDS,
        *NLM_OPTIONS,
    )
    uses_oclc = True
    writes_to_alma = True
    actions = ("create",)

    def form_fields(self, settings):
        return self.fields[:1] + (profile_field(settings, "oclc"),) + self.fields[1:]

    def run(self, ctx: Context) -> Result:
        rows = read_rows(ctx.input_file("spreadsheet"), self.columns)
        if len(rows) > MAX_EBOOKS:
            raise ToolError(f"The spreadsheet has {len(rows)} rows; the most at once is {MAX_EBOOKS}.")
        values = ctx.rules("oclc")["values"]
        ctx.client()
        oclc = ctx.oclc()
        extra = []
        if ctx.params.get("nlm_fields"):
            today = datetime.date.today().strftime("%Y%m%d")
            extra = [("911", [("a", "Electronic only")]),
                     ("998", [("a", f"ERMSLC {ctx.params.get('license') or ''}".strip()), ("b", today)])]
        folder = ctx.run.work / "records"
        folder.mkdir(exist_ok=True)
        plan, table = [], []
        for number, row in rows:
            ctx.log(f"Row {number}: {row['isbn']}")
            try:
                isbn = clean_isbn(row["isbn"])
                ids, why = alma_matches(ctx, "alma.isbn", isbn)
                if ids:
                    table.append([number, isbn, "Already in Alma", ", ".join(ids), "", ""])
                    continue
                choice = choose(oclc, "isbn", isbn, values, extra_agencies(ctx), ctx.log)
                if not choice.chosen:
                    table.append([number, isbn, "Not found in WorldCat", "No record with this ISBN in 020 $a in the "
                                  "rules' cataloguing languages", "", ""])
                    continue
                c = choice.chosen
                record, _ = prepare(ctx, choice, values, call_number=False, extra_fields=extra, local_999="WTC")
                doi, url = doi_and_url(choice.marcxml)
                (folder / f"{number}.xml").write_text(record, encoding="utf-8")
                plan.append({"row": number, "isbn": isbn, "title": c["title"], "doi": doi, "oclc": c["oclc_number"]})
                note = "" if ids is not None else f"Alma not checked: {why}"
                table.append([number, isbn, "Will create", note, f"{c['oclc_number']} (score {c['score']})", doi or url])
            except (ValueError, OclcError) as e:
                table.append([number, row["isbn"], "Problem", str(e), "", ""])
        (ctx.run.work / STATE).write_text(json.dumps(plan), encoding="utf-8")
        columns = ["Row", "eISBN", "Status", "Notes", "WorldCat record", "DOI / URL"]
        BatchTool._write_sheet(ctx.output_file("plan.xlsx"), columns, table)
        result = Result(summary=f"{len(plan)} of {len(rows)} eBook(s) would be created in Alma {ctx.environment_label}.",
                        files=["plan.xlsx"]).table("eBooks", columns, table)
        if plan:
            result.action("create", f"Create {len(plan)} record(s) in Alma {ctx.environment_label}",
                          f"This creates {len(plan)} bib record(s), each with a portfolio in collection "
                          f"{ctx.params['collection_id']}, in Alma {ctx.environment_label}. Continue?")
        return result

    def create(self, ctx: Context) -> Result:
        plan = json.loads((ctx.run.work / STATE).read_text(encoding="utf-8"))
        client = ctx.client()
        rows, failed = [], 0
        for i, p in enumerate(plan, start=1):
            ctx.log(f"[{i}/{len(plan)}] {p['isbn']}")
            ids, _ = alma_matches(ctx, "alma.isbn", p["isbn"])
            if ids:
                rows.append([p["row"], p["isbn"], "", "", "Skipped: now in Alma (" + ", ".join(ids) + ")"])
                continue
            record = (ctx.run.work / "records" / f"{p['row']}.xml").read_text(encoding="utf-8")
            try:
                mms_id = ET.fromstring(client.post_xml("bibs", bib_for_alma(record))).findtext("mms_id") or ""
                audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
                      environment=ctx.environment, event="alma_write", action="POST bib", mms_id=mms_id, isbn=p["isbn"])
            except AlmaError as e:
                failed += 1
                rows.append([p["row"], p["isbn"], "", "", f"Failed: {e}"])
                continue
            try:
                port = ET.fromstring(client.post_xml(f"bibs/{mms_id}/portfolios",
                                                     portfolio_xml(mms_id, p["title"], p["doi"], ctx.params)))
                pid = port.findtext("id") or ""
                audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
                      environment=ctx.environment, event="alma_write", action="POST portfolio", mms_id=mms_id,
                      portfolio_id=pid)
                rows.append([p["row"], p["isbn"], mms_id, pid, "Created"])
            except AlmaError as e:
                failed += 1
                rows.append([p["row"], p["isbn"], mms_id, "", f"Bib created, portfolio failed: {e}"])
        columns = ["Row", "eISBN", "MMS ID", "Portfolio ID", "Result"]
        BatchTool._write_sheet(ctx.output_file("results.xlsx"), columns, rows)
        made = sum(1 for r in rows if r[4] == "Created")
        return (Result(ok=not failed, summary=f"Created {made} of {len(plan)} eBook record(s) in Alma "
                                              f"{ctx.environment_label}" + (f"; {failed} had problems." if failed else "."),
                       files=["results.xlsx"]).table("eBooks", columns, rows))


# ---------------------------------------------------------------- print books, from a spreadsheet


class OclcPrintBatch(Tool):
    slug = "oclc_print_batch"
    name = "OCLC to Alma – Print batch"
    category = "OCLC to Alma"
    summary = "Create Alma records with a holding and an item for a spreadsheet of ISBNs and barcodes, from WorldCat."
    description = ("One row per book: ISBN, barcode, library and location (and optionally material type, item "
                   "policy, receiving date and 590 note, to differ from the form). For each row it checks whether Alma "
                   "already has the ISBN (and skips it, or adds the item to that record, as the rules say), finds the "
                   "best WorldCat record (as OCLC to Alma – Book does), makes the call number, and checks the "
                   "barcode, library and location with Alma. Once you confirm, it creates each bib with its holding "
                   f"and item. At most {MAX_PRINT} rows at a time. Needs an OCLC WorldCat Metadata API key.")
    columns = [Column("isbn", "ISBN", aliases=("ISBN-13", "ISBN 13")),
               Column("barcode", "Barcode", required=False, aliases=("Item barcode",)),
               Column("library", "Library", aliases=("Library code",)),
               Column("location", "Location", aliases=("Location code",)),
               Column("material_type", "Material type", required=False),
               Column("item_policy", "Item policy", required=False),
               Column("receiving_date", "Receiving date", required=False, aliases=("Received", "Arrival date")),
               Column("note_590", "590", required=False, aliases=("590 $a", "590 note", "Local note"))]
    fields = (
        Field("spreadsheet", "Spreadsheet (.xlsx or .csv)", "file", accept="xlsx,csv",
              help="First row: ISBN, Barcode, Library, Location, and optionally Material type, Item policy, "
                   "Receiving date (YYYY-MM-DD) and 590 (the 590 $a text)."),
        Field("material_type", "Material type", "text", required=False,
              help="For rows without one. Empty = the rules profile's default (UAL: Book)."),
        Field("item_policy", "Item policy", "text", required=False,
              help="For rows without one. Empty = the rules profile's default (UAL: none)."),
        Field("receiving_date", "Receiving date", "text", required=False,
              help="YYYY-MM-DD, for rows without one. Empty = the day the items are created."),
        Field("note_590", "Local note (590 $a)", "text", required=False,
              help="For rows without one. The rules add the $5 (UAL: CaAEU). Empty = no 590."),
        *CHOICE_FIELDS,
    )
    uses_oclc = True
    writes_to_alma = True
    actions = ("create",)
    PLAN_COLUMNS = ["Row", "ISBN", "Status", "Notes", "WorldCat record", "Call number", "Holding and item", "Check"]

    def form_fields(self, settings):
        return self.fields[:1] + (profile_field(settings, "oclc"),) + self.fields[1:]

    def run(self, ctx: Context) -> Result:
        rows = read_rows(ctx.input_file("spreadsheet"), self.columns)
        if len(rows) > MAX_PRINT:
            raise ToolError(f"The spreadsheet has {len(rows)} rows; the most at once is {MAX_PRINT}.")
        rules = ctx.rules("oclc")
        values = rules["values"]
        client = ctx.client()
        codes = items.AlmaCodes(client)
        oclc = ctx.oclc()
        folder = ctx.run.work / "records"
        folder.mkdir(exist_ok=True)
        plan, table, barcodes = [], [], set()
        for number, row in rows:
            ctx.log(f"Row {number}: {row['isbn']}")
            given = {k: str(row.get(k) or ctx.params.get(k) or "").strip()
                     for k in ("material_type", "item_policy", "receiving_date", "note_590")}
            try:
                isbn = clean_isbn(row["isbn"])
                given["receiving_date"] = check_date(given["receiving_date"])
            except ValueError as e:
                table.append([number, row["isbn"], "Problem", str(e), "", "", "", ""])
                continue
            req = items.request_from(values, {**given, "barcode": row.get("barcode"), "library": row.get("library"),
                                              "location": row.get("location")})
            if not req.wanted:
                req.problems.append("Give the barcode, library and location for this row.")
            else:
                items.check(req, codes, values, barcodes)
            if req.problems:
                table.append([number, isbn, "Problem", " ".join(req.problems), "", "", req.describe(), ""])
                continue
            ids, why = alma_matches(ctx, "alma.isbn", isbn)
            if ids:
                mode, what, hid = existing_plan(client, ids, req, values)
                if mode == "add":
                    plan.append({"row": number, "isbn": isbn, "item": req.to_dict(), "mode": "add", "mms_id": ids[0]})
                    table.append([number, isbn, "Will add item", what, "", "", req.describe(), ""])
                else:
                    table.append([number, isbn, "Already in Alma", what, "", "", "", ""])
                continue
            try:
                choice = choose(oclc, "isbn", isbn, values, extra_agencies(ctx), ctx.log)
            except OclcError as e:
                table.append([number, isbn, "Problem", str(e), "", "", "", ""])
                continue
            if not choice.chosen:
                table.append([number, isbn, "Not found in WorldCat", "No record with this ISBN in 020 $a in the "
                              "rules' cataloguing languages", "", "", "", ""])
                continue
            record, report = prepare(ctx, choice, values, note=given["note_590"])
            (folder / f"{number}.xml").write_text(record, encoding="utf-8")
            check = " ".join(report["callnumber_checks"])
            plan.append({"row": number, "isbn": isbn, "item": req.to_dict(), "check": check})
            c = choice.chosen
            note = "" if ids is not None else f"Alma not checked: {why}"
            table.append([number, isbn, "Will create", note, f"{c['oclc_number']} (score {c['score']})",
                          report["callnumber"] or f"none ({report['callnumber_note']})", req.describe(), check])
        (ctx.run.work / STATE).write_text(json.dumps(plan), encoding="utf-8")
        BatchTool._write_sheet(ctx.output_file("plan.xlsx"), self.PLAN_COLUMNS, table)
        adds = sum(1 for p in plan if p.get("mode") == "add")
        summary = (f"{len(plan) - adds} of {len(rows)} book(s) would be created in Alma {ctx.environment_label}, "
                   f"each with a holding and an item.")
        if adds:
            summary += f" {adds} would get an item on the record Alma already has."
        result = Result(summary=summary, files=["plan.xlsx"])
        result.pairs("Rules", [("Profile", f"{rules['profile']} (rules version {rules['version']})")])
        result.table("Books", self.PLAN_COLUMNS, table)
        if plan:
            result.action("create", f"Create {len(plan)} record(s) in Alma {ctx.environment_label}",
                          f"This creates {len(plan) - adds} bib record(s), each with a holding and an item"
                          + (f", and adds {adds} item(s) to existing records" if adds else "")
                          + f", in Alma {ctx.environment_label}. Continue?")
        return result

    def create(self, ctx: Context) -> Result:
        plan = json.loads((ctx.run.work / STATE).read_text(encoding="utf-8"))
        client = ctx.client()
        rows, failed = [], 0
        for i, p in enumerate(plan, start=1):
            ctx.log(f"[{i}/{len(plan)}] {p['isbn']}")
            req = items.ItemRequest(**p["item"])
            ids, _ = alma_matches(ctx, "alma.isbn", p["isbn"])
            if p.get("mode") == "add":
                if ids != [p["mms_id"]]:
                    rows.append([p["row"], p["isbn"], "", "Skipped: Alma's records for this ISBN changed since the "
                                                          "check (" + (", ".join(ids or []) or "none") + ")"])
                    continue
                if req.barcode and client.barcode_in_use(req.barcode):
                    rows.append([p["row"], p["isbn"], "", f"Skipped: barcode {req.barcode} is now used in Alma"])
                    continue
                ok, what = add_item(ctx, client, p["mms_id"], req, self.slug)
                failed += 0 if ok else 1
                rows.append([p["row"], p["isbn"], p["mms_id"], "Added: " + what if ok else what])
                continue
            if ids:
                rows.append([p["row"], p["isbn"], "", "Skipped: now in Alma (" + ", ".join(ids) + ")"])
                continue
            if req.barcode and client.barcode_in_use(req.barcode):
                rows.append([p["row"], p["isbn"], "", f"Skipped: barcode {req.barcode} is now used in Alma"])
                continue
            record = (ctx.run.work / "records" / f"{p['row']}.xml").read_text(encoding="utf-8")
            try:
                mms_id = ET.fromstring(client.post_xml("bibs", bib_for_alma(record))).findtext("mms_id") or ""
                audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
                      environment=ctx.environment, event="alma_write", action="POST bib", mms_id=mms_id, isbn=p["isbn"])
            except AlmaError as e:
                failed += 1
                rows.append([p["row"], p["isbn"], "", f"Failed: {e}"])
                continue
            ok, what = items.create(ctx, client, mms_id, req, ET.fromstring(record), self.slug)
            failed += 0 if ok else 1
            rows.append([p["row"], p["isbn"], mms_id, "Created: " + what if ok else what, p.get("check", "")])
        rows = [r + [""] * (5 - len(r)) for r in rows]
        columns = ["Row", "ISBN", "MMS ID", "Result", "Check"]
        BatchTool._write_sheet(ctx.output_file("results.xlsx"), columns, rows)
        made = sum(1 for r in rows if r[3].startswith(("Created", "Added")))
        return (Result(ok=not failed, summary=f"Created {made} of {len(plan)} book(s) in Alma {ctx.environment_label}"
                                              + (f"; {failed} had problems." if failed else "."),
                       files=["results.xlsx"]).table("Books", columns, rows))
