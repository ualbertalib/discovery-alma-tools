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
        if path.endswith("/items"):
            if self.item_status != 200:
                return self.item_status, {}, "<web_service_result><errorList><error><errorCode>401</errorCode>" \
                                             "<errorMessage>Bad policy</errorMessage></error></errorList></web_service_result>"
            return 200, {}, "<item><item_data><pid>23777</pid><barcode>3162101</barcode></item_data></item>"
        return 200, {}, "<portfolio><id>53777</id></portfolio>"

    item_status = 200


def mock_alma_codes(used_barcodes=()):
    """Alma's libraries, locations and code tables, and its barcode lookup."""
    responses.get(f"{BASE}/conf/libraries", json={"library": [{"code": "HSS", "name": "Rutherford HSS"},
                                                              {"code": "BSJ", "name": "Bibliothèque Saint-Jean"}]})
    for lib in ("HSS", "BSJ"):
        responses.get(f"{BASE}/conf/libraries/{lib}/locations",
                      json={"location": [{"code": "stacks", "name": "Stacks"}, {"code": "ref", "name": "Reference"}]})
    responses.get(f"{BASE}/conf/code-tables/PhysicalMaterialType",
                  json={"row": [{"code": "BOOK", "description": "Book"}, {"code": "SCORE", "description": "Score"}]})
    responses.get(f"{BASE}/conf/code-tables/ItemPolicy", json={"row": [{"code": "NOLOAN", "description": "No loan"}]})

    def barcode(request):
        code = request.params.get("item_barcode")
        return (302, {"Location": f"{BASE}/bibs/1/holdings/2/items/3"}, "") if code in used_barcodes else \
            (400, {}, "<web_service_result><errorList><error><errorCode>401689</errorCode><errorMessage>No items "
                      "found for barcode</errorMessage></error></errorList></web_service_result>")
    responses.add_callback(responses.GET, f"{BASE}/items", callback=barcode)


# ---------------------------------------------------------------- choosing and normalizing


UAL = __import__("alma_tools.oclc_rules", fromlist=["AREA"]).AREA.starting["UAL"]


def test_scores_come_from_the_rules():
    assert oclc.brief_score(brief(1), UAL) == 150                           # blank level 100 + DLC 50
    assert oclc.brief_score(brief(1, "M", "XYZ"), UAL) == 90
    assert oclc.brief_score(brief(1, "8", "BL"), UAL) == 130
    assert oclc.brief_score(brief(1, "3", "AEU"), UAL) == 0
    assert oclc.brief_score(brief(1, "3", "AEU"), UAL, ("aeu",)) == 50      # an extra agency for one run
    rec = oclc.parse_record(marcxml(1, extra='<datafield tag="042" ind1=" " ind2=" "><subfield code="a">lccopycat'
                                               '</subfield></datafield><datafield tag="050" ind1="0" ind2="0">'
                                               '<subfield code="a">QA76</subfield></datafield>'))
    assert oclc.field_points(rec, UAL) == (70, ["042 +50", "050, 055 +20"])
    both = oclc.parse_record(marcxml(1, extra="<datafield tag=\"050\" ind1=\"0\" ind2=\"0\"><subfield code=\"a\">QA76</subfield>"
                                              "</datafield><datafield tag=\"055\" ind1=\" \" ind2=\"4\"><subfield code=\"a\">QA76</subfield>"
                                              "</datafield>"))
    assert oclc.field_points(both, UAL) == (20, ["050, 055 +20"])          # counted once


class FakeWorldCat:
    def __init__(self, briefs, records):
        self.briefs, self.records, self.fetched = briefs, records, []

    def search(self, q):
        return self.briefs

    def marcxml(self, n):
        self.fetched.append(n)
        return self.records.get(n, "")


