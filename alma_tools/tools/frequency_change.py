"""Frequency Change: record a serial's new publication frequency, from a spreadsheet.

Rewrite of "Serials Maintenance/Frequency Change Automation/alma_frequency_change_automation.py"
(which used pymarc and pandas; this uses the shared helpers instead). For each row:
  - the current 310 becomes a 321 (former frequency) with its date range closed the year before
    the new frequency starts, and the 321s are put in date order
  - a new 310 $a <frequency> $b <effective year>-
  - 008/18 (frequency) and 008/19 (regularity) from the table below
  - optionally a 515 note for titles published continuously (articles released as they're ready)
Added: if the record's 310 already has the new frequency, the 310/321 are left alone, so running
the same spreadsheet twice doesn't create a second 321.
"""

import re
from xml.etree import ElementTree as ET

from .. import marcedit as me
from ..batch import BatchTool, Book, Column, Skip
from ..registry import Context
from ..serials import SERIALS_PAUSED

# Spreadsheet value (lower case) -> (310 $a text, 008/18 frequency, 008/19 regularity). From NLM's script.
FREQUENCIES = {
    "annual": ("Annual", "a", "r"),
    "semiannual": ("Semiannual", "f", "r"),
    "quarterly": ("Quarterly", "q", "r"),
    "bimonthly": ("Bimonthly", "b", "r"),
    "six issues a year": ("Six issues a year", "b", "x"),
    "six times a year": ("Six times a year", "b", "x"),
    "monthly": ("Monthly", "m", "r"),
    "semimonthly": ("Semimonthly", "s", "x"),
    "twice a month": ("Semimonthly", "s", "x"),
    "twice per month": ("Semimonthly", "s", "x"),
    "weekly": ("Weekly", "w", "r"),
    "biweekly": ("Biweekly", "e", "r"),
    "daily": ("Daily", "d", "r"),
    "three times a year": ("Three times a year", "t", "r"),
    "triannual": ("Three times a year", "t", "r"),
    "biennial": ("Biennial", "g", "r"),
    "triennial": ("Triennial", "h", "r"),
    "three times a week": ("Three times a week", "i", "r"),
    "three times a month": ("Three times a month", "j", "r"),
    "continuously updated": ("Continuously updated", "k", "r"),
    "10 issues/year": ("10 issues/year", "m", "x"),
    "10 issues per year": ("10 issues/year", "m", "x"),
    "11 issues/year": ("11 issues/year", "m", "x"),
    "11 issues per year": ("11 issues/year", "m", "x"),
    "12 issues/year": ("12 issues/year", "m", "x"),
    "12 issues per year": ("12 issues/year", "m", "x"),
    "21 issues per year": ("21 issues per year", "z", "x"),
    "irregular": ("Irregular", "x", "x"),
    "completely irregular": ("Irregular", "x", "x"),
    "semi-annual": ("Semiannual", "f", "r"),
    "biannual": ("Semiannual", "f", "r"),
    "twice a year": ("Semiannual", "f", "r"),
    "twice yearly": ("Semiannual", "f", "r"),
    "four issues a year": ("Quarterly", "q", "r"),
    "four times a year": ("Quarterly", "q", "r"),
}
NOTE_ANNUAL = "Articles published as they become available and compiled into annual volumes."
NOTE_OTHER = "Articles published as they become available and compiled into volumes or issues."


def closed_range(old_b: str, new_start: int) -> str:
    """The former frequency's dates: "2015-" → "2015-2023" when the new one starts in 2024
    ("2023" if it began that year); no dates → "-2023"; anything else is kept."""
    old_b = (old_b or "").strip()
    if not old_b:
        return f"-{new_start - 1}"
    if old_b.endswith("-") and old_b[:-1].strip().isdigit():
        start = int(old_b[:-1].strip())
        return str(start) if start == new_start - 1 else f"{start}-{new_start - 1}"
    return old_b


def _first_year(b: str) -> int:
    b = (b or "").strip()
    if not b:
        return 999999
    if b.startswith("-"):
        return 0
    first = b.split("-")[0].strip()
    return int(first) if first.isdigit() else 999999


def change_frequency(record: ET.Element, text: str, year: int, freq: str, reg: str,
                     continuous: bool, note: str) -> None:
    current = me.first_field(record, "310")
    if current is None or me.sub(current, "a").strip().rstrip(".").lower() != text.lower():
        if current is not None:
            me.remove_field(record, current)
            me.add_field(record, "321", subs=[("a", me.sub(current, "a") or "Unknown"),
                                              ("b", closed_range(me.sub(current, "b"), year))])
            olds = me.fields(record, "321")
            if len(olds) > 1:
                at = list(record).index(olds[0])
                for f in olds:
                    record.remove(f)
                for i, f in enumerate(sorted(olds, key=lambda f: _first_year(me.sub(f, "b")))):
                    record.insert(at + i, f)
        me.add_field(record, "310", subs=[("a", text), ("b", f"{year}-")])

    if len(me.get_control(record, "008")) >= 20:
        me.set_control_bytes(record, "008", 18, freq + reg)

    if continuous:
        f515 = me.first_field(record, "515")
        if f515 is None:
            me.add_field(record, "515", subs=[("a", note)])
        else:
            me.set_sub(f515, "a", note)


class FrequencyChange(BatchTool):
    slug = "frequency_change"
    paused = SERIALS_PAUSED
    name = "Frequency Change"
    category = "Serials"
    summary = "Record serials' new publication frequency (310, 321, 008/18-19, 515) from a spreadsheet."
    description = ("For each row: the current 310 becomes a 321 (former frequency) with its dates closed, a new "
                   "310 gives the new frequency from the effective year, and 008/18-19 are set to match. If "
                   "Continuous Publication is “yes”, a 515 note says articles are published as they become "
                   "available. You see every change before anything is saved. Frequencies understood: "
                   + ", ".join(sorted({v[0] for v in FREQUENCIES.values()})) + ".")
    columns = [Column("mms_id", "MMS ID"), Column("frequency", "New Frequency"),
               Column("year", "Effective Year"),
               Column("continuous", "Continuous Publication", required=False),
               Column("note", "Note Override", required=False),
               Column("source", "Source URL", required=False)]
    template_note = "Continuous Publication: yes/no. Note Override replaces the standard 515 text. Source URL is only for your reference."

    def edit_row(self, ctx: Context, book: Book, row: dict) -> str:
        rule = FREQUENCIES.get(" ".join(row["frequency"].lower().split()))
        if not rule:
            raise Skip(f"Unknown frequency “{row['frequency']}”.")
        if not re.fullmatch(r"\d{4}", row["year"].strip()):
            raise Skip(f"The effective year “{row['year']}” isn't a 4-digit year.")
        text, freq, reg = rule
        continuous = row["continuous"].strip().lower() in ("yes", "y", "true", "1", "x")
        note = row["note"].strip() or (NOTE_ANNUAL if text == "Annual" else NOTE_OTHER)
        change_frequency(book.record(row["mms_id"]), text, int(row["year"]), freq, reg, continuous, note)
        return f"{text} from {row['year']}"
