"""WorldCat (OCLC Metadata API): finding the best record for an ISBN or ISSN, and preparing it for Alma.

Merged from NLM's "OCLC to Alma" tools (book_workflow.py, journal_workflow.py,
ebook_batch_workflow.py and their src/shared/ copies). Needs a WSKey for the WorldCat
Metadata API in .env (OCLC_CLIENT_ID, OCLC_CLIENT_SECRET).

How a record is chosen (the rules profile's values, from the Rules page; see oclc_rules.py):
  1. Search WorldCat (bn:<ISBN> or in:<ISSN>) and keep records cataloged in the profile's
     languages (040 $b; UAL: eng).
  2. Download up to max_candidates of them (best encoding level and agency first) and keep
     those whose 020/022 $a really is the number searched.
  3. Score each: points for its encoding level, its cataloging agency, and fields it has
     (UAL: blank/I/L/1 100, M 90, 8 80; DLC/NLC/NLM/BL 50; 042 pcc/lccopycat/nlc 30; 050/055 20).
  4. The best score wins; among equal scores, the record with the most fields (or the oldest,
     as the profile says), then the oldest.
NLM's script counted M as full level, stopped at the first match scoring 80 or more (so the
oldest such record won), and had no points for fields.
"""

import datetime
import re
import time
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

import requests

from . import fieldrules as fr
from .config import ConfigError, Settings
from .oclc_countries import MARC_COUNTRY_MAP

MARC_NS = "http://www.loc.gov/MARC21/slim"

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


def _info(brief: dict) -> dict:
    return brief.get("catalogingInfo") or {}


def level_points(level: str, values: dict) -> int:
    for row in values.get("levels") or ():
        if (level or " ") in {fr.indicator(x) for x in row.get("levels") or ()}:
            return int(row.get("points") or 0)
    return 0


def agency_points(agency: str, values: dict, extra: tuple[str, ...] = ()) -> int:
    agency = (agency or "").strip().upper()
    best = 0
    for row in values.get("agencies") or ():
        if agency in {a.strip().upper() for a in row.get("agencies") or ()}:
            best = max(best, int(row.get("points") or 0))
    if extra and agency in {a.strip().upper() for a in extra}:
        best = max(best, max((int(r.get("points") or 0) for r in values.get("agencies") or ()), default=0))
    return best


def brief_score(brief: dict, values: dict, extra: tuple[str, ...] = ()) -> int:
    """Points WorldCat's brief record already shows: encoding level and agency."""
    info = _info(brief)
    return level_points(info.get("levelOfCataloging", ""), values) + \
        agency_points(info.get("catalogingAgency", ""), values, extra)


def field_points(record: ET.Element, values: dict) -> tuple[int, list[str]]:
    """Points for the fields the record has, and what they were for (e.g. ["042 pcc +30"])."""
    total, why = 0, []
    for row in values.get("field_points") or ():
        rule = fr.FieldRule.from_row(row)
        if rule.find(record):
            pts = int(row.get("points") or 0)
            total += pts
            why.append(f"{', '.join(rule.tags)} +{pts}")
    return total, why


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


def isbn_forms(isbn: str) -> set[str]:
    """An ISBN and its other form (10 <-> 13 digits, for 978 ISBNs)."""
    isbn = isbn.replace("-", "").upper()
    forms = {isbn}
    if len(isbn) == 10 and isbn[:9].isdigit():
        core = "978" + isbn[:9]
        check = (10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core)) % 10) % 10
        forms.add(core + str(check))
    elif len(isbn) == 13 and isbn.startswith("978") and isbn.isdigit():
        core = isbn[3:12]
        check = (11 - sum(int(d) * (10 - i) for i, d in enumerate(core)) % 11) % 11
        forms.add(core + ("X" if check == 10 else str(check)))
    return forms


def has_number(record: ET.Element, tag: str, number: str, isbn_10_13: bool = False) -> bool:
    """Whether a `tag` $a is the number. Only $a counts (not $z, $y or 022 $l); qualifiers such as
    "(pbk.)", " : pbk." or "pbk." after it, and hyphens in ISBNs, are ignored."""
    if tag == "020":
        want = isbn_forms(number) if isbn_10_13 else {number.replace("-", "").upper()}
    else:
        want = {number.upper()}
    for f in record.findall(f"datafield[@tag='{tag}']"):
        for s in f.findall("subfield[@code='a']"):
            m = re.match(r"\s*([0-9Xx-]+)", s.text or "")
            value = m.group(1).upper() if m else ""
            if (value.replace("-", "") if tag == "020" else value) in want:
                return True
    return False


@dataclass
class Choice:
    candidates: list[dict] = field(default_factory=list)   # every record looked at, best first
    chosen: dict | None = None
    marcxml: str = ""