def test_choose_scores_fields_and_breaks_ties_by_most_fields():
    big = '<datafield tag="500" ind1=" " ind2=" "><subfield code="a">More</subfield></datafield>'
    pcc = '<datafield tag="042" ind1=" " ind2=" "><subfield code="a">pcc</subfield></datafield>'
    wc = FakeWorldCat([brief(30, "3", "X"), brief(20), brief(10), brief(40), brief(5, lang="fre")],
                      {"30": marcxml(30, extra=pcc), "20": marcxml(20), "10": marcxml(10, number="000"),
                       "40": marcxml(40, extra=big)})
    choice = oclc.choose(wc, "isbn", ISBN, UAL)
    assert choice.chosen["oclc_number"] == "40"                    # 150 like 20, but more fields
    assert {c["oclc_number"]: c["note"] for c in choice.candidates} == {
        "40": "chosen", "20": "matches", "30": "matches", "10": f"{ISBN} isn't in its 020 $a"}
    assert "5" not in wc.fetched                                   # catalogued in French
    oldest = oclc.choose(wc, "isbn", ISBN, dict(UAL, tie_break="oldest"))
    assert oldest.chosen["oclc_number"] == "20"
    capped = oclc.choose(wc, "isbn", ISBN, dict(UAL, max_candidates=1))     # only 10 (best brief score, oldest)
    assert capped.chosen is None and [c["note"] for c in capped.candidates].count("not checked") == 3


def test_isbn_matching_ignores_qualifiers_and_can_match_the_other_form():
    for text in ("9780131103627", "9780131103627 (pbk.)", "9780131103627 pbk.", "9780131103627 : pbk.",
                 "978-0-13-110362-7(pbk.)"):
        rec = oclc.parse_record(marcxml(1, number=text))
        assert oclc.has_number(rec, "020", ISBN), text
    q = oclc.parse_record(marcxml(1, number="0131103628"))
    assert not oclc.has_number(q, "020", ISBN) and oclc.has_number(q, "020", ISBN, isbn_10_13=True)
    assert oclc.isbn_forms("0131103628") == {"0131103628", ISBN}
    linking = oclc.parse_record(f'<record><datafield tag="022" ind1=" " ind2=" "><subfield code="l">1550-7416'
                                f'</subfield></datafield></record>')
    assert not oclc.has_number(linking, "022", "1550-7416")


