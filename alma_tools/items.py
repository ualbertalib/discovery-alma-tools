"""New holdings and items, for the OCLC to Alma tools.

A holding is only made together with an item (UAL cataloger, 2026-12-15): when staff will
add items with an import profile instead, that job makes the holding, and two would clash.
So a request is either "bib only" (no library, location or barcode) or all three, and the
values are checked against Alma before anything is created:
  - the library and location codes exist (Alma's own lists; a name works too)
  - the material type and item policy exist (Alma's code tables; a description works too)
  - no item in Alma has the barcode (and, for a batch, no other row uses it)
If creating the item fails after the holding was made, the holding is deleted again.

When Alma already has the record and the rules say to add to it (Fairfax, 2026-12-22), the item
goes on the record's holding for the same library and location (existing_holding), or on a new
holding there if it has none; the bib itself isn't changed.
"""

import datetime
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from .alma import AlmaClient, AlmaError
from .runs import audit


@dataclass
class ItemRequest:
    barcode: str = ""
    library: str = ""
    location: str = ""
    material_type: str = ""
    policy: str = ""
    statistics_note: str = ""
    receiving_date: bool = False
    received: str = ""                  # YYYY-MM-DD chosen on the form; "" = the day the item is created
    scheme: str = " "
    problems: list[str] = field(default_factory=list)

    @property
    def wanted(self) -> bool:
        return bool(self.barcode or self.library or self.location)

    def describe(self) -> str:
        if not self.wanted:
            return "none (bib only)"
        bits = [f"{self.library} / {self.location}", f"barcode {self.barcode or '(from Alma)'}",
                self.material_type or "no material type"]
        if self.policy:
            bits.append(f"policy {self.policy}")
        if self.statistics_note:
            bits.append(f"statistics note 1 {self.statistics_note}")
        return ", ".join(bits)

    def to_dict(self) -> dict:
        return {k: v for k, v in vars(self).items() if k != "problems"}


def request_from(values: dict, given: dict) -> ItemRequest:
    """An item request from what staff gave (a form or a spreadsheet row), the rest from the rules."""
    g = {k: str(v or "").strip() for k, v in given.items()}
    return ItemRequest(barcode=g.get("barcode", ""), library=g.get("library", ""), location=g.get("location", ""),
                       material_type=g.get("material_type") or str(values.get("material_type") or "").strip(),
                       policy=g.get("item_policy") or str(values.get("item_policy") or "").strip(),
                       statistics_note=str(values.get("statistics_note_1") or "").strip(),
                       receiving_date=bool(values.get("receiving_date")),
                       received=g.get("receiving_date", ""),
                       scheme=values.get("shelving_scheme") or " ")


class AlmaCodes:
    """Alma's libraries, locations, material types and item policies, read once per run."""

    def __init__(self, client: AlmaClient):
        self.client = client
        self._libraries = None
        self._locations = {}
        self._tables = {}

    @staticmethod
    def _pick(found: dict[str, str], text: str) -> str | None:
        """The code for a code or a name/description, ignoring capitals."""
        t = text.strip().lower()
        for code, name in found.items():
            if code.lower() == t:
                return code
        for code, name in found.items():
            if (name or "").strip().lower() == t:
                return code
        return None

    def libraries(self) -> dict[str, str]:
        if self._libraries is None:
            data = self.client.get_json("conf/libraries")
            self._libraries = {l["code"]: l.get("name", "") for l in data.get("library") or [] if l.get("code")}
        return self._libraries

    def locations(self, library: str) -> dict[str, str]:
        if library not in self._locations:
            data = self.client.get_json(f"conf/libraries/{library}/locations")
            self._locations[library] = {l["code"]: l.get("name", "") for l in data.get("location") or []
                                        if l.get("code")}
        return self._locations[library]

    def table(self, name: str) -> dict[str, str]:
        if name not in self._tables:
            data = self.client.get_json(f"conf/code-tables/{name}")
            self._tables[name] = {r["code"]: r.get("description", "") for r in data.get("row") or [] if r.get("code")}
        return self._tables[name]


def check(req: ItemRequest, codes: AlmaCodes, values: dict, used_barcodes: set[str] | None = None) -> ItemRequest:
    """Fill req.problems, and replace names with Alma's codes. Does nothing for "bib only"."""
    if not req.wanted:
        return req
    missing = [n for n, v in (("library", req.library), ("location", req.location)) if not v]
    if values.get("require_barcode", True) and not req.barcode:
        missing.append("barcode")
    if missing:
        req.problems.append(f"For a holding and an item, give the {' and '.join(missing)} too "
                            "(or none of library, location and barcode, for the bib only).")
        return req
    try:
        lib = AlmaCodes._pick(codes.libraries(), req.library)
        if lib is None:
            req.problems.append(f"Alma has no library “{req.library}”.")
        else:
            req.library = lib
            loc = AlmaCodes._pick(codes.locations(lib), req.location)
            if loc is None:
                req.problems.append(f"Library {lib} has no location “{req.location}”.")
            else:
                req.location = loc
        for attr, table, label in (("material_type", "PhysicalMaterialType", "material type"),
                                   ("policy", "ItemPolicy", "item policy")):
            text = getattr(req, attr)
            if text:
                code = AlmaCodes._pick(codes.table(table), text)
                if code is None:
                    req.problems.append(f"Alma has no {label} “{text}”.")
                else:
                    setattr(req, attr, code)
        if req.barcode:
            if used_barcodes is not None and req.barcode in used_barcodes:
                req.problems.append(f"Barcode {req.barcode} is used by another row.")
            elif codes.client.barcode_in_use(req.barcode):
                req.problems.append(f"Barcode {req.barcode} is already used by an item in Alma.")
            if used_barcodes is not None:
                used_barcodes.add(req.barcode)
    except AlmaError as e:
        req.problems.append(f"Couldn't check with Alma: {e}")
    return req


