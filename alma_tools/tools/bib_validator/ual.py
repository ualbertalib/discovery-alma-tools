"""The Bib Validator's own rules, edited on the Rules page (see rules.py).

The NLM engine (engine/) is left as NLM wrote it. A rules profile decides what is done
with its results, and adds checks of its own:
  - which groups of NLM checks to keep (NLM_GROUPS; all off for UAL)
  - whether 999 fields are ignored (UAL's 999s hold old Workflows holdings data, which the
    engine would read as NLM processing codes and could skip the whole record over)
  - whether 040 $b is changed to "eng" automatically, or only reported
  - which subject heading indicators and 655 vocabularies are accepted
  - whether a record must have a 6XX, and which vocabularies it must have (e.g. LCSH)
  - "if ... then ..." checks, e.g. 008/24-27 has m -> 655 $a Academic theses
  - fields to remove (or report), e.g. 653 or 6XX _4

The starting values are the UAL cataloger's answers of 2026-12-11 to 2026-12-15.
"""

import re
from xml.etree import ElementTree as ET

from ... import fieldrules as fr
from ...rules import Area, Column, Setting

MARC_NS = "http://www.loc.gov/MARC21/slim"
ET.register_namespace("", MARC_NS)       # records are written back without ns0: prefixes

# Groups of NLM checks, found by their messages (the engine's messages are its interface).
NLM_GROUPS = {
    "nlm_035_9": ("035 $9 (NLM record number)", r"035 \$9"),
    "nlm_060": ("060 (NLM call number)", r"\b060\b"),
    "nlm_042_level": ("042 pcc and encoding level 5, 7 or not full",
                      r"Do you want to add 042 pcc|[Ee]ncoding level (is [57]|7 is only|is not full)"),
    "nlm_genre_008": ("MeSH genre terms and the 008 (Abstracts, Festschrift, Biography...) and still image / 336",
                      r"^CATALOGER: 655 \$a|^CATALOGER: 008/3[45] is|336 \$a is 'still image'"),
    "nlm_subjects": ("NLM subject heading rules (651/655 blank 2, no final period in 651/655 $a, 650 required, "
                     "650 _7 needs $2 meshscr)",
                     r"indicators should be blank and 2|Subfield a in field 65[15] should not end with a period"
                     r"|650 field not present|650 field with 2nd indicator '7'"),
    "nlm_only": ("NLM-only checks (DNLM, 210/510, PMC, 992, CITVIDEO, IndexCat, 999 codes)",
                 r"DNLM|\b510\b|\b210\b|PMC|992 \$e|CITVIDEO|^INDEXCAT:|999 is AUTH|Record is AUTH|999 \$a value of"
                 r"|Both 041 and 044 fields are missing"),
}
EB040 = "Subfield b in field 040 should be 'eng'."

FIELD_RULE_COLUMNS = (
    Column("tags", "Tags", "codes", help="e.g. 653, 6XX, 69X", width="9em"),
    Column("ind1", "1st ind.", "codes", help="_ = blank; empty = any", width="4em"),
    Column("ind2", "2nd ind.", "codes", width="4em"),
    Column("subfield", "Subfield", "text", width="3em"),
    Column("test", "Test", "choice", choices=fr.FIELD_TEST_LABELS),
    Column("values", "Values", "codes", width="14em"),
)


def _check_match_row(row: dict) -> dict:
    errors = {}
    for side in ("if", "then"):
        try:
            fr.Place.parse(row.get(f"{side}_place", ""))
        except ValueError as e:
            errors[f"{side}_place"] = str(e)
            continue
        if row.get(f"{side}_test") != "exists" and not (row.get(f"{side}_value") or "").strip():
            errors[f"{side}_value"] = "Give the text to look for."
    return errors


def _check_vocab_row(row: dict) -> dict:
    return {} if row.get("label") else {"label": "Give the vocabulary a name (e.g. LCSH)."}


def _match(if_place, if_test, if_value, then_place, then_test, then_value, both_ways, leader06=("a", "t")) -> dict:
    return {"leader06": list(leader06), "leader07": [], "if_place": if_place, "if_test": if_test, "if_value": if_value,
            "then_place": then_place, "then_test": then_test, "then_value": then_value, "both_ways": both_ways,
            "message": ""}


