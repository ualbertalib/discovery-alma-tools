"""OCLC to Alma tools, with WorldCat, Alma and Alma's catalog search (SRU) mocked."""

import json
import re
from xml.etree import ElementTree as ET

import openpyxl
import pytest
import responses

from alma_tools import oclc
from alma_tools.__main__ import EXIT_FAILED, EXIT_INPUT, EXIT_OK, main
from alma_tools.config import load_settings

from helpers import BASE, mock_conf, new_run, result, run, run_path

OCLC = "https://metadata.api.oclc.org/worldcat"
TOKEN = "https://oauth.oclc.org/token"
SRU = "https://x-sandbox.alma.example/view/sru/01X_INST"
ISBN = "9780131103627"


@pytest.fixture(autouse=True)
def oclc_keys(monkeypatch):
    monkeypatch.setenv("OCLC_CLIENT_ID", "client")
    monkeypatch.setenv("OCLC_CLIENT_SECRET", "secret")
    monkeypatch.setenv("OCLC_REQUEST_DELAY", "0")


def marcxml(oclc_number, number_tag="020", number=ISBN, extra=""):
    return (f'<record xmlns="{oclc.MARC_NS}"><leader>00000cam a2200000 i 4500</leader>'
            f'<controlfield tag="001">ocn{oclc_number}</controlfield>'
            f'<controlfield tag="008">200101s2020    nyua          000 0 eng d</controlfield>'
            f'<datafield tag="{number_tag}" ind1=" " ind2=" "><subfield code="a">{number} (pbk.)</subfield></datafield>'
            f'<datafield tag="035" ind1=" " ind2=" "><subfield code="z">x</subfield><subfield code="a">(OCoLC){oclc_number}</subfield></datafield>'
            f'<datafield tag="035" ind1=" " ind2=" "><subfield code="a">(OCoLC)ocm{oclc_number}</subfield></datafield>'
            f'<datafield tag="245" ind1="1" ind2="0"><subfield code="a">Title {oclc_number}</subfield></datafield>'
            f'<datafield tag="650" ind1=" " ind2="0"><subfield code="a">Subject</subfield></datafield>'
            f'<datafield tag="856" ind1="4" ind2="0"><subfield code="u">https://doi.org/10.1000/xyz{oclc_number}</subfield></datafield>'
            f"{extra}</record>")


def brief(number, level=" ", agency="DLC", lang="eng"):
    return {"oclcNumber": str(number), "title": f"Title {number}",
            "catalogingInfo": {"levelOfCataloging": level, "catalogingAgency": agency, "catalogingLanguage": lang}}


def mock_worldcat(briefs, records):
    responses.post(TOKEN, json={"access_token": "tok", "expires_in": 1200})
    responses.get(f"{OCLC}/search/brief-bibs", json={"briefRecords": briefs})
    for n, xml in records.items():
        responses.get(f"{OCLC}/manage/bibs/{n}", body=xml, content_type="application/marcxml+xml")


def sru_answer(mms_ids=()):
    recs = "".join(f'<record><recordData><record xmlns="{oclc.MARC_NS}"><controlfield tag="001">{m}</controlfield>'
                   f"</record></recordData></record>" for m in mms_ids)
    return (f'<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><numberOfRecords>{len(mms_ids)}'
            f"</numberOfRecords><records>{recs}</records></searchRetrieveResponse>")


class Posts:
    def __init__(self):
        self.bodies = []
        responses.add_callback(responses.POST, re.compile(rf"{BASE}/bibs.*"), callback=self.post)

    def post(self, request):
        path = request.path_url.split("/almaws/v1/")[1].split("?")[0]
        body = request.body.decode() if isinstance(request.body, bytes) else request.body
        self.bodies.append((path, body))
        if path == "bibs":
            return 200, {}, "<bib><mms_id>99777000001</mms_id></bib>"
        if path.endswith("holdings"):
            return 200, {}, "<holding><holding_id>22777</holding_id></holding>"
        return 200, {}, "<portfolio><id>53777</id></portfolio>"


# ---------------------------------------------------------------- choosing and normalizing


def test_score_and_choose_prefer_full_level_major_agency_then_older():
    assert oclc.score(brief(1)) == 150 and oclc.score(brief(1, "8", "XYZ")) == 80 and oclc.score(brief(1, "3", "X")) == 0

    class Fake:
        def search(self, q):
            assert q == f"bn:{ISBN}"
            return [brief(30, "3", "X"), brief(20), brief(10), brief(5, lang="fre")]

        def marcxml(self, n):
            return marcxml(n) if n != "10" else marcxml(n, number="000")   # 10 lacks the ISBN

    choice = oclc.choose(Fake(), "isbn", ISBN)
    assert choice.chosen["oclc_number"] == "20"
    assert [c["note"] for c in choice.candidates] == [f"{ISBN} isn't in its 020 $a", "chosen", "not checked"]


def test_normalize_generic_and_nlm_options():
    plain = ET.fromstring(oclc.normalize(marcxml(42)))
    assert plain.findtext("controlfield[@tag='001']") == "42"
    f035 = plain.findall("datafield[@tag='035']")
    assert len(f035) == 1 and [s.get("code") for s in f035[0]] == ["a", "z"]
    assert plain.find("datafield[@tag='650']") is not None and plain.find("datafield[@tag='856']") is not None
    assert plain.find("datafield[@tag='992']") is None

    nlm = ET.fromstring(oclc.normalize(marcxml(42), nlm_cleanup=True, nlm_fields=True))
    tags = [f.get("tag") for f in nlm.findall("datafield")]
    assert "650" not in tags and "856" not in tags and "950" in tags
    assert {"041", "044", "992", "993", "997", "999"} <= set(tags)
    assert tags == sorted(tags)
    assert nlm.find("datafield[@tag='999']/subfield").text == "ZZZ"
    ebook = ET.fromstring(oclc.normalize(marcxml(42), nlm_fields=True, local_999="WTC"))
    assert ebook.find("datafield[@tag='999']/subfield").text == "WTC"
    assert nlm.find("datafield[@tag='044']/subfield").text == "New York (State)" or \
        nlm.find("datafield[@tag='044']/subfield").text == "United States"


