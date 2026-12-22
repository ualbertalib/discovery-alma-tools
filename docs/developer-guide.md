# Developer guide

## How it fits together

```
browser ──> web/*.php (Apache + campus SSO) ──proc_open──> python -m alma_tools ... ──> Alma API
                 │                                                │
                 └──────────── reads ── runs/<run>/ <── writes ───┘
```

- **`alma_tools/`** (Python) does all the work: forms are checked, Alma is called, and results are written here. It's the only part that reads `.env` (the API keys).
- **`web/`** (PHP) only signs people in, shows forms, starts Python and shows what Python wrote. It's adapted from csu-textbook-adoptions, and Apache serves only this folder. Pages: `index.php` (tool menu), `tool.php` (a form), `run.php` (a run), `runs.php` (recent runs), `rules.php` (the Rules page), `users.php`, `keys.php` (API key status), `help.php`, plus `action.php` and `download.php`. `page_start()` in `lib.php` prints the header menus and the SANDBOX/PRODUCTION banner (`env_banner()`); on a form with an environment choice, CSS (`:has()`) shows the banner for the option chosen.
- **`runs/`** holds one folder per run, plus `audit.log`. It's outside `web/`, and git ignores it. See the docstring at the top of `alma_tools/runs.py` for its layout.
- NLM's original scripts in the other folders are left untouched, as a reference and so that NLM's updates can still be merged. New work goes in `alma_tools/` and `web/`.

A run, start to finish:

1. `tool.php` posts the form and calls `python -m alma_tools new <tool> --user U --set field=value --file field=/staged/path`. Python checks every field against the tool's `fields`, and whether this user may use Alma Tools; the run uses the server's one environment (nobody chooses it). It then makes the run folder, copies the uploads in, and prints `{"run": name}` or `{"errors": {...}}`.
2. `start_step()` in `lib.php` starts `python -m alma_tools run <name> --step run --user U` in the background (`setsid -f`). Its output goes to `run.log`, and its exit code to `run.log.exit`.
3. `run.php` reads `run.status.json` and `run.result.json` and reloads itself every 2 seconds while the run is going.
4. A result can offer **actions**, such as the Bib Validator's `apply`. `action.php` starts them the same way, with `--step apply`. Before doing anything, Python checks that the action was offered, by this run, to this user, once.

Python checks every permission itself, so the PHP pages are never the only safeguard.

