# Developer guide

## How it fits together

```
browser ──> web/*.php (Apache + campus SSO) ──proc_open──> python -m alma_tools ... ──> Alma API
                 │                                                │
                 └──────────── reads ── runs/<run>/ <── writes ───┘
```

- **`alma_tools/`** (Python) does all the work: forms are checked, Alma is called, and results are written here. It's the only part that reads `.env` (the API keys).
- **`web/`** (PHP) only signs people in, shows forms, starts Python and shows what Python wrote. It's adapted from csu-textbook-adoptions, and Apache serves only this folder.
- **`runs/`** holds one folder per run, plus `audit.log`. It's outside `web/`, and git ignores it. See the docstring at the top of `alma_tools/runs.py` for its layout.
- NLM's original scripts in the other folders are left untouched, as a reference and so that NLM's updates can still be merged. New work goes in `alma_tools/` and `web/`.

A run, start to finish:

1. `tool.php` posts the form and calls `python -m alma_tools new <tool> --user U --set field=value --file field=/staged/path`. Python checks every field against the tool's `fields`, including whether this user may use the chosen environment. It then makes the run folder, copies the uploads in, and prints `{"run": name}` or `{"errors": {...}}`.
2. `start_step()` in `lib.php` starts `python -m alma_tools run <name> --step run --user U` in the background (`setsid -f`). Its output goes to `run.log`, and its exit code to `run.log.exit`.
3. `run.php` reads `run.status.json` and `run.result.json` and reloads itself every 2 seconds while the run is going.
4. A result can offer **actions**, such as the Bib Validator's `apply`. `action.php` starts them the same way, with `--step apply`. Before doing anything, Python checks that the action was offered, by this run, to this user, once.

Python checks every permission itself, so the PHP pages are never the only safeguard.

**Key check:** `ctx.client()` doesn't return a client until Alma confirms that the key belongs to the chosen environment (`alma_tools/keycheck.py`, using `environment_type` from `GET conf/general`). So every tool that talks to Alma through `ctx.client()` is protected, including actions like `apply`. A successful check is reused for `ALMA_KEY_CHECK_HOURS` (default 24) if the key's fingerprint (a SHA-256 of the API address and key, never the key itself) is unchanged. A changed key is checked on the next run, and failed checks are never reused. The result is saved in the step's status (shown on the run page) and in `runs/key_check.json` (shown on the menu). Alma reports `"sandbox"` for a Sandbox key (confirmed against UAL's sandbox on 2026-12-08). Production is expected to report `"production"`, but that hasn't been seen yet; any other value stops the run and shows what Alma said. URL Redirect doesn't use `ctx.client()`, because it only adds the key to Alma API URLs a spreadsheet already contains.

## Working on your computer

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q tests                 # all tests, including 120 Bib Validator regression cases
.venv/bin/python -m pytest -q tests -k bib_validator_check_then_apply    # one test
```

**Against a fake Alma (no API key needed):**

```bash
.venv/bin/python dev/fake_alma.py                   # terminal 1: fake Alma on port 8098
ALMA_DEV_USER=$USER ALMA_RUNS_DIR=/tmp/alma-runs ALMA_SANDBOX_KEY=fake \
  ALMA_API_BASE=http://127.0.0.1:8098/almaws/v1 \
  php -S 127.0.0.1:8099 -t web                      # terminal 2: open http://127.0.0.1:8099
```

The fake Alma serves the test records as MMS IDs `990000000000001`…`990000000000120`. For example, `990000000000005` has one automatic fix (an 041 indicator). Add `ALMA_PRODUCTION_USERS=$USER` to see the Production choice.

**Against the real Alma Sandbox:** copy `.env.example` to `.env`, add `ALMA_SANDBOX_KEY`, and start PHP with only `ALMA_DEV_USER=$USER php -S 127.0.0.1:8099 -t web`.

`ALMA_DEV_USER` stands in for campus sign-in. Never set it on the server.

**From the terminal**, with the same checks and run folders:

```bash
.venv/bin/python -m alma_tools                                  # list the tools
.venv/bin/python -m alma_tools bib_validator --mms-id 99...     # run one; each tool has --help
.venv/bin/python -m alma_tools run <run name> --step apply      # an action it offered
```

## Adding a tool

1. Write the logic in `alma_tools/tools/<slug>.py` as a `Tool` subclass (see `alma_tools/registry.py`, and `basic_connection.py` for the smallest example):
   - `fields`: the form. The types are `text`, `mms_id`, `number`, `select`, `checkbox` and `file` (with `accept="xlsx"` or similar). The page and the terminal options are built from these. Don't add an `environment` field: set `uses_alma = True` and it's added for you.
   - `run(ctx)`: do the work and return a `Result` (summary, sections, files in `ctx.output_file(...)`). Use `ctx.client()` for Alma, and `ctx.log()` for progress lines. Raise `ToolError("message")` for problems the person should see.
   - **Tools that change Alma:** set `writes_to_alma = True`. `run` must only read and show the planned changes, then offer an action (`result.action("apply", ...)`, listed in `actions = ("apply",)`). The action method re-reads the record and refuses if it changed since the check (see `bib_validator/tool.py`), and records the write with `runs.audit(..., event="alma_write")`.
2. Add it to `all_tools()` in `registry.py`.
3. Add tests to `tests/` with Alma mocked (`responses`). `tests/test_tools.py` has examples.
4. Describe it for staff in `docs/staff-guide.md`.

No PHP changes are needed.

## Conventions

- Keep NLM's folders unchanged. Port the logic into `alma_tools/`, then fix it there.
- Never put a value from the browser into a path or a shell command. Run names are checked against `RUN_RE` / `RUN_NAME_RE`, and commands are passed to `proc_open` as arrays.
- In MARC, 008 byte numbers start at 0, so 008/31 is `text[31]`. Some comments in the validator engine say "character 31" for `text[30]`.

## The Bib Validator engine

`alma_tools/tools/bib_validator/engine/` is NLM's validation and correction code, copied with only its imports changed. Error message strings link a rule to its fix: `validate_marcxml_record()` reports a message, and `route_marc_error()` looks for the same text. If you change a message in one, change it in the other, and update `tests/bib_validator_regression/cases.json`.

`cases.json` records the engine's behaviour as of 2026-12-08. It isn't a cataloger-approved standard, so a failing case means behaviour changed and someone should look at it. When a change is intentional, update the case. The rules are NLM practice; which ones apply locally is waiting on a cataloger's review.
