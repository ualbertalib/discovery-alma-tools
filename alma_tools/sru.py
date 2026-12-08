"""Searching the Alma catalog through SRU (public search, no API key).

Used by Unique Title Search and the OCLC tools' "is it already in Alma?" check.
The institution's SRU address comes from keycheck.sru_url().
"""

import time
from xml.etree import ElementTree as ET

import requests

from .alma import AlmaError

NS = {"srw": "http://www.loc.gov/zing/srw/", "marc": "http://www.loc.gov/MARC21/slim"}
PAGE = 50          # Alma SRU quietly caps pages at 50 records


class SruResult:
    def __init__(self, total: int, records: list[str]):
        self.total = total          # how many Alma says match
        self.records = records      # MARC <record> XML strings (namespace removed), up to the limit


def _get(session: requests.Session, url: str, params: dict) -> ET.Element:
    for attempt in range(3):
        try:
            resp = session.get(url, params=params, timeout=60)
        except requests.RequestException as e:
            if attempt == 2:
                raise AlmaError(f"Could not reach Alma's catalog search (SRU): {e}") from e
            time.sleep(2 ** attempt)
            continue
        if resp.status_code >= 500 and attempt < 2:
            time.sleep(2 ** attempt)
            continue
        if resp.status_code in (400, 403, 404) and "xml" not in resp.headers.get("Content-Type", ""):
            raise AlmaError(f"Alma refused the catalog search (SRU, HTTP {resp.status_code}) at {url}. SRU is "
                            "probably not turned on for this Alma: an Alma administrator has to add an SRU "
                            "integration profile. If your SRU address is different, set it in .env "
                            "(ALMA_SRU_URL_SANDBOX / ALMA_SRU_URL_PRODUCTION).", resp.status_code)
        if not resp.ok:
            raise AlmaError(f"Alma's catalog search (SRU) returned HTTP {resp.status_code}.", resp.status_code)
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as e:
            raise AlmaError(f"Alma's catalog search (SRU) sent something that isn't XML ({e}).") from e
        diag = root.find(".//{http://www.loc.gov/zing/srw/diagnostic/}message")
        if diag is not None and diag.text:
            raise AlmaError(f"Alma's catalog search (SRU) refused the query: {diag.text}")
        return root
    raise AssertionError("unreachable")


def search(sru_url: str, index: str, term: str, limit: int = 100,
           session: requests.Session | None = None) -> SruResult:
    """Search one SRU index, e.g. search(url, "alma.isbn", "9780131103627"). Quotes in term are removed."""
    session = session or requests.Session()
    query = f'{index}="{term.replace(chr(34), " ").strip()}"'
    records, start, total = [], 1, 0
    while True:
        want = min(PAGE, limit - len(records)) if limit else 1
        root = _get(session, sru_url, {"version": "1.2", "operation": "searchRetrieve", "recordSchema": "marcxml",
                                       "maximumRecords": str(max(want, 1)), "startRecord": str(start),
                                       "query": query})
        count = root.find("srw:numberOfRecords", NS)
        total = int(count.text) if count is not None and (count.text or "").isdigit() else 0
        if not limit:
            break
        page = root.findall(".//srw:recordData/marc:record", NS)
        for rec in page:
            for el in rec.iter():
                el.tag = el.tag.split("}", 1)[-1]
            records.append(ET.tostring(rec, encoding="unicode"))
        start += len(page)
        if not page or len(records) >= limit or len(records) >= total:
            break
    return SruResult(total, records)