def choose(oclc: OclcClient, kind: str, number: str, values: dict, extra_agencies: tuple[str, ...] = (),
           log=lambda m: None) -> Choice:
    """Find the best WorldCat record for an ISBN (kind "isbn") or ISSN ("issn") with a rules
    profile's values (oclc_rules.py)."""
    index, tag = ("bn", "020") if kind == "isbn" else ("in", "022")
    languages = {x.strip().lower() for x in values.get("languages") or ()}
    briefs = [b for b in oclc.search(f"{index}:{number}")
              if not languages or (_info(b).get("catalogingLanguage") or "").lower() in languages]
    briefs.sort(key=lambda b: (-brief_score(b, values, extra_agencies), _oclc_int(b)))
    limit = int(values.get("max_candidates") or 20)
    choice = Choice()
    matches = []
    for i, b in enumerate(briefs):
        info = _info(b)
        row = {"oclc_number": str(b.get("oclcNumber", "")), "title": b.get("title", ""),
               "score": brief_score(b, values, extra_agencies), "level": info.get("levelOfCataloging", ""),
               "agency": info.get("catalogingAgency", ""), "fields": "", "points": "", "note": "not checked"}
        choice.candidates.append(row)
        if i >= limit or not row["oclc_number"]:
            continue
        log(f"  checking OCLC record {row['oclc_number']}")
        xml = oclc.marcxml(row["oclc_number"])
        if not xml:
            row["note"] = "full record not available"
            continue
        record = parse_record(xml)
        if not has_number(record, tag, number, bool(values.get("isbn_10_13"))):
            row["note"] = f"{number} isn't in its {tag} $a"
            continue
        extra, why = field_points(record, values)
        row["score"] += extra
        row["points"] = ", ".join(why)
        row["fields"], row["note"] = len(record), "matches"
        matches.append((row, xml))
    if matches:
        most = values.get("tie_break", "most_fields") == "most_fields"
        row, xml = max(matches, key=lambda m: (m[0]["score"], m[0]["fields"] if most else 0,
                                               -_oclc_int({"oclcNumber": m[0]["oclc_number"]})))
        row["note"] = "chosen"
        choice.chosen, choice.marcxml = row, xml
    choice.candidates.sort(key=lambda r: (r["note"] not in ("chosen", "matches"), -r["score"]))
    return choice


# ---------------------------------------------------------------- preparing the record for Alma


def mnemonic(field: ET.Element) -> str:
    """A field as MarcEdit shows it, e.g. "=050  \\4$aQA76.73$bL88 2020" (blank indicators as \\)."""
    ind = "".join("\\" if c == " " else c for c in (field.get("ind1", " ") + field.get("ind2", " ")))
    return f"={field.get('tag')}  {ind}" + "".join(f"${s.get('code')}{s.text or ''}" for s in field)


def parse_mnemonic(line: str) -> tuple[str, str, str, list[tuple[str, str]]] | None:
    m = re.match(r"^=(\d{3})  (.)(.)(\$.*)\Z", line.strip("\r\n"), re.S)
    if not m:
        return None
    subs = [(part[0], part[1:]) for part in m.group(4).split("$")[1:] if part]
    ind = lambda c: " " if c in ("\\", "#", "_") else c
    return m.group(1), ind(m.group(2)), ind(m.group(3)), subs


CLASS_RE = re.compile(r"^\s*([A-Z]{1,3})\s*(\d+(?:\.\d+)?)")
RANGE_RE = re.compile(r"^([A-Z]{1,3})(\d+(?:\.\d+)?)-(?:([A-Z]{1,3}))?(\d+(?:\.\d+)?)$")


def parse_range(text: str) -> tuple[str, float, float]:
    """"PR9180-9199.4" -> ("PR", 9180.0, 9199.4). ValueError if it isn't a class number range."""
    m = RANGE_RE.match(text.strip().upper().replace(" ", ""))
    if not m or (m.group(3) and m.group(3) != m.group(1)) or float(m.group(2)) > float(m.group(4)):
        raise ValueError(f"“{text}” isn't a range like PR9180-9199.4.")
    return m.group(1), float(m.group(2)), float(m.group(4))


def in_ranges(class_text: str, ranges) -> str:
    """The range class_text (e.g. "PR9199.3.A5") is in, or ""."""
    m = CLASS_RE.match(class_text or "")
    if not m:
        return ""
    for r in ranges or ():
        try:
            letters, low, high = parse_range(r)
        except ValueError:
            continue
        if m.group(1) == letters and low <= float(m.group(2)) <= high:
            return r
    return ""