GENRE_CODES = ["lcgft", "rvmgf", "aat", "rbmscv", "homoit"]       # 655 _7 $2 kept in records from OCLC too
RB_GENRE_CODES = ["rbbin", "rbgenr", "rbpap", "rbpri", "rbprov", "rbpub", "rbtyp"]   # accepted in our records only
# 6XX that are removed with 2nd indicator 7 whatever their $2 (Fairfax, 2026-12-22): only 655 _7 with an
# accepted $2, and 656/657 _7, are kept.
SUBJECT_7_REMOVED = ["600", "610", "611", "630", "647", "648", "650", "651"]

AREA = Area(
    name="bib_validator",
    label="Bib Validator",
    used_by="Bib Validator",
    description="What the Bib Validator checks and fixes. The NLM checks come from NLM's validator; the rest are ours.",
    settings=(
        Setting("nlm_checks", "NLM checks to keep", "options",
                choices=tuple((k, label) for k, (label, _) in NLM_GROUPS.items()),
                help="Ticked groups are reported as NLM's validator reports them. Unticked groups are left out."),
        Setting("ignore_999", "Ignore 999 fields", "flag",
                help="NLM uses 999 $a for processing codes that change what is checked; our 999s are old holdings data."),
        Setting("fix_040b", "Change 040 $b to “eng” automatically", "flag",
                help="When unticked, an 040 $b other than eng is only reported."),
        Setting("subject_tags", "Subject fields to check", "codes",
                help="Their 2nd indicator must be one of the accepted values below."),
        Setting("subject_ind2", "Accepted 2nd indicators for those fields", "codes",
                help="0 = LCSH, 5 = Canadian Subject Headings, 6 = RVM."),
        Setting("genre_ind1", "655: accepted 1st indicators", "codes", help="_ = blank."),
        Setting("genre_ind2", "655: accepted 2nd indicators (without a $2)", "codes"),
        Setting("genre_codes", "655: accepted $2 codes (with 2nd indicator 7)", "codes"),
        Setting("genre_single_a", "655 with 1st indicator blank: report more than one $a", "flag",
                help="1st indicator blank means a single $a."),
        Setting("require_6xx", "Report a record with no 6XX field at all", "flag"),
        Setting("vocabularies", "Vocabularies a record must have", "table",
                columns=(Column("label", "Name", width="6em"),
                         Column("languages", "Only when 008/35-37 is", "codes", help="empty = every record",
                                width="7em"),
                         Column("ind2", "6XX 2nd indicators", "codes", width="6em"),
                         Column("genre_codes", "or 655 _7 with $2", "codes", width="8em")),
                check_row=_check_vocab_row,
                help="A record needs at least one 6XX with one of those 2nd indicators, or a 655 _7 with one of those $2."),
        Setting("matches", "If ... then ... checks", "table",
                columns=(Column("leader06", "Leader/06", "codes", help="empty = all record types", width="4em"),
                         Column("leader07", "Leader/07", "codes", width="4em"),
                         Column("if_place", "If", help="e.g. 008/24-27, 502, 655 $a", width="7em"),
                         Column("if_test", "", "choice", choices=fr.CONDITION_TEST_LABELS),
                         Column("if_value", "", width="9em"),
                         Column("then_place", "Then", width="7em"),
                         Column("then_test", "", "choice", choices=fr.CONDITION_TEST_LABELS),
                         Column("then_value", "", width="9em"),
                         Column("both_ways", "Both ways", "flag"),
                         Column("message", "Message (optional)", width="10em")),
                check_row=_check_match_row,
                help="Places: Leader/06, 008/24-27, 502, 655 $a, 6XX $v (X = any digit). “is” ignores capitals and a final period; "
                     "“_” is a blank in the leader and 00X fields. “Both ways” also reports the Then without the If."),
        Setting("removals", "Fields to remove or report", "table",
                columns=FIELD_RULE_COLUMNS + (
                    Column("action", "Do", "choice", choices=(("remove", "remove"), ("report", "report"))),),
                check_row=fr.check_field_rule_row,
                help="Removals are automatic fixes: they're shown before saving, and nothing is saved until "
                     "someone clicks Save."),
    ),
    starting={
        "UAL": {
            "nlm_checks": [],
            "ignore_999": True,
            "fix_040b": False,
            "subject_tags": ["600", "610", "611", "630", "647", "648", "650", "651"],
            "subject_ind2": ["0", "1", "5", "6"],
            "genre_ind1": ["_"],
            "genre_ind2": ["0", "1", "2"],
            "genre_codes": GENRE_CODES + RB_GENRE_CODES,
            "genre_single_a": True,
            "require_6xx": True,
            "vocabularies": [
                {"label": "LCSH", "languages": [], "ind2": ["0"], "genre_codes": ["lcgft"]},
                {"label": "RVM", "languages": ["fre"], "ind2": ["6"], "genre_codes": ["rvmgf"]},
            ],
            # The cataloguer's checks (validator008checks.xlsx, 2026-12-21), for books (Leader/06 a, t).
            "matches": [
                _match("008/24-27", "contains", "m", "655 $a", "is", "Academic theses", True),
                _match("008/24-27", "contains", "m", "502", "exists", "", True),
                _match("008/24-27", "contains", "b", "504", "exists", "", True),
                _match("008/24-27", "contains", "6", "6XX $v", "contains", "comic", True),
                _match("008/18-21", "contains", "a", "300 $b", "exists", "", False),
                _match("008/18-21", "contains", "b", "300 $b", "contains", "map", True),
            ] + [_match("008/22", "is", code, "6XX $v", "contains", "juvenile", False) for code in "abcdj"],
            "removals": [
                {"tags": ["653", "654", "662", "688"], "ind1": [], "ind2": [], "subfield": "", "test": "",
                 "values": [], "action": "remove"},
                {"tags": ["69X"], "ind1": [], "ind2": [], "subfield": "5", "test": "is not", "values": ["CaAEU"],
                 "action": "remove"},
                {"tags": ["6XX"], "ind1": [], "ind2": ["3", "4"], "subfield": "", "test": "", "values": [],
                 "action": "remove"},
                {"tags": list(SUBJECT_7_REMOVED), "ind1": [], "ind2": ["7"], "subfield": "", "test": "",
                 "values": [], "action": "remove"},
                {"tags": ["655"], "ind1": [], "ind2": ["7"], "subfield": "2", "test": "is not",
                 "values": GENRE_CODES + RB_GENRE_CODES, "action": "remove"},
            ],
        },
    },
)

