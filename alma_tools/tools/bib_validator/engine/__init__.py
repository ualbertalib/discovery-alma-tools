"""The MARC validation and correction engine, from NLM's Bib Validator.

Copied from "Alma Validation/Bib Validator/bib_marc_validator" (with the 008/31 and
Congress-message fixes) and changed only to use relative imports. The rules are NLM
cataloging practice and are waiting for a local cataloger's review; see
docs/developer-guide.md before changing them.

validate_marcxml_record(xml, record_type) -> (should_validate, errors)
route_marc_error(error, xml) -> corrected xml
"""
