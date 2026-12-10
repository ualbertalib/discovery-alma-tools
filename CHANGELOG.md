# Changelog

Alma Tools releases (`alma_tools/` and `web/`). NLM's original scripts in the other folders are not versioned here.
Each release is a git tag (`v0.1.0`); the server installs a tag with `requirements.lock` (see docs/server-installation.md).
An entry says when `.env` needs a new or changed setting.

## 0.1.0 (not tagged yet)

First release, for a pilot in the Alma Sandbox.

- **Tools (16):** Basic Connection, Record Download, Bib Validator, Unique Title Search, URL Redirect, Ceased Title,
  Title Change, ISSN Update, Frequency Change, Batch Alma Sets, Copy Bib to Sandbox, Copy Authority to Sandbox,
  Copy Authority to Production, OCLC to Alma (Book, Journal, eBook batch).
- **Changing records:** tools that change Alma show the changes first, save only when the person who checked
  confirms, refuse records that changed since the check, and record every write in `runs/audit.log`.
- **Environments:** only the environments with an API key are offered; a SANDBOX / PRODUCTION banner shows which
  one a page is about. Each key is checked against Alma's own record of its environment.
- **Users:** owners in `.env` (`ALMA_OWNERS`); admins and users managed on the Users page.
- **NLM-specific steps** are options, off by default, until a UAL cataloger reviews them.
- **Library versions** are locked in `requirements.lock`.

`.env` settings: `ALMA_SANDBOX_KEY`, `ALMA_PRODUCTION_KEY`, `ALMA_OWNERS` (required), and optionally
`ALMA_REGION`, `ALMA_KEY_CHECK_HOURS`, `ALMA_SRU_URL_*`, `OCLC_*` (see `.env.example`).