# What the NLM rule set means as a profile: NLM's validator exactly as it was.
NLM_PROFILE = {"nlm_checks": list(NLM_GROUPS), "ignore_999": False, "fix_040b": True, "subject_tags": [],
               "subject_ind2": [], "genre_ind1": [], "genre_ind2": [], "genre_codes": [], "genre_single_a": False,
               "require_6xx": False,
               "vocabularies": [], "matches": [], "removals": [], "nlm": True}


# ---------------------------------------------------------------- applying a profile


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def dropped(message: str, values: dict) -> bool:
    """Whether an NLM message is left out by this profile."""
    keep = set(values.get("nlm_checks") or ())
    return any(re.search(pattern, message) for key, (_, pattern) in NLM_GROUPS.items() if key not in keep)


def strip_999(record_xml: str) -> str:
    root = ET.fromstring(record_xml)
    for el in list(root):
        if _local(el.tag) == "datafield" and el.get("tag") == "999":
            root.remove(el)
    return ET.tostring(root, encoding="unicode")


def _ind(v: str) -> str:
    return "blank" if v == " " else v


def _codes_text(values) -> str:
    return ", ".join(_ind(fr.indicator(v)) for v in values)


def checks(record_xml: str, values: dict) -> list[str]:
    """The profile's own checks (not the NLM engine's), as messages for a cataloger."""
    root = ET.fromstring(record_xml)
    out = []
    fields = list(fr.datafields(root))
    leader = next((el.text or "" for el in root if _local(el.tag) == "leader"), "")
    f008 = next((el.text or "" for el in root if _local(el.tag) == "controlfield" and el.get("tag") == "008"), "")

    tags, accepted = set(values.get("subject_tags") or ()), {fr.indicator(v) for v in values.get("subject_ind2") or ()}
    if tags and accepted:
        for f in fields:
            if f.get("tag") in tags and f.get("ind2", " ") not in accepted:
                out.append(f"CATALOGER: {f.get('tag')} has 2nd indicator {_ind(f.get('ind2', ' '))}; "
                           f"accepted: {_codes_text(values['subject_ind2'])}.")

    ind1s = {fr.indicator(v) for v in values.get("genre_ind1") or ()}
    ind2s = {fr.indicator(v) for v in values.get("genre_ind2") or ()}
    codes = {fr.norm(v) for v in values.get("genre_codes") or ()}
    if ind1s or ind2s or codes:
        for f in fields:
            if f.get("tag") != "655":
                continue
            twos = {fr.norm(v) for v in fr.subfield_values(f, "2")}
            ok_1 = not ind1s or f.get("ind1", " ") in ind1s
            ok_2 = f.get("ind2", " ") in ind2s or f.get("ind2") == "7" and bool(twos & codes)
            if not (ok_1 and ok_2):
                allowed = [f"{_codes_text(values.get('genre_ind1') or ['_'])} {_ind(i)}" for i in sorted(ind2s)]
                if codes:
                    allowed.append(f"{_codes_text(values.get('genre_ind1') or ['_'])} 7 with $2 "
                                   + ", ".join(values["genre_codes"]))
                ind = f"{_ind(f.get('ind1', ' '))} {_ind(f.get('ind2', ' '))}"
                out.append(f"CATALOGER: 655 has indicators {ind}" + (f" and $2 {', '.join(sorted(twos))}" if twos else "")
                           + f"; accepted: {'; '.join(allowed)}.")

    if values.get("genre_single_a"):
        for f in fields:
            if f.get("tag") == "655" and f.get("ind1", " ") == " " and len(fr.subfield_values(f, "a")) > 1:
                out.append(f"CATALOGER: {line(f)} has 1st indicator blank but more than one $a.")

    if values.get("require_6xx") and not any(f.get("tag", "").startswith("6") for f in fields):
        out.append("CATALOGER: The record has no subject or genre field (6XX).")

    language = f008[35:38] if len(f008) >= 38 else ""
    for v in values.get("vocabularies") or ():
        langs = [x.lower() for x in v.get("languages") or ()]
        if langs and language.lower() not in langs:
            continue
        i2 = {fr.indicator(x) for x in v.get("ind2") or ()}
        gc = {fr.norm(x) for x in v.get("genre_codes") or ()}
        has = any(f.get("tag", "").startswith("6") and f.get("ind2", " ") in i2 for f in fields) or any(
            f.get("tag") == "655" and f.get("ind2") == "7" and {fr.norm(x) for x in fr.subfield_values(f, "2")} & gc
            for f in fields)
        if not has:
            where = [f"a 6XX with 2nd indicator {_codes_text(v['ind2'])}"] if i2 else []
            where += [f"a 655 _7 with $2 {', '.join(v['genre_codes'])}"] if gc else []
            when = f"008/35-37 is {language} but " if langs else ""
            out.append(f"CATALOGER: {when}the record has no {v['label']} heading ({' or '.join(where)}).")

    for m in values.get("matches") or ():
        if m.get("leader06") and leader[6:7] not in [fr.indicator(x) for x in m["leader06"]]:
            continue
        if m.get("leader07") and leader[7:8] not in [fr.indicator(x) for x in m["leader07"]]:
            continue
        cond_if = fr.Condition.make(m["if_place"], m["if_test"], m.get("if_value", ""))
        cond_then = fr.Condition.make(m["then_place"], m["then_test"], m.get("then_value", ""))
        a, b = cond_if.true_for(root), cond_then.true_for(root)
        if a and not b:
            out.append(m.get("message") or f"CATALOGER: {cond_if.clause()}, so the record should have "
                                            f"{cond_then.phrase()}.")
        elif m.get("both_ways") and b and not a:
            out.append(m.get("message") or f"CATALOGER: The record has {cond_then.phrase()}, so it should have "
                                            f"{cond_if.phrase()}.")

    for f, rule, action in matching_rules(root, values):
        if action == "report":
            out.append(f"CATALOGER: {line(f)} matches “{rule.describe()}”.")
    return out


