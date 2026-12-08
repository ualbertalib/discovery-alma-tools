"""Batch Alma Sets."""

import json
import re

import responses

from alma_tools.__main__ import EXIT_FAILED, EXIT_OK

from helpers import BASE, mock_conf, new_run, result, run, run_path


class FakeSets:
    def __init__(self, members, content="BIB_MMS", fail_page=None):
        self.members = list(members)
        self.content = content
        self.fail_page = fail_page
        self.created, self.added = [], {}
        mock_conf()
        responses.add_callback(responses.GET, re.compile(rf"{BASE}/conf/sets/\d+/members.*"), callback=self.get_members)
        responses.add_callback(responses.GET, re.compile(rf"{BASE}/conf/sets/\d+$"), callback=self.get_set)
        responses.add_callback(responses.POST, f"{BASE}/conf/sets", callback=self.create)
        responses.add_callback(responses.POST, re.compile(rf"{BASE}/conf/sets/\d+\?op=add_members"), callback=self.add)

    def get_set(self, request):
        if not request.path_url.endswith("/500"):
            return 400, {}, json.dumps({"errorList": {"error": [{"errorCode": "402", "errorMessage": "No set"}]}})
        return 200, {}, json.dumps({"id": "500", "name": "Big set", "content": {"value": self.content},
                                    "number_of_members": {"value": len(self.members)}})

    def get_members(self, request):
        offset = int(re.search(r"offset=(\d+)", request.url).group(1))
        if self.fail_page is not None and offset == self.fail_page:
            return 500, {}, "{}"
        page = self.members[offset:offset + 100]
        return 200, {}, json.dumps({"member": [{"id": m} for m in page], "total_record_count": len(self.members)})

    def create(self, request):
        body = json.loads(request.body)
        new_id = str(900 + len(self.created))
        self.created.append(body["name"])
        return 200, {}, json.dumps({"id": new_id, "name": body["name"]})

    def add(self, request):
        set_id = request.path_url.split("/")[-1].split("?")[0]
        self.added.setdefault(set_id, []).extend(m["id"] for m in json.loads(request.body)["members"]["member"])
        return 200, {}, "{}"


def start(capsys, set_id="500", size="100", name=""):
    args = ["batch_sets", "--user", "alice", "--set", f"set_id={set_id}", "--set", f"batch_size={size}"]
    if name:
        args += ["--set", f"base_name={name}"]
    return new_run(capsys, *args)


@responses.activate
def test_batch_sets_preview_then_create(capsys):
    members = [str(990000000 + i) for i in range(250)]
    alma = FakeSets(members)
    name = start(capsys, size="100", name="Cleanup")
    assert run(name) == EXIT_OK
    res = result(name)
    assert [r[:2] for r in res["sections"][1]["rows"]] == [["Cleanup Batch 1", "100"], ["Cleanup Batch 2", "100"],
                                                          ["Cleanup Batch 3", "50"]]
    assert alma.created == []
    assert run(name, step="create") == EXIT_OK
    assert alma.created == ["Cleanup Batch 1", "Cleanup Batch 2", "Cleanup Batch 3"]
    assert alma.added["900"] == members[:100] and alma.added["902"] == members[200:]
    audit = (run_path(name).parent / "audit.log").read_text()
    assert audit.count('"POST set"') == 3


@responses.activate
def test_batch_sets_refuses_if_members_changed(capsys):
    alma = FakeSets([str(990000000 + i) for i in range(10)])
    name = start(capsys, size="5")
    assert run(name) == EXIT_OK
    alma.members.append("990000099")
    assert run(name, step="create") == EXIT_FAILED
    assert alma.created == []
    assert "changed" in result(name, "create")["summary"]


@responses.activate
def test_batch_sets_stops_if_a_page_of_members_fails(capsys):
    FakeSets([str(990000000 + i) for i in range(250)], fail_page=100)
    name = start(capsys)
    assert run(name) == EXIT_FAILED
    assert result(name)["actions"] == []


@responses.activate
def test_batch_sets_rejects_non_bib_and_unknown_sets(capsys):
    FakeSets(["1"], content="ITEM")
    name = start(capsys)
    assert run(name) == EXIT_FAILED
    assert "BIB_MMS" in result(name)["summary"]
    other = start(capsys, set_id="404")
    assert run(other) == EXIT_FAILED
    assert "not an MMS ID" in result(other)["summary"]