def test_ual_cleanup_and_call_number():
    extra = ('<datafield tag="050" ind1=" " ind2="4"><subfield code="a">QA76.73</subfield><subfield code="b">L88 2020'
             '</subfield></datafield><datafield tag="090" ind1=" " ind2=" "><subfield code="a">theirs</subfield></datafield>'
             '<datafield tag="500" ind1=" " ind2=" "><subfield code="a">Their copy</subfield><subfield code="5">XYZ'
             '</subfield></datafield><datafield tag="650" ind1=" " ind2="2"><subfield code="a">MeSH</subfield></datafield>'
             '<datafield tag="655" ind1=" " ind2="7"><subfield code="a">Fiction</subfield><subfield code="2">gsafd'
             '</subfield></datafield><datafield tag="938" ind1=" " ind2=" "><subfield code="a">x</subfield></datafield>')
    values = UAL
    report = {}
    rec = ET.fromstring(oclc.normalize(marcxml(1, extra=extra), rules=values, report=report))
    tags = [f.get("tag") for f in rec.findall("datafield")]
    assert "856" not in tags and "938" not in tags and "500" not in tags and "655" not in tags
    assert [f.findtext("subfield") for f in rec.findall("datafield[@tag='650']")] == ["Subject"]   # 650 _0 kept
    assert report["callnumber"] == "090 __ $a QA 76.73 L88 2020"
    assert len(rec.findall("datafield[@tag='090']")) == 1 and "950" not in tags
    assert len(report["removed"]) == 6
    kept = ET.fromstring(oclc.normalize(marcxml(1, extra=extra), rules=values, cleanup=False))
    assert kept.find("datafield[@tag='856']") is not None and kept.find("datafield[@tag='090']/subfield").text == "QA 76.73 L88 2020"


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
def test_oclc_book_check_then_create_with_holding_and_item(capsys):
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer())
    f050 = '<datafield tag="050" ind1="0" ind2="0"><subfield code="a">QA76</subfield><subfield code="b">.K47</subfield></datafield>'
    mock_worldcat([brief(20)], {"20": marcxml(20, extra=f050)})
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", "number=978-0-13-110362-7",
                   "--set", "library=Rutherford HSS", "--set", "location=stacks", "--set", "barcode=3162101",
                   "--set", "material_type=score")
    assert run(name) == EXIT_OK
    res = result(name)
    pairs = dict(map(tuple, res["sections"][0]["pairs"]))
    assert "ready to add" in res["summary"] and pairs["In Alma Sandbox"] == "Not in Alma"
    assert pairs["Rules"] == "UAL (rules version 0)" and pairs["Call number"] == "090 __ $a QA 76 K47"
    assert pairs["Holding and item"].startswith("HSS / stacks, barcode 3162101, SCORE")
    assert "856" in next(s for s in res["sections"] if s["title"] == "Fields removed by the rules")["items"][0]
    assert alma.bodies == []

    assert run(name, step="create") == EXIT_OK
    (bib_path, bib), (hold_path, hold), (item_path, item) = alma.bodies
    assert bib_path == "bibs" and "<suppress_from_publishing>false" in bib and "Title 20" in bib
    assert hold_path == "bibs/99777000001/holdings" and item_path == "bibs/99777000001/holdings/22777/items"
    f852 = ET.fromstring(hold).find(".//datafield[@tag='852']")
    assert [(s.get("code"), s.text) for s in f852] == [("b", "HSS"), ("c", "stacks"), ("h", "QA 76 K47")]   # no $i
    data = ET.fromstring(item).find("item_data")
    assert data.findtext("barcode") == "3162101" and data.findtext("physical_material_type") == "SCORE"
    assert data.findtext("statistics_note_1") == "NLMO2A" and data.findtext("arrival_date").endswith("Z")
    assert data.find("policy") is None
    audit = (run_path(name).parent / "audit.log").read_text()
    assert audit.count('"alma_write"') == 3


@responses.activate
def test_holding_is_removed_again_if_the_item_fails(capsys):
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20)})
    alma = Posts()
    alma.item_status = 400
    responses.delete(f"{BASE}/bibs/99777000001/holdings/22777", status=204)
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101")
    assert run(name) == EXIT_OK
    assert run(name, step="create") == EXIT_FAILED
    assert "holding was removed again" in result(name, "create")["summary"]
    assert any(c.request.method == "DELETE" for c in responses.calls)


@responses.activate
def test_item_details_are_checked_before_anything_is_offered(capsys):
    mock_conf()
    mock_alma_codes(used_barcodes={"3162101"})
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20)})
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=CAM",
                   "--set", "barcode=3162101")
    assert run(name) == EXIT_FAILED
    assert "give the location too" in " ".join(next(s for s in result(name)["sections"]
                                                    if s["title"] == "Holding and item problems")["items"])
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=CAM",
                   "--set", "location=x", "--set", "barcode=3162101", "--set", "item_policy=lost")
    assert run(name) == EXIT_FAILED
    problems = next(s for s in result(name)["sections"] if s["title"] == "Holding and item problems")["items"]
    assert problems == ["Alma has no library “CAM”.", "Alma has no item policy “lost”.",
                        "Barcode 3162101 is already used by an item in Alma."]
    assert result(name)["actions"] == []


@responses.activate
def test_bib_only_when_no_item_is_given(capsys):
    mock_conf()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20)})
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}")
    assert run(name) == EXIT_OK
    assert ["Holding and item", "none (bib only)"] in result(name)["sections"][0]["pairs"]
    assert run(name, step="create") == EXIT_OK
    assert [p for p, _ in alma.bodies] == ["bibs"]


