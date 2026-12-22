"""A fake Alma, for trying every tool's web pages on your own computer without real API keys.

    .venv/bin/python dev/fake_alma.py            # listens on http://127.0.0.1:8098

Then start the pages with ALMA_API_BASE=http://127.0.0.1:8098/almaws/v1 (see docs/developer-guide.md).

The key decides the environment, as in real Alma: the key "fake-production" is Production and any
other key is the Sandbox. Each environment has its own copy of the records below, kept in memory
until the server stops. Set FAKE_ALMA_ENVIRONMENT=production (or sandbox) to make every key report
that environment, to see what happens when a key belongs to the wrong one.

Records:
    MMS ID 990000000000001 ... 990000000000120   the Bib Validator's test records
    MMS ID 990000000000201 ... 990000000000204   serials, for Ceased Title, Title Change, ISSN Update and
                                                 Frequency Change (see dev/samples/)
    MMS ID 990000000000001 has a holding with two items and a portfolio
    MMS ID 990000000000999                       answers "not found"
    Authority 9810000000001                      Osler, William
    Set 9000001                                  a bib set with the first 25 records (Batch Alma Sets)
    Libraries HSS and BSJ, each with locations stacks and ref; material types BOOK and SCORE; item
    policy NOLOAN; item barcodes 31621000000001 and ...002 are in use (OCLC to Alma holdings and items)
The catalog search (SRU) is at http://127.0.0.1:8098/view/sru/01FAKE_INST and searches 245 $a,
020 and 022. Saving or creating anything prints what happened. Never point a real server at this.
"""

import difflib
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alma_tools import marc  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8098
FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "bib_validator_regression"
F008 = "850101c19859999xxumr p       0   a0eng  "
LIBRARIES = {"HSS": "Rutherford Humanities & Social Sciences", "BSJ": "Bibliothèque Saint-Jean"}
CODE_TABLES = {"PhysicalMaterialType": {"BOOK": "Book", "SCORE": "Score"}, "ItemPolicy": {"NOLOAN": "No loan"}}
USED_BARCODES = {"31621000000001", "31621000000002"}


def wrap(mms: str, record: str) -> str:
    return marc.bib_with_record(
        f"<bib><mms_id>{mms}</mms_id><last_modified_date>2026-01-01Z</last_modified_date><record/></bib>", record)


def serial(mms: str, *fields: str) -> str:
    return wrap(mms, '<record><leader>00000cas a2200000 a 4500</leader>'
                f'<controlfield tag="001">{mms}</controlfield><controlfield tag="008">{F008}</controlfield>'
                + "".join(fields) + "</record>")


def df(tag, subs, ind1=" ", ind2=" "):
    return (f'<datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">'
            + "".join(f'<subfield code="{c}">{v}</subfield>' for c, v in subs) + "</datafield>")


