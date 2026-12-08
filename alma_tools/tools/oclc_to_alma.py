"""OCLC to Alma: create Alma records from WorldCat.

Rewrites of NLM's "OCLC to Alma - Book" (book_workflow.py), "- Journal" (journal_workflow.py)
and "- Book batch" (ebook_batch_workflow.py). In two steps, like every tool that writes:
  run     check whether Alma already has the ISBN/ISSN (catalog search), choose the best
          WorldCat record (rules in oclc.py), prepare it and show it. Nothing is created.
  create  check Alma again, then create the bib (and a holding or portfolio).
Differences from NLM's scripts:
  - NLM's record changes (removing fields such as 856 and 776, moving subject headings to 950,
    adding 041/044 and local 9XX fields) are options, off by default.
  - The holding's library, location and 852 shelving scheme are fields (NLM's were fixed to
    NLM / GENCOLL / NLM classification); leave them empty for no holding.
  - NLM auto-accepted records scoring 100+; here a person always confirms.
  - The eBook tool doesn't change e-service parser settings (that's Alma configuration).
"""

import datetime
import json
import re
from xml.etree import ElementTree as ET

from .. import marc, sru
from ..alma import AlmaError
from ..batch import BatchTool, Column, read_rows
from ..config import ConfigError
from ..oclc import OclcError, bib_for_alma, choose, clean_isbn, clean_issn, normalize, parse_record
from ..registry import Context, Field, Result, Tool, ToolError
from ..runs import audit

RECORD = "new_record.xml"
STATE = "state.json"
MAX_EBOOKS = 200

NLM_OPTIONS = (
    Field("nlm_cleanup", "Remove fields NLM doesn't keep and move subject headings to 950 (NLM practice)", "checkbox",
          required=False, help="Removes 012, 016, 029, 037, 049, 051, 060, 096, 265, 380, 386, 541, 561-563, 752, 758, "
                               "776, 850, 856, 886, 887, 891, 938, 948, 994 and changes 6XX to 950."),
    Field("nlm_fields", "Add NLM's local fields (041/044 from the 008, 992-999 cataloging stamps)", "checkbox",
          required=False),
)
CANDIDATE_COLUMNS = ["OCLC number", "Title", "Score", "Level", "Agency", "Fields", "Note"]


def candidate_rows(choice) -> list[list]:
    return [[c["oclc_number"], c["title"], c["score"], c["level"].replace(" ", "blank (full)") or "",
             c["agency"], c["fields"], c["note"]] for c in choice.candidates]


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


class OclcToAlma(Tool):
    category = "OCLC to Alma"
    uses_oclc = True
    writes_to_alma = True
    actions = ("create",)
    kind = "isbn"                       # or "issn"
    sru_index = "alma.isbn"

    def clean(self, text: str) -> str:
        return clean_isbn(text) if self.kind == "isbn" else clean_issn(text)

    def run(self, ctx: Context) -> Result:
        try:
            number = self.clean(ctx.params["number"])
        except ValueError as e:
            raise ToolError(str(e)) from e
        ctx.client()
        label = self.kind.upper()
        ctx.log(f"Searching Alma {ctx.environment_label} for {label} {number}...")
        ids, why = alma_matches(ctx, self.sru_index, number)
        ctx.log(describe_matches(ids, why))

        ctx.log(f"Searching WorldCat for {label} {number}...")
        try:
            choice = choose(ctx.oclc(), self.kind, number, ctx.log)
        except OclcError as e:
            raise ToolError(str(e)) from e
        about = [(label, number), (f"In Alma {ctx.environment_label}", describe_matches(ids, why))]
        if not choice.chosen:
            result = Result(ok=False, summary=f"No English-language WorldCat record has {number} in its "
                                              f"{'020' if self.kind == 'isbn' else '022'} $a.").pairs("Search", about)
            if choice.candidates:
                result.table("WorldCat records looked at", CANDIDATE_COLUMNS, candidate_rows(choice))
            return result

        record = normalize(choice.marcxml, bool(ctx.params.get("nlm_cleanup")), bool(ctx.params.get("nlm_fields")))
        (ctx.run.work / RECORD).write_text(record, encoding="utf-8")
        (ctx.run.work / STATE).write_text(json.dumps({"number": number, "alma_ids": ids}), encoding="utf-8")
        c = choice.chosen
        holding = self.holding_text(ctx)
        result = Result(summary=f"WorldCat record {c['oclc_number']} is ready to add to Alma {ctx.environment_label}."
                        + (" Alma already has this number: check it isn't a duplicate." if ids else ""))
        result.pairs("Search", about + [("Chosen WorldCat record", f"{c['oclc_number']}: {c['title']}"),
                                        ("Score", c["score"]), ("Holding", holding or "none")])
        result.table("WorldCat records looked at", CANDIDATE_COLUMNS, candidate_rows(choice))
        result.text("The record that would be created", "\n".join(marc.field_lines(record)))
        result.action("create", f"Create this record in Alma {ctx.environment_label}",
                      f"This creates a new bib record in Alma {ctx.environment_label}"
                      + (f" with a holding in {holding}" if holding else "") + ". Continue?")
        return result

    def holding_text(self, ctx: Context) -> str:
        lib, loc = (ctx.params.get("library") or "").strip(), (ctx.params.get("location") or "").strip()
        return f"{lib} / {loc}" if lib and loc else ""

    def create(self, ctx: Context) -> Result:
        record = (ctx.run.work / RECORD).read_text(encoding="utf-8")
        state = json.loads((ctx.run.work / STATE).read_text(encoding="utf-8"))
        client = ctx.client()
        ids, _ = alma_matches(ctx, self.sru_index, state["number"])
        if ids and set(ids) - set(state["alma_ids"] or []):
            raise ToolError(f"Alma now has a record for {state['number']} ({', '.join(ids)}) that wasn't there when "
                            "you checked, so nothing was created.")
        ctx.log(f"Creating the bib in Alma {ctx.environment_label}...")
        saved = client.post_xml("bibs", bib_for_alma(record))
        mms_id = ET.fromstring(saved).findtext("mms_id") or ""
        audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
              environment=ctx.environment, event="alma_write", action="POST bib", mms_id=mms_id,
              number=state["number"])
        rows = [["Bib", mms_id, "Created"]]
        if self.holding_text(ctx):
            try:
                h = ET.fromstring(client.post_xml(f"bibs/{mms_id}/holdings", self.holding_xml(ctx)))
                hid = h.findtext("holding_id") or ""
                audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="create",
                      environment=ctx.environment, event="alma_write", action="POST holding", mms_id=mms_id,
                      holding_id=hid)
                rows.append(["Holding", hid, "Created"])
            except AlmaError as e:
                rows.append(["Holding", "", f"Failed: {e}"])
        ok = all(r[2] == "Created" for r in rows)
        return (Result(ok=ok, summary=f"Created bib {mms_id} in Alma {ctx.environment_label}"
                       + ("." if ok else ", but the holding failed: add it in Alma."))
                .table("Created", ["What", "ID", "Result"], rows))

    def holding_xml(self, ctx: Context) -> str:
        today = datetime.date.today().strftime("%y%m%d")
        holding = ET.Element("holding")
        rec = ET.SubElement(holding, "record")
        ET.SubElement(rec, "leader").text = "00214ny  a2200085zn 4500"
        ET.SubElement(rec, "controlfield", {"tag": "008"}).text = f"{today}0u    7   0001uu   0000000"
        f852 = ET.SubElement(rec, "datafield", {"tag": "852", "ind1": ctx.params.get("scheme") or " ", "ind2": " "})
        ET.SubElement(f852, "subfield", {"code": "b"}).text = ctx.params["library"].strip()
        ET.SubElement(f852, "subfield", {"code": "c"}).text = ctx.params["location"].strip()
        return ET.tostring(holding, encoding="unicode")


