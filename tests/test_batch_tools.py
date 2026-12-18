"""The spreadsheet tools (Ceased Title, Title Change, ISSN Update, Frequency Change) and batch.py."""

import json
import re
from xml.etree import ElementTree as ET

import openpyxl
import pytest
import responses

from alma_tools import marcedit as me
from alma_tools import serials
from alma_tools.__main__ import EXIT_FAILED, EXIT_OK
from alma_tools.batch import Column, read_rows
from alma_tools.registry import ToolError
from alma_tools.tools.frequency_change import change_frequency, closed_range
from alma_tools.tools.issn_update import rebuild_022

from helpers import BASE, mock_conf, new_run, result, run, run_path



F008 = "850101c19859999xxumr p       0   a0eng  "      # 40 characters; 008/18-19 = "mr"
assert len(F008) == 40


def df(tag, subs, ind1=" ", ind2=" "):
    inner = "".join(f'<subfield code="{c}">{v}</subfield>' for c, v in subs)
    return f'<datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">{inner}</datafield>'


def bib(mms, *fields, f008=F008, f006=None):
    c006 = f'<controlfield tag="006">{f006}</controlfield>' if f006 else ""
    return (f"<bib><mms_id>{mms}</mms_id><record><leader>00000cas a2200000 a 4500</leader>"
            f'<controlfield tag="001">{mms}</controlfield>{c006}<controlfield tag="008">{f008}</controlfield>'
            + "".join(fields) + "</record></bib>")


def rec(xml):
    return me.parse_bib(xml)[1]


class FakeAlma:
    """Bibs in memory behind the mocked API: GET and PUT bibs/{id}, GET bibs?other_system_id=."""

    def __init__(self, records):
        self.store = dict(records)
        self.puts = []
        self.ignore = set()          # MMS IDs whose saves Alma answers "OK" to but doesn't keep (e.g. CZ-linked)
        mock_conf()
        responses.add_callback(responses.GET, re.compile(rf"{BASE}/bibs/\d+"), callback=self.get)
        responses.add_callback(responses.PUT, re.compile(rf"{BASE}/bibs/\d+"), callback=self.put)
        responses.add_callback(responses.GET, re.compile(rf"{BASE}/bibs\?"), callback=self.search)

    def get(self, request):
        mms = request.path_url.split("/")[-1].split("?")[0]
        if mms not in self.store:
            return 400, {}, "<web_service_result><errorList><error><errorCode>402203</errorCode><errorMessage>Input parameters mmsId 1 is not valid.</errorMessage></error></errorList></web_service_result>"
        return 200, {"Content-Type": "application/xml"}, self.store[mms]

    def put(self, request):
        mms = request.path_url.split("/")[-1].split("?")[0]
        if mms not in self.ignore:
            self.store[mms] = request.body.decode() if isinstance(request.body, bytes) else request.body
        self.puts.append(mms)
        return 200, {"Content-Type": "application/xml"}, self.store[mms]

    def search(self, request):
        ui = re.search(r"other_system_id=([^&]+)", request.url).group(1)
        hits = [b for b in self.store.values() if f'<subfield code="9">{ui}</subfield>' in b]
        return 200, {"Content-Type": "application/xml"}, f'<bibs total_record_count="{len(hits)}">{"".join(hits)}</bibs>'

    def record(self, mms):
        return rec(self.store[mms])


def sheet(tmp_path, rows, name="in.xlsx"):
    path = tmp_path / name
    if name.endswith(".csv"):
        path.write_text("\n".join(",".join(r) for r in rows), encoding="utf-8-sig")
    else:
        wb = openpyxl.Workbook()
        for r in rows:
            wb.active.append(r)
        wb.save(path)
    return path


def plan(capsys, tool, path, *options, user="alice"):
    args = [tool, "--user", user, "--file", f"spreadsheet={path}"]
    for o in options:
        args += ["--set", f"{o}=1"]
    name = new_run(capsys, *args)
    assert run(name, user=user) == EXIT_OK, capsys.readouterr().out
    return name


# ---------------------------------------------------------------- reading spreadsheets


