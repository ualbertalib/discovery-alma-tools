import os

import pytest

from alma_tools import config


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """Every test gets its own runs folder and known keys, and never reads the real .env."""
    monkeypatch.setattr(config, "PROJECT_DIR", tmp_path)
    for name in list(os.environ):
        if name.startswith(("ALMA_", "OCLC_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALMA_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "sandbox-key")
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    monkeypatch.setenv("ALMA_PRODUCTION_USERS", "produser")
    monkeypatch.setenv("ALMA_USERS", "alice,bob")
    return tmp_path


@pytest.fixture
def settings():
    return config.load_settings()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """Retries wait between attempts; not in tests."""
    import time
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
