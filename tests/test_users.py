"""Owners (.env), admins and users (the Users page): who may change whom."""

import json

import pytest

from alma_tools import users
from alma_tools.__main__ import EXIT_INPUT, EXIT_OK, main


@pytest.fixture
def s(monkeypatch):
    from alma_tools.config import load_settings
    monkeypatch.setenv("ALMA_OWNERS", "owner1, Owner2")
    return load_settings()


def test_roles_and_who_gets_in(s):
    assert users.role(s, "owner1") == users.OWNER and users.role(s, "OWNER2") == users.OWNER   # case doesn't matter
    assert users.role(s, "carol") is None and not s.allowed("carol")
    users.add(s, "owner1", "carol")
    assert users.role(s, "carol") == users.USER and s.allowed("carol")


def test_only_admins_and_owners_manage(s):
    users.add(s, "owner1", "carol")                       # a plain user
    with pytest.raises(users.UsersError, match="Only admins and owners"):
        users.add(s, "carol", "dave")
    with pytest.raises(users.UsersError, match="Only admins and owners"):
        users.add(s, "stranger", "dave")


def test_admins_can_add_promote_demote_and_remove_others(s):
    users.add(s, "owner1", "ann", users.ADMIN)
    users.add(s, "ann", "bea", users.ADMIN)               # admins can make admins
    users.add(s, "ann", "carl")
    users.set_role(s, "bea", "carl", users.ADMIN)
    users.set_role(s, "bea", "ann", users.USER)           # ...and demote other admins
    users.remove(s, "carl", "ann")
    assert users.role(s, "ann") is None


def test_nobody_changes_owners_or_themselves(s):
    users.add(s, "owner1", "ann", users.ADMIN)
    with pytest.raises(users.UsersError, match="is an owner"):
        users.remove(s, "ann", "owner2")
    with pytest.raises(users.UsersError, match="is an owner"):
        users.add(s, "ann", "OWNER1")
    with pytest.raises(users.UsersError, match="your own access"):
        users.remove(s, "ann", "ann")
    with pytest.raises(users.UsersError, match="your own access"):
        users.set_role(s, "ann", "Ann", users.USER)


@pytest.mark.parametrize("bad", ["", "a b", "<script>", "../x", "x" * 101, "-x", "car\nol"])
def test_usernames_are_checked(s, bad):
    with pytest.raises(users.UsersError):
        users.add(s, "owner1", bad)


def test_bad_role_and_duplicates(s):
    with pytest.raises(users.UsersError, match="must be one of"):
        users.add(s, "owner1", "carol", "owner")
    users.add(s, "owner1", "carol")
    with pytest.raises(users.UsersError, match="already"):
        users.add(s, "owner1", "Carol")
    with pytest.raises(users.UsersError, match="isn't on the list"):
        users.remove(s, "owner1", "nobody")


def test_list_and_audit(s):
    users.add(s, "owner1", "zed")
    users.add(s, "owner1", "amy", users.ADMIN)
    names = [(u["name"], u["role"]) for u in users.list_users(s)]
    assert names == [("owner1", "owner"), ("owner2", "owner"), ("amy", "admin"), ("zed", "user")]
    log = [json.loads(line) for line in (s.runs_dir / "audit.log").read_text().splitlines()]
    assert [(e["event"], e["action"], e["target"], e["user"]) for e in log] == [
        ("users", "add", "zed", "owner1"), ("users", "add", "amy", "owner1")]


def test_cli(capsys, monkeypatch, s):
    assert main(["users", "add", "carol", "--user", "owner1", "--json"]) == EXIT_OK
    assert "Added carol" in json.loads(capsys.readouterr().out)["message"]
    assert main(["users", "remove", "owner1", "--user", "owner2", "--json"]) == EXIT_INPUT
    assert "is an owner" in json.loads(capsys.readouterr().out)["error"]
    assert main(["users", "list", "--user", "carol", "--json"]) == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["can_manage"] is False and [u["name"] for u in data["users"]] == ["owner1", "owner2", "carol"]
    assert main(["users", "list", "--user", "stranger", "--json"]) == EXIT_INPUT
    assert "not on the list" in json.loads(capsys.readouterr().out)["error"]
    main(["describe", "--user", "carol"])
    assert json.loads(capsys.readouterr().out)["role"] == "user"


# ---------------------------------------------------------------- ALMA_ACCESS=ad: an AD group in Apache decides


@pytest.fixture
def ad(monkeypatch):
    from alma_tools.config import load_settings
    monkeypatch.setenv("ALMA_OWNERS", "owner1")
    monkeypatch.setenv("ALMA_ACCESS", "AD")
    return load_settings()


def test_ad_access_lets_in_anyone_apache_signed_in(ad, capsys):
    assert ad.access == "ad"
    assert ad.allowed("carol") and ad.allowed("UALBERTA\\dave") and not ad.allowed("") and not ad.allowed("  ")
    assert ad.environments_for("carol") == ["sandbox"]
    assert main(["describe", "--user", "carol"]) == EXIT_OK
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["allowed"] and manifest["access"] == "ad" and manifest["tools"]


def test_ad_access_switches_the_users_page_off(ad, capsys):
    for args in (["list"], ["add", "carol", "--role", "user"], ["remove", "carol"]):
        assert main(["users", *args, "--user", "owner1", "--json"]) == EXIT_INPUT
        out = json.loads(capsys.readouterr().out)
        assert out["access"] == "ad" and "Active Directory" in out["error"]
    assert not (ad.runs_dir / "users.json").exists()


def test_ad_access_is_the_default_and_unknown_values_are_refused(monkeypatch):
    from alma_tools.config import ConfigError, load_settings
    monkeypatch.delenv("ALMA_ACCESS", raising=False)
    assert load_settings().access == "ad" and load_settings().allowed("carol")
    monkeypatch.setenv("ALMA_ACCESS", "list")
    assert not load_settings().allowed("carol")
    monkeypatch.setenv("ALMA_ACCESS", "ldap")
    with pytest.raises(ConfigError, match="ALMA_ACCESS"):
        load_settings()