def test_read_rows_matches_headers_loosely_and_reads_csv(tmp_path):
    cols = [Column("mms_id", "MMS ID"), Column("ceased", "Ceased date", required=False)]
    path = sheet(tmp_path, [[" mms  id ", "Ceased Date"], ["99100001", "2024"], ["", ""], ["99200001", ""]], "a.csv")
    assert read_rows(path, cols) == [(2, {"mms_id": "99100001", "ceased": "2024"}), (4, {"mms_id": "99200001", "ceased": ""})]
    with pytest.raises(ToolError, match="MMS ID"):
        read_rows(sheet(tmp_path, [["Title"], ["x"]], "b.csv"), cols)


def test_long_mms_ids_stored_as_numbers_are_refused(tmp_path):
    path = sheet(tmp_path, [["MMS ID"], [9916499543406676]])
    with pytest.raises(ToolError, match="Format the column as Text"):
        read_rows(path, [Column("mms_id", "MMS ID")])


# ---------------------------------------------------------------- serials edits


def test_ceased_edits():
    r = rec(bib("1", df("260", [("3", "v.1 (2015)- :"), ("a", "Place"), ("c", "[2015]-")]),
                df("264", [("c", "2015-")], ind2="1"), df("362", [("a", "Began with v. 1 (2015).")], ind1="1")))
    serials.cease_008(r, "2024")
    serials.close_260_264(r, "2024")
    serials.add_362_ceased(r, "v. 10 (2024)")
    serials.add_362_ceased(r, "v. 10 (2024)")                 # twice: no second note
    assert me.get_control(r, "008")[6:15] == "d19852024"
    f260, f264 = me.fields(r, "260")[0], me.fields(r, "264")[0]
    assert me.sub(f260, "3") == "v.1 (2015)-2024 :" and me.sub(f260, "c") == "[2015]-2024"
    assert me.sub(f264, "c") == "2015-2024"
    assert me.sub(me.first_field(r, "362"), "a") == "Began with v. 1 (2015); ceased with v. 10 (2024)."

    bare = rec(bib("2", f008="short"))
    serials.add_362_ceased(bare, "2020")
    assert me.field_text(me.first_field(bare, "362")) == "$a Ceased with 2020."
    with pytest.raises(ValueError, match="008"):
        serials.cease_008(bare, "2020")


def test_nlm_helpers():
    r = rec(bib("1", df("035", [("9", "101223209")]), df("510", [("a", "MEDLINE"), ("9", "1")]),
                df("995", [("a", "AUTH")])))
    assert serials.is_medline_indexed(r) and serials.nlm_ui(r) == "101223209"
    serials.stamp_995(r)
    assert me.sub(me.first_field(r, "995"), "c") == "REV" and me.sub(me.first_field(r, "995"), "d") == serials.today()
    none = rec(bib("2"))
    serials.stamp_995(none)
    assert not me.fields(none, "995")
    serials.stamp_995(none, create=True)
    assert me.field_text(me.first_field(none, "995")).startswith("$a AUTH $c REV $d ")


# ---------------------------------------------------------------- Ceased Title end to end


@responses.activate
def test_ceased_title_plans_then_saves(capsys, tmp_path):
    alma = FakeAlma({"99100001": bib("99100001", df("264", [("c", "2015-")], ind2="1")),
                     "99200001": bib("99200001", df("510", [("a", "MEDLINE"), ("9", "1")])),
                     "99300001": bib("99300001")})
    path = sheet(tmp_path, [["MMS ID", "Ceased date"], ["99100001", "v. 9 (2024)"], ["99200001", "2023"],
                            ["99300001", "no year"], ["99400001", "2020"]])
    name = plan(capsys, "ceased_title", path)
    res = result(name)
    statuses = [r[2] for r in res["sections"][0]["rows"]]
    assert statuses == ["Will change", "Will change", "Skipped", "Problem"]      # MEDLINE titles aren't skipped
    assert "+264 _1 $c 2015-2024" in res["sections"][1]["text"]
    assert alma.puts == []                                   # planning saves nothing
    assert res["actions"][0]["name"] == "apply" and "2 record" in res["actions"][0]["label"]
    assert (run_path(name) / "outputs" / "plan.xlsx").exists()

    assert run(name, step="apply") == EXIT_OK
    assert alma.puts == ["99100001", "99200001"]
    assert me.get_control(alma.record("99100001"), "008")[6:15] == "d19852024"
    assert result(name, "apply")["summary"] == "Saved 2 of 2 record(s) in Alma Sandbox."
    audit = [json.loads(line) for line in (run_path(name).parent / "audit.log").read_text().splitlines()]
    assert any(a.get("event") == "alma_write" and a["mms_id"] == "99100001" for a in audit)
    assert run(name, step="apply") != EXIT_OK                 # only once


