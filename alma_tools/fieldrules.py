"""Describing MARC fields in rules that catalogers edit on the Rules page.

Two kinds, shared by the Bib Validator and the OCLC tools:

FieldRule: "which fields" — tags, indicators and an optional subfield test.
    tags      "650", "6XX", "69X", "5XX" (X = any digit); several, comma-separated
    ind1/ind2 the indicator values that match ("_" = blank); empty = any
    subfield  a subfield code, for the test
    test      ""            every field with those tags and indicators
              "has"         ... that has the subfield
              "lacks"       ... that doesn't have it
              "is"          ... where the subfield is one of the values
              "is not"      ... where no such subfield is one of the values (also: no such subfield)
              "contains"    ... where the subfield contains one of the values
              "starts with" ... where the subfield starts with one of the values
    Values are compared ignoring capitals, spaces at the ends and a final period.
    e.g. 6XX, ind2 7, subfield 2, "is not", [lcgft, rvmgf]  = 6XX _7 whose $2 isn't lcgft or rvmgf.

Condition: one test on one place in the record, for "if ... then ..." checks.
    place     "Leader/06", "008/24-27", "006/00", "502", "655 $a"
    test      "exists", "is", "contains", "starts with"
    value     the text to look for ("_" = blank in Leader and control field positions)
    e.g. 008/24-27 contains m; 655 $a is Academic theses; 502 exists.

Both work on records with or without the MARC namespace, and never change them.
"""

import re
from dataclasses import dataclass
from xml.etree import ElementTree as ET

FIELD_TESTS = ("", "has", "lacks", "is", "is not", "contains", "starts with")
FIELD_TEST_LABELS = (("", "(any)"), ("has", "has the subfield"), ("lacks", "doesn't have the subfield"),
                     ("is", "subfield is one of"), ("is not", "subfield is none of"),
                     ("contains", "subfield contains one of"), ("starts with", "subfield starts with one of"))
CONDITION_TESTS = ("exists", "is", "contains", "starts with")
CONDITION_TEST_LABELS = (("exists", "exists"), ("is", "is"), ("contains", "contains"), ("starts with", "starts with"))

TAG_PATTERN_RE = re.compile(r"^[0-9Xx]{3}\Z")
PLACE_RE = re.compile(r"^\s*(LDR|Leader|\d[\dXx]{2})\s*(?:/\s*(\d{1,2})(?:\s*-\s*(\d{1,2}))?)?\s*(?:\$\s*([a-z0-9]))?\s*\Z",
                      re.IGNORECASE)


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def norm(text: str | None) -> str:
    """For comparing values: lower case, spaces at the ends and a final period removed."""
    return re.sub(r"\.\Z", "", (text or "").strip()).strip().lower()


def indicator(value: str) -> str:
    """ "_", "#", "\\", "blank" and "" mean a blank indicator."""
    v = (value or "").strip()
    return " " if v in ("", "_", "#", "\\") or v.lower() == "blank" else v


def datafields(record: ET.Element):
    return (el for el in record if _local(el.tag) == "datafield")


def subfield_values(field: ET.Element, code: str) -> list[str]:
    return [sf.text or "" for sf in field if _local(sf.tag) == "subfield" and sf.get("code") == code]


def tag_matches(pattern: str, tag: str) -> bool:
    pattern = pattern.strip().upper()
    return len(pattern) == 3 and len(tag) == 3 and all(p in ("X", t) for p, t in zip(pattern, tag))


def check_tags(tags: list[str]) -> None:
    for t in tags:
        if not TAG_PATTERN_RE.match(t.strip()):
            raise ValueError(f"“{t}” isn't a tag: use three characters, digits or X (e.g. 650, 6XX).")


@dataclass(frozen=True)
class FieldRule:
    tags: tuple[str, ...]
    ind1: tuple[str, ...] = ()
    ind2: tuple[str, ...] = ()
    subfield: str = ""
    test: str = ""
    values: tuple[str, ...] = ()

    @classmethod
    def from_row(cls, row: dict) -> "FieldRule":
        return cls(tags=tuple(row.get("tags") or ()), ind1=tuple(indicator(i) for i in row.get("ind1") or ()),
                   ind2=tuple(indicator(i) for i in row.get("ind2") or ()), subfield=(row.get("subfield") or "").strip(),
                   test=row.get("test") or "", values=tuple(norm(v) for v in row.get("values") or ()))

    def matches(self, field: ET.Element) -> bool:
        tag = field.get("tag", "")
        if not any(tag_matches(p, tag) for p in self.tags):
            return False
        if self.ind1 and field.get("ind1", " ") not in self.ind1:
            return False
        if self.ind2 and field.get("ind2", " ") not in self.ind2:
            return False
        if not self.test:
            return True
        found = [norm(v) for v in subfield_values(field, self.subfield)]
        if self.test == "has":
            return bool(found)
        if self.test == "lacks":
            return not found
        if self.test == "is":
            return any(v in self.values for v in found)
        if self.test == "is not":
            return not any(v in self.values for v in found)
        if self.test == "contains":
            return any(w in v for v in found for w in self.values)
        if self.test == "starts with":
            return any(v.startswith(w) for v in found for w in self.values)
        return False

    def find(self, record: ET.Element) -> list[ET.Element]:
        return [f for f in datafields(record) if self.matches(f)]

    def describe(self) -> str:
        """e.g. "6XX _7 whose $2 is none of lcgft, rvmgf"."""
        ind = ""
        if self.ind1 or self.ind2:
            show = lambda vals: "/".join(v.replace(" ", "_") for v in vals) or "*"
            ind = f" {show(self.ind1)}{show(self.ind2)}"
        text = ", ".join(self.tags) + ind
        label = dict(FIELD_TEST_LABELS).get(self.test, "")
        if self.test in ("has", "lacks"):
            text += f" that {'has' if self.test == 'has' else 'lacks'} ${self.subfield}"
        elif self.test:
            text += f" whose ${self.subfield} {label.replace('subfield ', '')} {', '.join(self.values)}"
        return text


