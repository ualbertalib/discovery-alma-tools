"""WorldCat (OCLC Metadata API): finding the best record for an ISBN or ISSN, and preparing it for Alma.

Merged from NLM's "OCLC to Alma" tools (book_workflow.py, journal_workflow.py,
ebook_batch_workflow.py and their src/shared/ copies). Needs a WSKey for the WorldCat
Metadata API in .env (OCLC_CLIENT_ID, OCLC_CLIENT_SECRET).

How a record is chosen (NLM's rules):
  1. Search WorldCat (bn:<ISBN> or in:<ISSN>) and keep records cataloged in English.
  2. Score them: full-level cataloging (Leader/17 blank, I, L, M, 1) +100, prepublication (8) +80;
     a major agency (DLC, NLC, NLM, BL) +50. Best score first; ties go to the older (lower) OCLC number.
  3. Fetch full records in that order and keep those whose 020/022 $a really is the number searched,
     stopping at the first scoring 80 or more, or after 5 lower-scoring matches.
  4. Of those, take the one with the most fields.
"""

import datetime
import re
import time
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

import requests

from .config import ConfigError, Settings
from .oclc_countries import MARC_COUNTRY_MAP

MARC_NS = "http://www.loc.gov/MARC21/slim"
FULL_LEVELS = (" ", "I", "L", "M", "1")
MAJOR_AGENCIES = ("DLC", "NLC", "NLM", "BL")

# NLM practice, applied only with the matching option:
NLM_REMOVE = ("012", "016", "029", "037", "049", "051", "060", "096", "265", "380", "386", "541", "561", "562",
              "563", "752", "758", "776", "850", "856", "886", "887", "891", "938", "948", "994")
NLM_SUBJECTS_TO_950 = ("600", "610", "611", "630", "647", "648", "650", "651", "653", "654", "655", "656", "657",
                       "658", "662", "688")


class OclcError(Exception):
    """WorldCat couldn't be reached or refused a request."""


def not_configured_message() -> str:
    return ("OCLC isn't set up yet: the administrator needs to add a WorldCat Metadata API key to the project's "
            ".env file (OCLC_CLIENT_ID and OCLC_CLIENT_SECRET).")


class OclcClient:
    def __init__(self, settings: Settings, session: requests.Session | None = None):
        if not settings.oclc_configured:
            raise ConfigError(not_configured_message())
        self.settings = settings
        self.session = session or requests.Session()
        self._token, self._expires = "", 0.0
        self._last = 0.0

    def _token_header(self) -> dict:
        if not self._token or time.time() > self._expires - 300:
            try:
                resp = self.session.post(self.settings.oclc_token_url, timeout=30,
                                         data={"grant_type": "client_credentials", "scope": "WorldCatMetadataAPI"},
                                         auth=(self.settings.oclc_client_id, self.settings.oclc_secret))
            except requests.RequestException as e:
                raise OclcError(f"Could not reach OCLC to sign in: {e}") from e
            if resp.status_code in (400, 401, 403):
                raise OclcError("OCLC refused the API key (OCLC_CLIENT_ID / OCLC_CLIENT_SECRET). Check that it is "
                                "right and allowed to use the WorldCat Metadata API.")
            if not resp.ok:
                raise OclcError(f"OCLC sign-in returned HTTP {resp.status_code}.")
            body = resp.json()
            self._token = body.get("access_token", "")
            self._expires = time.time() + int(body.get("expires_in", 1200))
            if not self._token:
                raise OclcError("OCLC sign-in didn't return a token.")
        return {"Authorization": f"Bearer {self._token}"}

    def _get(self, path: str, accept: str, params: dict | None = None) -> requests.Response | None:
        wait = self.settings.oclc_delay - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)                       # OCLC limits how fast requests may come
        url = f"{self.settings.oclc_api_base}/{path}"
        for attempt in range(3):
            try:
                resp = self.session.get(url, params=params, timeout=30,
                                        headers={**self._token_header(), "Accept": accept})
            except requests.RequestException as e:
                if attempt == 2:
                    raise OclcError(f"Could not reach WorldCat: {e}") from e
                time.sleep(2 ** attempt)
                continue
            finally:
                self._last = time.time()
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            if resp.status_code == 404:
                return None
            if not resp.ok:
                raise OclcError(f"WorldCat returned HTTP {resp.status_code} for {path}.")
            return resp
        return None

    def search(self, query: str) -> list[dict]:
        """Brief records for a WorldCat query such as "bn:9780131103627"."""
        resp = self._get("search/brief-bibs", "application/json", {"q": query, "limit": 50})
        if resp is None:
            return []
        data = resp.json()
        found = data.get("briefRecords") or data.get("briefBibs") or []
        return found if isinstance(found, list) else [found]

    def marcxml(self, oclc_number: str) -> str:
        resp = self._get(f"manage/bibs/{oclc_number}", "application/marcxml+xml")
        return resp.text if resp is not None else ""