@responses.activate
def test_batch_skips_records_changed_since_the_plan(capsys, tmp_path):
    alma = FakeAlma({"99100001": bib("99100001"), "99200001": bib("99200001")})
    name = plan(capsys, "ceased_title", sheet(tmp_path, [["MMS ID", "Ceased date"], ["99100001", "2024"], ["99200001", "2024"]]))
    alma.store["99200001"] = alma.store["99200001"].replace("</record>", df("500", [("a", "edited meanwhile")]) + "</record>")
    assert run(name, step="apply") == EXIT_OK
    assert alma.puts == ["99100001"]
    rows = result(name, "apply")["sections"][0]["rows"]
    assert rows[1][:3] == ["99200001", "3", "Skipped"]


@responses.activate
def test_ceased_title_ignores_medline_and_995(capsys, tmp_path):
    FakeAlma({"99200001": bib("99200001", df("510", [("a", "MEDLINE"), ("9", "1")]), df("995", [("d", "20200101")]))})
    name = plan(capsys, "ceased_title", sheet(tmp_path, [["MMS ID", "Ceased date"], ["99200001", "2023"]]))
    text = result(name)["sections"][1]["text"]
    assert "008" in text and "995" not in text


# ---------------------------------------------------------------- Title Change


@responses.activate
def test_title_change_links_both_records(capsys, tmp_path):
    alma = FakeAlma({
        "99100001": bib("99100001", df("010", [("a", "sn 85001234")]), df("022", [("a", "1111-1111")]),
                   df("035", [("a", "(OCoLC)123")]), df("035", [("9", "8500001")]),
                   df("245", [("a", "Old journal.")], "0", "0"), df("995", [("d", "20200101")])),
        "99200001": bib("99200001", df("022", [("a", "2222-2222")]), df("035", [("9", "101000002")]),
                   df("245", [("a", "New journal /")], "0", "0")),
    })
    path = sheet(tmp_path, [["Previous title MMS ID", "New title MMS ID", "Ceased date"], ["99100001", "99200001", "v. 4 (2024)"]])
    name = plan(capsys, "title_change", path)
    assert run(name, step="apply") == EXIT_OK
    old, new = alma.record("99100001"), alma.record("99200001")
    assert me.field_text(me.first_field(old, "785")) == "$t New journal $x 2222-2222"
    assert me.field_text(me.first_field(new, "780")) == "$t Old journal $x 1111-1111 $w (DLC)sn 85001234 $w (OCoLC)123"
    assert me.first_field(old, "988") is None                            # NLM's steps aren't offered
    assert me.sub(me.first_field(old, "995"), "d") == "20200101"
    assert me.get_control(old, "008")[6] == "d"

    # Running the same spreadsheet again changes nothing.
    again = plan(capsys, "title_change", path)
    assert result(again)["summary"].startswith("0 record(s) would change")
    assert result(again)["actions"] == []


@responses.activate
def test_title_change_chain_saves_the_middle_record_once(capsys, tmp_path):
    alma = FakeAlma({m: bib(m, df("245", [("a", f"Title {m}")], "0", "0")) for m in ("99100001", "99200001", "99300001")})
    path = sheet(tmp_path, [["Previous title MMS ID", "New title MMS ID"], ["99100001", "99200001"], ["99200001", "99300001"]])
    name = plan(capsys, "title_change", path)
    assert run(name, step="apply") == EXIT_OK
    assert sorted(alma.puts) == ["99100001", "99200001", "99300001"]
    middle = alma.record("99200001")
    assert me.sub(me.first_field(middle, "780"), "t") == "Title 99100001"
    assert me.sub(me.first_field(middle, "785"), "t") == "Title 99300001"


# ---------------------------------------------------------------- ISSN Update


