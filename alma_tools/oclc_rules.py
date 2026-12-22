"""The OCLC to Alma tools' rules, edited on the Rules page (see rules.py): how a WorldCat
record is chosen, what is removed from it, how the call number is made, and the defaults
for the holding and item.

The starting values are the UAL cataloger's answers of 2026-12-11 to 2026-12-15. NLM's
own choices (oclc.py) are noted where they differ.
"""

import re

from . import fieldrules as fr
from .rules import Area, Column, Setting
from .tools.bib_validator.ual import FIELD_RULE_COLUMNS, GENRE_CODES


def dotnet_to_python(find: str, replace: str) -> tuple[str, str]:
    """A MarcEdit (.NET) regular expression and replacement, in Python's spelling.

    .NET: (?<name>...), \\k<name>, and $1 ${1} ${name} $0 $& $$ in the replacement, where a
    backslash is an ordinary character. Python: (?P<name>...), (?P=name), \\g<1> \\g<name>.
    """
    find = re.sub(r"\(\?<([A-Za-z_]\w*)>", r"(?P<\1>", find)
    find = re.sub(r"\\k<([A-Za-z_]\w*)>", r"(?P=\1)", find)
    out, i = [], 0
    while i < len(replace):
        c = replace[i]
        if c == "\\":
            out.append("\\\\")
        elif c == "$" and i + 1 < len(replace):
            rest = replace[i + 1:]
            m = re.match(r"\{(\w+)\}|(\d+)|(&)|(\$)", rest)
            if m:
                if m.group(4):
                    out.append("$")
                else:
                    out.append(f"\\g<{m.group(1) or m.group(2) or '0'}>")
                i += 1 + m.end()
                continue
            out.append("$")
        else:
            out.append(c)
        i += 1
    return find, "".join(out)


def _check_replacement(row: dict) -> dict:
    try:
        find, replace = dotnet_to_python(row.get("find", ""), row.get("replace", ""))
        pattern = re.compile(find)
        pattern.sub(replace, "QA76.73 .L88 2020")
    except re.error as e:
        return {"find": f"This isn't a regular expression Alma Tools understands: {e}."}
    except (IndexError, KeyError) as e:
        return {"replace": f"The replacement refers to a group the expression doesn't have ({e})."}
    if not row.get("find"):
        return {"find": "Give the text or expression to find."}
    return {}


def _check_ranges(values: list[str]) -> str:
    from .oclc import parse_range
    for v in values:
        try:
            parse_range(v)
        except ValueError as e:
            return str(e)
    return ""


def _check_points_row(row: dict) -> dict:
    errors = fr.check_field_rule_row(row)
    return errors


def _check_levels_row(row: dict) -> dict:
    return {} if row.get("levels") else {"levels": "Give at least one level (_ = blank)."}


