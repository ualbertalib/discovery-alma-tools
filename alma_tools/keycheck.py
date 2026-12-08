"""Check which Alma environment an API key really belongs to.

Every key is set up in .env under a name (ALMA_SANDBOX_KEY, ALMA_PRODUCTION_KEY), but
nothing stops a Production key being pasted into the Sandbox line. So before a tool
uses a key, Alma is asked: GET /almaws/v1/conf/general returns "environment_type"
("sandbox" for a sandbox key). If it doesn't match the environment the person chose,
the run stops before reading or changing anything.

A successful check is trusted for ALMA_KEY_CHECK_HOURS (default 24) as long as the key
hasn't changed: each check stores a fingerprint (a one-way hash of the key and the API
address, never the key itself), so a key changed in .env is checked again on the next
run. A key can't move between Alma environments, so an unchanged fingerprint means an
unchanged answer. Failed checks are never trusted: the next run checks again.

The key needs the "Configuration - <environment> - Read-only" permission for this
call; without it the run stops too, with a message saying so. Every check's result is
saved in <runs>/key_check.json so the menu page can show it without calling Alma.
"""

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass

from .alma import AlmaClient, AlmaError
from .config import ENVIRONMENT_LABELS, ConfigError, Settings

CACHE_NAME = "key_check.json"


@dataclass
class KeyCheck:
    environment: str          # what the key is set up as ("sandbox" / "production")
    ok: bool
    message: str
    reported: str = ""        # what Alma says the key belongs to
    institution: str = ""
    institution_code: str = ""
    alma_url: str = ""
    checked: float = 0.0
    fingerprint: str = ""
    cached: bool = False      # True when this answer came from an earlier check


def fingerprint(settings: Settings, environment: str) -> str:
    """A one-way hash of the key and the API address: shows whether either changed, without storing the key."""
    raw = f"{settings.api_base}\n{settings.keys.get(environment, '')}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def verified(settings: Settings, environment: str, client: AlmaClient | None = None) -> KeyCheck:
    """The last successful check if it's recent and the key hasn't changed, otherwise a new check."""
    saved = latest(settings).get(environment) or {}
    age_hours = (time.time() - float(saved.get("checked", 0))) / 3600
    if (saved.get("ok") and saved.get("fingerprint") == fingerprint(settings, environment)
            and saved.get("institution_code")
            and 0 <= age_hours < settings.key_check_hours):
        fields = {k: v for k, v in saved.items() if k in KeyCheck.__dataclass_fields__}
        return KeyCheck(**{**fields, "cached": True})
    return check_key(settings, environment, client)


def check_key(settings: Settings, environment: str, client: AlmaClient | None = None) -> KeyCheck:
    """Ask Alma which environment the key for `environment` belongs to, and save the answer for the menu."""
    label = ENVIRONMENT_LABELS[environment]
    if not settings.keys.get(environment):
        result = KeyCheck(environment, False, f"No API key is configured for {label}.")
    else:
        client = client or AlmaClient(settings.api_base, settings.keys[environment], timeout=20)
        try:
            data = client.request("GET", "conf/general", headers={"Accept": "application/json"}).json()
        except AlmaError as e:
            if e.code == "UNAUTHORIZED" or e.status in (401, 403):
                msg = (f"The {label} key can't be checked: it needs the “Configuration – {label} – Read-only” "
                       "permission in the Ex Libris Developer Network. Nothing was done in Alma.")
            else:
                msg = f"The {label} key couldn't be checked: {e} Nothing was done in Alma."
            result = KeyCheck(environment, False, msg)
        except ValueError:
            result = KeyCheck(environment, False, f"Alma's answer about the {label} key couldn't be read.")
        else:
            reported = str(data.get("environment_type", "")).strip().lower()
            institution = str((data.get("institution") or {}).get("desc", ""))
            institution_code = str((data.get("institution") or {}).get("value", ""))
            alma_url = str(data.get("alma_url", ""))
            if reported == environment:
                result = KeyCheck(environment, True, f"Verified: the {label} key belongs to Alma {label}"
                                  + (f" ({institution})." if institution else "."), reported, institution,
                                  institution_code, alma_url)
            else:
                shown = ENVIRONMENT_LABELS.get(reported, reported or "an unknown environment")
                result = KeyCheck(environment, False,
                                  f"STOPPED: the key set up as {label} belongs to Alma {shown}"
                                  + (f" ({alma_url})" if alma_url else "") + ". Nothing was done in Alma. "
                                  "Ask the administrator to fix the keys in the project's .env file.",
                                  reported, institution, institution_code, alma_url)
    result.checked = time.time()
    result.fingerprint = fingerprint(settings, environment)
    save(settings, result)
    return result


def save(settings: Settings, result: KeyCheck) -> None:
    """Remember the latest check for each environment. Never raises: the check itself matters more."""
    try:
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        path = settings.runs_dir / CACHE_NAME
        data = latest(settings)
        data[result.environment] = asdict(result)
        tmp = path.with_name(f"{CACHE_NAME}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def latest(settings: Settings) -> dict:
    """The last saved check for each environment: {"sandbox": {...KeyCheck...}, ...}."""
    try:
        return json.loads((settings.runs_dir / CACHE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sru_url(settings: Settings, check: KeyCheck) -> str:
    """The institution's SRU address for the checked environment.

    ALMA_SRU_URL_<ENVIRONMENT> in .env wins; otherwise it's built from what Alma reported in the
    key check: <alma_url>view/sru/<institution code>, e.g.
    https://ualberta-psb.alma.exlibrisgroup.com/view/sru/01UOA_INST for UAL's sandbox.
    """
    override = settings.sru_overrides.get(check.environment, "")
    if override:
        return override
    if not (check.alma_url and check.institution_code):
        raise ConfigError(f"The SRU address for {ENVIRONMENT_LABELS[check.environment]} isn't known. "
                          f"Set ALMA_SRU_URL_{check.environment.upper()} in the project's .env file.")
    return f"{check.alma_url.rstrip('/')}/view/sru/{check.institution_code}"
