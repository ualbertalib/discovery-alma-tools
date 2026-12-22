# Server installation

Alma Tools is installed the same way as csu-textbook-adoptions: Apache serves the PHP pages in `web/` behind campus SSO, and the pages start the Python package as the web server user. The examples assume RHEL/Rocky with Apache (user `apache`). On Debian/Ubuntu the user is `www-data`, and SELinux usually doesn't apply.

**Two servers, one per Alma environment.** UAL installs Alma Tools twice, the same way, with a different `.env`:

| | Test server | Production server |
|---|---|---|
| Address | `https://lsp-test.library.ualberta.ca/alma-tools` | `https://lsp.library.ualberta.ca/alma-tools` |
| `.env` key | `ALMA_SANDBOX_KEY` only | `ALMA_PRODUCTION_KEY` only |

Every run on a server uses its environment: no form asks, the banner says SANDBOX or PRODUCTION, and the production server's header is red. Alma Tools refuses to start if both keys are set. The key check (section 4) stops runs if a key is on the wrong line. Each server keeps its own `runs/`: users, Rules page settings and history, audit log and runs aren't shared. To start production with the rules agreed on the test server, copy `runs/rules.json` across (the history starts again). Install and check a new release on the test server first.

**Requirements:**
- Python 3.10 or newer
- PHP 8.1 or newer, with `proc_open` allowed
- util-linux 2.31+ (for `setsid -f`)
- outbound HTTPS to `api-<region>.hosted.exlibrisgroup.com`; URL Redirect also needs outbound HTTP/HTTPS to the video sites

## 1. Get the code and the Python part

```bash
cd /opt
git clone https://github.com/ualbertalib/discovery-alma-tools.git alma-tools
cd alma-tools
git checkout v0.1.5             # the latest release tag (see CHANGELOG.md), never an untagged branch
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock      # the exact library versions the release was tested with
cp .env.example .env            # then fill in this server's key (see the table above)
chgrp apache .env && chmod 640 .env
mkdir -p runs && chgrp apache runs && chmod 2770 runs
```

Check that it runs as the web server user:

```bash
sudo -u apache .venv/bin/python -m alma_tools
sudo -u apache .venv/bin/python -m alma_tools --version
sudo -u apache .venv/bin/python -m alma_tools basic_connection --mms-id <an MMS ID in this server's environment> --user <your username>
```

## 2. Apache and sign-in

Serve only `web/`. `.env`, `alma_tools/` and `runs/` are outside it, so they can't be fetched through the browser. Require sign-in **and the Alma Tools Active Directory group** for the folder (with `mod_authnz_ldap`; the group and LDAP settings come from IT, and each server can have its own group):

```apache
Alias /alma-tools /opt/alma-tools/web
<Directory /opt/alma-tools/web>
    # sign-in and LDAP settings as IT sets them up (AuthType, AuthLDAPURL, AuthLDAPBindDN...)
    Require ldap-group CN=<the Alma Tools group>,OU=...,DC=...
</Directory>
```

Sign-in must set `REMOTE_USER`. **By default (`ALMA_ACCESS=ad`) Alma Tools lets in everyone Apache lets through**, so the group line is what keeps everyone else out. Never use `Require valid-user` alone with `ALMA_ACCESS=ad`: every campus account, students included, would get in. People are added and removed in the AD group; there's no Users page, and `ALMA_OWNERS` isn't used. The name Apache passes is still recorded on every run, rules change and Alma save.

**A server without the AD group:** set `ALMA_ACCESS=list` in `.env`. Then only the owners (`ALMA_OWNERS`) and the people added on the Users page get in, even with `Require valid-user`; nobody listed means nobody gets in. Owners add the first admins on the Users page; admins can then add people, make them admins and remove them, but can't change owners or themselves. Name two owners, since owners can only be changed in `.env`. If someone is refused, the page shows the exact name Apache passed, which is the form to use there. Switching between `ad` and `list` keeps the Users page's list as it was.

Python enforces this, so it holds even if a page is reached some other way.

Serve the site over HTTPS only. The session cookie is marked secure when the request is HTTPS. `ALMA_DEV_USER` (for testing with PHP's own server) is ignored under Apache, so it can't bypass sign-in.

PHP settings:
- `proc_open` must not be in `disable_functions`.
- `upload_max_filesize` and `post_max_size` must be at least `max_upload_mb` in `web/config.php` (10M).
- Sessions must work (`session.save_path` writable).

## 3. SELinux

```bash
setsebool -P httpd_can_network_connect on     # Alma API calls and URL Redirect
```

Apache also needs permission to run the venv's Python and to write to `runs/`. Your sysadmin may prefer to set file contexts (`semanage fcontext`). If something works from the shell but not from the page, check SELinux first:

```bash
ausearch -m avc -ts recent
```

## 4. Before staff use it

- On the **test server**: run **Basic Connection** from the page, then run the **Bib Validator** on a Sandbox record, save the corrections, and check `runs/audit.log` for the `alma_write` line with your username.
- Only then set up the **production server**: press **Check the keys now** on its **API keys** page and run **Basic Connection** before anyone saves changes there.

Every key needs the **Configuration – <environment> – Read-only** permission as well as Bibs. Alma Tools uses it to ask Alma which environment the key belongs to (`environment_type` in `GET /almaws/v1/conf/general`), and stops runs if it doesn't match. A successful check is reused for `ALMA_KEY_CHECK_HOURS` (default 24); changing a key in `.env` triggers a new check on the next run. From the shell: `sudo -u apache .venv/bin/python -m alma_tools check-keys`.

Some tools need more than that (`.env.example` lists them): **Batch Alma Sets** needs Configuration read/write, and the tools that create or change records need Bibs read/write. The server also needs to reach:

- **Alma's catalog search (SRU)** at `https://<your Alma>/view/sru/<institution code>`, for Unique Title Search and the OCLC tools' duplicate check. An Alma administrator has to turn it on (an SRU integration profile); until then those checks report that SRU isn't available.
- **OCLC** (`oauth.oclc.org`, `metadata.api.oclc.org`) for the OCLC to Alma tools, with a WorldCat Metadata API key in `OCLC_CLIENT_ID` / `OCLC_CLIENT_SECRET`.

## Updating

Install a new release by its tag. Read its entry in `CHANGELOG.md` first: it says if `.env` needs a new setting.

```bash
cd /opt/alma-tools
git fetch --tags
git checkout v<new version>
.venv/bin/pip install -r requirements.lock      # always: it may pin newer library versions
sudo -u apache .venv/bin/python -m alma_tools --version
```

To go back, check out the previous tag and install its `requirements.lock` the same way. `runs/` and `.env` are not touched by an update. The version is shown at the foot of every page.

If other applications share the host name, each needs its own session cookie name: Alma Tools uses `almatools` (`session_name` in `web/config.php`), sent only to its own URL folder.

## Housekeeping

Run folders hold uploaded spreadsheets and copies of records. Nothing deletes them yet. To keep, for example, 90 days:

```bash
find /opt/alma-tools/runs -mindepth 1 -maxdepth 1 -name '20*' -type d -mtime +90 -exec rm -rf {} +
```

Keep `runs/audit.log`, `runs/users.json` (the people added on the Users page), `runs/rules.json` and `runs/rules_history/` (the cataloguers' settings on the Rules page, and their history); back them up with the rest of the server. The `find` above only removes run folders (named `20...`), never these.