def test_isbn_issn_checks():
    assert oclc.clean_isbn("978-0-13-110362-7") == ISBN
    assert oclc.clean_issn("1550741x") == "1550-741X"
    with pytest.raises(ValueError):
        oclc.clean_isbn("12345")
    with pytest.raises(ValueError):
        oclc.clean_issn("1550-74")


# ---------------------------------------------------------------- tools


def test_oclc_tools_say_when_oclc_is_not_set_up(capsys, monkeypatch):
    monkeypatch.delenv("OCLC_CLIENT_ID")
    assert not load_settings().oclc_configured
    assert main(["new", "oclc_book", "--user", "alice", "--set", f"number={ISBN}"]) == EXIT_INPUT
    assert "OCLC_CLIENT_ID" in capsys.readouterr().out
    main(["describe", "--user", "alice"])
    assert json.loads(capsys.readouterr().out)["oclc_configured"] is False


@responses.activate
def test_oclc_book_check_then_create_with_holding(capsys):
    mock_conf()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20)})
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", "number=978-0-13-110362-7",
                   "--set", "library=MAIN", "--set", "location=STACKS", "--set", "scheme=0")
    assert run(name) == EXIT_OK
    res = result(name)
    assert "ready to add" in res["summary"]
    assert ["In Alma Sandbox", "Not in Alma"] in res["sections"][0]["pairs"]
    assert "245 10 $a Title 20" in res["sections"][2]["text"]
    assert alma.bodies == []

    assert run(name, step="create") == EXIT_OK
    (bib_path, bib), (hold_path, hold) = alma.bodies
    assert bib_path == "bibs" and "<suppress_from_publishing>false" in bib and "Title 20" in bib
    assert hold_path == "bibs/99777000001/holdings"
    f852 = ET.fromstring(hold).find(".//datafield[@tag='852']")
    assert f852.get("ind1") == "0" and [s.text for s in f852] == ["MAIN", "STACKS"]
    assert "99777000001" in result(name, "create")["summary"]
    audit = (run_path(name).parent / "audit.log").read_text()
    assert audit.count('"alma_write"') == 2


@responses.activate
def test_oclc_journal_refuses_if_alma_gets_the_issn_meanwhile(capsys):
    mock_conf()
    responses.get(SRU, body=sru_answer())
    responses.get(SRU, body=sru_answer(["991999"]))
    mock_worldcat([brief(7)], {"7": marcxml(7, "022", "1550-7416")})
    alma = Posts()
    name = new_run(capsys, "oclc_journal", "--user", "alice", "--set", "number=15507416")
    assert run(name) == EXIT_OK
    assert run(name, step="create") == EXIT_FAILED
    assert alma.bodies == [] and "991999" in result(name, "create")["summary"]


@responses.activate
def test_oclc_book_not_found(capsys):
    mock_conf()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(30)], {"30": marcxml(30, number="1111111111")})
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}")
    assert run(name) == EXIT_FAILED
    assert result(name)["actions"] == []


@responses.activate
def test_oclc_refused_key_is_explained(capsys):
    mock_conf()
    responses.get(SRU, body=sru_answer())
    responses.post(TOKEN, status=401)
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}")
    assert run(name) == EXIT_FAILED
    assert "refused the API key" in result(name)["summary"]


@responses.activate
def test_ebook_batch(capsys, tmp_path):
    mock_conf()
    responses.add_callback(responses.GET, SRU, callback=lambda r: (200, {}, sru_answer(["991555"] if "9780000000002" in r.url else [])))
    mock_worldcat([brief(20)], {"20": marcxml(20, extra='<datafield tag="020" ind1=" " ind2=" "><subfield code="a">9780000000001</subfield></datafield>')})
    alma = Posts()
    wb = openpyxl.Workbook()
    for row in (["No.", "Book Title", "Series", "Edition", "eISBN"], [1, "A & B", "", "", "9780000000001"],
                [2, "Held", "", "", "9780000000002"], [3, "Bad", "", "", "12"]):
        wb.active.append(row)
    path = tmp_path / "ebooks.xlsx"
    wb.save(path)
    name = new_run(capsys, "oclc_ebook_batch", "--user", "alice", "--file", f"spreadsheet={path}",
                   "--set", "collection_id=6100", "--set", "service_id=6200", "--set", "library=MAIN")
    assert run(name) == EXIT_OK
    rows = result(name)["sections"][0]["rows"]
    assert [r[2] for r in rows] == ["Will create", "Already in Alma", "Problem"]
    assert rows[0][5] == "10.1000/xyz20"
    assert run(name, step="create") == EXIT_OK
    [(p1, bib), (p2, port)] = alma.bodies
    portfolio = ET.fromstring(port)
    assert p2 == "bibs/99777000001/portfolios"
    assert portfolio.findtext("electronic_collection/id") == "6100"
    assert portfolio.findtext("linking_details/parser_parameters_override") == "bkey=10.1000/xyz20"
    assert portfolio.find("license") is None
    assert (run_path(name) / "outputs" / "results.xlsx").exists()
