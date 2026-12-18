"""The CLI and the three tools, end to end, with Alma and the web mocked."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl
import pytest
import requests
import responses

from alma_tools import marc
from alma_tools.__main__ import EXIT_FAILED, EXIT_INPUT, EXIT_OK, main
from alma_tools.config import load_settings
from alma_tools.runs import open_run
from alma_tools.tools import url_redirect as ur

from helpers import BASE, FIXTURE, MMS, bib_for, mock_conf, new_run, run


# ---------------------------------------------------------------- describe and form checks


def test_each_server_has_one_environment_and_nobody_chooses_it(capsys, monkeypatch):
    main(["describe", "--user", "alice"])
    data = json.loads(capsys.readouterr().out)
    assert data["environments"] == ["sandbox"]
    for tool in data["tools"]:
        assert all(f["name"] != "environment" for f in tool["fields"])          # no choice on any form
    assert {t["environment"] for t in data["tools"] if t["uses_alma"]} == {"sandbox"}
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "")                                  # the production server
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    main(["describe", "--user", "alice"])
    assert json.loads(capsys.readouterr().out)["environments"] == ["production"]


def test_both_keys_on_one_server_are_refused(monkeypatch):
    from alma_tools.config import ConfigError
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    with pytest.raises(ConfigError, match="one environment per server"):
        load_settings()


def test_new_rejects_bad_input_and_production_without_a_key(capsys, monkeypatch):
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "")
    code = main(["new", "basic_connection", "--user", "alice", "--set", "mms_id=nope",
                 "--set", "environment=production", "--set", "sneaky=1"])
    assert code == EXIT_INPUT
    errors = json.loads(capsys.readouterr().out)["errors"]
    assert set(errors) == {"mms_id", "environment", "sneaky"}


def test_production_checked_again_when_running(capsys, monkeypatch):
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "")                                  # the production server
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    name = new_run(capsys, "basic_connection", "--user", "produser", "--set", f"mms_id={MMS}")
    assert open_run(load_settings(), name).info["environment"] == "production"
    # Production key removed after creating it: refused.
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "")
    assert run(name, user="produser") == EXIT_INPUT
    # Taken off the user list after creating it: refused too.
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    monkeypatch.setenv("ALMA_OWNERS", "alice")
    assert run(name, user="produser") == EXIT_INPUT


def test_run_names_from_outside_are_checked(capsys):
    assert main(["run", "../../etc", "--user", "alice"]) == EXIT_INPUT


# ---------------------------------------------------------------- basic connection


@responses.activate
def test_basic_connection(capsys):
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(FIXTURE.read_text(encoding="utf-8")))
    name = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    result = open_run(load_settings(), name).result()
    assert result["ok"] and "Danviks Hospitals" in json.dumps(result, ensure_ascii=False)
    assert run(name) == EXIT_INPUT          # a run folder runs once


@responses.activate
def test_basic_connection_reports_alma_errors(capsys):
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", status=401, body="no")
    name = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_FAILED
    assert "API key" in open_run(load_settings(), name).result()["summary"]


# ---------------------------------------------------------------- bib validator


@responses.activate
def test_bib_validator_check_then_apply(capsys, tmp_path):
    mock_conf()
    bib = bib_for(FIXTURE.read_text(encoding="utf-8"))
    responses.get(f"{BASE}/bibs/{MMS}", body=bib)
    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    r = open_run(load_settings(), name).result()
    assert [a["name"] for a in r["actions"]] == ["apply"]
    change = next(s for s in r["sections"] if s["kind"] == "text")["text"]
    assert "-041 0_ $a swe $h h value" in change and "+041 1_ $a swe $h h value" in change
    assert not [c for c in responses.calls if c.request.method == "PUT"]     # nothing saved yet

    assert run(name, user="bob", step="apply") == EXIT_INPUT                  # only the person who checked it

    def saved(request):
        body = request.body.decode("utf-8")
        f041 = ET.fromstring(body).find("record/datafield[@tag='041']")
        assert f041.get("ind1") == "1"
        assert marc.MARC_NS not in body and " id=" not in body               # no namespace, no validator ids
        return 200, {}, body
    responses.add_callback(responses.PUT, f"{BASE}/bibs/{MMS}", callback=saved)
    assert run(name, step="apply") == EXIT_OK
    assert "Saved" in open_run(load_settings(), name).result("apply")["summary"]
    assert run(name, step="apply") == EXIT_INPUT                              # only once

    audit = [json.loads(line) for line in (tmp_path / "runs" / "audit.log").read_text().splitlines()]
    writes = [a for a in audit if a.get("event") == "alma_write"]
    assert len(writes) == 1 and writes[0]["user"] == "alice" and writes[0]["mms_id"] == MMS


@responses.activate
def test_bib_validator_apply_refuses_if_record_changed(capsys):
    mock_conf()
    record = FIXTURE.read_text(encoding="utf-8")
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record))
    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    responses.replace(responses.GET, f"{BASE}/bibs/{MMS}", body=bib_for(record.replace("swe", "eng")))
    assert run(name, step="apply") == EXIT_FAILED
    assert "changed in Alma" in open_run(load_settings(), name).result("apply")["summary"]
    assert not [c for c in responses.calls if c.request.method == "PUT"]


def cz_linked(bib):
    return bib.replace(f"<mms_id>{MMS}</mms_id>",
                       f'<mms_id>{MMS}</mms_id><linked_record_id type="CZ">992550000000095947</linked_record_id>', 1)


@responses.activate
def test_bib_validator_offers_no_save_for_community_zone_records(capsys):
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=cz_linked(bib_for(FIXTURE.read_text(encoding="utf-8"))))
    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    r = open_run(load_settings(), name).result()
    assert r["actions"] == [] and "Community Zone" in r["summary"]
    assert any(s["title"] == "Corrections that would be needed" for s in r["sections"])
    assert run(name, step="apply") == EXIT_INPUT                              # not offered, so refused


@responses.activate
def test_bib_validator_says_so_when_alma_doesnt_keep_the_changes(capsys, tmp_path):
    mock_conf()
    bib = bib_for(FIXTURE.read_text(encoding="utf-8"))
    responses.get(f"{BASE}/bibs/{MMS}", body=bib)
    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK
    responses.put(f"{BASE}/bibs/{MMS}", body=bib)                             # "saved", but nothing changed
    assert run(name, step="apply") == EXIT_FAILED
    r = open_run(load_settings(), name).result("apply")
    assert "doesn't have" in r["summary"] and "Saved" not in r["summary"]
    unkept = next(s for s in r["sections"] if s["title"] == "Changes Alma didn't keep")["text"]
    assert "+041 1_ $a swe $h h value" in unkept
    audit = [json.loads(line) for line in (tmp_path / "runs" / "audit.log").read_text().splitlines()]
    assert next(a for a in audit if a.get("event") == "alma_write")["unkept"]


# ---------------------------------------------------------------- url redirect


def test_convert_url_value():
    assert ur.convert_url_value(None) == ur.MANUAL
    assert ur.convert_url_value("https://v.example/launch.asp?id=1") == "https://v.example/watch=id=1"
    assert ur.convert_url_value("https://v.example/watch=1") == "https://v.example/watch=1"
    assert ur.convert_url_value("https://other.example/x") == ur.MANUAL


def public(host):
    return ["93.184.216.34"]


@responses.activate
def test_follow_redirects_blocks_private_hops():
    responses.get("https://v.example/watch=1", status=302, headers={"Location": "http://internal.example/admin"})
    resolver = lambda h: ["10.0.0.5"] if h == "internal.example" else ["93.184.216.34"]
    result = ur.follow_redirects("https://v.example/watch=1", requests.Session(), resolver=resolver)
    assert result == "no redirect (error: points to a private or local address)"
    assert len(responses.calls) == 1        # the private address was never requested


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "192.168.1.1", "::1"])
def test_check_public_rejects_local_addresses(address):
    with pytest.raises(ValueError):
        ur.check_public("http://x.example/", resolver=lambda h: [address])


@responses.activate
def test_alma_key_is_sent_but_never_written():
    url = f"{BASE}/bibs/1/watch=1"
    responses.get(url, status=301, headers={"Location": f"{BASE}/bibs/2/watch=1?apikey=sandbox-key"})
    responses.get(f"{BASE}/bibs/2/watch=1", status=200)
    result = ur.follow_redirects(url, requests.Session(), api_key="sandbox-key", resolver=public)
    assert "apikey=sandbox-key" in responses.calls[0].request.url
    assert result == f"{BASE}/bibs/2/watch=1" and "sandbox-key" not in result


@responses.activate
def test_url_redirect_end_to_end(capsys, tmp_path, monkeypatch):
    responses.get("https://v.example/watch=1", status=302, headers={"Location": "https://v.example/final/1"})
    responses.get("https://v.example/final/1", status=200)
    responses.get("https://v.example/watch=2", status=200)
    monkeypatch.setattr(ur, "resolve", public)
    monkeypatch.setattr(ur.time, "sleep", lambda s: None)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Title", "Uniform Resource Identifier"])
    ws.append(["A", "https://v.example/launch.asp?1"])
    ws.append(["B", "https://v.example/watch=2"])
    ws.append(["C", "https://elsewhere.example/page"])
    src = tmp_path / "upload.xlsx"
    wb.save(src)

    name = new_run(capsys, "url_redirect", "--user", "alice", "--file", f"spreadsheet={src}")
    assert run(name) == EXIT_OK
    out = open_run(load_settings(), name).outputs / ur.OUTPUT_NAME
    rows = list(openpyxl.load_workbook(out).active.values)
    assert rows[0][2:] == ("Converted URL", "Redirected URL")
    assert rows[1][3] == "https://v.example/final/1"
    assert rows[2][3] == "no redirect"
    assert rows[3][2:] == ("manual cleanup", "no redirect")


def test_url_redirect_rejects_non_xlsx(capsys, tmp_path):
    bad = tmp_path / "data.xlsx"
    bad.write_text("not a zip")
    assert main(["new", "url_redirect", "--user", "alice", "--file", f"spreadsheet={bad}"]) == EXIT_INPUT
    assert "spreadsheet" in json.loads(capsys.readouterr().out)["errors"]


# ---------------------------------------------------------------- key check (sandbox vs production)


@responses.activate
def test_sandbox_run_stops_if_the_key_belongs_to_production(capsys):
    mock_conf("production")
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(FIXTURE.read_text(encoding="utf-8")))
    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_FAILED
    run_ = open_run(load_settings(), name)
    assert run_.result()["summary"].startswith("STOPPED: the key set up as Sandbox belongs to Alma Production")
    assert run_.status()["key_check"]["ok"] is False
    assert [c.request.url for c in responses.calls] == [f"{BASE}/conf/general"]     # the record was never read


@responses.activate
def test_key_without_configuration_permission_stops(capsys):
    mock_conf(status=400)
    name = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_FAILED
    assert "Configuration – Sandbox – Read-only" in open_run(load_settings(), name).result()["summary"]


@responses.activate
def test_key_check_is_reused_until_the_key_changes(capsys, monkeypatch):
    record = FIXTURE.read_text(encoding="utf-8")
    mock_conf()
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(record))
    conf_calls = lambda: sum(1 for c in responses.calls if c.request.url.endswith("/conf/general"))

    name = new_run(capsys, "bib_validator", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name) == EXIT_OK and conf_calls() == 1
    second = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(second) == EXIT_OK and conf_calls() == 1                       # reused, not asked again
    assert open_run(load_settings(), second).status()["key_check"]["cached"] is True

    # Someone puts a different key in .env before the save: it's checked again, and refused.
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "a-production-key")
    responses.replace(responses.GET, f"{BASE}/conf/general", json={"environment_type": "production"})
    assert run(name, step="apply") == EXIT_FAILED and conf_calls() == 2
    assert not [c for c in responses.calls if c.request.method == "PUT"]


@responses.activate
def test_key_check_expires_and_failures_are_not_reused(capsys, monkeypatch):
    mock_conf(status=400)
    responses.get(f"{BASE}/bibs/{MMS}", body=bib_for(FIXTURE.read_text(encoding="utf-8")))
    conf_calls = lambda: sum(1 for c in responses.calls if c.request.url.endswith("/conf/general"))
    first = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(first) == EXIT_FAILED
    responses.replace(responses.GET, f"{BASE}/conf/general", json={"environment_type": "sandbox"})
    fixed = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(fixed) == EXIT_OK and conf_calls() == 2                        # the failure wasn't trusted
    monkeypatch.setenv("ALMA_KEY_CHECK_HOURS", "0")
    again = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(again) == EXIT_OK and conf_calls() == 3                        # 0 hours: check every run


@responses.activate
def test_check_keys_command_and_menu_cache(capsys, monkeypatch):
    mock_conf()                                                                  # Alma says: a Sandbox key
    assert main(["check-keys", "--json"]) == EXIT_OK
    assert [(r["environment"], r["ok"]) for r in json.loads(capsys.readouterr().out)] == [("sandbox", True)]
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "")                                  # a Sandbox key on the production line
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    assert main(["check-keys", "--json"]) == EXIT_FAILED
    assert [(r["environment"], r["ok"]) for r in json.loads(capsys.readouterr().out)] == [("production", False)]
    main(["describe", "--user", "produser"])
    checks = json.loads(capsys.readouterr().out)["key_checks"]
    assert list(checks) == ["production"] and not checks["production"]["ok"]
    main(["describe", "--user", "mallory"])
    assert json.loads(capsys.readouterr().out)["key_checks"] == {}                 # unlisted people see nothing


@pytest.mark.parametrize("url, gets_key", [
    (f"{BASE}/bibs/1", True),
    ("http://api-na.hosted.exlibrisgroup.com/almaws/v1/bibs/1", False),      # never unencrypted
    ("https://evilhosted.exlibrisgroup.com/almaws/v1/bibs/1", False),         # not an Ex Libris host
    ("https://api-na.hosted.exlibrisgroup.com.evil.example/almaws/v1/", False),
    ("https://hosted.exlibrisgroup.com@evil.example/almaws/v1/", False),
])
def test_alma_key_only_for_https_ex_libris_hosts(url, gets_key):
    assert ("apikey=k" in ur.with_alma_api_key(url, "k")) == gets_key


def test_connections_go_to_the_checked_address(monkeypatch):
    """DNS rebinding: the request must connect to the address check_public approved,
    not to whatever the host's DNS answers a moment later."""
    connected = []

    def fake_connect(address, *args, **kwargs):
        connected.append(address)
        raise OSError("not really connecting")

    monkeypatch.setattr(ur, "_create_connection", fake_connect)
    result = ur.follow_redirects("http://v.example/watch=1", requests.Session(), resolver=public, timeout=2)
    assert result.startswith("no redirect (error:")
    assert connected and all(host == "93.184.216.34" for host, port in connected)
    import urllib3.util.connection
    assert urllib3.util.connection.create_connection is not ur._pinned_create_connection   # put back
    assert not ur._PINNED                                                                  # cleared