def initial_data() -> dict:
    bibs = {}
    for i, case in enumerate(json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8")).values(), 1):
        mms = f"99{i:013d}"
        bibs[mms] = wrap(mms, (FIXTURES / "inputs" / case["input"]).read_text(encoding="utf-8"))
    bibs["990000000000201"] = serial("990000000000201", df("022", [("a", "1111-1111")]), df("035", [("a", "(OCoLC)1001")]),
                                     df("245", [("a", "Journal of fake studies.")], "0", "0"),
                                     df("264", [("a", "Edmonton"), ("c", "1985-")], ind2="1"),
                                     df("310", [("a", "Quarterly"), ("b", "1985-")]),
                                     df("362", [("a", "Began with v. 1 (1985).")], "1"))
    bibs["990000000000202"] = serial("990000000000202", df("022", [("a", "2222-2222")]),
                                     df("245", [("a", "Journal of new fake studies.")], "0", "0"),
                                     df("264", [("c", "2025-")], ind2="1"))
    bibs["990000000000203"] = serial("990000000000203", df("035", [("9", "8904605")]),
                                     df("245", [("a", "Academic fakery.")], "0", "0"), df("337", [("a", "computer")]))
    bibs["990000000000204"] = serial("990000000000204", df("245", [("a", "Monthly fake review.")], "0", "0"),
                                     df("310", [("a", "Monthly"), ("b", "2001-")]))
    return {
        "bibs": bibs,
        "holdings": {"990000000000001": {"22000001": {
            "xml": "<holding><holding_id>22000001</holding_id><record><leader>00214nx  a2200085zn 4500</leader>"
                   '<datafield tag="852" ind1="0" ind2=" "><subfield code="b">MAIN</subfield>'
                   '<subfield code="c">STACKS</subfield></datafield></record></holding>',
            "library": "MAIN", "location": "STACKS",
            "items": {f"2300000{n}": f"<item><bib_data/><holding_data/><item_data><pid>2300000{n}</pid>"
                                     f"<barcode>FAKE{n}</barcode></item_data></item>" for n in (1, 2)}}}},
        "portfolios": {"990000000000001": {"53000001": "<portfolio><id>53000001</id><is_local>true</is_local></portfolio>"}},
        "authorities": {"9810000000001": '<authority><mms_id>9810000000001</mms_id><record><leader>00000nz  a2200000n  4500'
                        '</leader><controlfield tag="001">9810000000001</controlfield>'
                        + df("100", [("a", "Osler, William,"), ("c", "Sir,"), ("d", "1849-1919")], "1")
                        + "</record></authority>"},
        "sets": {"9000001": {"name": "Fake bib set", "content": "BIB_MMS",
                             "members": [f"99{i:013d}" for i in range(1, 26)]}},
    }


DATA = {"sandbox": initial_data(), "production": initial_data()}
LOCK = threading.Lock()
COUNTER = [0]


def new_id(prefix: str) -> str:
    COUNTER[0] += 1
    return f"{prefix}{COUNTER[0]:07d}"


NOT_FOUND = """<web_service_result xmlns="http://com/exlibris/urm/general/xmlbeans"><errorsExist>true</errorsExist>
<errorList><error><errorCode>402203</errorCode><errorMessage>Input parameters {what} is not valid.</errorMessage>
</error></errorList></web_service_result>"""


def sru_response(env: str, params: dict) -> str:
    query = params.get("query", [""])[0]
    m = re.match(r'\s*([\w.]+)\s*=\s*"(.*)"\s*$', query)
    index, term = (m.group(1), m.group(2).lower()) if m else ("", "")
    tags = {"alma.title": ("245",), "alma.isbn": ("020",), "alma.issn": ("022",)}.get(index, ())
    hits = []
    for bib in DATA[env]["bibs"].values():
        rec = ET.fromstring(marc.record_from_bib(bib))
        values = [(s.text or "").lower() for el in rec.iter() if el.tag.endswith("datafield") and el.get("tag") in tags
                  for s in el if s.get("code") == "a"]
        if term and any(term.replace("-", "") in v.replace("-", "") for v in values):
            hits.append(marc.record_from_bib(bib))
    start = int(params.get("startRecord", ["1"])[0]) - 1
    size = int(params.get("maximumRecords", ["10"])[0])
    page = "".join(f"<record><recordData>{h}</recordData></record>" for h in hits[start:start + size])
    return (f'<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><numberOfRecords>{len(hits)}'
            f"</numberOfRecords><records>{page}</records></searchRetrieveResponse>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def env(self) -> str:
        forced = os.environ.get("FAKE_ALMA_ENVIRONMENT")
        if forced:
            return forced
        return "production" if self.headers.get("Authorization", "") == "apikey fake-production" else "sandbox"

    def send(self, status: int, body: str, content_type: str = "application/xml"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self) -> str:
        return self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")

    def route(self):
        url = urlparse(self.path)
        return url.path.split("/almaws/v1/", 1)[-1].strip("/").split("/"), parse_qs(url.query)

    # ------------------------------------------------------------ GET

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith("/view/sru/"):
            return self.send(200, sru_response(os.environ.get("FAKE_ALMA_ENVIRONMENT") or "sandbox", parse_qs(url.query)))
        parts, q = self.route()
        env = self.env()
        d = DATA[env]
        with LOCK:
            if parts == ["conf", "general"]:
                return self.send(200, json.dumps({"institution": {"value": "01FAKE_INST", "desc": "Fake Alma"},
                                                  "alma_url": f"http://127.0.0.1:{PORT}/", "environment_type": env}),
                                 "application/json")
            if parts[:2] == ["conf", "sets"] and len(parts) >= 3:
                s = d["sets"].get(parts[2])
                if s is None:
                    return self.send(400, json.dumps({"errorList": {"error": [{"errorCode": "402", "errorMessage": "No such set"}]}}),
                                     "application/json")
                if len(parts) == 4 and parts[3] == "members":
                    off, lim = int(q.get("offset", ["0"])[0]), int(q.get("limit", ["100"])[0])
                    return self.send(200, json.dumps({"member": [{"id": m} for m in s["members"][off:off + lim]],
                                                      "total_record_count": len(s["members"])}), "application/json")
                return self.send(200, json.dumps({"id": parts[2], "name": s["name"], "content": {"value": s["content"]},
                                                  "number_of_members": {"value": len(s["members"])}}), "application/json")
            if parts == ["conf", "libraries"]:
                return self.send(200, json.dumps({"library": [{"code": c, "name": n} for c, n in LIBRARIES.items()]}),
                                 "application/json")
            if parts[:2] == ["conf", "libraries"] and parts[3:] == ["locations"]:
                if parts[2] not in LIBRARIES:
                    return self.send(400, NOT_FOUND.format(what=f"library {parts[2]}"))
                return self.send(200, json.dumps({"location": [{"code": "stacks", "name": "Stacks"},
                                                               {"code": "ref", "name": "Reference"}]}), "application/json")
            if parts[:2] == ["conf", "code-tables"] and len(parts) == 3 and parts[2] in CODE_TABLES:
                return self.send(200, json.dumps({"row": [{"code": c, "description": n}
                                                          for c, n in CODE_TABLES[parts[2]].items()]}), "application/json")
            if parts == ["items"] and "item_barcode" in q:
                barcode = q["item_barcode"][0]
                used = barcode in USED_BARCODES or any(f"<barcode>{barcode}</barcode>" in i for h in d["holdings"].values()
                                                       for v in h.values() for i in v["items"].values())
                if used:
                    return self.send(302, "")
                return self.send(400, NOT_FOUND.format(what=f"No items found for barcode {barcode}"))
            if parts == ["bibs"] and "other_system_id" in q:
                ui = q["other_system_id"][0]
                hits = [b for b in d["bibs"].values() if f'<subfield code="9">{ui}</subfield>' in b]
                return self.send(200, f'<bibs total_record_count="{len(hits)}">{"".join(hits)}</bibs>')
            if parts[:2] == ["bibs", "authorities"] and len(parts) == 3:
                a = d["authorities"].get(parts[2])
                return self.send(200, a) if a else self.send(400, NOT_FOUND.format(what=parts[2]))
            if parts[0] == "bibs" and len(parts) >= 2:
                mms = parts[1]
                if mms not in d["bibs"]:
                    return self.send(400, NOT_FOUND.format(what=f"mmsId {mms}"))
                rest = parts[2:]
                holdings = d["holdings"].get(mms, {})
                if not rest:
                    return self.send(200, d["bibs"][mms])
                if rest == ["holdings"]:
                    inner = "".join(f"<holding><holding_id>{h}</holding_id><library>{v.get('library', '')}</library>"
                                    f"<location>{v['location']}</location></holding>"
                                    for h, v in holdings.items())
                    return self.send(200, f'<holdings total_record_count="{len(holdings)}">{inner}</holdings>')
                if len(rest) >= 2 and rest[0] == "holdings" and rest[1] in holdings:
                    h = holdings[rest[1]]
                    if len(rest) == 2:
                        return self.send(200, h["xml"])
                    if rest[2:] == ["items"]:
                        return self.send(200, f'<items total_record_count="{len(h["items"])}">{"".join(h["items"].values())}</items>')
                    if len(rest) == 4 and rest[3] in h["items"]:
                        return self.send(200, h["items"][rest[3]])
                ports = d["portfolios"].get(mms, {})
                if rest == ["portfolios"]:
                    return self.send(200, f'<portfolios total_record_count="{len(ports)}">{"".join(ports.values())}</portfolios>')
                if len(rest) == 2 and rest[0] == "portfolios" and rest[1] in ports:
                    return self.send(200, ports[rest[1]])
            return self.send(400, NOT_FOUND.format(what=url.path))

    # ------------------------------------------------------------ DELETE (a holding, when its item failed)

    def do_DELETE(self):
        parts, _ = self.route()
        env = self.env()
        with LOCK:
            holdings = DATA[env]["holdings"]
            if len(parts) == 4 and parts[0] == "bibs" and parts[2] == "holdings" and parts[3] in holdings.get(parts[1], {}):
                del holdings[parts[1]][parts[3]]
                print(f"[{env}] deleted holding {parts[3]} on bib {parts[1]}", flush=True)
                return self.send(204, "")
            return self.send(400, NOT_FOUND.format(what=self.path))

    # ------------------------------------------------------------ PUT (save a bib)

    def do_PUT(self):
        parts, _ = self.route()
        env, body = self.env(), self.body()
        with LOCK:
            bibs = DATA[env]["bibs"]
            if len(parts) != 2 or parts[0] != "bibs" or parts[1] not in bibs:
                return self.send(400, NOT_FOUND.format(what=self.path))
            mms = parts[1]
            print(f"[{env}] PUT bib {mms}:", flush=True)
            before = marc.field_lines(marc.record_from_bib(bibs[mms]))
            for line in difflib.unified_diff(before, marc.field_lines(marc.record_from_bib(body)), lineterm="", n=0):
                if line[:1] in "+-" and not line.startswith(("+++", "---")):
                    print("   ", line, flush=True)
            bibs[mms] = body
            self.send(200, body)

    # ------------------------------------------------------------ POST (create things)

    def do_POST(self):
        parts, q = self.route()
        env, body = self.env(), self.body()
        d = DATA[env]
        with LOCK:
            if parts == ["conf", "sets"]:
                data = json.loads(body)
                sid = new_id("91")
                d["sets"][sid] = {"name": data["name"], "content": data["content"]["value"], "members": []}
                print(f"[{env}] created set {sid}: {data['name']}", flush=True)
                return self.send(200, json.dumps({"id": sid, "name": data["name"]}), "application/json")
            if parts[:2] == ["conf", "sets"] and q.get("op") == ["add_members"] and parts[2] in d["sets"]:
                ids = [m["id"] for m in json.loads(body)["members"]["member"]]
                d["sets"][parts[2]]["members"] += ids
                print(f"[{env}] added {len(ids)} member(s) to set {parts[2]}", flush=True)
                return self.send(200, json.dumps({"id": parts[2]}), "application/json")
            if parts == ["bibs", "authorities"]:
                aid = new_id("981")
                d["authorities"][aid] = body.replace("<authority>", f"<authority><mms_id>{aid}</mms_id>", 1)
                print(f"[{env}] created authority {aid}", flush=True)
                return self.send(200, d["authorities"][aid])
            if parts == ["bibs"]:
                mms = new_id("9977")
                root = ET.fromstring(body)
                ET.SubElement(root, "mms_id").text = mms
                f001 = root.find("record/controlfield[@tag='001']")      # Alma puts the MMS ID in the 001
                if f001 is not None:
                    f001.text = mms
                d["bibs"][mms] = ET.tostring(root, encoding="unicode")
                print(f"[{env}] created bib {mms}: {marc.first_subfield(marc.record_from_bib(body), '245', 'a')}", flush=True)
                return self.send(200, d["bibs"][mms])
            if len(parts) >= 3 and parts[0] == "bibs" and parts[1] in d["bibs"]:
                mms, rest = parts[1], parts[2:]
                if rest == ["holdings"]:
                    hid = new_id("22")
                    f852 = ET.fromstring(body).find(".//datafield[@tag='852']")
                    lib = f852.findtext("subfield[@code='b']") if f852 is not None else ""
                    loc = f852.findtext("subfield[@code='c']") if f852 is not None else ""
                    d["holdings"].setdefault(mms, {})[hid] = {"xml": body, "library": lib or "", "location": loc or "",
                                                              "items": {}}
                    print(f"[{env}] created holding {hid} on bib {mms}", flush=True)
                    return self.send(200, body.replace("<holding>", f"<holding><holding_id>{hid}</holding_id>", 1))
                if len(rest) == 3 and rest[0] == "holdings" and rest[2] == "items":
                    pid = new_id("23")
                    d["holdings"][mms][rest[1]]["items"][pid] = body
                    print(f"[{env}] created item {pid}", flush=True)
                    return self.send(200, body.replace("<item_data>", f"<item_data><pid>{pid}</pid>", 1))
                if rest == ["portfolios"]:
                    pid = new_id("53")
                    d["portfolios"].setdefault(mms, {})[pid] = body
                    print(f"[{env}] created portfolio {pid} on bib {mms}", flush=True)
                    return self.send(200, body.replace("<portfolio>", f"<portfolio><id>{pid}</id>", 1))
            return self.send(400, NOT_FOUND.format(what=self.path))


if __name__ == "__main__":
    n = len(DATA["sandbox"]["bibs"])
    print(f"Fake Alma on http://127.0.0.1:{PORT}/almaws/v1 with {n} bib records in each environment. "
          f'The key "fake-production" is Production; any other key is the Sandbox.', flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
