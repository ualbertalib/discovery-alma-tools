"""Record Download, Unique Title Search, and the shared MARC-editing and SRU helpers."""

import pytest
import responses

from alma_tools import marcedit, sru
from alma_tools.__main__ import EXIT_FAILED, EXIT_OK, main
from alma_tools.alma import AlmaError
from alma_tools.tools.unique_title_search import matches, normalize_rda_title, title_for_search

from helpers import BASE, MMS, bib_for, mock_conf, new_run, result, run, run_path

SRU = "https://x-sandbox.alma.example/view/sru/01X_INST"


def record(*fields, mms="111"):
    body = "".join(fields)
    return f'<record><leader>00000nas a2200000 a 4500</leader><controlfield tag="001">{mms}</controlfield>{body}</record>'


def df(tag, subs, ind1=" ", ind2=" "):
    inner = "".join(f'<subfield code="{c}">{v}</subfield>' for c, v in subs)
    return f'<datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">{inner}</datafield>'


def sru_page(records, total=None):
    recs = "".join(f"<record><recordData>{r.replace('<record>', '<record xmlns=\"http://www.loc.gov/MARC21/slim\">', 1)}"
                   f"</recordData></record>" for r in records)
    return (f'<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
            f"<numberOfRecords>{len(records) if total is None else total}</numberOfRecords>"
            f"<records>{recs}</records></searchRetrieveResponse>")


# ---------------------------------------------------------------- marcedit


def test_marcedit_edits_in_place_and_keeps_tag_order():
    bib, rec = marcedit.parse_bib(bib_for(record('<controlfield tag="008">' + "x" * 40 + "</controlfield>",
                                                 df("245", [("a", "T")]), df("500", [("a", "n")]))))
    assert marcedit.set_control_bytes(rec, "008", 6, "d")
    assert marcedit.get_control(rec, "008")[5:8] == "xdx"
    marcedit.add_field(rec, "362", "1", " ", [("a", "Began with v. 1.")])
    marcedit.add_field(rec, "999", subs=[("a", "end")])
    assert [f.get("tag") for f in marcedit.fields(rec, "245", "362", "500", "999")] == ["245", "362", "500", "999"]
    f = marcedit.first_field(rec, "245")
    marcedit.set_sub(f, "b", "sub")
    assert marcedit.field_text(f) == "$a T $b sub"
    assert "<mms_id>" in marcedit.to_xml(bib)
    assert not marcedit.set_control_bytes(rec, "006", 0, "a")


# ---------------------------------------------------------------- normalization (same rules as NLM's script)


@pytest.mark.parametrize("title, expected", [
    ("The Journal of things : an annual review /", "the journal of things"),
    ("Æsthetic œuvre", "aesthetic oeuvre"),
    ("Café <<extra>> & co.", "cafe co"),
    ("Title = Titre", "title"),
    ("", ""),
])
def test_normalize_rda_title(title, expected):
    assert normalize_rda_title(title) == expected


def test_title_skips_nonfiling_characters_and_matches_245_or_130():
    rec = record(df("245", [("a", "The Lancet."), ("b", "x")], ind2="4"))
    assert title_for_search(rec) == ("Lancet.", "lancet")
    hits = [record(df("245", [("a", "Lancet")]), mms="1"),
            record(df("130", [("a", "Lancet (London)")]), df("245", [("a", "Other")]), mms="2"),
            record(df("130", [("a", "Lancet.")]), df("245", [("a", "The Lancet")], ind2="4"), mms="3"),
            record(df("245", [("a", "Lancet")]), mms="999")]
    found = matches(hits, "lancet", exclude_mms="999")
    assert [m["mms_id"] for m in found] == ["3", "1"]          # 130 first; the record itself left out


# ---------------------------------------------------------------- SRU


@responses.activate
def test_sru_pages_and_reports_errors():
    responses.get(SRU, body=sru_page([record(mms=str(i)) for i in range(50)], total=60))
    responses.get(SRU, body=sru_page([record(mms=str(i)) for i in range(50, 60)], total=60))
    result = sru.search(SRU, "alma.title", 'a "quoted" title', limit=100)
    assert result.total == 60 and len(result.records) == 60
    assert "startRecord=51" in responses.calls[1].request.url
    assert "%22a++quoted++title%22" in responses.calls[0].request.url

    responses.get(SRU + "/bad", body='<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/"><diagnostics>'
                  '<diagnostic xmlns="http://www.loc.gov/zing/srw/diagnostic/"><message>Bad index</message>'
                  "</diagnostic></diagnostics></searchRetrieveResponse>")
    with pytest.raises(AlmaError, match="Bad index"):
        sru.search(SRU + "/bad", "alma.nope", "x")


# ---------------------------------------------------------------- the tools


@responses.activate
def test_record_download(capsys):
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record(df("245", [("a", "Downloaded")]), mms=MMS)))
    name = new_run(capsys, "record_download", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    path = run_path(name)
    assert result(name)["files"] == [f"{MMS}_bib.xml", f"{MMS}_marcxml.xml"]
    assert "Downloaded" in (path / "outputs" / f"{MMS}_marcxml.xml").read_text()
    assert "<mms_id>" in (path / "outputs" / f"{MMS}_bib.xml").read_text()


@responses.activate
def test_unique_title_search_uses_the_institutions_own_sru(capsys):
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record(df("245", [("a", "Journal of tests :"), ("b", "x")]), mms=MMS)))
    responses.get(SRU, body=sru_page([record(df("245", [("a", "Journal of tests.")]), mms="555"),
                                      record(df("245", [("a", "Journal of tests")]), mms=MMS),
                                      record(df("245", [("a", "Journal of other tests")]), mms="556")]))
    name = new_run(capsys, "unique_title_search", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    res = result(name)
    assert res["summary"] == "1 other record(s) have the same title."
    assert res["sections"][-1]["rows"][0][0] == "555"
    assert 'alma.title%3D%22Journal+of+tests+%3A%22' in responses.calls[-1].request.url.replace("%20", "+")


@responses.activate
def test_sru_address_can_be_set_in_env(capsys, monkeypatch):
    monkeypatch.setenv("ALMA_SRU_URL_SANDBOX", "https://elsewhere.example/sru")
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record(df("245", [("a", "Unique")]), mms=MMS)))
    responses.get("https://elsewhere.example/sru", body=sru_page([]))
    name = new_run(capsys, "unique_title_search", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    assert "unique" in result(name)["summary"]


@responses.activate
def test_unique_title_search_without_245(capsys):
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record(mms=MMS)))
    name = new_run(capsys, "unique_title_search", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_FAILED


@responses.activate
def test_sru_not_turned_on_explains_itself():
    responses.get(SRU, status=400, body="<html>Bad request.</html>", content_type="text/html")
    with pytest.raises(AlmaError, match="SRU integration profile"):
        sru.search(SRU, "alma.title", "x")
