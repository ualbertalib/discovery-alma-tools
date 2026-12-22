# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

This is the University of Alberta Library's fork (`origin` = `ualbertalib/discovery-alma-tools`) of NLM's [`NIH-NLM/nlm-discovery-alma-tools`](https://github.com/NIH-NLM/nlm-discovery-alma-tools). There is no `upstream` remote configured. All history before the fork is NLM's, so the cataloging rules encode NLM practice. Questions about why a rule exists belong upstream, while deciding whether a rule applies here is a local cataloger's call.

The fork has two parts:

- **Alma Tools** (`alma_tools/`, `web/`, `tests/`, `docs/`, `dev/`): UAL's web app. Staff use a browser menu of tools, and the tool logic is refactored out of NLM's scripts. **All new work goes here.**
- **NLM's original scripts** (every folder with spaces in its name): standalone scripts, kept unchanged as a reference and so NLM's updates can still be merged. Don't add features there; port the logic into `alma_tools/` and fix it there.

## Alma Tools web app

The pattern is copied from the team's `~/dev/Alma/csu-textbook-adoptions`. The Python package does all the work, and thin PHP pages (Apache + campus SSO via `REMOTE_USER`) run it with `proc_open`. `docs/developer-guide.md` covers the architecture, local setup and how to add a tool. Read it before changing anything here.

```bash
.venv/bin/pip install -r requirements.lock -r requirements.txt   # tested versions + test tools
.venv/bin/python -m pytest -q tests                      # all tests (incl. 120 Bib Validator regression cases)
.venv/bin/python -m pytest -q tests -k <name>            # one test
.venv/bin/python -m alma_tools                           # list tools; `<tool> --help` to run one from the terminal
.venv/bin/python dev/fake_alma.py                        # fake Alma on :8098 (both environments, SRU, sets...)
.venv/bin/python dev/fake_oclc.py                        # fake WorldCat on :8097
# then php -S with the env vars in docs/developer-guide.md ("Against a fake Alma and a fake WorldCat")
for f in web/*.php; do php -l "$f"; done
```

Key points that span several files:
- **The `python -m alma_tools` CLI is the contract between PHP and Python:** `describe` (JSON manifest of tools and form fields), `new` (validate the form, create a run folder), and `run <name> --step run|<action>`. PHP builds forms from the manifest, so adding a tool needs no PHP. A tool is a `Tool` subclass (`alma_tools/registry.py`), registered in `all_tools()`.
- **Run folders** (`runs/<YYYYMMDD-HHMMSS>-<tool>-<hex>/`, layout in `alma_tools/runs.py`) are the only shared state. PHP reads `<step>.status.json`, `<step>.result.json`, `<step>.log` and `<step>.log.exit`. The name regex exists twice and must match: `RUN_NAME_RE` in `runs.py` and `RUN_RE` in `web/lib.php`.
- **Python enforces every permission itself.** PHP filtering is a convenience, not the safeguard. That covers who may use Alma Tools at all (default `ALMA_ACCESS=ad`: an AD group in Apache decides, anyone Apache passes is allowed and the Users page is off, so Apache must `Require ldap-group`; with `ALMA_ACCESS=list`: owners in `ALMA_OWNERS`, everyone else in `runs/users.json` via the Users page and `alma_tools/users.py`, nobody listed = nobody gets in, because campus SSO lets every student in), who may manage users (owners and admins; nobody changes owners or themselves), one Alma environment per server (both keys set = refused at startup; no environment choice anywhere), plus actions only by the run's creator, only if offered, and only once.
- **Tools that write to Alma** set `writes_to_alma = True`. `run` only reads and shows the planned diff, then offers an action. The action re-fetches the record, refuses if it changed since the check, logs an `alma_write` audit event, and then checks Alma's returned copy actually has the changes (`marc.unkept_changes`): Alma answers 200 for a PUT to a Community Zone-linked bib but keeps nothing. CZ-linked bibs (`marc.linked_zone`) get no save action (Bib Validator) or are skipped (`batch.Book.record`).
- **Key check:** `ctx.client()` (`registry.py`) refuses to hand out a client until Alma's `GET conf/general` reports an `environment_type` that matches the server's environment (`keycheck.py`). Always get Alma clients through `ctx.client()`, never by building `AlmaClient` in a tool. A successful check is cached in `runs/key_check.json` for `ALMA_KEY_CHECK_HOURS` (default 24), keyed by a fingerprint of the key, so a changed key is re-checked at once. Keys therefore need Configuration read-only permission. `"sandbox"` is confirmed; `"production"` is assumed until a Production key is set up.
- **Releases:** the server installs a git tag (`vX.Y.Z`) with `requirements.lock` (exact tested versions, like `composer.lock`; a test checks `.venv` matches it). Bump `__version__` in `alma_tools/__init__.py` and `CHANGELOG.md` together. Each PHP app on the shared host needs its own session cookie name (`session_name` in `web/config.php`).
- Only Python reads `.env`. PHP passes `ALMA_RUNS_DIR` to Python so the two always agree on where runs live.
- **Spreadsheet edit tools** subclass `batch.BatchTool` (`edit_row` changes records in place via `book.record(mms_id)` and `marcedit.py`); `batch.py` does plan → apply, the changed-since-plan check, audit and result sheets. Shared serials edits are in `serials.py`.
- **One environment per server** (decided 2026-12-17): UAL runs a test server (`lsp-test.library.ualberta.ca/alma-tools`, `ALMA_SANDBOX_KEY` only) and a production server (`lsp.library.ualberta.ca/alma-tools`, `ALMA_PRODUCTION_KEY` only). `load_settings` refuses both keys; forms have no environment field; `ctx.client()` and `ctx.sru_url()` take no environment. NLM's Move/Copy tools were removed for this reason (in git history before v0.1.2).
- **SRU** (catalog search) address comes from the key check (`keycheck.sru_url`) unless `ALMA_SRU_URL_<ENV>` is set. UAL's Sandbox has SRU on; Production didn't (HTTP 400 on 2026-12-08). **OCLC** tools (`oclc.py`, `uses_oclc = True`) need `OCLC_CLIENT_ID` / `OCLC_CLIENT_SECRET`; none exist yet.
- **Rules page** (`alma_tools/rules.py`, `web/rules.php`): cataloguing rules staff edit themselves, in areas (`bib_validator` in `tools/bib_validator/ual.py`, `oclc` in `oclc_rules.py`) with named profiles, stored in `runs/rules.json` with versioned history. Tools read them with `ctx.rules(area)` (snapshotted into the run) and offer the profile with `profile_field()` in `form_fields()`. Shared field-rule/condition matching is in `fieldrules.py`. The Bib Validator's engine stays NLM's; `ual.py` filters and extends it.
- **Paused tools:** `Tool.paused = "why"` hides and refuses a tool (none are paused now; the serials tools were until the Serials cataloguers' review); `ALMA_ENABLE_PAUSED_TOOLS=1` shows them for developers and tests.
- **OCLC holdings** are only created together with an item (`items.py`), checked against Alma's conf first, and the holding is deleted again if the item fails. The 090 is built from 050/055 $a+$b with the rules' find-and-replace on that text (`oclc.call_number`) and goes whole into 852 $h. A number already in Alma is skipped, unless the rules' `existing` setting is `add`: then the item goes on the existing bib's holding for that library/location (`items.existing_holding`), or a new one; the bib isn't changed.
- **NLM-only practice** in ported tools (995 stamps, 035 $9, MEDLINE, 988, local 9XX, NLM's OCLC field removals) is an opt-in checkbox, off by default, pending a cataloger's review. Each tool module's docstring lists how it differs from NLM's script.

## NLM's original scripts

They are a public collection of standalone Python scripts for Ex Libris Alma workflows, aimed at librarians and cataloging staff, not developers. There is no top-level package, build system, linter config, or CI for them. Each tool lives in its own folder (folder names contain spaces, so always quote paths) with its own `README.md`, and runs on its own. The root `README.md` holds the tool index, and each area folder (`Alma Automation/`, `OCLC to Alma/`, etc.) has an index README too.

When you add, move, or rename a tool, update its own README, the area README, and the **Tool Index** in the root `README.md`.

### Conventions across NLM's scripts

- **`_github.py` suffix**: these are public-share versions of scripts that were originally built inside an internal Django app (form/view integrations). Each one runs alone (`python <script>_github.py`), with heavy plain-language comments for non-programmer readers. Keep that teaching style when you edit them.
- **API keys never go in code.** Scripts hold placeholders such as `API_KEY = "your_api_key_here"` or `open(r"your_file_path_here.txt")`, often with a commented-out key-file reader. Key files use the format in `alma_api_keys_github.txt` / `oclc_api_keys_github.txt` (`alma_sandbox_key = "..."`, `alma_production_key = "..."`). Only commit `*_github.txt` templates or `.env.example`, never real key files.
- **Sandbox first.** Tools default to the Alma sandbox key. Production-touching workflows (for example `Alma Testing/Move_Authority_Sandbox_to_Prod`) are deliberate, so don't switch a script's default environment.
- Many tools include NLM-specific MARC rules (035 $9 NLM Unique IDs, MeSH 655 terms, local 9XX fields), and the READMEs tell other libraries how to adapt them. Keep that adaptation guidance accurate when you change rules.
- Input is usually a CSV/XLSX template that sits beside the script (for example `ISSN.csv`, `frequency_changes_template.csv`).
- Dependencies are per tool. `requirements.txt` exists only under `OCLC to Alma/*` (`pip install -r requirements.txt` from that folder). The other tools mostly need `requests`, plus `openpyxl`/`pandas` where spreadsheets are used.

### Bib Validator (`Alma Validation/Bib Validator/`)

This is the most complex tool. Its engine (`bib_marc_validator/`) has been copied into `alma_tools/tools/bib_validator/engine/` with relative imports, and its regression cases are in `tests/bib_validator_regression/` (`cases.json` + `inputs/`). **Make changes in the `alma_tools` copy.** The notes below about the original also apply to the copy.

- `bib_validator_cli.py` is the user entry point. It fetches a bib by MMS ID from the Alma API, validates it, and optionally PUTs the corrections back.
- The real code is the `bib_marc_validator/` package. `validate_marcxml_record()` in `bib_validator.py` returns error messages. `bib_xml_corrections.py` maps each error message to a fix (`route_marc_error` / `correct_marc_error`), and the CLI decides "auto-correctable" by whether a fix exists. Error message strings are therefore the contract between the validator and the corrections, so if you change a message, update the matching correction and the regression expectations.
- `bib_validator.py`, `bib_xml_corrections.py`, `xml_helpers.py`, and `xml_formatters.py` at the tool root are currently byte-identical copies of the package versions, so keep both in sync when you edit.
- Package modules import absolutely (`from bib_marc_validator.xml_helpers import ...`), so the `Bib Validator/` folder must be on `sys.path`.

#### Regression tests (original copy)

`bib_marc_validator/tests/marc_correction_tests.py` (pytest, parametrized) reads `tests/regression tests/test libraries/default.json` using paths relative to `bib_marc_validator/`. For each input XML in `xml test inputs/`, it checks the errors before correction, the errors left after correction, and the errors solved. Run it from inside `bib_marc_validator/` with both that folder and its parent on the path:

```bash
cd "Alma Validation/Bib Validator/bib_marc_validator"
PYTHONPATH=".:.." python -m pytest tests/marc_correction_tests.py
# single case:
PYTHONPATH=".:.." python -m pytest tests/marc_correction_tests.py -k S0001_01
```

The test follows the same steps as `create_regression_test.py`: `add_id_to_each_tag`, then validate as `"indexcat"` → `route_marc_error` → validate as `"regular"`. `validate_marcxml_record` returns `(should_validate, errors)`. Errors can be dicts that carry random per-run UUIDs, so the test compares only the error message text.

The expected results in `default.json` were regenerated from the code on 2026-12-08. They record the current behaviour, not cataloger-approved correctness. They store plain message strings, while new entries from `create_regression_test.py` still store dicts with ids. The test accepts both. When a rule change is intentional, update the affected entries. When a test fails unexpectedly (including after pulling NLM changes), treat it as a behaviour change to investigate.

MARC 008 byte numbers start at 0, so 008/31 is `controlfield.text[31]`. Several code comments say "character 31" for `text[30]`, which is easy to misread.

To add a regression case, run `python create_regression_test.py` from `bib_marc_validator/`. It prompts for an XML file, runs validation and correction, and if you answer `y` it writes the output XML to `xml test outputs/` and adds an entry to `default.json`.

### OCLC to Alma (`OCLC to Alma/`)

`- Book` and `- Journal` each have a workflow script (`book_workflow.py` / `journal_workflow.py`) and a `src/shared/` package (`oclc_service.py`, `oclc_token_manager.py`, `constants.py`, `marc_country_mapping.py`). The `src/shared/` packages are separate copies, not a shared library, so a fix in one may need to be made in the other. `- Book batch` is a self-contained single script (`ebook_batch_workflow.py`) configured through `.env` (see `.env.example`).

### Instructional videos

Some tool folders ship an `.mp4` with a matching `.html` player page in the same folder. The pages are served via GitHub Pages at `https://nih-nlm.github.io/nlm-discovery-alma-tools/<url-encoded path>`. The pattern is:
- The HTML uses a relative `<video src="...mp4">` and includes navigation links back to the tool folder and the repo on GitHub.
- The tool's README has an "Instructional Video" section that links the Pages URL for in-browser viewing and gives offline instructions (download both the HTML and MP4 into one folder).
- The root README links the video under the relevant tool.
