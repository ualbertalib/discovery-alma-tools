"""Changing many bib records from a spreadsheet, in two steps.

Used by Ceased Title, Title Change, ISSN Update and Frequency Change. A tool subclasses
BatchTool and says which columns it reads and how to change the records for one row;
this module does the rest:

  run    reads the spreadsheet, fetches each record, applies the tool's edits to a copy,
         and shows what would change (nothing is saved). The plan is kept in the run folder.
  apply  for each planned record: read it again, skip it if it changed in Alma since the
         plan, otherwise save the new version. Every save is written to the audit log.
         One failed record doesn't stop the others.

If several rows change the same record (e.g. a chain of title changes, A→B then B→C),
the changes are combined and the record is saved once.
"""

import csv
import datetime
import json
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl

from . import marc, marcedit
from .alma import AlmaClient, AlmaError, check_mms_id
from .registry import Context, Field, Result, Tool, ToolError
from .runs import audit

MAX_ROWS = 2000
SHOW_DIFFS = 100       # records whose changes are shown on the page; all are in the plan spreadsheet
PLAN = "plan.json"


class Skip(Exception):
    """Raised by a tool's edit_row: leave this row's records alone, with the reason shown."""


@dataclass
class Column:
    key: str
    header: str
    required: bool = True
    aliases: tuple[str, ...] = ()

    def names(self) -> set[str]:
        return {_norm(n) for n in (self.header, *self.aliases)}


def _norm(header) -> str:
    return " ".join(str(header or "").replace(" ", " ").split()).lower()


# ---------------------------------------------------------------- reading the spreadsheet


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 10 ** 15:
        # Excel keeps only 15 significant digits, so a long MMS ID typed as a number is already wrong.
        raise ToolError(f"The number {value} looks like an MMS ID stored as a number, and Excel has probably "
                        "changed its last digits. Format the column as Text and type the IDs again "
                        "(or save the sheet as CSV from the original source).")
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d" if value.time() == datetime.time() else "%Y-%m-%d %H:%M")
    if isinstance(value, datetime.date):
        return value.isoformat()
    return str(value).strip()


def _raw_rows(path: Path) -> list[list]:
    if path.suffix.lower() == ".xlsx":
        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        except Exception as e:
            raise ToolError(f"Could not open the spreadsheet: {e}") from e
        try:
            return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        finally:
            wb.close()
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ToolError("Could not read the CSV file: save it as UTF-8 CSV and try again.")
    return [r for r in csv.reader(text.splitlines())]


def read_rows(path: Path, columns: list[Column]) -> list[tuple[int, dict]]:
    """[(spreadsheet row number, {column key: text})] for every non-empty row."""
    raw = _raw_rows(path)
    if not raw:
        raise ToolError("The spreadsheet is empty.")
    headers = [_norm(h) for h in raw[0]]
    where, missing = {}, []
    for col in columns:
        idx = next((i for i, h in enumerate(headers) if h in col.names()), None)
        if idx is None and col.required:
            missing.append(col.header)
        where[col.key] = idx
    if missing:
        found = ", ".join(str(h) for h in raw[0] if h not in (None, "")) or "none"
        raise ToolError(f"The spreadsheet's first row needs the column(s) {', '.join(missing)}. "
                        f"Columns found: {found}.")
    rows = []
    for number, values in enumerate(raw[1:], start=2):
        row = {}
        for col in columns:
            i = where[col.key]
            row[col.key] = _cell(values[i]) if i is not None and i < len(values) else ""
        if any(row.values()):
            rows.append((number, row))
    if not rows:
        raise ToolError("The spreadsheet has headings but no rows.")
    if len(rows) > MAX_ROWS:
        raise ToolError(f"The spreadsheet has {len(rows)} rows; the most this tool takes at once is {MAX_ROWS}. "
                        "Split it into smaller files.")
    return rows


# ---------------------------------------------------------------- planning