**Key check:** `ctx.client()` doesn't return a client until Alma confirms that the key belongs to the server's environment (`alma_tools/keycheck.py`, using `environment_type` from `GET conf/general`). So every tool that talks to Alma through `ctx.client()` is protected, including actions like `apply`. A successful check is reused for `ALMA_KEY_CHECK_HOURS` (default 24) if the key's fingerprint (a SHA-256 of the API address and key, never the key itself) is unchanged. A changed key is checked on the next run, and failed checks are never reused. The result is saved in the step's status (shown on the run page) and in `runs/key_check.json` (shown on the menu). Alma reports `"sandbox"` for a Sandbox key (confirmed against UAL's sandbox on 2026-12-08). Production is expected to report `"production"`, but that hasn't been seen yet; any other value stops the run and shows what Alma said. URL Redirect doesn't use `ctx.client()`, because it only adds the key to Alma API URLs a spreadsheet already contains.

**Catalog search (SRU):** Alma's REST API can't search by title or ISBN, so Unique Title Search and the OCLC tools' duplicate check use Alma's SRU service. Its address is built from the key check's answer: `<alma_url>view/sru/<institution code>` (`keycheck.sru_url`), unless `ALMA_SRU_URL_<ENVIRONMENT>` is set. SRU only works once an Alma administrator has added an SRU integration profile. UAL's Sandbox has SRU on (since 2026-12-08); Production answered HTTP 400 (not turned on) that day, so `sru.py` explains that in its error.

**Rules (`alma_tools/rules.py`):** cataloguing rules that staff change on the Rules page instead of in the code. An *area* (`Area`: the Bib Validator's in `tools/bib_validator/ual.py`, the OCLC tools' in `oclc_rules.py`) lists its `Setting`s (text, codes, number, choice, flag, options, or a table of `Column`s) and its starting values. Values live in named profiles in `runs/rules.json`; every change is versioned in `runs/rules_history/`, audited (`event="rules"`) and refused if the page was out of date (`base_version`). `rules.php` builds its forms from `rules show`, so a new setting needs no PHP. A tool adds the profile choice with `profile_field(settings, area)` in `form_fields()`, and reads `ctx.rules(area)`, which snapshots the values into the run so its check and its action use the same rules. `fieldrules.py` has the shared "field rule" (tag with X wildcards, indicators, subfield test) and "condition" (Leader/06, 008 positions, a field's subfield) used in tables. To add a setting: add it to the area with a starting value in each built-in profile, use it in the tool, and add a test; saved profiles without it get the starting value.

**Holdings and items (`items.py`):** the OCLC tools make a holding only together with an item. Library, location, material type and item policy are checked against Alma's configuration (`AlmaCodes`: `conf/libraries`, its locations, and the `PhysicalMaterialType` / `ItemPolicy` code tables), and the barcode with `GET items?item_barcode=`. `create()` deletes the holding again if the item fails.

## Releases and library versions

`requirements.txt` says which library versions are acceptable; `requirements.lock` records the exact ones tested, like `composer.lock`. The server installs the lock file. A test fails if your `.venv` doesn't match it. To upgrade a library: install the newer version in `.venv`, run the tests, then rebuild `requirements.lock` as its header explains.

To release: set `__version__` in `alma_tools/__init__.py`, add a `CHANGELOG.md` entry (say if `.env` needs a new setting), merge, then tag `main` (`git tag v0.1.0 && git push origin v0.1.0`) and make a GitHub Release from the tag with the changelog entry. The version is shown at the foot of every page and by `python -m alma_tools --version`.

## Working on your computer

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock -r requirements.txt   # tested versions + test tools
.venv/bin/python -m pytest -q tests                 # all tests, including 120 Bib Validator regression cases
.venv/bin/python -m pytest -q tests -k bib_validator_check_then_apply    # one test
```

**Against a fake Alma and a fake WorldCat (no keys needed):**

```bash
.venv/bin/python dev/fake_alma.py                   # terminal 1: fake Alma on port 8098
.venv/bin/python dev/fake_oclc.py                   # terminal 2: fake WorldCat on port 8097
ALMA_DEV_USER=$USER ALMA_OWNERS=$USER ALMA_RUNS_DIR=/tmp/alma-runs \
  ALMA_SANDBOX_KEY=fake ALMA_PRODUCTION_KEY=' ' \
  ALMA_API_BASE=http://127.0.0.1:8098/almaws/v1 \
  OCLC_CLIENT_ID=fake OCLC_CLIENT_SECRET=fake OCLC_REQUEST_DELAY=0 \
  OCLC_API_BASE=http://127.0.0.1:8097/worldcat OCLC_TOKEN_URL=http://127.0.0.1:8097/token \
  php -S 127.0.0.1:8099 -t web                      # terminal 3: open http://127.0.0.1:8099
```

The fake Alma tells the environments apart by key, as real Alma does (`fake-production` is Production), and keeps a separate copy of the data for each. It has the Bib Validator's test records (MMS IDs `990000000000001`…`990000000000120`; `990000000000005` has one automatic fix), four serials (`…201`–`…204`) for the spreadsheet tools, a holding with items and a portfolio on `…001`, authority `9810000000001`, set `9000001`, and an SRU catalog search. Sample spreadsheets are in `dev/samples/`. The fake WorldCat finds two records for any ISBN or ISSN, except ISBNs ending in 0. The docstrings at the top of both files list everything. To see the production server instead, use `ALMA_SANDBOX_KEY=' ' ALMA_PRODUCTION_KEY=fake-production`. A key that isn't used must be a single space: leaving it out, or setting it empty, doesn't work, because PHP drops empty variables when it starts Python, Python then uses the key from `.env`, and two keys are refused.

**Against the real Alma Sandbox:** copy `.env.example` to `.env`, add `ALMA_SANDBOX_KEY` (and, to try the Users page, `ALMA_ACCESS=list` with yourself in `ALMA_OWNERS`), and start PHP with only `ALMA_DEV_USER=$USER php -S 127.0.0.1:8099 -t web`.

`ALMA_DEV_USER` stands in for campus sign-in. It only works with PHP's own server (`php -S`), and is ignored under Apache.

**From the terminal**, with the same checks and run folders:

```bash
.venv/bin/python -m alma_tools                                  # list the tools
.venv/bin/python -m alma_tools bib_validator --mms-id 99...     # run one; each tool has --help
.venv/bin/python -m alma_tools run <run name> --step apply      # an action it offered
```

## Adding a tool

1. Write the logic in `alma_tools/tools/<slug>.py` as a `Tool` subclass (see `alma_tools/registry.py`, and `basic_connection.py` for the smallest example):
   - `fields`: the form. The types are `text`, `mms_id`, `number`, `select`, `checkbox` and `file` (with `accept="xlsx"` or `"xlsx,csv"`). The page and the terminal options are built from these. Don't add an `environment` field: set `uses_alma = True` and it's added for you.
   - `run(ctx)`: do the work and return a `Result` (summary, sections, files in `ctx.output_file(...)`). Use `ctx.client()` for Alma, `ctx.sru_url()` for the catalog search (`sru.search`), `ctx.oclc()` for WorldCat, and `ctx.log()` for progress lines. Raise `ToolError("message")` for problems the person should see.
   - **Tools that change Alma:** set `writes_to_alma = True`. `run` must only read and show the planned changes, then offer an action (`result.action("apply", ...)`, listed in `actions = ("apply",)`; the method of the same name runs it). The action re-reads what it changes and refuses if it changed since the check (see `bib_validator/tool.py`), and records each write with `runs.audit(..., event="alma_write")`.
   - **Changing bib records from a spreadsheet:** subclass `batch.BatchTool` instead. Give `columns` (`batch.Column`), `option_fields`, and `edit_row(ctx, book, row)`, which changes records in place through `book.record(mms_id)` (helpers in `marcedit.py`) and returns a note or raises `batch.Skip("why")`. Planning, the diff, the re-check, saving, auditing and the result spreadsheets are done for you. `ceased_title.py` is the smallest example.
   - **One environment per server:** each install has one API key (Sandbox on the test server, Production on the production server), and Alma Tools refuses to start with both. A tool can't reach the other environment: `ctx.client()` has no environment argument. That's why NLM's Move tools (copying between environments) aren't ported any more.
   - **Tools that use WorldCat:** set `uses_oclc = True`; runs are refused with a clear message until OCLC is set up.
   - **Switching a tool off for a while** (e.g. waiting for a cataloger's review): set `paused = "why"`. It's hidden and refused, with that message, and its code and tests stay. `ALMA_ENABLE_PAUSED_TOOLS=1` in `.env` offers it again on your computer. No tool is paused at the moment (the serials tools were, until the Serials cataloguers' review in December 2026).
2. Add it to `all_tools()` in `registry.py`.
3. Add tests to `tests/` with Alma mocked (`responses`). `tests/helpers.py` has shortcuts; `tests/test_batch_tools.py` has an in-memory fake Alma (`FakeAlma`) and `tests/test_copy_tools.py` one with two environments.
4. Describe it for staff in `docs/staff-guide.md`, and add what it needs to `dev/fake_alma.py` so it can be tried locally.

No PHP changes are needed.

## Conventions

- Keep NLM's folders unchanged. Port the logic into `alma_tools/`, then fix it there. Each tool's module docstring names the NLM script it replaces and lists the differences.
- NLM-only practice (995 stamps, 035 $9 NLM UIs, MEDLINE checks, local 9XX fields, NLM's OCLC field removals) is a checkbox labelled "(NLM practice)" or "NLM's ...", off by default, until a cataloger decides what applies here. Once they decide, local practice goes on the Rules page (if it may change) or in the code with a comment giving the date and who decided; the NLM code stays for merges (e.g. the serials tools no longer offer NLM's options).
- Never put a value from the browser into a path or a shell command. Run names are checked against `RUN_RE` / `RUN_NAME_RE`, and commands are passed to `proc_open` as arrays.
- In MARC, 008 byte numbers start at 0, so 008/31 is `text[31]`. Some comments in the validator engine say "character 31" for `text[30]`.

## The Bib Validator engine

`alma_tools/tools/bib_validator/engine/` is NLM's validation and correction code, copied with only its imports changed. Error message strings link a rule to its fix: `validate_marcxml_record()` reports a message, and `route_marc_error()` looks for the same text. If you change a message in one, change it in the other, and update `tests/bib_validator_regression/cases.json`.

The engine itself is unchanged: UAL's rules (`ual.py`) filter its messages, adjust its fixes, and add checks and removals after it (`tool.check()`). The **NLM** profile choice runs it exactly as NLM wrote it. The regression cases test the engine alone.

`cases.json` records the engine's behaviour as of 2026-12-08. It isn't a cataloger-approved standard, so a failing case means behaviour changed and someone should look at it. When a change is intentional, update the case. The rules are NLM practice; which ones apply locally is waiting on a cataloger's review.
