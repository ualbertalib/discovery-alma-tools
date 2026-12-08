"""Shared by the tool tests: a mocked Alma and shortcuts for the CLI."""

import json
from pathlib import Path

import responses

from alma_tools import marc
from alma_tools.__main__ import EXIT_OK, main

BASE = "https://api-na.hosted.exlibrisgroup.com/almaws/v1"
MMS = "991234567"
FIXTURE = Path(__file__).parent / "bib_validator_regression" / "inputs" / "S0005_01.xml"


def mock_conf(environment="sandbox", status=200):
    """Alma's answer to the key check (GET conf/general)."""
    if status != 200:
        responses.get(f"{BASE}/conf/general", status=status,
                      body="<web_service_result><errorList><error><errorCode>UNAUTHORIZED</errorCode>"
                           "<errorMessage>API-key not defined or not configured to allow this API.</errorMessage>"
                           "</error></errorList></web_service_result>")
    else:
        responses.get(f"{BASE}/conf/general", json={"institution": {"value": "01X_INST", "desc": "Test Library"},
                                                    "alma_url": f"https://x-{environment}.alma.example/",
                                                    "environment_type": environment})


def bib_for(record_xml: str) -> str:
    return marc.bib_with_record(f"<bib><mms_id>{MMS}</mms_id><record/></bib>", record_xml)


def new_run(capsys, *args) -> str:
    capsys.readouterr()                  # drop earlier output, e.g. a previous run's log lines
    assert main(["new", *args]) == EXIT_OK
    return json.loads(capsys.readouterr().out)["run"]


def run(name, user="alice", step="run"):
    return main(["run", name, "--user", user, "--step", step])


def run_path(name) -> Path:
    from alma_tools.config import load_settings
    from alma_tools.runs import open_run
    return open_run(load_settings(), name).path


def result(name, step="run") -> dict:
    return json.loads((run_path(name) / f"{step}.result.json").read_text())
