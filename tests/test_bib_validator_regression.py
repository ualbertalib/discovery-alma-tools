"""Regression cases for the validation and correction engine.

Each case in bib_validator_regression/cases.json was recorded from the engine's own
output on 2026-12-08: the errors found ("indexcat" rules), the errors still found
after the automatic corrections ("regular" rules), and the ones solved. They record
current behaviour, not cataloger-approved correctness: when a test fails, something
changed and needs a look. Only error messages are compared; dict errors carry random
field ids.
"""

import json
from pathlib import Path

import pytest

from alma_tools.tools.bib_validator.engine.bib_validator import validate_marcxml_record
from alma_tools.tools.bib_validator.engine.bib_xml_corrections import route_marc_error
from alma_tools.tools.bib_validator.engine.xml_formatters import add_id_to_each_tag

HERE = Path(__file__).parent / "bib_validator_regression"
CASES = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))


def messages(errors):
    return sorted({e.get("error", "Unknown error") if isinstance(e, dict) else str(e) for e in errors})


@pytest.mark.parametrize("name", list(CASES))
def test_case(name):
    case = CASES[name]
    xml = add_id_to_each_tag((HERE / "inputs" / case["input"]).read_text(encoding="utf-8"))

    _, found = validate_marcxml_record(xml, "indexcat")
    assert messages(found) == messages(case["errors_before_correction"])

    for error in found:
        xml = route_marc_error(error, xml)

    _, remaining = validate_marcxml_record(xml, "regular")
    assert messages(remaining) == messages(case["errors_not_solved"])

    left = set(messages(remaining))
    assert [m for m in messages(found) if m not in left] == messages(case["errors_solved"])


def _with_655(ind1, ind2, source=None):
    sub2 = f'<subfield code="2">{source}</subfield>' if source else ""
    return add_id_to_each_tag(
        '<record xmlns="http://www.loc.gov/MARC21/slim"><leader>00000nam a2200000 i 4500</leader>'
        f'<datafield tag="655" ind1="{ind1}" ind2="{ind2}"><subfield code="a">Cookbooks</subfield>{sub2}</datafield>'
        '</record>')


@pytest.mark.parametrize("ind1, ind2, source, flagged", [
    (" ", "7", "lcgft", False),   # UAL practice
    (" ", "2", None, False),      # MeSH: acceptable, left alone
    (" ", "7", None, True),       # _7 must name its vocabulary
    (" ", "0", None, True),
    (" ", "4", None, True),
    ("1", "2", None, True),
])
def test_655_indicators_ual_rule(ind1, ind2, source, flagged):
    xml = _with_655(ind1, ind2, source)
    _, found = validate_marcxml_record(xml, "regular")
    hits = [e for e in found if "Field 655 indicators" in str(e)]
    assert bool(hits) == flagged
    for error in hits:              # never rewritten automatically (e.g. LCGFT relabelled as MeSH)
        assert route_marc_error(error, xml) == xml
