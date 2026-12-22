"""The Bib Validator with the UAL rules profile (ual.py) and with NLM's original rules."""

import json

import responses

from alma_tools import rules
from alma_tools.__main__ import EXIT_OK, describe
from alma_tools.tools.bib_validator import ual
from alma_tools.tools.bib_validator.tool import NLM_CHOICE, check

from helpers import BASE, MMS, bib_for, mock_conf, new_run, result, run

NS = "http://www.loc.gov/MARC21/slim"
F008 = "200101s2020    abc" + " " * 6 + "    " + " 000 0 " + "eng" + " d"
assert len(F008) == 40


def df(tag, subs, ind1=" ", ind2=" "):
    inner = "".join(f'<subfield code="{c}">{v}</subfield>' for c, v in subs)
    return f'<datafield tag="{tag}" ind1="{ind1}" ind2="{ind2}">{inner}</datafield>'


def record(*fields, f008=F008, leader="00000cam a2200000 i 4500", f040=("a", "AEU"), lang="eng"):
    f008 = f008[:35] + lang + f008[38:]
    base = [df("040", [f040, ("b", "eng"), ("c", "AEU"), ("e", "rda")]),
            df("245", [("a", "A title /"), ("c", "by someone.")], ind1="0", ind2="0")]
    body = "".join(sorted(base + list(fields), key=lambda f: f.split('tag="')[1][:3]))
    return (f'<record xmlns="{NS}"><leader>{leader}</leader><controlfield tag="001">99123</controlfield>'
            f'<controlfield tag="008">{f008}</controlfield>{body}</record>')


UAL = ual.AREA.starting["UAL"]
LCSH = df("650", [("a", "Cats.")], ind2="0")


def has(messages, text):
    return any(text in m for m in messages)


def test_nlm_checks_are_left_out_for_ual_and_kept_for_nlm():
    xml = record(LCSH, df("510", [("a", "PMC")], ind1="4"))
    nlm, us = check(xml, ual.NLM_PROFILE), check(xml, UAL)
    assert has(nlm["errors"], "No 060") and has(nlm["errors"], "035 $9") and has(nlm["errors"], "510")
    assert has(us["errors"], "035 field is missing")              # not an NLM-only check, so kept
    for text in ("035 $9", "No 060", "042 pcc", "DNLM", "510", "blank and 2", "650 field not present"):
        assert not has(us["errors"], text), text


def test_999_is_ignored_for_ual():
    xml = record(LCSH, df("999", [("a", "NLM")]))
    assert check(xml, ual.NLM_PROFILE)["should_validate"] is False
    c = check(xml, UAL)
    assert c["should_validate"] is True
    assert "999" in c["corrected"]                              # ignored, not removed


def test_040b_is_reported_not_changed_for_ual():
    xml = record(LCSH).replace('<subfield code="b">eng</subfield>', '<subfield code="b">fre</subfield>', 1)
    us, nlm = check(xml, UAL), check(xml, ual.NLM_PROFILE)
    assert ual.EB040 in us["manual"] and ual.EB040 not in us["auto"]
    assert ual.EB040 in nlm["auto"]


def test_subject_indicators_and_655_vocabularies():
    xml = record(df("650", [("a", "Art.")], ind2="2"), df("651", [("a", "Alberta.")], ind2="0"),
                 df("650", [("a", "Kids.")], ind2="1"),
                 df("655", [("a", "Maps.")], ind2="0"), df("655", [("a", "Atlases")], ind2="2"),
                 df("655", [("a", "Academic theses."), ("2", "lcgft")], ind2="7"),
                 df("655", [("a", "Posters."), ("2", "lcgft")], ind1="1", ind2="7"))
    c = check(xml, UAL)
    assert has(c["manual"], "650 has 2nd indicator 2; accepted: 0, 1, 5, 6.")
    assert not has(c["manual"], "650 has 2nd indicator 1")                    # LC children's headings accepted
    assert not has(c["manual"], "651 has")
    genre = [m for m in c["manual"] if m.startswith("CATALOGER: 655 has")]
    assert len(genre) == 1 and "indicators 1 7" in genre[0] and "blank 0; blank 1; blank 2; blank 7 with $2 lcgft" in genre[0]