def call_number(record: ET.Element, values: dict) -> tuple[ET.Element | None, str, list[str]]:
    """The UAL 090 made from the record's 050 or 055 (the rules' sources, in order), a note for the
    page, and what staff should check afterwards. (None, why, checks) if there's nothing to make it from.

    As UAL does it in MarcEdit (cataloguer, 2026-12-18): the source's $a and $b, joined with a space,
    become the 090 $a, then the rules' find-and-replace list is applied to that $a. The whole call
    number is in $a (no $b). A source whose class number is in the rules' ranges is passed over for
    the next one (an 050 in Canadian literature and history, when there's an 055)."""
    from .oclc_rules import dotnet_to_python
    found = [f for tag in values.get("callnumber_sources") or () for f in record.findall(f"datafield[@tag='{tag}']")]
    sources = " or ".join(values.get("callnumber_sources") or ["050"])
    if not found:
        return None, f"no {sources} to make a call number from", [f"No {sources}: no call number; add one in Alma."]
    source, note = found[0], ""
    ranges = values.get("callnumber_next_ranges") or ()
    for later in found[1:]:
        hit = in_ranges(source.findtext("subfield[@code='a']") or "", ranges)
        if not hit or later.get("tag") == source.get("tag"):
            break
        note = f" (the {source.get('tag')} is in {hit})"
        source = later
    a = " ".join((s.text or "").strip() for s in source.findall("subfield[@code='a']"))
    b = " ".join((s.text or "").strip() for s in source.findall("subfield[@code='b']"))
    text = f"{a} {b}".strip()
    for row in values.get("callnumber_replacements") or ():
        find, replace = dotnet_to_python(row.get("find", ""), row.get("replace", ""))
        text = re.sub(find, replace, text)
    text = " ".join(text.split())
    checks = [] if b else [f"The {source.get('tag')} has no $b: check the call number."]
    if not text:
        return None, f"the call number formatting left nothing of {mnemonic(source)}", \
            [f"No call number made from the {source.get('tag')}; add one in Alma."]
    f090 = ET.Element("datafield", {"tag": "090", "ind1": " ", "ind2": " "})
    ET.SubElement(f090, "subfield", {"code": "a"}).text = text
    return f090, f"from {source.get('tag')}{note}", checks


def field_line(field: ET.Element) -> str:
    ind = (field.get("ind1", " ") + field.get("ind2", " ")).replace(" ", "_")
    return f"{field.get('tag')} {ind} " + " ".join(f"${s.get('code')} {s.text or ''}" for s in field)


def normalize(marcxml: str, nlm_cleanup: bool = False, nlm_fields: bool = False,
              extra_fields: list[tuple[str, list[tuple[str, str]]]] = (), local_999: str = "ZZZ",
              rules: dict | None = None, cleanup: bool = True, make_call_number: bool = True,
              report: dict | None = None) -> str:
    """The WorldCat record made ready for Alma, as a non-namespaced <record>.

    rules:  a rules profile's values (oclc_rules.py): its "removals" are removed first (unless
            cleanup is False), and an 090 is made from the 050/055 with its call number formatting
            (unless make_call_number is False). Leave out for neither.
    report: if given, filled with "removed" (lines of the removed fields) and "callnumber" (the
            090 as a line, or ""), "callnumber_note" and "callnumber_checks" (what to check in Alma).

    Always: the 001 loses its ocm/ocn/on prefix, 035s with "(OCoLC)ocm..." numbers are dropped,
    035 subfields are put in $9 $a $z order and duplicates removed, and fields are sorted by tag.
    nlm_cleanup: NLM's list of fields to remove (NLM_REMOVE, including 856 and 776) and its move of
                 subject headings (6XX) to the local 950.
    nlm_fields:  NLM's added fields: 041 and 044 $9 from the 008 if missing, and the local
                 992 / 993-996 / 997 / 999 cataloging stamps (999 $a ZZZ; NLM's eBook script used WTC).
    extra_fields: more local fields (tag, subfields) to add, e.g. the eBook tool's 911/998.
    """
    record = parse_record(marcxml)
    report = report if report is not None else {}
    report.update({"removed": [], "callnumber": "", "callnumber_note": "", "callnumber_checks": []})
    if rules and cleanup:
        removals = [fr.FieldRule.from_row(r) for r in rules.get("removals") or ()]
        for f in list(record):
            if f.tag == "datafield" and any(r.matches(f) for r in removals):
                record.remove(f)
                report["removed"].append(field_line(f))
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
    if rules and make_call_number:
        f090, note, checks = call_number(record, rules)
        report["callnumber_note"], report["callnumber_checks"] = note, checks
        if f090 is not None:
            for old in record.findall("datafield[@tag='090']"):
                record.remove(old)
            record.append(f090)
            report["callnumber"] = field_line(f090)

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