# ---------------------------------------------------------------- who may use Alma Tools


def test_unlisted_user_gets_nothing(capsys, settings):
    from alma_tools.__main__ import describe
    m = describe(settings, "mallory")
    assert m["allowed"] is False and m["tools"] == [] and m["environments"] == []
    assert describe(settings, "alice")["allowed"] and describe(settings, "produser")["allowed"]


def test_unlisted_user_cannot_make_or_run_a_run(capsys):
    assert main(["new", "basic_connection", "--user", "mallory", "--set", f"mms_id={MMS}"]) == EXIT_INPUT
    assert "not on the list" in capsys.readouterr().out
    name = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}")
    assert run(name, user="mallory") == EXIT_INPUT
    assert "not on the list" in capsys.readouterr().err


def test_empty_user_list_lets_nobody_in(monkeypatch):
    from alma_tools.config import load_settings
    monkeypatch.setenv("ALMA_OWNERS", "")
    s = load_settings()
    assert not s.allowed("alice") and not s.allowed("")
    assert not s.allowed("produser")


def test_names_ending_in_a_newline_are_refused():
    from alma_tools.runs import RUN_NAME_RE, STEP_RE
    assert STEP_RE.match("apply") and not STEP_RE.match("apply\n")
    assert RUN_NAME_RE.match("20261208-141500-bib_validator-a1b2c3")
    assert not RUN_NAME_RE.match("20261208-141500-bib_validator-a1b2c3\n")