@responses.activate
def test_print_batch(capsys, tmp_path):
    mock_conf()
    mock_alma_codes(used_barcodes={"999"})
    responses.add_callback(responses.GET, SRU, callback=lambda r: (200, {}, sru_answer(["991555"] if "9780000000002" in r.url else [])))
    mock_worldcat([brief(20)], {"20": marcxml(20, extra='<datafield tag="020" ind1=" " ind2=" "><subfield code="a">'
                                                         '9780000000001</subfield></datafield>')})
    alma = Posts()
    wb = openpyxl.Workbook()
    for row in (["ISBN", "Barcode", "Library", "Location", "Material type"],
                ["9780000000001", "111", "HSS", "stacks", ""], ["9780000000002", "112", "BSJ", "ref", ""],
                ["9780000000001", "111", "BSJ", "ref", "Score"], ["9780000000001", "999", "HSS", "stacks", ""],
                ["9780000000001", "", "HSS", "stacks", ""], ["12", "113", "HSS", "stacks", ""]):
        wb.active.append(row)
    path = tmp_path / "books.xlsx"
    wb.save(path)
    name = new_run(capsys, "oclc_print_batch", "--user", "alice", "--file", f"spreadsheet={path}",
                   "--set", "item_policy=No loan")
    assert run(name) == EXIT_OK
    rows = next(s for s in result(name)["sections"] if s["title"] == "Books")["rows"]
    assert [r[2] for r in rows] == ["Will create", "Already in Alma", "Problem", "Problem", "Problem", "Problem"]
    assert "used by another row" in rows[2][3] and "already used by an item" in rows[3][3]
    assert "give the barcode too" in rows[4][3] and "isn't an ISBN" in rows[5][3]
    assert "NOLOAN" in rows[0][6]
    assert run(name, step="create") == EXIT_OK
    assert [p for p, _ in alma.bodies] == ["bibs", "bibs/99777000001/holdings", "bibs/99777000001/holdings/22777/items"]
    assert ET.fromstring(alma.bodies[2][1]).findtext("item_data/policy") == "NOLOAN"
    assert (run_path(name) / "outputs" / "results.xlsx").exists()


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


# ---------------------------------------------------------------- Fairfax's additions (2026-12-22)


def use_oclc_rules(**changes):
    from alma_tools import rules
    rules.save_profile(load_settings(), "alice", "oclc", "UAL", dict(UAL, **changes))


def holdings_answer(*holdings):
    body = "".join(f"<holding><holding_id>{h}</holding_id><library>{lib}</library><location>{loc}</location></holding>"
                   for h, lib, loc in holdings)
    return f'<holdings total_record_count="{len(holdings)}">{body}</holdings>'


def existing_bib(mms_id):
    return (f"<bib><mms_id>{mms_id}</mms_id><record><leader>00000cam a2200000 i 4500</leader>"
            f'<controlfield tag="001">{mms_id}</controlfield><datafield tag="090" ind1=" " ind2=" ">'
            f'<subfield code="a">QA76</subfield><subfield code="b">.E9</subfield></datafield></record></bib>')


def test_ual_removals_from_incoming_records():
    extra = "".join(f'<datafield tag="{t}" ind1=" " ind2="{i}"><subfield code="a">{a}</subfield>{s}</datafield>'
                    for t, i, a, s in (("650", "3", "Sidelined", ""), ("650", "1", "Kids", ""),
                                       ("691", " ", "Ours", '<subfield code="5">CaAEU</subfield>'),
                                       ("656", "2", "MeSH occupation", ""),
                                       ("655", "7", "Bindings", '<subfield code="2">rbbin</subfield>'),
                                       ("655", "7", "Comics", '<subfield code="2">lcgft</subfield>')))
    report = {}
    out = oclc.normalize(marcxml(1, extra=extra), rules=UAL, report=report)
    for gone in ("Sidelined", "Kids", "Ours", "MeSH occupation", "Bindings"):
        assert gone not in out, gone
    assert "Comics" in out


