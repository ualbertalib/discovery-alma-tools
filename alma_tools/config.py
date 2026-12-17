"""Settings, read from the project's .env file and the environment.

Real environment variables win over .env, so tests and the server can override
anything. Only this Python package reads the API keys; the PHP pages never do.

    ALMA_REGION            ca, na, eu, ap or cn (default ca: UAL is hosted in Canada)
    ALMA_SANDBOX_KEY       API key for the Alma sandbox: on the test server only
    ALMA_PRODUCTION_KEY    API key for Alma production: on the production server only. Setting both
                           is refused: each server works on one environment, so nobody can pick
                           the wrong one (decided 2026-12-17)
    ALMA_OWNERS            comma-separated usernames of the owners: they can always use Alma Tools
                           and manage its users. Everyone else is added on the Users page (users.py).
                           Nobody listed and nobody added = nobody gets in. Everyone who may use
                           Alma Tools uses the server's environment
    ALMA_ACCESS            who gets in: "ad" (default, decided 2026-12-17) = everyone Apache lets
                           through, because an Active Directory group on the Alma Tools folder
                           decides (Apache's Require ldap-group); the Users page is switched off and
                           owners don't matter; the signed-in name is still recorded on every run
                           and change. Apache MUST check the group: with Require valid-user alone,
                           every campus account (students too) gets in. "list" = the owners and
                           the Users page, as above, for a server without the AD group.
    ALMA_RUNS_DIR          where run folders go (default <project>/runs)
    ALMA_SRU_URL_SANDBOX   SRU address for the sandbox (default: worked out from the key check)
    ALMA_SRU_URL_PRODUCTION  the same for production
    ALMA_KEY_CHECK_HOURS   how long a successful key check is trusted (default 24; 0 = check every run)
    ALMA_API_BASE          testing only: use this API address instead of Ex Libris's (e.g. a fake Alma)
    OCLC_CLIENT_ID         WorldCat Metadata API key (WSKey) client ID, for the OCLC to Alma tools
    OCLC_CLIENT_SECRET     its secret
    OCLC_REQUEST_DELAY     seconds to wait between OCLC requests (default 0.5)
    OCLC_API_BASE, OCLC_TOKEN_URL   testing only: a fake OCLC
    ALMA_ENABLE_PAUSED_TOOLS  1 = offer tools that are switched off for now (registry.Tool.paused);
                           for developers trying them out, never on the server
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ACCESS_LIST, ACCESS_AD = "list", "ad"

ENVIRONMENTS = ("sandbox", "production")
ENVIRONMENT_LABELS = {"sandbox": "Sandbox", "production": "Production"}
REGIONS = ("na", "eu", "ap", "ca", "cn")


class ConfigError(Exception):
    """A setting is missing or wrong. The message says what to fix."""


def read_env_file(path: Path) -> dict[str, str]:
    """Read KEY=VALUE lines. Blank lines and # comments are skipped; quotes around values are removed."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


@dataclass
class Settings:
    region: str = "ca"
    keys: dict[str, str] = field(default_factory=dict)        # environment -> API key ("" if not set)
    owners: frozenset[str] = frozenset()
    runs_dir: Path = PROJECT_DIR / "runs"
    api_base_override: str = ""
    key_check_hours: float = 24
    sru_overrides: dict[str, str] = field(default_factory=dict)
    oclc_client_id: str = ""
    oclc_secret: str = ""
    oclc_delay: float = 0.5
    oclc_api_base: str = "https://metadata.api.oclc.org/worldcat"
    oclc_token_url: str = "https://oauth.oclc.org/token"
    enable_paused: bool = False
    access: str = "ad"                    # ACCESS_AD (default) or ACCESS_LIST

    @property
    def oclc_configured(self) -> bool:
        return bool(self.oclc_client_id and self.oclc_secret)

    @property
    def api_base(self) -> str:
        return self.api_base_override or f"https://api-{self.region}.hosted.exlibrisgroup.com/almaws/v1"

    def allowed(self, user: str) -> bool:
        """May this person use Alma Tools at all? With ALMA_ACCESS=ad, anyone Apache signed in (an
        AD group decided before the request reached us); otherwise owners (.env) and the people on
        the Users page."""
        if self.access == ACCESS_AD:
            return bool((user or "").strip())
        from .users import role
        return role(self, user) is not None

    def environments_for(self, user: str) -> list[str]:
        """The server's environment, as a list: [] if this user may not use Alma Tools or no key is
        set; otherwise the one environment whose key is set (load_settings refuses both)."""
        if not self.allowed(user):
            return []
        return [e for e in ENVIRONMENTS if self.keys.get(e)]

    def api_key(self, environment: str) -> str:
        key = self.keys.get(environment, "")
        if not key:
            name = f"ALMA_{environment.upper()}_KEY"
            raise ConfigError(f"No API key is configured for {ENVIRONMENT_LABELS[environment]}. "
                              f"Ask the administrator to set {name} in the project's .env file.")
        return key


