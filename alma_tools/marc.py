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


def fields_changed(diff: list[str]) -> str:
    """ "1 field" / "3 fields": how many fields a list of - / + lines touches."""
    n = max(sum(1 for d in diff if d.startswith("-")), sum(1 for d in diff if d.startswith("+")))
    return f"{n} field" + ("" if n == 1 else "s")