# ---------------------------------------------------------------- choosing a record


def score(brief: dict) -> int:
    info = brief.get("catalogingInfo") or {}
    s = 100 if info.get("levelOfCataloging", "") in FULL_LEVELS else 80 if info.get("levelOfCataloging") == "8" else 0
    return s + (50 if info.get("catalogingAgency", "") in MAJOR_AGENCIES else 0)


def _oclc_int(brief: dict) -> int:
    try:
        return int(brief.get("oclcNumber", ""))
    except ValueError:
        return 10 ** 15


def parse_record(marcxml: str) -> ET.Element:
    """The <record> from OCLC's MARCXML, with the MARC namespace removed."""
    root = ET.fromstring(marcxml)
    for el in root.iter():
        el.tag = el.tag.split("}", 1)[-1]
    record = root if root.tag == "record" else root.find(".//record")
    if record is None:
        raise OclcError("WorldCat's record has no MARC record in it.")
    return record


def has_number(record: ET.Element, tag: str, number: str) -> bool:
    """Whether a `tag` $a is the number (ignoring qualifiers like "(online)" and hyphens in ISBNs)."""
    want = number.replace("-", "") if tag == "020" else number
    for f in record.findall(f"datafield[@tag='{tag}']"):
        for s in f.findall("subfield[@code='a']"):
            value = (s.text or "").strip().split(" ")[0]
            if (value.replace("-", "") if tag == "020" else value) == want:
                return True
    return False


@dataclass
class Choice:
    candidates: list[dict] = field(default_factory=list)   # every English record looked at, best first
    chosen: dict | None = None
    marcxml: str = ""


def choose(oclc: OclcClient, kind: str, number: str, log=lambda m: None) -> Choice:
    """Find the best WorldCat record for an ISBN (kind "isbn") or ISSN ("issn")."""
    index, tag = ("bn", "020") if kind == "isbn" else ("in", "022")
    briefs = [b for b in oclc.search(f"{index}:{number}")
              if (b.get("catalogingInfo") or {}).get("catalogingLanguage") == "eng"]
    briefs.sort(key=lambda b: (-score(b), _oclc_int(b)))
    choice = Choice()
    for b in briefs:
        choice.candidates.append({"oclc_number": str(b.get("oclcNumber", "")), "title": b.get("title", ""),
                                  "score": score(b),
                                  "level": (b.get("catalogingInfo") or {}).get("levelOfCataloging", ""),
                                  "agency": (b.get("catalogingInfo") or {}).get("catalogingAgency", ""),
                                  "fields": "", "note": "not checked"})
    matches, best = [], -1
    for row in choice.candidates:
        if not row["oclc_number"] or (matches and row["score"] < best):
            continue
        log(f"  checking OCLC record {row['oclc_number']}")
        xml = oclc.marcxml(row["oclc_number"])
        if not xml:
            row["note"] = "full record not available"
            continue
        record = parse_record(xml)
        if not has_number(record, tag, number):
            row["note"] = f"{number} isn't in its {tag} $a"
            continue
        row["fields"], row["note"] = len(record), "matches"
        best = row["score"]
        matches.append((row, xml))
        if row["score"] >= 80 or len(matches) >= 5:
            break
    if matches:
        row, xml = max(matches, key=lambda m: m[0]["fields"])      # max keeps the first of equals
        row["note"] = "chosen"
        choice.chosen, choice.marcxml = row, xml
    return choice


# ---------------------------------------------------------------- preparing the record for Alma


