"""Edits shared by the serials tools (Ceased Title, Title Change, ISSN Update).

Ported from NLM's ceasedtitle2_github.py and titlechange_github.py. The two NLM scripts had
drifted apart; where they differ, the Ceased Title version is used (see the notes below).
The functions change a <record> element in place. Re-running them on a record that has
already been changed leaves it alone, so a batch can safely be run twice.

NLM local practice (995 review stamp, MEDLINE check, 988) is here too, but the tools don't
offer it: the UAL cataloger asked for none of NLM's local steps (2026-12-16).
"""

import datetime
import re
from xml.etree import ElementTree as ET

from . import marcedit as me

# The four serials tools are switched off until the Serials cataloguers have reviewed them
# (UAL cataloger, 2026-12-11). See registry.Tool.paused.
SERIALS_PAUSED = ("Switched off for now: the Serials cataloguers will review the serials tools before "
                  "they are used.")

def extract_year(text: str) -> str | None:
    """The first 4-digit year in e.g. "v.50 no.4 (2024)", or None."""
    m = re.search(r"\b(\d{4})\b", text or "")
    return m.group(1) if m else None


def today() -> str:
    return datetime.date.today().strftime("%Y%m%d")


def cease_008(record: ET.Element, year: str) -> None:
    """008/06 = 'd' (ceased) and 008/11-14 = the ceased year. The start date is kept."""
    f008 = me.get_control(record, "008")
    if len(f008) < 40:
        raise ValueError("The record's 008 is missing or shorter than 40 characters, so it can't be marked ceased.")
    me.set_control_bytes(record, "008", 6, "d")
    me.set_control_bytes(record, "008", 11, year)


def close_260_264(record: ET.Element, year: str) -> None:
    """Close the open date range in 260/264: $c "2015-" → "2015-2024", "[2015]-" → "[2015]-2024"
    (the closing year isn't bracketed: UAL cataloger, 2026-12-16; NLM wrote "[2015]-[2024]"),
    and $3 "v.1 (2015)- :" → "v.1 (2015)-2024 :".

    (NLM's Title Change script changed only $3, and added "-<year> :" even when $3 had no open
    range; its Ceased Title script, used here, changes only open ranges.)"""
    for f in me.fields(record, "260", "264"):
        c = me.subfields(f, "c")
        if c and c[0].text:
            value = c[0].text.strip()
            m = re.match(r"(\[\d{4}\])\s*-\s*$", value)
            if m:
                c[0].text = f"{m.group(1)}-{year}"
            elif value.endswith("-"):
                c[0].text = value + year
        s3 = me.subfields(f, "3")
        if s3 and s3[0].text:
            value = s3[0].text.strip()
            if re.search(r"-\s*:$", value):
                s3[0].text = re.sub(r"-\s*:$", f"-{year} :", value)


def add_362_ceased(record: ET.Element, ceased: str) -> None:
    """362 1_ "Ceased with <ceased>.": appended to each existing 362 1_ $a ("Began with v.1 (2010);
    ceased with ..."), added as $a where a 362 1_ has none, or added as a new field."""
    ceased = ceased.strip().rstrip(".")
    existing = [f for f in me.fields(record, "362") if f.get("ind1") == "1"]
    if not existing:
        me.add_field(record, "362", "1", " ", [("a", f"Ceased with {ceased}.")])
        return
    for f in existing:
        a = me.subfields(f, "a")
        if not a or not a[0].text:
            me.set_sub(f, "a", f"Ceased with {ceased}.")
        elif f"ceased with {ceased}".lower() not in a[0].text.lower():       # not already there
            a[0].text = f"{a[0].text.rstrip().rstrip('.')}; ceased with {ceased}."


# ---------------------------------------------------------------- NLM local practice (optional)


def is_medline_indexed(record: ET.Element) -> bool:
    """510 $a MEDLINE or PubMed with $9 = 1 (currently indexed). NLM ceases these another way."""
    return any(me.sub(f, "9") == "1" and me.sub(f, "a") in ("MEDLINE", "PubMed") for f in me.fields(record, "510"))


def stamp_995(record: ET.Element, create: bool = False) -> None:
    """NLM's review stamp: 995 $d = today (adding $c REV if there was no $d). With create=True a
    995 $a AUTH $c REV $d <today> is added when the record has none (as NLM's ISSN Update does)."""
    found = me.fields(record, "995")
    for f in found:
        if me.subfields(f, "d"):
            me.set_sub(f, "d", today())
        else:
            me.add_sub(f, "c", "REV")
            me.add_sub(f, "d", today())
    if not found and create:
        me.add_field(record, "995", subs=[("a", "AUTH"), ("c", "REV"), ("d", today())])


def nlm_ui(record: ET.Element) -> str:
    """The NLM Unique ID (first 035 $9), without a "(DNLM)" prefix."""
    values = me.sub_values(record, "035", "9")
    return values[0].replace("(DNLM)", "").strip() if values else ""