# ---------------------------------------------------------------- which environments are offered


def test_a_form_cant_pick_the_other_environment(capsys, monkeypatch):
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "")                                  # the production server
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    assert main(["new", "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}",
                 "--set", "environment=sandbox"]) == EXIT_INPUT
    assert "only works on Alma Production" in json.loads(capsys.readouterr().out)["errors"]["environment"]
    name = new_run(capsys, "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}",
                   "--set", "environment=production")                           # an old form: harmless
    assert open_run(load_settings(), name).info["environment"] == "production"


def test_no_keys_means_a_clear_message(capsys, monkeypatch):
    monkeypatch.setenv("ALMA_SANDBOX_KEY", "")
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "")
    assert main(["new", "basic_connection", "--user", "alice", "--set", f"mms_id={MMS}"]) == EXIT_INPUT
    assert "No Alma API key is set up" in json.loads(capsys.readouterr().out)["errors"]["_"]


# ---------------------------------------------------------------- release


def test_installed_libraries_match_the_lock_file():
    """Tests must run against the versions the server installs (requirements.lock). If this fails,
    either reinstall from the lock file or, after upgrading on purpose, rebuild the lock file."""
    from importlib.metadata import version
    lock = Path(__file__).parent.parent / "requirements.lock"
    pinned = dict(line.split("==") for line in lock.read_text().splitlines() if "==" in line and not line.startswith("#"))
    assert {"requests", "openpyxl", "urllib3"} <= set(pinned)
    assert {name: version(name) for name in pinned} == pinned


