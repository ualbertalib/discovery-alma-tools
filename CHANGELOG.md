# Changelog

Alma Tools releases (`alma_tools/` and `web/`). NLM's original scripts in the other folders are not versioned here.
Each release is a git tag (`v0.1.0`); the server installs a tag with `requirements.lock` (see docs/server-installation.md).
An entry says when `.env` needs a new or changed setting.

## 0.1.5 (2026-12-22)

Additions and answers from the UAL cataloguer (2026-12-22). No `.env` changes. These are new **starting values**
for the UAL rules: if a server already has a saved `runs/rules.json`, its saved UAL profiles keep their old values
until someone changes them on the Rules page.

- **Bib Validator (UAL rules):** 6XX with 2nd indicator 3 are removed; 2nd indicator 1 (LC children's headings) is
  accepted and no longer removed; 69X are kept when they have $5 CaAEU; 655 _7 accepts the RBMS codes rbbin, rbgenr,
  rbpap, rbpri, rbprov, rbpub, rbtyp; 600/610/611/630/647/648/650/651 _7 are removed whatever their $2, and 656/657 _7
  are kept. New check: a 655 with 1st indicator blank and more than one $a.
- **The cataloguer's "if … then …" checks** (books only, Leader/06 a or t), as UAL starting values: 008/24-27 m ↔ 655
  "Academic theses" and a 502; b ↔ 504; 6 ↔ 6XX $v containing "comic"; 008/18-21 a → 300 $b; b ↔ 300 $b containing
  "map"; 008/22 a, b, c, d or j → 6XX $v containing "juvenile". Places in these checks can use X for any digit
  (e.g. 6XX $v).
- **OCLC to Alma (UAL rules):** 042 is worth 50 points (was 30); ISBN-10 and -13 count as the same number; 6XX with
  2nd indicator 1, 2, 3 or 4 and all 69X are removed from WorldCat records; the holding's shelving scheme is 0
  (Library of Congress).
- **590 local note:** Book, Journal and eBook batch have a Local note (590 $a) field and the Print batch a 590 column;
  the record gets `590 __ $a <text> $5 CaAEU` (the $5 is a rules setting).
- **Receiving date** can be chosen (form field; Print batch column), otherwise the day the item is created.
- **Call numbers (OCLC to Alma):** built as UAL does in MarcEdit: the 050/055 $a and $b joined with a space, then
  UAL's three find-and-replace steps (now the UAL starting values), all in 090 $a; the holding gets the whole call
  number in 852 $h (no $i). The find-and-replace list now works on that $a text, not on the whole field line. An 050
  in PR9180-9199.4, PQ3900-3919.3 or F1001-1145.2 gives way to the 055 (a new Rules setting). Records with no 050/055,
  or no $b, are still created and are flagged (on the page, and in a Check column in the Print batch's sheets).
- **Already in Alma:** still skipped and reported by default. A rules profile can instead add the holding and item to
  the existing record, on its holding for the same library and location if it has one.

## 0.1.4 (2026-12-18)

- **Records linked to the Community Zone** (e.g. from SFX) are no longer offered for saving: Alma answers "saved" to
  changes to them but keeps nothing. The Bib Validator still shows the corrections that would be needed and explains
  why there's no save button; the spreadsheet tools skip them.
- **After every save**, the Bib Validator and the spreadsheet tools check that Alma's copy of the record has the
  changes, and say so (in red, listing them) if it doesn't. The audit log records any changes Alma didn't keep.
- No `.env` changes.

## 0.1.3 (2026-12-17)

- **`ALMA_ACCESS=ad` is now the default:** an Active Directory group in Apache decides who gets in, and the Users page
  is off. Apache must `Require ldap-group` for the Alma Tools folder; with `Require valid-user` alone, every campus
  account would get in.
- `.env`: `ALMA_ACCESS=ad` (default). **A server without the AD group in Apache must set `ALMA_ACCESS=list`.**

## 0.1.2 (2026-12-17)

- **One Alma environment per server.** UAL runs a test server (`https://lsp-test.library.ualberta.ca/alma-tools`,
  Sandbox) and a production server (`https://lsp.library.ualberta.ca/alma-tools`, Production). Each `.env` has only its
  own key; Alma Tools refuses to start if both are set. No form asks for the environment any more, so nobody can change
  the wrong one, and the production server's header is red on every page.
- **Removed:** Copy Bib to Sandbox, Copy Authority to Sandbox and Copy Authority to Production. They need both keys on
  one server.
- `ALMA_REGION` now defaults to `ca` (UAL's Alma is hosted in Canada).
- The terminal's `--environment` option is gone; a run uses the server's environment.
- `.env`: **on the production server, remove `ALMA_SANDBOX_KEY`; on the test server, remove `ALMA_PRODUCTION_KEY`.**
  Set `ALMA_REGION=ca` if it isn't already.

## 0.1.1 (2026-12-17)

- **Active Directory access:** `ALMA_ACCESS=ad` in `.env` lets in everyone Apache lets through, for when an AD group
  on the Alma Tools folder decides who gets in; the Users page is then switched off. The default (`list`) is unchanged.
- The refusal page now shows the name Apache passed, to copy into `ALMA_OWNERS` or the Users page exactly.
- `.env`: optional `ALMA_ACCESS` (`list` or `ad`, default `list`).

## 0.1.0 (2026-12-17)

First release, for a pilot in the Alma Sandbox.

- **Tools (17):** Basic Connection, Record Download, Bib Validator, Unique Title Search, URL Redirect, Ceased Title,
  Title Change, ISSN Update, Frequency Change, Batch Alma Sets, Copy Bib to Sandbox, Copy Authority to Sandbox,
  Copy Authority to Production, OCLC to Alma (Book, Journal, eBook batch, Print batch).
- **Changing records:** tools that change Alma show the changes first, save only when the person who checked
  confirms, refuse records that changed since the check, and record every write in `runs/audit.log`.
- **Environments:** only the environments with an API key are offered; a SANDBOX / PRODUCTION banner shows which
  one a page is about. Each key is checked against Alma's own record of its environment.
- **Users:** owners in `.env` (`ALMA_OWNERS`); admins and users managed on the Users page.
- **NLM-specific steps** are options, off by default; UAL's cataloguers decided which rules apply here (December 2026),
  as below.
- **Rules page:** the Bib Validator's and the OCLC tools' rules are settings staff change themselves, in named profiles
  (default "UAL"), with history and restore. Stored in `runs/rules.json` and `runs/rules_history/`.
- **Bib Validator:** the UAL profile by default (NLM-only checks off, 999 ignored, 040 $b reported, subject and genre
  indicator checks, required vocabularies, "if … then …" checks, field removals); NLM's rules unchanged as a choice.
- **OCLC to Alma:** scoring, languages, field removals and the 090 call number come from the rules; ISBN qualifiers are
  ignored; a holding is only made with an item (barcode, library, location, material type, item policy, statistics
  note, receiving date), checked with Alma first and undone if the item fails. The old shelving-scheme field is gone.
- **OCLC to Alma – Print batch:** one row per book, with its barcode, library and location.
- **Serials tools** changed as the Serials cataloguers asked: no NLM options; `[2015]-` closes as `[2015]-2024`;
  008/23 o counts as online; ISSN Update keeps one 022 and puts the linking ISSN in 023 0_ and the other format's
  ISSN in 776; Frequency Change has new six-to-eight and nine-to-12 issues a year rows (replacing NLM's six and
  10/11/12 rows) and no longer adds 515 notes, so its spreadsheet loses the Continuous Publication and Note
  Override columns.
- **Switching a tool off for a while:** `Tool.paused` hides and refuses a tool (none are paused now).
- **Library versions** are locked in `requirements.lock`.

`.env` settings: `ALMA_SANDBOX_KEY`, `ALMA_PRODUCTION_KEY`, `ALMA_OWNERS` (required), and optionally
`ALMA_REGION`, `ALMA_KEY_CHECK_HOURS`, `ALMA_SRU_URL_*`, `OCLC_*` (see `.env.example`). `ALMA_ENABLE_PAUSED_TOOLS` is
for developers only, never on the server.
