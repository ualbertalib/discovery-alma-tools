"""Regression tests for the bib validator and correction engine.

Mirrors the flow in create_regression_test.py, which generates the expected
results stored in tests/regression tests/test libraries/default.json:
  1. tag every datafield/subfield with an id
  2. validate as "indexcat"
  3. route each error to its correction
  4. re-validate as "regular"

Expected errors may be stored as dicts that carry datafield/subfield ids.
Those ids are random UUIDs that are generated on every run, so only the
error messages are compared.

Run from the bib_marc_validator/ folder:
    PYTHONPATH=".:.." python -m pytest tests/marc_correction_tests.py
"""
import json

import pytest

from bib_marc_validator.bib_validator import validate_marcxml_record
from bib_marc_validator.bib_xml_corrections import route_marc_error
from xml_formatters import add_id_to_each_tag

TEST_LIBRARY = "tests/regression tests/test libraries/default.json"


def error_messages(errors):
    """Return the sorted, de-duplicated messages from a list of str/dict errors."""
    messages = set()
    for error in errors:
        if isinstance(error, dict):
            messages.add(error.get("error", "Unknown error"))
        else:
            messages.add(str(error))
    return sorted(messages)


def load_cases():
    with open(TEST_LIBRARY, "r", encoding="utf-8") as file:
        library = json.load(file)

    cases = []
    for name, case in library.items():
        cases.append(pytest.param(
            case["input_filepath"],
            case["errors_before_correction"],
            case["errors_not_solved"],
            case["errors_solved"],
            id=name,
        ))
    return cases


@pytest.mark.parametrize(
    "input_filepath, errors_before_correction, errors_not_solved, errors_solved",
    load_cases(),
)
def test_corrections_engine(input_filepath,
                            errors_before_correction,
                            errors_not_solved,
                            errors_solved):
    with open(input_filepath, "rb") as file:
        xml_string = file.read().decode("utf-8")

    xml_string = add_id_to_each_tag(xml_string)

    # Validator finds the expected errors
    _, errors_found = validate_marcxml_record(xml_string, "indexcat")
    assert error_messages(errors_found) == error_messages(errors_before_correction)

    # Correct as many errors as possible
    for error in errors_found:
        xml_string = route_marc_error(error, xml_string)

    # Only the expected errors remain
    _, errors_remaining = validate_marcxml_record(xml_string, "regular")
    assert error_messages(errors_remaining) == error_messages(errors_not_solved)

    # And the expected errors were solved
    remaining = set(error_messages(errors_remaining))
    errors_actually_solved = [e for e in error_messages(errors_found) if e not in remaining]
    assert errors_actually_solved == error_messages(errors_solved)
