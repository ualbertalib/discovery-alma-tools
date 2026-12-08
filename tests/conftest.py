import pytest

from alma_tools import config


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """Every test gets its own runs folder and known keys, and never reads the real .env."""
    monkeypatch.setattr(config, "PROJECT_DIR", tmp_path)
    for name in ("ALMA_REGION", "ALMA_SANDBOX_KEY", "ALMA_PRODUCTION_KEY", "ALMA_PRODUCTION_USERS", "ALMA_RUNS_DIR", "ALMA_API_BASE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALMA_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "sandbox-key")
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    monkeypatch.setenv("ALMA_PRODUCTION_USERS", "produser")
    return tmp_path


@pytest.fixture
def settings():
    return config.load_settings()