def test_rebuild_022_print_and_electronic():
    p = rec(bib("1", df("022", [("a", "0000-0000"), ("l", "1234-5678"), ("2", "1")])))
    rebuild_022(p, "0889-325X", "1938-808X", "", nlm_codes=False)
    assert [me.field_text(f) for f in me.fields(p, "022")] == ["$a 0889-325X $l 1234-5678 $2 1", "$a 1938-808X"]

    e = rec(bib("2", df("337", [("a", "computer")])))
    rebuild_022(e, "0889-325X", "1938-808X", "1550-7416", nlm_codes=True)
    assert [me.field_text(f) for f in me.fields(e, "022")] == [
        "$a 1938-808X $l 1550-7416 $9 EY $7 (Electronic)", "$a 0889-325X $9 PN $7 (Print)"]


@responses.activate
def test_issn_update(capsys, tmp_path):
    online = F008[:23] + "o" + F008[24:]
    alma = FakeAlma({"99100001": bib("99100001", f008=online), "99200001": bib("99200001")})
    path = sheet(tmp_path, [["MMS ID", "Title", "Print ISSN", "Electronic ISSN", "Linking ISSN"],
                            ["99100001", "Academic medicine", "", "1938-808X", ""],
                            ["99200001", "bad", "1938-80", "", ""], ["", "no id", "1111-1111", "", ""]], "ISSN.csv")
    name = plan(capsys, "issn_update", path)
    rows = result(name)["sections"][0]["rows"]
    assert [r[2] for r in rows] == ["Will change", "Skipped", "Skipped"]
    assert rows[0][3] == "electronic record"                                       # 008/23 o = online
    assert run(name, step="apply") == EXIT_OK
    r = alma.record("99100001")
    assert [me.field_text(f) for f in me.fields(r, "022")] == ["$a 1938-808X"]
    assert me.first_field(r, "023") is None and me.first_field(r, "776") is None    # no linking or print ISSN given
    assert me.first_field(r, "995") is None


# ---------------------------------------------------------------- Frequency Change


@pytest.mark.parametrize("old_b, start, expected", [("2015-", 2024, "2015-2023"), ("2023-", 2024, "2023"),
                                                     ("", 2024, "-2023"), ("1990-2000", 2024, "1990-2000")])
def test_closed_range(old_b, start, expected):
    assert closed_range(old_b, start) == expected


def test_change_frequency_demotes_310_orders_321_and_sets_008():
    r = rec(bib("1", df("245", [("a", "T")]), df("310", [("a", "Quarterly"), ("b", "2010-")]),
                df("321", [("a", "Annual"), ("b", "1985-2009")]), df("500", [("a", "n")])))
    change_frequency(r, "Monthly", 2024, "m", "r")
    tags = [f.get("tag") for f in r.findall("datafield")]
    assert tags == ["245", "310", "321", "321", "500"]                     # no 515 (UAL)
    assert [me.field_text(f) for f in me.fields(r, "310", "321")] == [
        "$a Monthly $b 2024-", "$a Annual $b 1985-2009", "$a Quarterly $b 2010-2023"]
    assert me.get_control(r, "008")[18:20] == "mr"
    # Again with the same frequency: no second 321.
    change_frequency(r, "Monthly", 2024, "m", "r")
    assert len(me.fields(r, "321")) == 2


@responses.activate
def test_frequency_change_end_to_end(capsys, tmp_path):
    alma = FakeAlma({"99100001": bib("99100001", df("310", [("a", "Monthly"), ("b", "2000-")]))})
    path = sheet(tmp_path, [["MMS ID", "New Frequency", "Effective Year", "Source URL"], ["99100001", "annual", "2024", ""],
                            ["99100001", "fortnightly-ish", "2024", ""], ["99200001", "Annual", "24", ""]])
    name = plan(capsys, "frequency_change", path)
    assert [r[2] for r in result(name)["sections"][0]["rows"]] == ["Will change", "Skipped", "Skipped"]
    assert run(name, step="apply") == EXIT_OK
    r = alma.record("99100001")
    assert me.field_text(me.first_field(r, "310")) == "$a Annual $b 2024-"
    assert me.first_field(r, "515") is None
    assert me.get_control(r, "008")[18:20] == "ar"


def test_non_spreadsheet_upload_refused(capsys, tmp_path):
    from alma_tools.__main__ import main
    bad = tmp_path / "x.txt"
    bad.write_text("hi")
    assert main(["new", "ceased_title", "--user", "alice", "--file", f"spreadsheet={bad}"]) != EXIT_OK
    assert "xlsx or .csv" in capsys.readouterr().out


