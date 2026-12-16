"""The Rules page's storage (rules.py), field rules and conditions (fieldrules.py)."""

import json
from xml.etree import ElementTree as ET

import pytest

from alma_tools import fieldrules as fr
from alma_tools import rules
from alma_tools.__main__ import EXIT_INPUT, EXIT_OK, main
from alma_tools.oclc_rules import dotnet_to_python


F008 = "200101s2020    abc" + " " * 6 + "m   " + " 000 0 " + "eng" + " d"       # 008/24-27 "m   ", 008/35-37 eng
assert len(F008) == 40 and F008[24] == "m" and F008[35:38] == "eng"


def rec(*fields, leader="00000nam a2200000 i 4500", f008=F008):
    body = "".join(fields)
    return ET.fromstring(f'<record><leader>{leader}</leader><controlfield tag="008">{f008}</controlfield>{body}</record>')


def df(tag, subs, ind1=" ", ind2=" "):
    inner = "".join(f'<subfield code="{c}">{v}</subfield>' for c, v in subs)
    return f'<datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">{inner}</datafield>'


# ---------------------------------------------------------------- field rules


def rule(**kw):
    row = {"tags": [], "ind1": [], "ind2": [], "subfield": "", "test": "", "values": []}
    row.update(kw)
    return fr.FieldRule.from_row(row)


def test_field_rule_tags_indicators_and_subfield_tests():
    r = rec(df("650", [("a", "Cats"), ("2", "fast")], ind2="7"), df("650", [("a", "Dogs.")], ind2="0"),
            df("655", [("a", "Academic theses."), ("2", "LCGFT")], ind2="7"), df("650", [("a", "X")], ind2="7"),
            df("500", [("a", "Note"), ("5", "AEU")]), df("693", [("a", "local")]))
    not_listed = rule(tags=["6XX"], ind2=["7"], subfield="2", test="is not", values=["lcgft", "rvmgf"])
    assert [f.findtext("subfield") for f in not_listed.find(r)] == ["Cats", "X"]     # no $2 counts as "not listed"
    assert len(rule(tags=["5XX"], subfield="5", test="has").find(r)) == 1
    assert len(rule(tags=["69X"]).find(r)) == 1
    assert len(rule(tags=["650"], ind2=["_"]).find(r)) == 0
    assert len(rule(tags=["655"], subfield="a", test="is", values=["academic theses"]).find(r)) == 1
    assert len(rule(tags=["650"], subfield="a", test="contains", values=["og"]).find(r)) == 1
    assert len(rule(tags=["650"], subfield="a", test="starts with", values=["ca"]).find(r)) == 1
    assert "whose $2 is none of lcgft, rvmgf" in not_listed.describe()


def test_field_rule_row_checks():
    assert "tags" in fr.check_field_rule_row({"tags": ["6X"]})
    assert "subfield" in fr.check_field_rule_row({"tags": ["650"], "test": "is", "values": ["x"]})
    assert "values" in fr.check_field_rule_row({"tags": ["650"], "test": "is", "subfield": "2", "values": []})
    assert fr.check_field_rule_row({"tags": ["6XX"], "ind2": ["_", "7"]}) == {}


def test_conditions():
    r = rec(df("502", [("a", "Thesis (M.Sc.)")]), df("655", [("a", "Academic theses.")], ind2="7"))
    assert fr.Condition.make("008/24-27", "contains", "m").true_for(r)
    assert fr.Condition.make("Leader/06", "is", "a").true_for(r)
    assert fr.Condition.make("502", "exists", "").true_for(r)
    assert not fr.Condition.make("504", "exists", "").true_for(r)
    assert fr.Condition.make("655 $a", "is", "ACADEMIC THESES").true_for(r)        # capitals, final period
    assert not fr.Condition.make("655 $a", "is", "Academic").true_for(r)
    assert fr.Condition.make("008/22", "is", "_").true_for(r)                       # "_" = blank
    for bad in ("650/01", "008 $a", "Leader/07-06", "65"):
        with pytest.raises(ValueError):
            fr.Place.parse(bad)


def test_marcedit_expressions_become_python():
    find, repl = dotnet_to_python(r"^=050  ..\$a(?<cls>[A-Z]+)(\d+)", r"=090  \\$a${cls} $2 $$")
    import re
    assert re.sub(find, repl, r"=050  \4$aQA76$bL88") == r"=090  \\$aQA 76 $$bL88"


# ---------------------------------------------------------------- storage


def oclc_values(settings):
    return rules.profile(settings, "oclc")[1]


def test_starting_values_until_someone_saves(settings):
    name, values, version = rules.profile(settings, "oclc")
    assert (name, version) == ("UAL", 0)
    assert values["agencies"][0]["agencies"] == ["DLC", "NLC", "NLM", "BL"]
    assert rules.profile_names(settings, "bib_validator") == ["UAL"]


