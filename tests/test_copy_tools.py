"""Copying records between Production and the Sandbox (production users only, both keys)."""

import json
import re

import responses

from alma_tools.__main__ import EXIT_FAILED, EXIT_INPUT, EXIT_OK, main

from helpers import BASE, new_run, result, run, run_path

KEYS = {"apikey sandbox-key": "sandbox", "apikey production-key": "production"}
AUTH = ('<authority><mms_id>{id}</mms_id><record><controlfield tag="001">{id}</controlfield>'
        '<datafield tag="100" ind1="1" ind2=" "><subfield code="a">Osler, William,</subfield>'
        '<subfield code="d">1849-1919</subfield></datafield></record></authority>')


class TwoAlmas:
    """Production and Sandbox behind the same URL, told apart by the API key, as in real Alma."""

    def __init__(self):
        self.data = {"sandbox": {}, "production": {}}
        self.posts = []
        responses.add_callback(responses.GET, re.compile(rf"{BASE}/.*"), callback=self.get)
        responses.add_callback(responses.POST, re.compile(rf"{BASE}/.*"), callback=self.post)

    def env(self, request):
        return KEYS[request.headers["Authorization"]]

    def conf(self, request):
        env = self.env(request)
        return 200, {}, json.dumps({"institution": {"value": "01X_INST", "desc": "Test"},
                                    "alma_url": f"https://x-{env}.example/", "environment_type": env})

    def get(self, request):
        path = request.path_url.split("/almaws/v1/")[1].split("?")[0]
        if path == "conf/general":
            return self.conf(request)
        store = self.data[self.env(request)]
        if path in store:
            return 200, {}, store[path]
        return 400, {}, "<web_service_result><errorList><error><errorCode>402203</errorCode><errorMessage>Not found</errorMessage></error></errorList></web_service_result>"

    def post(self, request):
        env, path = self.env(request), request.path_url.split("/almaws/v1/")[1].split("?")[0]
        body = request.body.decode() if isinstance(request.body, bytes) else request.body
        self.posts.append((env, path, body))
        if path == "bibs/authorities":
            return 200, {}, body.replace("<authority>", "<authority><mms_id>555000111</mms_id>")
        if path == "bibs":
            return 200, {}, body.replace("<bib>", "<bib><mms_id>555000222</mms_id>")
        if path.endswith("/holdings"):
            return 200, {}, body.replace("<holding>", "<holding><holding_id>2201</holding_id>")
        if path.endswith("/items"):
            if "BADLOC" in body:
                return 400, {}, "<web_service_result><errorList><error><errorCode>401</errorCode><errorMessage>Bad location</errorMessage></error></errorList></web_service_result>"
            return 200, {}, body.replace("<item_data>", "<item_data><pid>2301</pid>")
        if path.endswith("/portfolios"):
            return 200, {}, body.replace("<portfolio>", "<portfolio><id>5301</id>")
        return 500, {}, ""


def start(capsys, tool, record_id, user="produser"):
    return new_run(capsys, tool, "--user", user, "--set", f"record_id={record_id}")


def test_copy_tools_only_with_a_production_key(capsys, monkeypatch):
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "")
    main(["describe", "--user", "alice"])
    slugs = [t["slug"] for t in json.loads(capsys.readouterr().out)["tools"]]
    assert "copy_bib_to_sandbox" not in slugs
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "production-key")
    main(["describe", "--user", "produser"])
    tools = {t["slug"]: t for t in json.loads(capsys.readouterr().out)["tools"]}
    assert "copy_bib_to_sandbox" in tools
    assert [f["name"] for f in tools["copy_bib_to_sandbox"]["fields"]] == ["record_id"]   # no environment choice
    monkeypatch.setenv("ALMA_PRODUCTION_KEY", "")
    code = main(["new", "copy_authority_to_sandbox", "--user", "alice", "--set", "record_id=1234567"])
    assert code == EXIT_INPUT