def test_frequency_rows_and_closed_ranges_arent_bracketed():
    from alma_tools.tools.frequency_change import FREQUENCIES
    assert FREQUENCIES["semimonthly"] == ("Semimonthly", "s", "x")              # left as NLM had it
    assert FREQUENCIES["seven times a year"] == ("Seven times a year", "b", "x")
    assert FREQUENCIES["eight issues a year"] == ("Eight issues a year", "b", "x")
    assert FREQUENCIES["nine issues a year"] == ("Nine issues a year", "m", "x")
    assert FREQUENCIES["12 times a year"] == ("12 times a year", "m", "x")
    assert "10 issues/year" not in FREQUENCIES and "12 issues per year" not in FREQUENCIES     # replaced
    r = rec(bib("1", df("264", [("c", "[2015]-")], ind2="1")))
    serials.close_260_264(r, "2024")
    assert me.sub(me.first_field(r, "264"), "c") == "[2015]-2024"


def test_ual_issns_one_022_linking_in_023_other_format_in_776():
    from alma_tools.tools.issn_update import ual_issns
    p = rec(bib("1", df("022", [("a", "0000-0000"), ("l", "1234-5678"), ("y", "1938-808X"), ("2", "1")], ind1="0"),
                df("022", [("a", "1938-808X")]), df("245", [("a", "Journal of things /")], "0", "0")))
    ual_issns(p, "0889-325X", "1938-808X", "")
    assert [(f.get("ind1"), me.field_text(f)) for f in me.fields(p, "022")] == [("0", "$a 0889-325X $2 1")]
    assert [(f.get("ind1"), me.field_text(f)) for f in me.fields(p, "023")] == [("0", "$a 1234-5678")]   # old $l
    assert [(f.get("ind1") + f.get("ind2"), me.field_text(f)) for f in me.fields(p, "776")] == [
        ("08", "$i Online version: $t Journal of things $x 1938-808X")]
    tags = [f.get("tag") for f in p.findall("datafield")]
    assert tags.index("022") < tags.index("023") < tags.index("245") < tags.index("776")

    # Again: nothing more is added; a linking ISSN from the spreadsheet replaces the 023's.
    ual_issns(p, "0889-325X", "1938-808X", "2222-2222")
    assert len(me.fields(p, "776")) == 1 and me.field_text(me.first_field(p, "023")) == "$a 2222-2222"


def test_ual_issns_electronic_record_updates_its_print_776():
    from alma_tools.tools.issn_update import ual_issns
    e = rec(bib("2", df("022", [("a", "1938-808X")]),
                df("776", [("i", "Print version:"), ("t", "Old"), ("x", "0000-0000")], "0", "8"), f006="m        d        "))
    ual_issns(e, "0889-325X", "", "")
    assert [me.field_text(f) for f in me.fields(e, "022")] == ["$a 1938-808X"]
    assert [me.field_text(f) for f in me.fields(e, "776")] == ["$i Print version: $t Old $x 0889-325X"]
    assert me.first_field(e, "023") is None


@responses.activate
def test_batch_skips_community_zone_records_and_reports_unkept_changes(capsys, tmp_path):
    cz = bib("99300001").replace("<mms_id>99300001</mms_id>",
                                 '<mms_id>99300001</mms_id><linked_record_id type="CZ">9925500</linked_record_id>')
    alma = FakeAlma({"99100001": bib("99100001"), "99200001": bib("99200001"), "99300001": cz})
    path = sheet(tmp_path, [["MMS ID", "Ceased date"], ["99100001", "2024"], ["99200001", "2024"], ["99300001", "2024"]])
    name = plan(capsys, "ceased_title", path)
    rows = result(name)["sections"][0]["rows"]
    assert [r[2] for r in rows] == ["Will change", "Will change", "Skipped"] and "Community Zone" in rows[2][3]

    alma.ignore.add("99200001")                        # Alma answers "saved" but keeps the old record
    assert run(name, step="apply") == EXIT_FAILED      # one record failed
    out = result(name, "apply")
    assert [r[2] for r in out["sections"][0]["rows"]] == ["Saved", "Failed"]
    assert "doesn't have these changes" in out["sections"][0]["rows"][1][3] and "1 failed" in out["summary"]
