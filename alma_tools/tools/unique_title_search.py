"""Unique Title Search: is a record's title already used by another record in the catalog?

Rewrite of "Alma Lookup Tools/Unique Title Search/unique_title_search_github.py".
The title (245 $a $n $p, without non-filing characters) is normalized the way NLM's
Oracle BI script does, the catalog is searched through SRU, and every hit whose
normalized 245 or 130 matches is listed. Differences from the original:
  - The SRU address is the institution's own (from the key check), not NLM's.
  - The record being checked is left out of its own matches.
Read-only.
"""

import re
import unicodedata
from xml.etree import ElementTree as ET

from .. import marc, sru
from ..registry import Context, Field, Result, Tool

LIMIT = 2000
REPLACEMENTS = {
    "æ": "ae", "ǣ": "ae", "œ": "oe", "þ": "th", "i︠a︡": "ia", "t︠s︡": "ts", "i︠u︡": "iu", "z︠h︡": "zh",
    "ʻ": "", "ʼ": "", "ʾ": "", "︠": "", "︡": "", "︣": "",
}


def normalize_rda_title(title: str) -> str:
    """Normalize a title for comparison: cut at the first " :", " /" or " =", lower-case,
    transliterate a few ligatures, drop diacritics, <<...>> and punctuation, squeeze spaces."""
    if not title:
        return ""
    title = re.sub(r"(.+?(?:\s:|\s/|\s=|$)).*", r"\1", title).lower()
    title = unicodedata.normalize("NFC", title)
    for old, new in REPLACEMENTS.items():
        title = title.replace(old, new)
    title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    title = re.sub(r"<<.*?>>", "", title)
    title = re.sub(r"[^\w\s]", "", title)
    return " ".join(title.split())


def _anp(field: ET.Element | None, nonfiling_ind: str) -> tuple[str, str]:
    """(all subfields, $a $n $p without the non-filing characters given by indicator nonfiling_ind)."""
    if field is None:
        return "", ""
    subs = [s for s in field.findall("subfield") if s.text]
    raw = " ".join(s.text for s in subs)
    anp = " ".join(s.text for s in subs if s.get("code") in ("a", "n", "p"))
    skip = field.get(nonfiling_ind, "")
    if skip.isdigit() and 0 < int(skip) <= len(anp):
        anp = anp[int(skip):]
    return raw, anp


def title_for_search(record_xml: str) -> tuple[str, str]:
    """(title to search for, normalized form) from a record's 245, or ("", "") if it has none."""
    root = ET.fromstring(record_xml)
    for el in root.iter():
        el.tag = el.tag.split("}", 1)[-1]
    _, anp = _anp(root.find(".//datafield[@tag='245']"), "ind2")
    if not anp:
        return "", ""
    return anp, normalize_rda_title(anp)


def matches(records: list[str], target: str, exclude_mms: str = "") -> list[dict]:
    """The SRU records whose normalized 245 or 130 equals target. Records with a 130 come first."""
    found = []
    for xml in records:
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            continue
        mms = root.findtext("controlfield[@tag='001']") or ""
        if mms and mms == exclude_mms:
            continue
        t245, a245 = _anp(root.find("datafield[@tag='245']"), "ind2")
        t130, a130 = _anp(root.find("datafield[@tag='130']"), "ind1")
        n245, n130 = normalize_rda_title(a245), normalize_rda_title(a130)
        if n245 == target or (n130 and n130 == target):
            found.append({"mms_id": mms, "title": t245, "uniform_title": t130,
                          "matched": "245" if n245 == target else "130"})
    found.sort(key=lambda m: not m["uniform_title"])
    return found


class UniqueTitleSearch(Tool):
    slug = "unique_title_search"
    name = "Unique Title Search"
    category = "Lookup"
    summary = "Check whether a record's title is already used by other records in the catalog."
    description = ("Takes the title of one record (245 $a $n $p, without non-filing characters), searches the "
                   "catalog for it, and lists every other record whose title (245) or uniform title (130) is the "
                   "same once capitals, accents and punctuation are ignored. Useful before deciding whether a "
                   "130 qualifier is needed. Nothing in Alma is changed.")
    fields = (Field("mms_id", "MMS ID", "mms_id"),)

    def run(self, ctx: Context) -> Result:
        mms_id = ctx.params["mms_id"]
        client = ctx.client()
        ctx.log(f"Reading bib {mms_id}...")
        record = marc.record_from_bib(client.get_bib(mms_id))
        query, target = title_for_search(record)
        if not query:
            return Result(ok=False, summary="This record has no 245 $a, $n or $p to search for.")

        url = ctx.sru_url()
        ascii_query = unicodedata.normalize("NFKD", query).encode("ascii", "ignore").decode("ascii")
        ctx.log(f"Searching the catalog for “{ascii_query}”...")
        hits = sru.search(url, "alma.title", ascii_query, limit=LIMIT)
        found = matches(hits.records, target, exclude_mms=mms_id)
        ctx.log(f"The catalog returned {len(hits.records)} of {hits.total} record(s); {len(found)} match.")

        about = [("MMS ID", mms_id), ("Title searched", query), ("Normalized", target),
                 ("Catalog records checked", f"{len(hits.records)} of {hits.total}")]
        if hits.total > LIMIT:
            about.append(("Note", f"Only the first {LIMIT} search results were checked."))
        if not found:
            return Result(summary="No other record has this title: it is unique.").pairs("Search", about)
        return (Result(summary=f"{len(found)} other record(s) have the same title.")
                .pairs("Search", about)
                .table("Records with the same title", ["MMS ID", "Matched on", "245", "130"],
                       [[m["mms_id"], m["matched"], m["title"], m["uniform_title"]] for m in found]))
