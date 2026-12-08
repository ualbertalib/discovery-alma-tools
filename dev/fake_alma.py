"""A fake Alma Bibs API, for trying the web pages on your own computer without a real API key.

    .venv/bin/python dev/fake_alma.py            # listens on http://127.0.0.1:8098

Then start the pages with ALMA_API_BASE=http://127.0.0.1:8098/almaws/v1 (see docs/developer-guide.md).

It serves the Bib Validator's test records as bib records:
    MMS ID 990000000000001 ... 990000000000120   one per test record (tests/bib_validator_regression/inputs)
    MMS ID 990000000000999                       answers 404, like a record that doesn't exist
Saving a record (PUT) keeps it in memory until the server stops, and prints what changed.
The key check (GET conf/general) answers "sandbox"; set FAKE_ALMA_ENVIRONMENT=production to
see what happens when a key belongs to the wrong environment.
Any API key is accepted. Never point a real server at this.
"""

import difflib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from alma_tools import marc  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "bib_validator_regression"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))
BIBS: dict[str, str] = {}
for i, case in enumerate(CASES.values(), 1):
    mms = f"99{i:013d}"
    record = (FIXTURES / "inputs" / case["input"]).read_text(encoding="utf-8")
    BIBS[mms] = marc.bib_with_record(
        f"<bib><mms_id>{mms}</mms_id><last_modified_date>2026-01-01Z</last_modified_date><record/></bib>", record)

NOT_FOUND = """<web_service_result xmlns="http://com/exlibris/urm/general/xmlbeans"><errorsExist>true</errorsExist>
<errorList><error><errorCode>402203</errorCode><errorMessage>Input parameters mmsId {mms} is not valid.</errorMessage>
</error></errorList></web_service_result>"""


class Handler(BaseHTTPRequestHandler):
    def _mms(self):
        parts = self.path.split("?")[0].rstrip("/").split("/")
        return parts[-1] if len(parts) >= 2 and parts[-2] == "bibs" else None

    def _send(self, status, body):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.split("?")[0].rstrip("/").endswith("/conf/general"):
            env = os.environ.get("FAKE_ALMA_ENVIRONMENT", "sandbox")
            body = json.dumps({"institution": {"value": "01FAKE_INST", "desc": "Fake Alma"},
                               "alma_url": f"https://fake-{env}.alma.example/", "environment_type": env})
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        mms = self._mms()
        if mms in BIBS:
            self._send(200, BIBS[mms])
        else:
            self._send(400, NOT_FOUND.format(mms=mms))

    def do_PUT(self):
        mms = self._mms()
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")
        if mms not in BIBS:
            return self._send(400, NOT_FOUND.format(mms=mms))
        before = marc.field_lines(marc.record_from_bib(BIBS[mms]))
        after = marc.field_lines(marc.record_from_bib(body))
        print(f"PUT {mms}:", flush=True)
        for line in difflib.unified_diff(before, after, lineterm="", n=0):
            if line[:1] in "+-" and not line.startswith(("+++", "---")):
                print("   ", line, flush=True)
        BIBS[mms] = body
        self._send(200, body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8098
    print(f"Fake Alma on http://127.0.0.1:{port}/almaws/v1 with {len(BIBS)} bib records "
          f"(MMS IDs 990000000000001 to 99{len(BIBS):013d}).")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