@responses.activate
def test_590_note_and_shelving_scheme_0(capsys):
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20, extra='<datafield tag="590" ind1=" " ind2=" "><subfield code="a">'
                                                         'Their copy.</subfield><subfield code="5">XYZ</subfield></datafield>')})
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101",
                   "--set", "note_590=University of Alberta copy in the  Smith collection.",
                   "--set", "receiving_date=2026-11-30")
    assert run(name) == EXIT_OK
    shown = next(s for s in result(name)["sections"] if s["title"] == "The record that would be created")["text"]
    assert "590 __ $a University of Alberta copy in the Smith collection. $5 CaAEU" in shown
    assert "Their copy" not in shown                                     # WorldCat's 590 $5 removed first
    assert run(name, step="create") == EXIT_OK
    (_, bib), (_, hold), (_, item) = alma.bodies
    assert ET.fromstring(hold).find(".//datafield[@tag='852']").get("ind1") == "0"
    assert ET.fromstring(item).findtext("item_data/arrival_date") == "2026-11-30Z"


@responses.activate
def test_a_receiving_date_must_be_a_date(capsys):
    mock_conf()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}",
                   "--set", "receiving_date=30/11/2026")
    assert run(name) == EXIT_FAILED
    assert "isn't a date like 2026-12-31" in result(name)["summary"]


@responses.activate
def test_already_in_alma_is_skipped_by_default(capsys):
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer(["991555"]))
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101")
    assert run(name) == EXIT_FAILED
    res = result(name)
    assert "skipped, as the rules say" in res["summary"] and res["actions"] == []
    assert alma.bodies == [] and not any("worldcat" in c.request.url for c in responses.calls)


@responses.activate
def test_already_in_alma_can_get_the_item_on_its_holding(capsys):
    use_oclc_rules(existing="add")
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer(["991555"]))
    responses.get(f"{BASE}/bibs/991555/holdings", body=holdings_answer(("22111", "BSJ", "ref"), ("22555", "HSS", "stacks")))
    responses.get(f"{BASE}/bibs/991555", body=existing_bib("991555"))
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101")
    assert run(name) == EXIT_OK
    assert "on its holding 22555 in HSS / stacks" in result(name)["summary"]
    assert run(name, step="create") == EXIT_OK
    assert [p for p, _ in alma.bodies] == ["bibs/991555/holdings/22555/items"]     # no new bib, no new holding
    assert "(existing)" in result(name, "create")["summary"]


@responses.activate
def test_already_in_alma_without_a_holding_there_gets_a_new_one(capsys):
    use_oclc_rules(existing="add")
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer(["991555"]))
    responses.get(f"{BASE}/bibs/991555/holdings", body=holdings_answer(("22111", "BSJ", "ref")))
    responses.get(f"{BASE}/bibs/991555", body=existing_bib("991555"))
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101")
    assert run(name) == EXIT_OK and "a new holding" in result(name)["summary"]
    assert run(name, step="create") == EXIT_OK
    (hold_path, hold), (item_path, _) = alma.bodies
    assert hold_path == "bibs/991555/holdings" and item_path == "bibs/991555/holdings/22777/items"
    f852 = ET.fromstring(hold).find(".//datafield[@tag='852']")
    assert [(s.get("code"), s.text) for s in f852] == [("b", "HSS"), ("c", "stacks"), ("h", "QA76 .E9")]


@responses.activate
def test_already_in_alma_twice_is_still_skipped(capsys):
    use_oclc_rules(existing="add")
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer(["991555", "991556"]))
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101")
    assert run(name) == EXIT_FAILED
    assert "more than once" in result(name)["summary"] and result(name)["actions"] == []


