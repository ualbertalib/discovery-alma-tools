"""Settings, read from the project's .env file and the environment.

Real environment variables win over .env, so tests and the server can override
anything. Only this Python package reads the API keys; the PHP pages never do.

    ALMA_REGION            na, eu, ap, ca or cn (default na)
    ALMA_SANDBOX_KEY       API key for the Alma sandbox
    ALMA_PRODUCTION_KEY    API key for Alma production
    ALMA_USERS             comma-separated usernames allowed to use Alma Tools at all. Empty = nobody:
                           the server must list its staff (people in ALMA_PRODUCTION_USERS count too)
    ALMA_PRODUCTION_USERS  comma-separated usernames allowed to choose Production
    ALMA_RUNS_DIR          where run folders go (default <project>/runs)
    ALMA_SRU_URL_SANDBOX   SRU address for the sandbox (default: worked out from the key check)
    ALMA_SRU_URL_PRODUCTION  the same for production
    ALMA_KEY_CHECK_HOURS   how long a successful key check is trusted (default 24; 0 = check every run)
    ALMA_API_BASE          testing only: use this API address instead of Ex Libris's (e.g. a fake Alma)
    OCLC_CLIENT_ID         WorldCat Metadata API key (WSKey) client ID, for the OCLC to Alma tools
    OCLC_CLIENT_SECRET     its secret
    OCLC_REQUEST_DELAY     seconds to wait between OCLC requests (default 0.5)
    OCLC_API_BASE, OCLC_TOKEN_URL   testing only: a fake OCLC
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent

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
    region: str = "na"
    keys: dict[str, str] = field(default_factory=dict)        # environment -> API key ("" if not set)
    production_users: frozenset[str] = frozenset()
    users: frozenset[str] = frozenset()
    runs_dir: Path = PROJECT_DIR / "runs"
    api_base_override: str = ""
    key_check_hours: float = 24
    sru_overrides: dict[str, str] = field(default_factory=dict)
    oclc_client_id: str = ""
    oclc_secret: str = ""
    oclc_delay: float = 0.5
    oclc_api_base: str = "https://metadata.api.oclc.org/worldcat"
    oclc_token_url: str = "https://oauth.oclc.org/token"

    @property
    def oclc_configured(self) -> bool:
        return bool(self.oclc_client_id and self.oclc_secret)

    @property
    def api_base(self) -> str:
        return self.api_base_override or f"https://api-{self.region}.hosted.exlibrisgroup.com/almaws/v1"

    def allowed(self, user: str) -> bool:
        """May this person use Alma Tools at all? Only listed people: an empty list lets nobody in."""
        return bool(user) and (user in self.users or user in self.production_users)

    def environments_for(self, user: str) -> list[str]:
        """The environments this user may choose. Sandbox for everyone; Production only for listed users."""
        if not self.allowed(user):
            return []
        allowed = ["sandbox"]
        if user in self.production_users:
            allowed.append("production")
        return allowed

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

    region = values.get("ALMA_REGION", "na").strip().lower() or "na"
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
        return frozenset(u.strip() for u in values.get(name, "").split(",") if u.strip())

    runs_dir = Path(values.get("ALMA_RUNS_DIR") or PROJECT_DIR / "runs")
    return Settings(
        region=region,
        keys={"sandbox": values.get("ALMA_SANDBOX_KEY", ""), "production": values.get("ALMA_PRODUCTION_KEY", "")},
        production_users=user_list("ALMA_PRODUCTION_USERS"),
        users=user_list("ALMA_USERS"),
        runs_dir=runs_dir,
        api_base_override=values.get("ALMA_API_BASE", "").rstrip("/"),
        key_check_hours=max(key_check_hours, 0),
        sru_overrides={e: values.get(f"ALMA_SRU_URL_{e.upper()}", "").strip() for e in ENVIRONMENTS},
        oclc_client_id=values.get("OCLC_CLIENT_ID", "").strip(),
        oclc_secret=values.get("OCLC_CLIENT_SECRET", "").strip(),
        oclc_delay=max(oclc_delay, 0),
        oclc_api_base=(values.get("OCLC_API_BASE") or "https://metadata.api.oclc.org/worldcat").rstrip("/"),
        oclc_token_url=values.get("OCLC_TOKEN_URL") or "https://oauth.oclc.org/token",
    )