def test_fields_are_removed_by_the_rules_and_shown_first():
    xml = record(LCSH, df("653", [("a", "keyword")]), df("690", [("a", "local")]),
                 df("691", [("a", "Our collection"), ("5", "CaAEU")]),
                 df("650", [("a", "Kids")], ind2="1"), df("650", [("a", "Sidelined")], ind2="3"),
                 df("650", [("a", "Art"), ("2", "aat")], ind2="7"), df("650", [("a", "Dogs"), ("2", "fast")], ind2="7"),
                 df("655", [("a", "Fiction."), ("2", "gsafd")], ind2="7"),
                 df("655", [("a", "Bindings."), ("2", "rbbin")], ind2="7"),
                 df("656", [("a", "Bookbinders."), ("2", "lcsh")], ind2="7"))
    c = check(xml, UAL)
    removed = [m for m in c["auto"] if m.startswith("Remove ")]
    assert len(removed) == 6                                  # 653, 690, 650 _3, both 650 _7, 655 gsafd
    assert all(f'tag="{t}"' not in c["corrected"] for t in ("653", "690"))
    assert "Sidelined" not in c["corrected"] and "aat" not in c["corrected"] and "fast" not in c["corrected"]
    assert "gsafd" not in c["corrected"]
    for kept in ("Our collection", "Kids", "rbbin", "Bookbinders"):        # 69X $5 CaAEU, 6XX _1, rb codes, 656 _7
        assert kept in c["corrected"], kept
    assert not has(c["manual"], "650 has 2nd indicator")        # removed, so not also reported
    assert not has(c["remaining"], "Remove ")


def test_records_need_a_6xx_and_the_right_vocabularies():
    assert has(check(record(), UAL)["manual"], "no subject or genre field (6XX)")
    c = check(record(df("650", [("a", "Chats.")], ind2="6"), lang="fre"), UAL)
    assert has(c["manual"], "no LCSH heading") and not has(c["manual"], "RVM")
    c = check(record(LCSH, lang="fre"), UAL)
    assert has(c["manual"], "008/35-37 is fre but the record has no RVM heading")
    c = check(record(LCSH, df("655", [("a", "Romans."), ("2", "rvmgf")], ind2="7"), lang="fre"), UAL)
    assert not has(c["manual"], "heading (")


def test_theses_need_a_655_and_a_502():
    thesis = F008[:24] + "m   " + F008[28:]
    c = check(record(LCSH, f008=thesis), UAL)
    assert has(c["manual"], 'CATALOGER: 008/24-27 contains "m", so the record should have 655 $a "Academic theses".')
    assert has(c["manual"], 'CATALOGER: 008/24-27 contains "m", so the record should have a 502.')
    both = record(LCSH, df("502", [("a", "Thesis (M.A.)")]),
                  df("655", [("a", "Academic theses."), ("2", "lcgft")], ind2="7"), f008=thesis)
    assert not has(check(both, UAL)["manual"], "008/24-27")
    genre_only = record(LCSH, df("655", [("a", "Academic theses."), ("2", "lcgft")], ind2="7"))
    assert has(check(genre_only, UAL)["manual"], 'so it should have 008/24-27 containing "m"')    # both ways now


@responses.activate
def test_a_changed_profile_is_used_and_the_run_keeps_its_copy(settings, capsys):
    values = dict(UAL, require_6xx=False, matches=[], vocabularies=[])
    rules.save_profile(settings, "alice", "bib_validator", "UAL", values)
    rules.copy_profile(settings, "alice", "bib_validator", "UAL", "Strict")
    strict = dict(values, require_6xx=True)
    rules.save_profile(settings, "alice", "bib_validator", "Strict", strict)
    form = next(t for t in describe(settings, "alice")["tools"] if t["slug"] == "bib_validator")
    choices = next(f for f in form["fields"] if f["name"] == "profile")["choices"]
    assert [c[0] for c in choices] == ["UAL", "Strict", NLM_CHOICE]

    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record()))          # no 6XX
    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}", "--set", "profile=Strict")
    assert run(name) == EXIT_OK
    r = result(name)
    assert ["Rules", "Strict (rules version 3)"] in r["sections"][0]["pairs"]
    assert any("no subject or genre field" in i for s in r["sections"] if s["kind"] == "list" for i in s["items"])
    rules.save_profile(settings, "bob", "bib_validator", "Strict", values)           # changed after the check
    from alma_tools.config import load_settings
    from alma_tools.runs import open_run
    copy = json.loads((open_run(load_settings(), name).work / "rules-bib_validator.json").read_text())
    assert copy["profile"] == "Strict" and copy["values"]["require_6xx"] is True


def test_655_with_first_indicator_blank_has_one_a():
    two = record(LCSH, df("655", [("a", "Maps."), ("a", "Atlases.")], ind2="0"))
    assert has(check(two, UAL)["manual"], "1st indicator blank but more than one $a")
    one = record(LCSH, df("655", [("a", "Maps.")], ind2="0"))
    assert not has(check(one, UAL)["manual"], "more than one $a")