@responses.activate
def test_copy_authority_to_sandbox(capsys):
    alma = TwoAlmas()
    alma.data["production"]["bibs/authorities/1234567"] = AUTH.format(id="1234567")
    name = start(capsys, "copy_authority_to_sandbox", "1234567")
    assert run(name, user="produser") == EXIT_OK
    res = result(name)
    assert ["Heading", "Osler, William, 1849-1919"] in res["sections"][0]["pairs"]
    assert alma.posts == []
    assert run(name, user="produser", step="copy") == EXIT_OK
    [(env, path, body)] = alma.posts
    assert (env, path) == ("sandbox", "bibs/authorities") and "<mms_id>" not in body
    assert "555000111" in result(name, "copy")["summary"]
    status = json.loads((run_path(name) / "copy.status.json").read_text())
    assert {c["environment"] for c in status["key_checks"]} == {"sandbox", "production"}


@responses.activate
def test_copy_authority_to_production_refuses_existing_ids(capsys):
    alma = TwoAlmas()
    alma.data["sandbox"]["bibs/authorities/1234567"] = AUTH.format(id="1234567")
    alma.data["production"]["bibs/authorities/1234567"] = AUTH.format(id="1234567")
    name = start(capsys, "copy_authority_to_production", "1234567")
    assert run(name, user="produser") == EXIT_FAILED
    assert "already has" in result(name)["summary"] and result(name)["actions"] == []

    del alma.data["production"]["bibs/authorities/1234567"]
    name = start(capsys, "copy_authority_to_production", "1234567")
    assert run(name, user="produser") == EXIT_OK
    assert run(name, user="produser", step="copy") == EXIT_OK
    assert alma.posts[0][:2] == ("production", "bibs/authorities")
    audit = [json.loads(line) for line in (run_path(name).parent / "audit.log").read_text().splitlines()]
    write = [a for a in audit if a.get("event") == "alma_write"][-1]
    assert write["environment"] == "production" and write["source_environment"] == "sandbox"


@responses.activate
def test_copy_bib_with_inventory(capsys):
    alma = TwoAlmas()
    p = alma.data["production"]
    mms = "991000001"
    p[f"bibs/{mms}"] = (f'<bib><mms_id>{mms}</mms_id><record><datafield tag="245" ind1="0" ind2="0">'
                        '<subfield code="a">A book</subfield></datafield></record></bib>')
    p[f"bibs/{mms}/holdings"] = ('<holdings total_record_count="1"><holding><holding_id>2200</holding_id>'
                                 "<location>STACKS</location></holding></holdings>")
    p[f"bibs/{mms}/holdings/2200"] = "<holding><holding_id>2200</holding_id><record/></holding>"
    p[f"bibs/{mms}/holdings/2200/items"] = ('<items total_record_count="2"><item><item_data><pid>2300</pid></item_data>'
                                            "</item><item><item_data><pid>2399</pid></item_data></item></items>")
    p[f"bibs/{mms}/holdings/2200/items/2300"] = ("<item><bib_data/><holding_data/><item_data><pid>2300</pid>"
                                                 "<barcode>B1</barcode></item_data></item>")
    p[f"bibs/{mms}/holdings/2200/items/2399"] = ("<item><item_data><pid>2399</pid><location>BADLOC</location>"
                                                 "</item_data></item>")
    p[f"bibs/{mms}/portfolios"] = '<portfolios total_record_count="1"><portfolio><id>5300</id></portfolio></portfolios>'
    p[f"bibs/{mms}/portfolios/5300"] = "<portfolio><id>5300</id><is_local>true</is_local></portfolio>"

    name = start(capsys, "copy_bib_to_sandbox", mms)
    assert run(name, user="produser") == EXIT_OK
    pairs = dict(map(tuple, result(name)["sections"][0]["pairs"]))
    assert pairs["Holdings"] == "STACKS (2 item(s))" and pairs["Portfolios"] == "1"
    assert run(name, user="produser", step="copy") == EXIT_FAILED          # one item failed...
    rows = result(name, "copy")["sections"][0]["rows"]
    assert [r[0] for r in rows] == ["Bib", "Holding", "Item", "Item", "Portfolio"]
    assert [r[3] for r in rows][:3] == ["Created"] * 3 and rows[3][3].startswith("Failed")
    assert rows[4][3] == "Created"                                          # ...but the rest was copied
    item_body = [b for e, path, b in alma.posts if path.endswith("/items")][0]
    assert "<pid>" not in item_body and "<bib_data" not in item_body and "B1" in item_body
    assert all(env == "sandbox" for env, _, _ in alma.posts)