@responses.activate
def test_print_batch_adds_to_existing_records_and_takes_590_and_date_columns(capsys, tmp_path):
    use_oclc_rules(existing="add")
    mock_conf()
    mock_alma_codes()
    responses.add_callback(responses.GET, SRU, callback=lambda r: (200, {}, sru_answer(["991555"] if "9780000000002" in r.url else [])))
    responses.get(f"{BASE}/bibs/991555/holdings", body=holdings_answer(("22555", "BSJ", "ref")))
    responses.get(f"{BASE}/bibs/991555", body=existing_bib("991555"))
    mock_worldcat([brief(20)], {"20": marcxml(20, extra='<datafield tag="020" ind1=" " ind2=" "><subfield code="a">'
                                                         '9780000000001</subfield></datafield>')})
    alma = Posts()
    wb = openpyxl.Workbook()
    for row in (["ISBN", "Barcode", "Library", "Location", "Receiving date", "590"],
                ["9780000000001", "111", "HSS", "stacks", "2026-12-01", "University of Alberta copy in the Smith collection."],
                ["9780000000002", "112", "BSJ", "ref", "", ""],
                ["9780000000001", "113", "HSS", "stacks", "yesterday", ""]):
        wb.active.append(row)
    path = tmp_path / "books.xlsx"
    wb.save(path)
    name = new_run(capsys, "oclc_print_batch", "--user", "alice", "--file", f"spreadsheet={path}",
                   "--set", "receiving_date=2026-12-02")
    assert run(name) == EXIT_OK
    rows = next(s for s in result(name)["sections"] if s["title"] == "Books")["rows"]
    assert [r[2] for r in rows] == ["Will create", "Will add item", "Problem"]
    assert "holding 22555" in rows[1][3] and "isn't a date" in rows[2][3]
    record = (run_path(name) / "work" / "records" / "2.xml").read_text()
    assert "Smith collection" in record and "CaAEU" in record
    assert run(name, step="create") == EXIT_OK
    paths = [p for p, _ in alma.bodies]
    assert paths == ["bibs", "bibs/99777000001/holdings", "bibs/99777000001/holdings/22777/items",
                     "bibs/991555/holdings/22555/items"]
    assert ET.fromstring(alma.bodies[2][1]).findtext("item_data/arrival_date") == "2026-12-01Z"
    assert ET.fromstring(alma.bodies[3][1]).findtext("item_data/arrival_date") == "2026-12-02Z"   # the form's date



# ---------------------------------------------------------------- call numbers (cataloguer, 2026-12-18)


def call_field(tag, a, b=None, ind1=" ", ind2="4", extra=""):
    subs = f'<subfield code="a">{a}</subfield>' + (f'<subfield code="b">{b}</subfield>' if b is not None else "")
    return f'<datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">{subs}{extra}</datafield>'


@pytest.mark.parametrize("tag, a, b, expected", [
    ("050", "D173", ".E585 2019", "D 173 E585 2019"),
    ("050", "PS3562.O6195", "H67 2019", "PS 3562 O6195 H67 2019"),
    ("055", "PS8511.I575", ".S76 1988", "PS 8511 I575 S76 1988"),        # her example says I573: a typo
    ("050", "PZ7.1.M24", "Un 2015", "PZ 7.1 M24 Un 2015"),
    ("050", "M1003", ".A75 op.78 1963", "M 1003 A75 op.78 1963"),
    ("050", "M242", ".A13 no.3 1963", "M 242 A13 no.3 1963"),
    ("050", "PL720.7", ".N55 2004", "PL 720.7 N55 2004"),
    ("050", " F1408.2", ".F45 1965", "F 1408.2 F45 1965"),
    ("050", "HD9717.5.R6", "B33 1967", "HD 9717.5 R6 B33 1967"),
    ("055", "KF385.ZA2", "B69 2019", "KF 385 ZA2 B69 2019"),
])
def test_ual_call_numbers_match_the_cataloguers_examples(tag, a, b, expected):
    rec = ET.fromstring(f"<record>{call_field(tag, a, b, extra='<subfield code=\"2\">kfmod</subfield>')}</record>")
    f090, note, checks = oclc.call_number(rec, UAL)
    assert [(s.get("code"), s.text) for s in f090] == [("a", expected)] and checks == []
    assert (f090.get("ind1"), f090.get("ind2")) == (" ", " ")


