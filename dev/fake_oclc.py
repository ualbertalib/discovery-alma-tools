"""A fake WorldCat Metadata API, for trying the OCLC to Alma tools without OCLC credentials.

    .venv/bin/python dev/fake_oclc.py            # listens on http://127.0.0.1:8097

Start the pages with OCLC_CLIENT_ID=fake OCLC_CLIENT_SECRET=fake
OCLC_API_BASE=http://127.0.0.1:8097/worldcat OCLC_TOKEN_URL=http://127.0.0.1:8097/token.

Any ISBN (bn:...) or ISSN (in:...) is "found": two English records, a full-level one from DLC
and a minimal one, whose 020/022 $a is the number searched. ISBNs ending in 0 find nothing.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8097
NUMBERS: dict[str, tuple[str, str]] = {}      # OCLC number -> (020 or 022, the ISBN/ISSN)


def record(oclc: str, tag: str, number: str) -> str:
    kind = "book" if tag == "020" else "journal"
    leader = "00000cam a2200000 i 4500" if tag == "020" else "00000cas a2200000 a 4500"
    return f"""<record xmlns="http://www.loc.gov/MARC21/slim"><leader>{leader}</leader>
<controlfield tag="001">ocn{oclc}</controlfield>
<controlfield tag="008">200101s2020    abca          000 0 eng d</controlfield>
<datafield tag="{tag}" ind1=" " ind2=" "><subfield code="a">{number}</subfield></datafield>
<datafield tag="035" ind1=" " ind2=" "><subfield code="a">(OCoLC){oclc}</subfield></datafield>
<datafield tag="040" ind1=" " ind2=" "><subfield code="a">DLC</subfield><subfield code="b">eng</subfield></datafield>
<datafield tag="050" ind1="0" ind2="0"><subfield code="a">QA76.73</subfield><subfield code="b">.F35 2020</subfield></datafield>
<datafield tag="245" ind1="0" ind2="0"><subfield code="a">A fake {kind} for {number} /</subfield><subfield code="c">by Nobody.</subfield></datafield>
<datafield tag="264" ind1=" " ind2="1"><subfield code="a">Edmonton :</subfield><subfield code="b">Fake Press,</subfield><subfield code="c">2020.</subfield></datafield>
<datafield tag="650" ind1=" " ind2="0"><subfield code="a">Testing.</subfield></datafield>
<datafield tag="856" ind1="4" ind2="0"><subfield code="u">https://doi.org/10.5555/fake.{oclc}</subfield></datafield>
</record>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, status, body, ctype="application/json"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send(200, json.dumps({"access_token": "fake-token", "expires_in": 1200}))

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.endswith("/search/brief-bibs"):
            q = parse_qs(url.query).get("q", [""])[0]
            index, _, number = q.partition(":")
            if index not in ("bn", "in") or number.endswith("0"):
                return self.send(200, json.dumps({"numberOfRecords": 0, "briefRecords": []}))
            tag = "020" if index == "bn" else "022"
            base = "".join(c for c in number if c.isdigit())[-6:]
            briefs = []
            for n, level, agency in ((f"1{base}", " ", "DLC"), (f"2{base}", "3", "XYZ")):
                NUMBERS[n] = (tag, number)
                briefs.append({"oclcNumber": n, "title": f"A fake record for {number}",
                               "catalogingInfo": {"levelOfCataloging": level, "catalogingAgency": agency,
                                                  "catalogingLanguage": "eng"}})
            return self.send(200, json.dumps({"numberOfRecords": 2, "briefRecords": briefs}))
        if "/manage/bibs/" in url.path:
            n = url.path.rsplit("/", 1)[-1]
            if n not in NUMBERS:
                return self.send(404, "{}")
            return self.send(200, record(n, *NUMBERS[n]), "application/marcxml+xml")
        self.send(404, "{}")


if __name__ == "__main__":
    print(f"Fake WorldCat on http://127.0.0.1:{PORT}/worldcat (token: http://127.0.0.1:{PORT}/token)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
