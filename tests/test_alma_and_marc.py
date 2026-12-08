import pytest
import responses

from alma_tools import marc
from alma_tools.alma import AlmaClient, AlmaError, check_mms_id

BASE = "https://api-na.hosted.exlibrisgroup.com/almaws/v1"

BIB = """<?xml version="1.0" encoding="UTF-8"?>
<bib><mms_id>991234567</mms_id><last_modified_date>2026-01-02Z</last_modified_date>
<record><leader>00000nam a2200000 i 4500</leader><controlfield tag="001">991234567</controlfield>
<datafield tag="245" ind1="1" ind2="0"><subfield code="a">A title /</subfield><subfield code="c">Someone.</subfield></datafield>
</record></bib>"""

ERROR_XML = """<web_service_result xmlns="http://com/exlibris/urm/general/xmlbeans"><errorsExist>true</errorsExist>
<errorList><error><errorCode>402203</errorCode><errorMessage>Input parameters mmsId 1 is not valid.</errorMessage>
</error></errorList></web_service_result>"""


def client():
    return AlmaClient(BASE, "k", sleep=lambda s: None)


def test_check_mms_id():
    assert check_mms_id(" 991234567 ") == "991234567"
    for bad in ("", "abc", "99/../users", "1234"):
        with pytest.raises(ValueError):
            check_mms_id(bad)


@responses.activate
def test_get_bib_sends_key_and_returns_xml():
    responses.get(f"{BASE}/bibs/991234567", body=BIB)
    assert "<mms_id>991234567</mms_id>" in client().get_bib("991234567")
    assert responses.calls[0].request.headers["Authorization"] == "apikey k"


@responses.activate
def test_alma_error_message_is_readable():
    responses.get(f"{BASE}/bibs/991234567", body=ERROR_XML, status=400)
    with pytest.raises(AlmaError) as e:
        client().get_bib("991234567")
    assert "402203" in str(e.value) and "not valid" in str(e.value) and "may not exist" in str(e.value)


@responses.activate
def test_retries_server_errors_then_succeeds():
    responses.get(f"{BASE}/bibs/991234567", status=503)
    responses.get(f"{BASE}/bibs/991234567", body=BIB)
    assert "991234567" in client().get_bib("991234567")
    assert len(responses.calls) == 2


@responses.activate
def test_unauthorized_hint():
    responses.get(f"{BASE}/bibs/991234567", status=401, body="no")
    with pytest.raises(AlmaError, match="API key"):
        client().get_bib("991234567")


def test_record_round_trip_drops_namespace_and_ids():
    record = marc.record_from_bib(BIB)
    assert record.startswith(f'<record xmlns="{marc.MARC_NS}"')
    assert marc.first_subfield(record, "245", "a") == "A title /"
    changed = record.replace("A title /", "A new title /").replace('<datafield tag="245"', '<datafield id="x1" tag="245"')
    bib = marc.bib_with_record(BIB, changed)
    assert "A new title /" in bib and "<mms_id>991234567</mms_id>" in bib
    assert marc.MARC_NS not in bib and 'id="x1"' not in bib


def test_field_lines():
    lines = marc.field_lines(marc.record_from_bib(BIB))
    assert lines[0].startswith("LDR") and "245 10 $a A title / $c Someone." in lines