HOLDING_FIELDS = (
    Field("library", "Library code for a holding", "text", required=False,
          help="Alma library code (852 $b). Leave empty to create the bib without a holding."),
    Field("location", "Location code for the holding", "text", required=False, help="Alma location code (852 $c)."),
    Field("scheme", "Shelving scheme (852 first indicator)", "select", required=False, default=" ",
          choices=((" ", "No information"), ("0", "Library of Congress"), ("1", "Dewey"),
                   ("2", "National Library of Medicine"), ("8", "Other scheme"))),
)


class OclcBook(OclcToAlma):
    slug = "oclc_book"
    name = "OCLC to Alma – Book"
    summary = "Create an Alma record for a book from the best WorldCat record for its ISBN."
    description = ("Checks whether Alma already has the ISBN, finds the best English-language WorldCat record "
                   "whose 020 $a is that ISBN (full-level and major-agency records first), and shows it. Once you "
                   "confirm, creates it in Alma, with a holding if you give a library and location. Needs an OCLC "
                   "WorldCat Metadata API key.")
    fields = (Field("number", "ISBN", "text"), *HOLDING_FIELDS, *NLM_OPTIONS)


class OclcJournal(OclcToAlma):
    slug = "oclc_journal"
    name = "OCLC to Alma – Journal"
    summary = "Create an Alma record for a journal from the best WorldCat record for its ISSN."
    description = ("Checks whether Alma already has the ISSN, finds the best English-language WorldCat record "
                   "whose 022 $a is that ISSN, and shows it. Once you confirm, creates it in Alma, with a holding "
                   "if you give a library and location. Needs an OCLC WorldCat Metadata API key.")
    fields = (Field("number", "ISSN", "text"), *HOLDING_FIELDS, *NLM_OPTIONS)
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
        *NLM_OPTIONS,
    )
    uses_oclc = True
    writes_to_alma = True
    actions = ("create",)

    def run(self, ctx: Context) -> Result:
        rows = read_rows(ctx.input_file("spreadsheet"), self.columns)
        if len(rows) > MAX_EBOOKS:
            raise ToolError(f"The spreadsheet has {len(rows)} rows; the most at once is {MAX_EBOOKS}.")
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
                choice = choose(oclc, "isbn", isbn, ctx.log)
                if not choice.chosen:
                    table.append([number, isbn, "Not found in WorldCat", "No English record with this ISBN in 020 $a",
                                  "", ""])
                    continue
                c = choice.chosen
                record = normalize(choice.marcxml, bool(ctx.params.get("nlm_cleanup")),
                                   bool(ctx.params.get("nlm_fields")), extra, local_999="WTC")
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