def load_settings(env_file: Path | None = None) -> Settings:
    values = read_env_file(env_file or PROJECT_DIR / ".env")
    values.update({k: v for k, v in os.environ.items() if k.startswith(("ALMA_", "OCLC_"))})

    if values.get("ALMA_SANDBOX_KEY", "").strip() and values.get("ALMA_PRODUCTION_KEY", "").strip():
        raise ConfigError("Both ALMA_SANDBOX_KEY and ALMA_PRODUCTION_KEY are set. Alma Tools works on one environment "
                          "per server, so staff can't change the wrong one: set only ALMA_SANDBOX_KEY on the test "
                          "server and only ALMA_PRODUCTION_KEY on the production server.")

    region = values.get("ALMA_REGION", "ca").strip().lower() or "ca"
    if region not in REGIONS:
        raise ConfigError(f"ALMA_REGION must be one of {', '.join(REGIONS)} (it is '{region}').")

    try:
        key_check_hours = float(values.get("ALMA_KEY_CHECK_HOURS", "24") or 24)
    except ValueError:
        raise ConfigError("ALMA_KEY_CHECK_HOURS must be a number of hours, e.g. 24.") from None
    try:
        oclc_delay = float(values.get("OCLC_REQUEST_DELAY", "0.5") or 0.5)
    except ValueError:
        raise ConfigError("OCLC_REQUEST_DELAY must be a number of seconds, e.g. 0.5.") from None

    def user_list(name: str) -> frozenset[str]:
        return frozenset(u.strip().lower() for u in values.get(name, "").split(",") if u.strip())

    access = (values.get("ALMA_ACCESS") or ACCESS_AD).strip().lower()
    if access not in (ACCESS_LIST, ACCESS_AD):
        raise ConfigError(f"ALMA_ACCESS must be “{ACCESS_LIST}” (the Users page) or “{ACCESS_AD}” (an Active Directory "
                          "group in Apache decides).")

    runs_dir = Path(values.get("ALMA_RUNS_DIR") or PROJECT_DIR / "runs")
    return Settings(
        region=region,
        keys={"sandbox": values.get("ALMA_SANDBOX_KEY", "").strip(),
              "production": values.get("ALMA_PRODUCTION_KEY", "").strip()},
        owners=user_list("ALMA_OWNERS"),
        runs_dir=runs_dir,
        api_base_override=values.get("ALMA_API_BASE", "").rstrip("/"),
        key_check_hours=max(key_check_hours, 0),
        sru_overrides={e: values.get(f"ALMA_SRU_URL_{e.upper()}", "").strip() for e in ENVIRONMENTS},
        oclc_client_id=values.get("OCLC_CLIENT_ID", "").strip(),
        oclc_secret=values.get("OCLC_CLIENT_SECRET", "").strip(),
        oclc_delay=max(oclc_delay, 0),
        oclc_api_base=(values.get("OCLC_API_BASE") or "https://metadata.api.oclc.org/worldcat").rstrip("/"),
        oclc_token_url=values.get("OCLC_TOKEN_URL") or "https://oauth.oclc.org/token",
        enable_paused=values.get("ALMA_ENABLE_PAUSED_TOOLS", "").strip() == "1",
        access=access,
    )