def normalize(marcxml: str, nlm_cleanup: bool = False, nlm_fields: bool = False,
              extra_fields: list[tuple[str, list[tuple[str, str]]]] = (), local_999: str = "ZZZ") -> str:
    """The WorldCat record made ready for Alma, as a non-namespaced <record>.

    Always: the 001 loses its ocm/ocn/on prefix, 035s with "(OCoLC)ocm..." numbers are dropped,
    035 subfields are put in $9 $a $z order and duplicates removed, and fields are sorted by tag.
    nlm_cleanup: NLM's list of fields to remove (NLM_REMOVE, including 856 and 776) and its move of
                 subject headings (6XX) to the local 950.
    nlm_fields:  NLM's added fields: 041 and 044 $9 from the 008 if missing, and the local
                 992 / 993-996 / 997 / 999 cataloging stamps (999 $a ZZZ; NLM's eBook script used WTC).
    extra_fields: more local fields (tag, subfields) to add, e.g. the eBook tool's 911/998.
    """
    record = parse_record(marcxml)
    seen_035 = set()
    for f in list(record):
        tag = f.get("tag")
        if tag == "001" and f.text:
            f.text = re.sub(r"^(ocm|ocn|on)", "", f.text.strip())
        if not tag or f.tag != "datafield":
            continue
        if nlm_cleanup and tag in NLM_REMOVE:
            record.remove(f)
            continue
        if nlm_cleanup and tag in NLM_SUBJECTS_TO_950:
            f.set("tag", "950")
            continue
        if tag == "035":
            subs = list(f)
            if any(s.get("code") == "a" and re.match(r"\(OCoLC\)(ocm|ocn|on)", (s.text or "").strip()) for s in subs):
                record.remove(f)
                continue
            order = {"9": 0, "a": 1, "z": 2}
            for s in subs:
                f.remove(s)
            for s in sorted(subs, key=lambda s: order.get(s.get("code"), 3)):
                f.append(s)
            key = ET.tostring(f, encoding="unicode")
            if key in seen_035:
                record.remove(f)
            else:
                seen_035.add(key)

    def add(tag, subs, ind1=" ", ind2=" "):
        el = ET.SubElement(record, "datafield", {"tag": tag, "ind1": ind1, "ind2": ind2})
        for code, value in subs:
            ET.SubElement(el, "subfield", {"code": code}).text = value

    if nlm_fields:
        f008 = record.findtext("controlfield[@tag='008']") or ""
        country, lang = (f008[15:18].strip().lower(), f008[35:38].strip().lower()) if len(f008) >= 38 else ("", "")
        if lang and record.find("datafield[@tag='041']") is None:
            add("041", [("a", lang)], ind1="0")
        if country and record.find("datafield[@tag='044']") is None:
            name = MARC_COUNTRY_MAP.get(country) or (
                {"u": "United States", "c": "Canada", "a": "Australia"}.get(country[-1]) if len(country) == 3 else None)
            if name:
                add("044", [("9", name)])
        today = datetime.date.today().strftime("%Y%m%d")
        add("992", [("p", "Px"), ("e", "EF"), ("a", today)])
        for tag in ("993", "994", "995", "996"):
            add(tag, [("a", "[CAT ONLY]"), ("b", today)])
        add("997", [("a", "[CAT ONLY]")])
        add("999", [("a", local_999)])
    for tag, subs in extra_fields:
        add(tag, subs)

    children = sorted(list(record), key=lambda el: "0000" if el.tag == "leader" else el.get("tag", "ZZZZ"))
    for el in list(record):
        record.remove(el)
    record.extend(children)
    return ET.tostring(record, encoding="unicode")


def bib_for_alma(record_xml: str) -> str:
    """The <bib> to POST to Alma for a new record (published, findable)."""
    bib = ET.Element("bib")
    ET.SubElement(bib, "suppress_from_publishing").text = "false"
    ET.SubElement(bib, "suppress_from_external_search").text = "false"
    bib.append(ET.fromstring(record_xml))
    return ET.tostring(bib, encoding="unicode")


# ---------------------------------------------------------------- ISBN / ISSN checks


def clean_isbn(text: str) -> str:
    """The ISBN without hyphens or spaces, or ValueError."""
    isbn = re.sub(r"[\s-]", "", str(text or "")).upper()
    if not re.fullmatch(r"\d{9}[\dX]|\d{13}", isbn):
        raise ValueError(f"“{text}” isn't an ISBN (10 or 13 digits).")
    return isbn


def clean_issn(text: str) -> str:
    issn = str(text or "").strip().upper()
    if re.fullmatch(r"\d{7}[\dX]", issn):
        issn = issn[:4] + "-" + issn[4:]
    if not re.fullmatch(r"\d{4}-\d{3}[\dX]", issn):
        raise ValueError(f"“{text}” isn't an ISSN (1234-567X).")
    return issn
