"""Editing MARC records as Alma sends them: <bib> with a non-namespaced <record> inside.

Shared by the tools that change records (Ceased Title, Title Change, ISSN Update,
Frequency Change, the OCLC tools). Each NLM script had its own copy of helpers like
these; they are collected and tested here once.

    bib, record = parse_bib(xml)          # edit `record` in place...
    xml = to_xml(bib)                     # ...and serialize the whole <bib> again
"""

import copy
from xml.etree import ElementTree as ET


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def parse_bib(bib_xml: str | bytes) -> tuple[ET.Element, ET.Element]:
    """Parse Alma's <bib> XML. Returns (bib element, its <record>). Namespaces are removed."""
    root = ET.fromstring(bib_xml)
    for el in root.iter():
        el.tag = _local(el.tag)
    record = root if root.tag == "record" else root.find(".//record")
    if record is None:
        raise ValueError("Alma's response has no MARC record in it.")
    return root, record


def to_xml(el: ET.Element) -> str:
    return ET.tostring(el, encoding="unicode")


def clone(el: ET.Element) -> ET.Element:
    return copy.deepcopy(el)


# ---------------------------------------------------------------- control fields


def controlfield(record: ET.Element, tag: str) -> ET.Element | None:
    return record.find(f"controlfield[@tag='{tag}']")


def get_control(record: ET.Element, tag: str) -> str:
    cf = controlfield(record, tag)
    return (cf.text or "") if cf is not None else ""


def set_control_bytes(record: ET.Element, tag: str, start: int, value: str) -> bool:
    """Set bytes start.. of a control field (0-based, as in MARC: 008/06 is start=6).
    Pads short fields with spaces. Returns False if the field doesn't exist."""
    cf = controlfield(record, tag)
    if cf is None:
        return False
    text = (cf.text or "").ljust(start + len(value))
    cf.text = text[:start] + value + text[start + len(value):]
    return True


# ---------------------------------------------------------------- data fields


def fields(record: ET.Element, *tags: str) -> list[ET.Element]:
    """Data fields with any of the given tags, in record order."""
    return [f for f in record.findall("datafield") if f.get("tag") in tags]


def first_field(record: ET.Element, tag: str) -> ET.Element | None:
    found = fields(record, tag)
    return found[0] if found else None


def subfields(field: ET.Element, code: str) -> list[ET.Element]:
    return [s for s in field.findall("subfield") if s.get("code") == code]


def sub(field: ET.Element | None, code: str) -> str:
    """Text of the first $code, or ""."""
    if field is None:
        return ""
    found = subfields(field, code)
    return (found[0].text or "") if found else ""


def sub_values(record: ET.Element, tag: str, code: str) -> list[str]:
    """Every $code text of every `tag` field."""
    return [s.text for f in fields(record, tag) for s in subfields(f, code) if s.text]


def set_sub(field: ET.Element, code: str, value: str) -> ET.Element:
    """Set the first $code, adding it at the end if there is none."""
    found = subfields(field, code)
    if found:
        found[0].text = value
        return found[0]
    return add_sub(field, code, value)


def add_sub(field: ET.Element, code: str, value: str) -> ET.Element:
    s = ET.SubElement(field, "subfield", {"code": code})
    s.text = value
    return s


def remove_subs(field: ET.Element, code: str) -> int:
    found = subfields(field, code)
    for s in found:
        field.remove(s)
    return len(found)


def make_field(tag: str, ind1: str = " ", ind2: str = " ", subs: list[tuple[str, str]] = ()) -> ET.Element:
    f = ET.Element("datafield", {"tag": tag, "ind1": ind1, "ind2": ind2})
    for code, value in subs:
        add_sub(f, code, value)
    return f


def insert_field(record: ET.Element, field: ET.Element) -> ET.Element:
    """Insert a data field after the last field with the same or a lower tag (MARC order)."""
    tag = field.get("tag", "")
    children = list(record)
    pos = len(children)
    for i, child in enumerate(children):
        if child.tag == "datafield" and child.get("tag", "") > tag:
            pos = i
            break
    record.insert(pos, field)
    return field


def add_field(record: ET.Element, tag: str, ind1: str = " ", ind2: str = " ",
              subs: list[tuple[str, str]] = ()) -> ET.Element:
    return insert_field(record, make_field(tag, ind1, ind2, subs))


def remove_field(record: ET.Element, field: ET.Element) -> None:
    record.remove(field)


def field_text(field: ET.Element) -> str:
    """'$a ... $b ...' for messages."""
    return " ".join(f"${s.get('code')} {s.text or ''}" for s in field.findall("subfield"))