def test_version_is_reported(capsys):
    from alma_tools import __version__
    with pytest.raises(SystemExit):
        main(["--version"])
    assert capsys.readouterr().out.strip() == f"Alma Tools {__version__}"
    main(["describe", "--user", "alice"])
    assert json.loads(capsys.readouterr().out)["version"] == __version__


# ---------------------------------------------------------------- paused tools


SERIALS = {"ceased_title", "title_change", "issn_update", "frequency_change"}


def test_serials_tools_are_on(settings):
    from alma_tools.__main__ import describe
    assert SERIALS <= {t["slug"] for t in describe(settings, "alice")["tools"]}


def test_a_paused_tool_is_hidden_and_refused_unless_developers_switch_it_on(settings, capsys, tmp_path, monkeypatch):
    from alma_tools.__main__ import describe
    from alma_tools.tools.ceased_title import CeasedTitle
    monkeypatch.setattr(CeasedTitle, "paused", "Switched off until the cataloguers have looked at it.")
    assert "ceased_title" not in {t["slug"] for t in describe(settings, "alice")["tools"]}
    sheet = tmp_path / "s.csv"
    sheet.write_text("MMS ID,Ceased date\n99100001,2024\n")
    assert main(["new", "ceased_title", "--user", "alice", "--file", f"spreadsheet={sheet}"]) == EXIT_INPUT
    assert "cataloguers have looked" in json.loads(capsys.readouterr().out)["errors"]["_"]
    monkeypatch.setenv("ALMA_ENABLE_PAUSED_TOOLS", "1")
    assert "ceased_title" in {t["slug"] for t in describe(load_settings(), "alice")["tools"]}