def test_save_copy_default_delete_and_restore(settings):
    values = oclc_values(settings)
    values["max_candidates"] = "12"
    values["languages"] = "eng, fre"
    assert "Saved" in rules.save_profile(settings, "alice", "oclc", "UAL", values, base_version=0)
    name, saved, version = rules.profile(settings, "oclc")
    assert saved["max_candidates"] == 12 and saved["languages"] == ["eng", "fre"] and version == 1

    rules.copy_profile(settings, "bob", "oclc", "UAL", "Theses project", base_version=1)
    rules.set_default(settings, "bob", "oclc", "Theses project", base_version=2)
    assert rules.profile_names(settings, "oclc") == ["Theses project", "UAL"]
    with pytest.raises(rules.RulesError, match="default"):
        rules.delete_profile(settings, "bob", "oclc", "Theses project", base_version=3)

    rules.restore(settings, "alice", "oclc", 1, base_version=3)
    assert rules.profile_names(settings, "oclc") == ["UAL"]
    rules.restore(settings, "alice", "oclc", 0, base_version=4)
    assert rules.profile(settings, "oclc")[1]["max_candidates"] == 20

    hist = rules.history(settings)
    assert [h["version"] for h in hist] == [5, 4, 3, 2, 1, 0]
    assert hist[1]["changed_by"] == "alice" and "restored version 1" in hist[1]["change"]
    log = [json.loads(line) for line in (settings.runs_dir / "audit.log").read_text().splitlines()]
    assert [e["action"] for e in log if e["event"] == "rules"] == ["save", "copy", "default", "restore", "restore"]


def test_a_stale_page_cant_overwrite_a_newer_change(settings):
    rules.save_profile(settings, "alice", "oclc", "UAL", oclc_values(settings), base_version=0)
    with pytest.raises(rules.RulesError, match="Someone changed the rules"):
        rules.save_profile(settings, "bob", "oclc", "UAL", oclc_values(settings), base_version=0)


def test_bad_values_are_reported_per_cell_and_nothing_is_saved(settings):
    values = oclc_values(settings)
    values["max_candidates"] = "500"
    values["removals"] = {"0": {"tags": "6X", "test": ""}, "1": {"tags": "", "_delete": "1"},
                          "2": {"tags": "", "test": "is"}}      # a blank row with only a menu chosen is skipped
    values["callnumber_replacements"] = [{"find": "(", "replace": "x"}]
    with pytest.raises(rules.RulesInvalid) as e:
        rules.save_profile(settings, "alice", "oclc", "UAL", values, base_version=0)
    assert set(e.value.errors) == {"max_candidates", "removals.0.tags", "callnumber_replacements.0.find"}
    assert rules.version(settings) == 0


def test_validator_if_then_rows_are_checked(settings):
    values = rules.profile(settings, "bib_validator")[1]
    values["matches"] = [{"if_place": "008/24-27", "if_test": "contains", "if_value": "",
                          "then_place": "655 a", "then_test": "is", "then_value": "x"}]
    with pytest.raises(rules.RulesInvalid) as e:
        rules.save_profile(settings, "alice", "bib_validator", "UAL", values)
    assert set(e.value.errors) == {"matches.0.if_value", "matches.0.then_place"}


def test_profile_names_are_checked(settings):
    with pytest.raises(rules.RulesError, match="profile name"):
        rules.copy_profile(settings, "alice", "oclc", "UAL", "../../etc")
    rules.copy_profile(settings, "alice", "oclc", "UAL", "Project A")
    with pytest.raises(rules.RulesError, match="already"):
        rules.copy_profile(settings, "alice", "oclc", "UAL", "project a")


def test_cli_for_the_page(settings, capsys, tmp_path):
    assert main(["rules", "show", "--user", "alice"]) == EXIT_OK
    shown = json.loads(capsys.readouterr().out)
    assert [a["name"] for a in shown["areas"]] == ["bib_validator", "oclc"] and shown["version"] == 0
    assert shown["areas"][1]["settings"][0]["name"] == "languages"

    f = tmp_path / "v.json"
    f.write_text(json.dumps({**oclc_values(settings), "max_candidates": "0"}))
    assert main(["rules", "save", "oclc", "UAL", "--values-file", str(f), "--base-version", "0",
                 "--user", "alice"]) == EXIT_INPUT
    assert "max_candidates" in json.loads(capsys.readouterr().out)["errors"]

    assert main(["rules", "show", "--user", "mallory"]) == EXIT_INPUT
    assert "not on the list" in json.loads(capsys.readouterr().out)["error"]
    assert main(["rules", "copy", "oclc", "UAL", "--user", "alice"]) == EXIT_INPUT