def matching_rules(root: ET.Element, values: dict, action: str | None = None):
    """(field, rule, action) for every field a removal rule matches (each field once, first rule wins)."""
    rules = [(fr.FieldRule.from_row(r), r.get("action") or "remove") for r in values.get("removals") or ()]
    found = []
    for f in fr.datafields(root):
        for rule, act in rules:
            if rule.matches(f):
                if action is None or act == action:
                    found.append((f, rule, act))
                break
    return found


def line(field: ET.Element) -> str:
    ind = (field.get("ind1", " ") + field.get("ind2", " ")).replace(" ", "_")
    subs = " ".join(f"${sf.get('code', '?')} {sf.text or ''}" for sf in field if _local(sf.tag) == "subfield")
    return f"{field.get('tag')} {ind} {subs}".strip()


def remove_fields(record_xml: str, values: dict) -> tuple[str, list[str]]:
    """The record without the fields the removal rules remove, and a message for each one."""
    root = ET.fromstring(record_xml)
    messages = []
    for f, rule, _ in matching_rules(root, values, "remove"):
        root.remove(f)
        messages.append(f"Remove {line(f)} ({rule.describe()})")
    if not messages:
        return record_xml, []
    ET.register_namespace("", MARC_NS)
    return ET.tostring(root, encoding="unicode"), messages