AREA = Area(
    name="oclc",
    label="OCLC to Alma",
    used_by="OCLC to Alma – Book, Journal, eBook batch and Print batch",
    description="How a WorldCat record is chosen and prepared, and what the new holding and item get.",
    settings=(
        Setting("languages", "Cataloguing languages (040 $b)", "codes",
                help="Only WorldCat records catalogued in these languages are considered."),
        Setting("levels", "Points for the encoding level (Leader/17)", "table",
                columns=(Column("levels", "Levels", "codes", help="_ = blank", width="10em"),
                         Column("points", "Points", "number", width="5em")),
                check_row=_check_levels_row),
        Setting("agencies", "Points for the cataloguing agency (040 $a)", "table",
                columns=(Column("agencies", "Agencies", "codes", width="16em"),
                         Column("points", "Points", "number", width="5em")),
                help="As WorldCat reports the agency. A form field can add agencies for one run."),
        Setting("field_points", "Points for fields in the record", "table",
                columns=FIELD_RULE_COLUMNS + (Column("points", "Points", "number", width="5em"),),
                check_row=_check_points_row,
                help="Each row counts once, however many fields match it."),
        Setting("tie_break", "Among equal scores", "choice",
                choices=(("most_fields", "the record with the most fields wins"),
                         ("oldest", "the oldest record (lowest OCLC number) wins"))),
        Setting("max_candidates", "Most WorldCat records to look at for one number", "number", minimum=1,
                maximum=50, help="Each one is downloaded to score its fields."),
        Setting("isbn_10_13", "Treat the 10- and 13-digit forms of an ISBN as the same number", "flag"),
        Setting("removals", "Fields to remove from WorldCat records", "table", columns=FIELD_RULE_COLUMNS,
                check_row=fr.check_field_rule_row,
                help="Removed before the record is shown, so you see the record as it would be created. "
                     "A form option can skip this for a run."),
        Setting("existing", "When Alma already has the ISBN or ISSN", "choice",
                choices=(("skip", "skip it and report it"),
                         ("add", "add the holding and item to the existing record (on its holding for that library "
                                 "and location, if it has one)")),
                help="Adding needs exactly one existing record, and a barcode, library and location. The "
                     "existing record itself isn't changed."),
        Setting("local_note_code", "Institution code for the local note (590 $5)", "text",
                help="Added after the 590 $a text staff give on the form or in the spreadsheet."),
        Setting("callnumber_sources", "Call number from (in order)", "codes",
                help="The first of these fields the record has is made into an 090."),
        Setting("callnumber_next_ranges", "Use the next field instead for these class numbers", "codes",
                check=_check_ranges,
                help="e.g. PR9180-9199.4: an 050 in this range is passed over for the 055, if the record has one. "
                     "The ends are included."),
        Setting("callnumber_replacements", "Call number formatting (find and replace)", "table",
                columns=(Column("find", "Find (regular expression)", width="22em"),
                         Column("replace", "Replace with", width="16em")),
                check_row=_check_replacement,
                help="As in MarcEdit's Edit Subfield utility on 090 $a: the 050/055 $a and $b are joined with a "
                     "space (e.g. QA76.73 .L88 2020), then each row is applied in order, so MarcEdit expressions can be "
                     "pasted as they are ($1 for groups; type spaces as spaces). Extra spaces are removed at the end. "
                     "The result is the 090 $a and the holding's 852 $h."),
        Setting("shelving_scheme", "Shelving scheme (852 1st indicator)", "choice",
                choices=((" ", "No information"), ("0", "Library of Congress"), ("1", "Dewey"),
                         ("2", "National Library of Medicine"), ("8", "Other scheme"))),
        Setting("material_type", "Item material type", "text", help="Alma code or name, e.g. BOOK or Book."),
        Setting("item_policy", "Item policy", "text", help="Empty for none."),
        Setting("require_barcode", "Every item needs a barcode", "flag",
                help="When unticked, an item without a barcode gets one from Alma (if Alma is set up to make them)."),
        Setting("statistics_note_1", "Item statistics note 1", "text",
                help="A short code to find these items in reports. NLMO2A (NLM's “OCLC to Alma”) until UAL "
                     "chooses its own."),
        Setting("receiving_date", "Set the item's receiving date", "flag",
                help="To the date chosen on the form; the day of the run if none is chosen."),
    ),
    starting={
        "UAL": {
            "languages": ["eng"],
            "levels": [{"levels": ["_", "I", "L", "1"], "points": 100}, {"levels": ["M"], "points": 90},
                       {"levels": ["8"], "points": 80}],
            "agencies": [{"agencies": ["DLC", "NLC", "NLM", "BL"], "points": 50}],
            "field_points": [
                {"tags": ["042"], "ind1": [], "ind2": [], "subfield": "a", "test": "is",
                 "values": ["pcc", "lccopycat", "nlc"], "points": 50},
                {"tags": ["050", "055"], "ind1": [], "ind2": [], "subfield": "", "test": "", "values": [],
                 "points": 20},
            ],
            "tie_break": "most_fields",
            "max_candidates": 20,
            "isbn_10_13": True,
            "removals": [
                {"tags": ["019", "029", "090", "263", "506", "530", "653", "69X", "856", "9XX"], "ind1": [],
                 "ind2": [], "subfield": "", "test": "", "values": []},
                {"tags": ["5XX"], "ind1": [], "ind2": [], "subfield": "5", "test": "has", "values": []},
                {"tags": ["6XX"], "ind1": [], "ind2": ["1", "2", "3", "4"], "subfield": "", "test": "", "values": []},
                {"tags": ["6XX"], "ind1": [], "ind2": ["7"], "subfield": "2", "test": "is not",
                 "values": list(GENRE_CODES)},
            ],
            "callnumber_sources": ["050", "055"],
            "callnumber_next_ranges": ["PR9180-9199.4", "PQ3900-3919.3", "F1001-1145.2"],
            "callnumber_replacements": [{"find": r" \.", "replace": " "},
                                        {"find": r"(\.)([A-Z])", "replace": " $2"},
                                        {"find": r"([A-Z]{1,})(.*)", "replace": "$1 $2"}],
            "existing": "skip",
            "local_note_code": "CaAEU",
            "shelving_scheme": "0",
            "material_type": "BOOK",
            "item_policy": "",
            "require_barcode": True,
            "statistics_note_1": "NLMO2A",
            "receiving_date": True,
        },
    },
)