def test_050_in_canadian_ranges_gives_way_to_the_055():
    f055 = call_field("055", "PS8511.I575", ".S76 1988", ind2="3")
    for a, source in (("PR9199.3.A5", "055"), ("PR9180", "055"), ("PR9199.4", "055"), ("F1001", "055"),
                      ("F1145.2", "055"), ("PQ3919.3", "055"), ("PR9200", "050"), ("F1146", "050"), ("PS8511", "050")):
        rec = ET.fromstring(f"<record>{call_field('050', a, 'B1 2000')}{f055}</record>")
        f090, note, _ = oclc.call_number(rec, UAL)
        assert note.startswith(f"from {source}"), (a, note)
    rec = ET.fromstring(f"<record>{call_field('050', 'PR9199.3', 'A5 2000')}</record>")     # no 055: the 050 it is
    assert oclc.call_number(rec, UAL)[0].findtext("subfield") == "PR 9199.3 A5 2000"


def test_ranges_are_checked_on_the_rules_page():
    from alma_tools import rules
    with pytest.raises(rules.RulesInvalid) as e:
        rules.clean(rules.areas()["oclc"], dict(UAL, callnumber_next_ranges=["PR9180-9199.4", "F1145-1001"]))
    assert "F1145-1001" in e.value.errors["callnumber_next_ranges"]


def test_missing_call_number_or_b_is_flagged():
    _, note, checks = oclc.call_number(ET.fromstring("<record/>"), UAL)
    assert checks == ["No 050 or 055: no call number; add one in Alma."]
    f090, _, checks = oclc.call_number(ET.fromstring(f"<record>{call_field('050', 'QA76.73')}</record>"), UAL)
    assert f090.findtext("subfield") == "QA 76.73" and checks == ["The 050 has no $b: check the call number."]


@responses.activate
def test_book_without_050_is_created_and_flagged(capsys):
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20)})
    alma = Posts()
    name = new_run(capsys, "oclc_book", "--user", "alice", "--set", f"number={ISBN}", "--set", "library=HSS",
                   "--set", "location=stacks", "--set", "barcode=3162101")
    assert run(name) == EXIT_OK
    assert next(s for s in result(name)["sections"] if s["title"] == "Check in Alma afterwards")["items"] == [
        "No 050 or 055: no call number; add one in Alma."]
    assert result(name)["actions"]
    assert run(name, step="create") == EXIT_OK
    assert [p for p, _ in alma.bodies] == ["bibs", "bibs/99777000001/holdings", "bibs/99777000001/holdings/22777/items"]
    assert ET.fromstring(alma.bodies[1][1]).find(".//subfield[@code='h']") is None
    assert "Check in Alma" in [s["title"] for s in result(name, "create")["sections"]]


@responses.activate
def test_print_batch_flags_call_numbers_in_both_sheets(capsys, tmp_path):
    mock_conf()
    mock_alma_codes()
    responses.get(SRU, body=sru_answer())
    mock_worldcat([brief(20)], {"20": marcxml(20, extra='<datafield tag="020" ind1=" " ind2=" "><subfield code="a">'
                                                         '9780000000001</subfield></datafield>' + call_field("050", "QA76"))})
    Posts()
    wb = openpyxl.Workbook()
    for row in (["ISBN", "Barcode", "Library", "Location"], ["9780000000001", "111", "HSS", "stacks"]):
        wb.active.append(row)
    path = tmp_path / "books.xlsx"
    wb.save(path)
    name = new_run(capsys, "oclc_print_batch", "--user", "alice", "--file", f"spreadsheet={path}")
    assert run(name) == EXIT_OK
    plan = next(s for s in result(name)["sections"] if s["title"] == "Books")
    assert plan["columns"][-1] == "Check" and plan["rows"][0][-1] == "The 050 has no $b: check the call number."
    assert run(name, step="create") == EXIT_OK
    sheet = openpyxl.load_workbook(run_path(name) / "outputs" / "results.xlsx").active
    rows = list(sheet.values)
    assert rows[0][-1] == "Check" and rows[1][-1] == "The 050 has no $b: check the call number."