def check_field_rule_row(row: dict) -> dict[str, str]:
    """Problems with one rule row, keyed by column, for the Rules page."""
    errors = {}
    try:
        check_tags(row.get("tags") or [])
        if not row.get("tags"):
            errors["tags"] = "Give at least one tag."
    except ValueError as e:
        errors["tags"] = str(e)
    for col in ("ind1", "ind2"):
        bad = [v for v in row.get(col) or () if len(indicator(v)) != 1]
        if bad:
            errors[col] = "Indicators are single characters (_ for blank)."
    test, code = row.get("test") or "", (row.get("subfield") or "").strip()
    if test and not re.fullmatch(r"[a-z0-9]", code):
        errors["subfield"] = "Give the subfield code this test looks at (one letter or digit)."
    if test in ("is", "is not", "contains", "starts with") and not row.get("values"):
        errors["values"] = "Give the values to look for."
    return errors


# ---------------------------------------------------------------- conditions ("if ... then ...")


@dataclass(frozen=True)
class Place:
    tag: str                  # "LDR" or a tag
    start: int | None = None  # byte positions, for the leader and control fields
    end: int | None = None
    code: str = ""            # subfield, for data fields

    @classmethod
    def parse(cls, text: str) -> "Place":
        m = PLACE_RE.match(text or "")
        if not m:
            raise ValueError(f"“{text}” isn't a place in the record: use e.g. Leader/06, 008/24-27, 502, 655 $a "
                             "or 6XX $v.")
        tag = "LDR" if m.group(1).upper() in ("LDR", "LEADER") else m.group(1).upper()
        if "X" in tag and (tag.startswith("00") or m.group(2) is not None):
            raise ValueError(f"“{text}”: X (any digit) only works for data fields (010-999), e.g. 6XX $v.")
        start = int(m.group(2)) if m.group(2) is not None else None
        end = int(m.group(3)) if m.group(3) is not None else start
        control = tag == "LDR" or "X" not in tag and tag < "010"
        if control and m.group(4):
            raise ValueError(f"“{text}”: the leader and control fields have no subfields; give positions, e.g. 008/24-27.")
        if not control and start is not None:
            raise ValueError(f"“{text}”: positions are only for the leader and control fields (001-009).")
        if start is not None and end < start:
            raise ValueError(f"“{text}”: the positions are the wrong way round.")
        return cls(tag, start, end, (m.group(4) or "").lower())

    @property
    def control(self) -> bool:
        return self.tag == "LDR" or "X" not in self.tag and self.tag < "010"

    def label(self) -> str:
        name = "Leader" if self.tag == "LDR" else self.tag
        if self.start is not None:
            name += f"/{self.start:02d}" + (f"-{self.end:02d}" if self.end != self.start else "")
        return name + (f" ${self.code}" if self.code else "")

    def values(self, record: ET.Element) -> list[str] | None:
        """What's at this place: one string per field (or per subfield). [] if absent."""
        out = []
        for el in record:
            kind = _local(el.tag)
            if self.tag == "LDR" and kind == "leader" or kind == "controlfield" and el.get("tag") == self.tag:
                text = el.text or ""
                out.append(text if self.start is None else text[self.start:self.end + 1])
            elif kind == "datafield" and tag_matches(self.tag, el.get("tag") or ""):
                if self.code:
                    out += subfield_values(el, self.code)
                else:
                    out.append(" ".join(sf.text or "" for sf in el if _local(sf.tag) == "subfield"))
        return out


@dataclass(frozen=True)
class Condition:
    place: Place
    test: str
    value: str = ""

    @classmethod
    def make(cls, place: str, test: str, value: str) -> "Condition":
        if test not in CONDITION_TESTS:
            raise ValueError(f"“{test}” isn't a test.")
        if test != "exists" and not (value or "").strip():
            raise ValueError("Give the text to look for.")
        return cls(Place.parse(place), test, (value or "").strip())

    def _want(self) -> str:
        if self.place.control:
            return self.value.replace("_", " ").lower()
        return norm(self.value)

    def true_for(self, record: ET.Element) -> bool:
        found = self.place.values(record)
        if self.test == "exists":
            return any(v.strip() for v in found) if self.place.control else bool(found)
        want = self._want()
        for v in found:
            v = v.lower() if self.place.control else norm(v)
            if (self.test == "is" and v == want or self.test == "contains" and want in v
                    or self.test == "starts with" and v.startswith(want)):
                return True
        return False

    def clause(self) -> str:
        """e.g. '008/24-27 contains "m"', 'the record has a 502'."""
        if self.test == "exists":
            return f"the record has {self.phrase()}"
        return f'{self.place.label()} {self.test} "{self.value}"'

    def phrase(self) -> str:
        """e.g. 'a 502', '655 $a "Academic theses"', '008/24-27 containing "m"'."""
        if self.test == "exists":
            return f"a {self.place.label()}"
        if self.test == "is":
            return f'{self.place.label()} "{self.value}"'
        return f'{self.place.label()} {"containing" if self.test == "contains" else "starting with"} "{self.value}"'
