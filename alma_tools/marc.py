"""MARCXML helpers: take the MARC record out of Alma's <bib> envelope and put it back.

Alma's Bibs API wraps the MARC <record> in a <bib> element and doesn't use the
MARC namespace. The validator works on a namespaced record, so record_from_bib()
adds the namespace and bib_with_record() removes it again before saving.
"""

import difflib
from xml.etree import ElementTree as ET

MARC_NS = "http://www.loc.gov/MARC21/slim"
NS = {"marc": MARC_NS}


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _strip_namespaces(el: ET.Element) -> ET.Element:
    for node in el.iter():
        node.tag = _local(node.tag)
        for name in list(node.attrib):
            if name.startswith("{"):     # e.g. xsi:schemaLocation
                del node.attrib[name]
    return el


def _find_record(root: ET.Element) -> ET.Element | None:
    if _local(root.tag) == "record":
        return root
    for el in root.iter():
        if _local(el.tag) == "record":
            return el
    return None


def record_from_bib(bib_xml: str | bytes) -> str:
    """The MARC record from Alma's <bib> XML, as a string in the MARC namespace.

    Raises ValueError if the XML has no <record>.
    """
    root = ET.fromstring(bib_xml)
    record = _find_record(root)
    if record is None:
        raise ValueError("Alma's response has no MARC record in it.")
    record = _strip_namespaces(record)
    for node in record.iter():
        node.tag = f"{{{MARC_NS}}}{node.tag}"
    ET.register_namespace("", MARC_NS)
    return ET.tostring(record, encoding="unicode")


def bib_with_record(bib_xml: str | bytes, record_xml: str) -> str:
    """Alma's <bib> XML with its <record> replaced by record_xml (namespace removed), ready to PUT."""
    root = ET.fromstring(bib_xml)
    new_record = _strip_namespaces(ET.fromstring(record_xml))
    for node in new_record.iter():          # ids added for the validator must not reach Alma
        node.attrib.pop("id", None)
    old = None
    for parent in root.iter():
        for i, child in enumerate(list(parent)):
            if _local(child.tag) == "record":
                old = (parent, i, child)
                break
        if old:
            break
    if old is None:
        raise ValueError("Alma's response has no MARC record to replace.")
    parent, i, child = old
    parent.remove(child)
    parent.insert(i, new_record)
    return ET.tostring(root, encoding="unicode")


def field_lines(record_xml: str) -> list[str]:
    """One readable line per field, e.g. "245 10 $a Title : $b subtitle /", for showing changes."""
    record = _find_record(ET.fromstring(record_xml))
    lines = []
    if record is None:
        return lines
    for el in record:
        tag = _local(el.tag)
        if tag == "leader":
            lines.append(f"LDR    {el.text or ''}")
        elif tag == "controlfield":
            lines.append(f"{el.get('tag', '???')}    {el.text or ''}")
        elif tag == "datafield":
            ind = (el.get("ind1", " ") + el.get("ind2", " ")).replace(" ", "_")
            subs = " ".join(f"${sf.get('code', '?')} {sf.text or ''}" for sf in el if _local(sf.tag) == "subfield")
            lines.append(f"{el.get('tag', '???')} {ind} {subs}")
    return lines


def first_subfield(record_xml: str, tag: str, code: str) -> str | None:
    """The first $code of the first field `tag`, or None."""
    record = _find_record(ET.fromstring(record_xml))
    if record is None:
        return None
    for field in record:
        if _local(field.tag) == "datafield" and field.get("tag") == tag:
            for sf in field:
                if _local(sf.tag) == "subfield" and sf.get("code") == code and sf.text:
                    return sf.text
    return None


def changes(before_xml: str, after_xml: str) -> list[str]:
    """The fields that differ, as "- old" / "+ new" lines."""
    diff = difflib.unified_diff(field_lines(before_xml), field_lines(after_xml), lineterm="", n=0)
    return [line for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---"))]


CZ_LINKED = ("This record is linked to the Community Zone: its fields come from the Community Zone, and Alma "
             "doesn't keep changes made to them in our catalogue (it answers \u201csaved\u201d but nothing changes). "
             "To correct it, the record would first have to be unlinked from the Community Zone, a cataloguing "
             "decision, or the problem reported to Ex Libris.")


def linked_zone(bib_xml: str | bytes) -> str:
    """ "CZ" or "NZ" if Alma's <bib> says the record is linked to the Community or Network Zone, else ""."""
    el = ET.fromstring(bib_xml).find("linked_record_id")
    return (el.get("type") or "").strip().upper() if el is not None and (el.text or "").strip() else ""


def _comparable(line: str) -> str:
    """A field line without what Alma recomputes on save (the leader's record length and base address)."""
    if line.startswith("LDR    ") and len(line) >= 7 + 17:
        ldr = line[7:]
        return "LDR    " + "     " + ldr[5:12] + "     " + ldr[17:]
    return line


def unkept_changes(before_xml: str, sent_xml: str, saved_bib_xml: str | bytes) -> list[str]:
    """The planned changes (before -> sent) that Alma's saved copy doesn't have, as "- " / "+ " lines.
    Empty when Alma kept every change. Fields Alma changes by itself (005, the leader's lengths) and
    fields that weren't part of the change are ignored."""
    from collections import Counter
    sent = Counter(_comparable(line) for line in field_lines(sent_xml))
    saved = Counter(_comparable(line) for line in field_lines(record_from_bib(saved_bib_xml)))
    unkept, seen = [], set()
    for line in changes(before_xml, sent_xml):
        field = _comparable(line[1:])
        if field not in seen and sent[field] != saved[field]:
            seen.add(field)
            unkept.append(line)
    return unkept


def fields_changed(diff: list[str]) -> str:
    """ "1 field" / "3 fields": how many fields a list of - / + lines touches."""
    n = max(sum(1 for d in diff if d.startswith("-")), sum(1 for d in diff if d.startswith("+")))
    return f"{n} field" + ("" if n == 1 else "s")