def holding_xml(req: ItemRequest, call_h: str = "", call_i: list[str] = (), serial: bool = False) -> str:
    today = datetime.date.today().strftime("%y%m%d")
    holding = ET.Element("holding")
    rec = ET.SubElement(holding, "record")
    # Leader/06: x = single-part item holdings (a book), y = serial item holdings.
    ET.SubElement(rec, "leader").text = f"00214n{'y' if serial else 'x'}  a2200085zn 4500"
    ET.SubElement(rec, "controlfield", {"tag": "008"}).text = f"{today}0u    7   0001uu   0000000"
    f852 = ET.SubElement(rec, "datafield", {"tag": "852", "ind1": req.scheme or " ", "ind2": " "})
    ET.SubElement(f852, "subfield", {"code": "b"}).text = req.library
    ET.SubElement(f852, "subfield", {"code": "c"}).text = req.location
    if call_h:
        ET.SubElement(f852, "subfield", {"code": "h"}).text = call_h
    for i in call_i:
        ET.SubElement(f852, "subfield", {"code": "i"}).text = i
    return ET.tostring(holding, encoding="unicode")


def item_xml(req: ItemRequest) -> str:
    item = ET.Element("item")
    data = ET.SubElement(item, "item_data")
    if req.barcode:
        ET.SubElement(data, "barcode").text = req.barcode
    if req.material_type:
        ET.SubElement(data, "physical_material_type").text = req.material_type
    if req.policy:
        ET.SubElement(data, "policy").text = req.policy
    if req.statistics_note:
        ET.SubElement(data, "statistics_note_1").text = req.statistics_note
    if req.receiving_date:
        ET.SubElement(data, "arrival_date").text = (req.received or datetime.date.today().isoformat()) + "Z"
    return ET.tostring(item, encoding="unicode")


def call_number_parts(record: ET.Element) -> tuple[str, list[str]]:
    """The 090 $a and $b of a prepared record, for the holding's 852 $h and $i."""
    f090 = record.find("datafield[@tag='090']")
    if f090 is None:
        return "", []
    h = " ".join((s.text or "").strip() for s in f090.findall("subfield[@code='a']")).strip()
    return h, [(s.text or "").strip() for s in f090.findall("subfield[@code='b']") if (s.text or "").strip()]


def existing_holding(client: AlmaClient, mms_id: str, library: str, location: str) -> str:
    """The id of bib mms_id's holding in that library and location, or "" if it has none."""
    for h in ET.fromstring(client.get_xml(f"bibs/{mms_id}/holdings")).findall("holding"):
        if (h.findtext("library") or "").strip() == library and (h.findtext("location") or "").strip() == location:
            return h.findtext("holding_id") or ""
    return ""


def create(ctx, client: AlmaClient, mms_id: str, req: ItemRequest, record: ET.Element, tool: str,
           serial: bool = False, holding_id: str = "", new_bib: bool = True) -> tuple[bool, str]:
    """Create the holding (unless holding_id is an existing one) and the item under bib mms_id.
    (ok, what happened). If the item fails, a holding made here is deleted again."""
    done = f"Bib {mms_id} created; " if new_bib else f"Existing bib {mms_id}: "
    def log_write(action: str, **ids):
        audit(ctx.settings, user=ctx.user, tool=tool, run=ctx.run.name, step="create", environment=ctx.environment,
              event="alma_write", action=action, mms_id=mms_id, **ids)

    if req.barcode and client.barcode_in_use(req.barcode):
        return False, f"{done}no item: barcode {req.barcode} is now used by another item."
    hid, made = holding_id, False
    if not hid:
        h, i = call_number_parts(record)
        try:
            hid = ET.fromstring(client.post_xml(f"bibs/{mms_id}/holdings", holding_xml(req, h, i, serial))).findtext("holding_id") or ""
        except AlmaError as e:
            return False, f"{done}the holding failed: {e}"
        made = True
        log_write("POST holding", holding_id=hid)
    try:
        item = ET.fromstring(client.post_xml(f"bibs/{mms_id}/holdings/{hid}/items", item_xml(req)))
    except AlmaError as e:
        if not made:
            return False, f"{done}the item failed on existing holding {hid}: {e}"
        try:
            client.delete(f"bibs/{mms_id}/holdings/{hid}")
            log_write("DELETE holding (item failed)", holding_id=hid)
            return False, f"{done}the item failed ({e}), so its holding was removed again."
        except AlmaError as e2:
            return False, (f"{done}holding {hid} created; the item failed ({e}) and the holding "
                           f"couldn't be removed ({e2}). Remove or finish it in Alma.")
    pid = item.findtext("item_data/pid") or ""
    barcode = item.findtext("item_data/barcode") or req.barcode
    log_write("POST item", holding_id=hid, item_id=pid, barcode=barcode)
    where = f"holding {hid}" + ("" if made else " (existing)")
    return True, f"Bib {mms_id}, {where}, item {pid} (barcode {barcode})"