class Book:
    """The records a batch reads and changes, fetched once each and edited in memory."""

    def __init__(self, client: AlmaClient, log):
        self.client = client
        self.log = log
        self.originals: dict[str, str] = {}          # MMS ID -> <bib> XML as first read
        self.bibs: dict[str, ET.Element] = {}         # MMS ID -> the <bib>, with this batch's changes
        self.rows: dict[str, list[int]] = {}           # MMS ID -> rows that changed it
        self._snapshot: dict[str, ET.Element] | None = None
        self._row = 0

    def record(self, mms_id: str) -> ET.Element:
        """The record's <record> element, to read or change in place."""
        mms_id = check_mms_id(mms_id)
        if mms_id not in self.bibs:
            self.log(f"  reading bib {mms_id}")
            bib_xml = self.client.get_bib(mms_id)
            if marc.linked_zone(bib_xml) == "CZ":
                raise Skip(f"Bib {mms_id} is linked to the Community Zone, so Alma won't keep changes to it.")
            self.originals[mms_id] = bib_xml
            self.bibs[mms_id] = marcedit.parse_bib(bib_xml)[0]
        if self._snapshot is not None and mms_id not in self._snapshot:
            self._snapshot[mms_id] = marcedit.clone(self.bibs[mms_id])
        return _record_of(self.bibs[mms_id])

    def begin_row(self, number: int) -> None:
        self._snapshot, self._row = {}, number

    def end_row(self, keep: bool) -> dict[str, list[str]]:
        """Finish a row: keep its changes (returning the diff per record) or undo them."""
        snapshot, self._snapshot = self._snapshot or {}, None
        diffs = {}
        for mms_id, before in snapshot.items():
            if not keep:
                self.bibs[mms_id] = before
                continue
            diff = marc.changes(_record_xml(before), _record_xml(self.bibs[mms_id]))
            if diff:
                diffs[mms_id] = diff
                self.rows.setdefault(mms_id, []).append(self._row)
        return diffs

    def changed(self) -> list[str]:
        return [m for m in self.rows if marc.changes(marc.record_from_bib(self.originals[m]),
                                                     _record_xml(self.bibs[m]))]


def _record_of(bib: ET.Element) -> ET.Element:
    return bib if bib.tag == "record" else bib.find(".//record")


def _record_xml(bib: ET.Element) -> str:
    return marcedit.to_xml(_record_of(bib))


@dataclass
class RowOutcome:
    number: int
    ids: str
    status: str                      # "change", "no change", "skip", "error"
    message: str = ""
    diffs: dict = field(default_factory=dict)


STATUS_LABEL = {"change": "Will change", "no change": "No change needed", "skip": "Skipped", "error": "Problem"}


class BatchTool(Tool):
    """A tool that changes bib records listed in a spreadsheet. Subclasses set `columns`,
    `option_fields` and implement edit_row(); `fields` is built from them."""

    category = "Automation"
    writes_to_alma = True
    actions = ("apply",)
    columns: list[Column] = []
    option_fields: tuple[Field, ...] = ()
    template_note = ""

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        cols = ", ".join(c.header + ("" if c.required else " (optional)") for c in cls.columns)
        cls.fields = (Field("spreadsheet", "Spreadsheet (.xlsx or .csv)", "file", accept="xlsx,csv",
                            help=f"First row: {cols}." + (f" {cls.template_note}" if cls.template_note else "")),
                      *cls.option_fields)

    # Subclasses implement this. Read and change records through book.record(mms_id) (changes are
    # made in place); return a short note for the results table, or raise Skip("why").
    def edit_row(self, ctx: Context, book: Book, row: dict) -> str:
        raise NotImplementedError

    def row_ids(self, row: dict) -> str:
        """How the row is named in the results table (default: its MMS ID columns)."""
        return " → ".join(row[c.key] for c in self.columns if "mms" in c.key and row.get(c.key))

    # ------------------------------------------------------------ run: plan only

    def run(self, ctx: Context) -> Result:
        rows = read_rows(ctx.input_file("spreadsheet"), self.columns)
        client = ctx.client()
        ctx.log(f"Planning changes for {len(rows)} row(s) in Alma {ctx.environment_label}. Nothing is saved yet.")
        book = Book(client, ctx.log)
        outcomes = []
        for number, row in rows:
            ids = self.row_ids(row)
            ctx.log(f"Row {number}: {ids}")
            book.begin_row(number)
            try:
                note = self.edit_row(ctx, book, row)
                diffs = book.end_row(keep=True)
                outcomes.append(RowOutcome(number, ids, "change" if diffs else "no change", note or "", diffs))
            except Skip as e:
                book.end_row(keep=False)
                outcomes.append(RowOutcome(number, ids, "skip", str(e)))
            except (AlmaError, ValueError, ToolError) as e:
                book.end_row(keep=False)
                outcomes.append(RowOutcome(number, ids, "error", str(e)))
            ctx.log(f"  {STATUS_LABEL[outcomes[-1].status]}" + (f": {outcomes[-1].message}" if outcomes[-1].message else ""))

        changed = book.changed()
        self._save_plan(ctx, book, changed)
        self._write_sheet(ctx.output_file("plan.xlsx"), ["Row", "Record(s)", "Status", "Message", "Changes"],
                          [[o.number, o.ids, STATUS_LABEL[o.status], o.message, _diff_text(o.diffs)] for o in outcomes])
        counts = {k: sum(1 for o in outcomes if o.status == k) for k in STATUS_LABEL}

        summary = (f"{len(changed)} record(s) would change. Rows: {counts['change']} with changes, "
                   f"{counts['no change']} already up to date, {counts['skip']} skipped, {counts['error']} with problems.")
        result = Result(ok=True, summary=summary, files=["plan.xlsx"])
        result.table("Rows", ["Row", "Record(s)", "Status", "Message"],
                     [[o.number, o.ids, STATUS_LABEL[o.status], o.message] for o in outcomes])
        if changed:
            lines = []
            for mms_id in changed[:SHOW_DIFFS]:
                rows_note = ", ".join(str(r) for r in book.rows[mms_id])
                lines.append(f"Bib {mms_id} (row {rows_note}):")
                lines += marc.changes(marc.record_from_bib(book.originals[mms_id]), _record_xml(book.bibs[mms_id]))
                lines.append("")
            if len(changed) > SHOW_DIFFS:
                lines.append(f"... and {len(changed) - SHOW_DIFFS} more record(s): see plan.xlsx.")
            result.text("What would change", "\n".join(lines).rstrip())
            result.action("apply", f"Save {len(changed)} record(s) in Alma {ctx.environment_label}",
                          f"This saves the changes shown above to {len(changed)} bib record(s) in Alma "
                          f"{ctx.environment_label}. Records changed by someone else since this check are "
                          "skipped. Continue?")
        return result

    def _save_plan(self, ctx: Context, book: Book, changed: list[str]) -> None:
        folder = ctx.run.work / "records"
        folder.mkdir(exist_ok=True)
        plan = []
        for mms_id in changed:
            (folder / f"{mms_id}.original.xml").write_text(book.originals[mms_id], encoding="utf-8")
            (folder / f"{mms_id}.new.xml").write_text(_record_xml(book.bibs[mms_id]), encoding="utf-8")
            plan.append({"mms_id": mms_id, "rows": book.rows[mms_id]})
        (ctx.run.work / PLAN).write_text(json.dumps(plan, indent=1), encoding="utf-8")

    # ------------------------------------------------------------ apply: save the planned records

    def apply(self, ctx: Context) -> Result:
        plan = json.loads((ctx.run.work / PLAN).read_text(encoding="utf-8"))
        folder = ctx.run.work / "records"
        client = ctx.client()
        ctx.log(f"Saving {len(plan)} record(s) to Alma {ctx.environment_label}...")
        done, rows_out = {"saved": 0, "skipped": 0, "failed": 0}, []
        for i, item in enumerate(plan, start=1):
            mms_id = item["mms_id"]
            original = (folder / f"{mms_id}.original.xml").read_text(encoding="utf-8")
            new_record = (folder / f"{mms_id}.new.xml").read_text(encoding="utf-8")
            try:
                current = client.get_bib(mms_id)
                if marc.record_from_bib(current) != marc.record_from_bib(original):
                    status, message = "skipped", "Changed in Alma since the check; run the tool again for this record."
                else:
                    saved = client.put_bib(mms_id, marc.bib_with_record(current, new_record))
                    diff = marc.changes(marc.record_from_bib(original), new_record)
                    unkept = marc.unkept_changes(marc.record_from_bib(original), new_record, saved)
                    audit(ctx.settings, user=ctx.user, tool=self.slug, run=ctx.run.name, step="apply",
                          environment=ctx.environment, event="alma_write", action="PUT bib", mms_id=mms_id,
                          changes=diff, unkept=unkept)
                    if unkept:
                        status, message = "failed", ("Alma answered, but its copy doesn't have these changes: "
                                                     + "; ".join(unkept))
                    else:
                        status, message = "saved", ""
            except (AlmaError, ValueError) as e:
                status, message = "failed", str(e)
            done[status] += 1
            rows_out.append([mms_id, ", ".join(str(r) for r in item["rows"]), status.capitalize(), message])
            ctx.log(f"[{i}/{len(plan)}] {mms_id}: {status}" + (f" ({message})" if message else ""))

        self._write_sheet(ctx.output_file("results.xlsx"), ["MMS ID", "Row(s)", "Result", "Message"], rows_out)
        summary = (f"Saved {done['saved']} of {len(plan)} record(s) in Alma {ctx.environment_label}"
                   + (f"; {done['skipped']} skipped because they changed" if done["skipped"] else "")
                   + (f"; {done['failed']} failed" if done["failed"] else "") + ".")
        return (Result(ok=done["failed"] == 0, summary=summary, files=["results.xlsx"])
                .table("Records", ["MMS ID", "Row(s)", "Result", "Message"], rows_out))

    @staticmethod
    def _write_sheet(path: Path, headers: list[str], rows: list[list]) -> None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(headers)
        for r in rows:
            ws.append(r)
            for cell in ws[ws.max_row]:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"           # text, never a formula
        for col, width in zip("ABCDE", (10, 24, 16, 50, 80)):
            ws.column_dimensions[col].width = width
        wb.save(path)


def _diff_text(diffs: dict) -> str:
    return "\n".join(f"{m}: {line}" for m, lines in diffs.items() for line in lines)

