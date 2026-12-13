"""Shadow AI's unknown-app queue: which names reach it, what each source keeps, and the organisation's decisions
(count as a known tool, add to its own catalogue, not AI). Router and database are real."""

import json

from api.routes.discovery_sources import devices, proxy_logs
from api.routes.discovery_sources.catalog import ai_host, ai_looking
from api.routes.laptop_reports import LaptopReport, device_record
from tests.test_discovery_review import _integration, _raw_facts, env  # noqa: F401
from tests.test_discovery_sources import fake_http, ms_token, run  # noqa: F401


def test_only_ai_looking_names_pass():
    assert ai_looking("Grok Bot") == ("like", "grok")
    assert ai_looking("Read AI") == ("word", None) and ai_looking("PixAI") == ("word", None) and ai_looking("GPT4All") == ("word", None)
    assert ai_looking("ChatGPT Atlas", "com.openai.atlas") == ("like", "chatgpt")
    assert ai_looking("Aibo", "com.anthropic.aibo") == ("vendor", "claude") and ai_looking("Studio", "ai.unsloth.studio") == ("vendor", None)
    for name, bundle in [("Cursor", None), ("Slack", "com.tinyspeck.slackmacgap"), ("Mail", None), ("Adobe AIR", None), ("Drata Agent", None), ("WeChat", None), ("Migration Assistant", None)]:
        assert ai_looking(name, bundle) is None, name
    assert ai_host("api.fal.ai") and ai_host("mygpt.example.com") and not ai_host("api.openai.com") and not ai_host("example.com")


def test_jamf_and_fleet_keep_ai_looking_names(fake_http):  # noqa: F811
    def handler(r):
        if r.url.path == "/api/oauth/token":
            return (200, {"access_token": "t"})
        if r.url.path == "/api/v4/computers-inventory":
            return (200, {"totalCount": 2, "results": [
                {"general": {"name": "LT-1"}, "hardware": {"serialNumber": "C02X"}, "userAndLocation": {"email": "arjun@acme.com"},
                 "applications": [{"name": "Read AI.app", "bundleId": "com.readai.desktop", "version": "3.2"}, {"name": "Slack.app"}]},
                {"general": {"name": "LT-2"}, "hardware": {"serialNumber": "C03Y"}, "applications": [{"name": "Safari.app"}]},
            ]})
        if r.url.path == "/api/v1/fleet/hosts":
            return (200, {"hosts": [{"hardware_serial": "C04Z", "computer_name": "LT-3", "software": [{"name": "GPT4All.app", "source": "apps", "version": "3.10"}, {"name": "Zoom.us.app", "source": "apps"}]}]})
        return (404, {})

    fake_http(handler)
    _, facts = run(devices.jamf({"url": "https://acme.jamfcloud.com", "client_id": "c"}, "s"))
    [d] = facts["devices"]  # LT-2 has nothing worth keeping
    assert d["apps"] == [] and d["unknown"] == [{"name": "Read AI.app", "bundle": "com.readai.desktop", "version": "3.2", "kind": "installed", "reason": "word", "like": None}]
    _, facts = run(devices.fleet({"url": "https://fleet.acme.com"}, "tok"))
    assert [u["name"] for u in facts["devices"][0]["unknown"]] == ["GPT4All.app"]


def test_defender_finds_programs_that_call_ai_apis(fake_http):  # noqa: F811
    def handler(r):
        if t := ms_token(r):
            return t
        query = json.loads(r.content)["Query"]
        if query.startswith("DeviceProcessEvents"):
            assert "matches regex" in query
            return (200, {"results": [{"DeviceId": "m1", "AadDeviceId": "AAD-1", "DeviceName": "lt-1", "FileName": "Read AI.exe", "Upn": "arjun@acme.com", "Runs": 3}]})
        if query.startswith("DeviceNetworkEvents"):
            assert "InitiatingProcessFileName" in query
            row = {"DeviceId": "m1", "AadDeviceId": "AAD-1", "DeviceName": "lt-1", "Upn": "arjun@acme.com"}
            return (200, {"results": [
                {**row, "Host": "api.anthropic.com", "Program": "goose.exe", "Requests": 1200},
                {**row, "Host": "api.anthropic.com", "Program": "goose.exe", "Requests": 84},
                {**row, "Host": "api.openai.com", "Program": "chrome.exe", "Requests": 9},  # a browser is not an app
                {**row, "Host": "claude.ai", "Program": "electron.exe", "Requests": 9},  # a chat site, not an API
            ]})
        return (200, {"results": []})

    fake_http(handler)
    _, facts = run(devices.defender({"tenant_id": "t", "client_id": "c"}, "s"))
    unknown = {u["name"]: u for u in facts["devices"][0]["unknown"]}
    assert set(unknown) == {"Read AI.exe", "goose.exe"}
    assert unknown["goose.exe"]["reason"] == "api" and unknown["goose.exe"]["requests"] == 1284 and unknown["goose.exe"]["host"] == "api.anthropic.com"


def test_proxy_logs_keep_unknown_ai_hosts():
    log = "user,host\narjun,api.fal.ai\npriya,api.fal.ai\narjun,example.com\narjun,api.openai.com\n"
    assert proxy_logs.unknown_hosts(log) == [{"host": "api.fal.ai", "requests": 2, "users": ["arjun", "priya"]}]


def test_laptop_report_keeps_only_ai_looking_unknowns():
    record = device_record(LaptopReport(serial="C02X", apps=[{"name": "Cursor"}, {"name": "Grok Bot", "version": "1.4"}, {"name": "Slack"}]))
    assert [a["service"] for a in record["apps"]] == ["cursor"]
    assert record["unknown"] == [{"name": "Grok Bot", "bundle": None, "version": "1.4", "kind": "installed", "reason": "like", "like": "grok"}]


def test_queue_and_decisions(env):  # noqa: F811
    c, factory, _ = env
    jamf = _integration(c, "jamf", url="https://acme.jamfcloud.com", client_id="c")
    logs = _integration(c, "proxy_logs")
    unknown = lambda name, reason, like=None, **kw: {"name": name, "bundle": kw.get("bundle"), "version": kw.get("version"), "kind": "installed", "reason": reason, "like": like}  # noqa: E731
    _raw_facts(factory, jamf, "jamf", {"devices": [
        {"serial": "C02X", "name": "LT-1", "user": "arjun@acme.com", "apps": [], "unknown": [unknown("Grok Bot", "like", "grok"), unknown("Read AI", "word", version="3.2")]},
        {"serial": "C03Y", "name": "LT-2", "user": "priya@acme.com", "apps": [], "unknown": [unknown("Grok Bot.app", "like", "grok"), unknown("GPT4All", "word")]},
    ]})
    assert c.post(f"/api/v1/integrations/{logs}/upload", json={"text": "user,host\narjun,api.fal.ai\n"}).status_code == 200

    got = c.get("/api/v1/shadow-ai/unknown-apps").json()
    items = {u["key"]: u for u in got["open"]}
    assert set(items) == {"app:grok bot", "app:read ai", "app:gpt4all", "host:api.fal.ai"}
    grok = items["app:grok bot"]
    assert grok["laptops"] == 2 and grok["people"] == 2 and grok["like"]["label"] == "Grok" and grok["sources"][0]["source"] and grok["firstSeen"]
    assert items["host:api.fal.ai"]["kind"] == "host" and items["host:api.fal.ai"]["people"] == 1
    assert c.get("/api/v1/shadow-ai").json()["unknownApps"] == 4

    # Count as a known tool: it leaves the queue and the laptops now show Grok.
    assert c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:grok bot", "action": "count"}).json()["toolKey"] == "grok"
    tools = {t["service"] for lt in c.get("/api/v1/shadow-ai/laptops").json()["laptops"] for t in lt["tools"]}
    assert "grok" in tools

    # Add to the organisation's catalogue, not allowed: the usual check fires for it.
    r = c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:read ai", "action": "add", "label": "Read AI", "vendor": "Read AI", "category": "meeting", "stance": {"status": "not_allowed"}})
    assert r.status_code == 200, r.text
    key = r.json()["toolKey"]
    own = next(t for t in c.get("/api/v1/shadow-ai/tools").json() if t["key"] == key)
    assert own["own"] and own["label"] == "Read AI" and own["stance"]["status"] == "not_allowed"
    assert f"not_allowed:{key}" in {f["key"] for f in c.get("/api/v1/shadow-ai").json()["findings"]}

    # Not AI hides it; undo brings it back.
    assert c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:gpt4all", "action": "not_ai"}).status_code == 200
    got = c.get("/api/v1/shadow-ai/unknown-apps").json()
    assert [u["key"] for u in got["notAi"]] == ["app:gpt4all"] and {u["key"] for u in got["open"]} == {"host:api.fal.ai"}
    assert c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:gpt4all", "action": "reopen"}).status_code == 200
    assert "app:gpt4all" in {u["key"] for u in c.get("/api/v1/shadow-ai/unknown-apps").json()["open"]}

    # A host added as a tool is read as that tool from the next upload.
    r = c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "host:api.fal.ai", "action": "add", "label": "fal", "category": "api"})
    assert r.status_code == 200
    assert c.post(f"/api/v1/integrations/{logs}/upload", json={"text": "user,host\narjun,api.fal.ai\n"}).status_code == 200
    assert "host:api.fal.ai" not in {u["key"] for u in c.get("/api/v1/shadow-ai/unknown-apps").json()["open"]}

    # Mistakes are refused.
    assert c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:read ai", "action": "not_ai"}).status_code == 404  # already decided
    assert c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:gpt4all", "action": "add", "label": "GPT4All", "category": "nonsense"}).status_code == 422
    assert c.post("/api/v1/shadow-ai/unknown-apps/decide", json={"key": "app:gpt4all", "action": "count"}).status_code == 422  # resembles no tool
    assert c.put("/api/v1/shadow-ai/tools/org_not_this_orgs_tool", json={"status": "approved"}).status_code == 404


def test_agent_reports_unknown_ai_apps(env):  # noqa: F811
    c, _, _ = env
    assert c.put("/api/v1/shadow-ai/agent").json()["connected"] is True
    secret = c.post("/api/v1/shadow-ai/agent/secret").json()["secret"]
    details = {"system_info": {"hardware_serial": "C02X", "computer_name": "LT-1"}, "os_version": {"platform": "darwin"}}
    node = c.post("/api/v1/public/osquery/enroll", json={"enroll_secret": secret, "host_identifier": "u1", "host_details": details}).json()["node_key"]
    cfg = c.post("/api/v1/public/osquery/config", json={"node_key": node}).json()
    assert "regex_match(lower(path)" in cfg["schedule"]["fm_ai_started"]["query"]
    deco = {"serial": "C02X", "computer": "LT-1", "console_user": "arjun"}
    lines = [
        {"name": "fm_ai_started", "action": "added", "decorations": deco, "columns": {"path": "/Applications/Read AI.app/Contents/MacOS/Read AI", "signing_id": "com.readai.desktop", "username": "arjun"}},
        {"name": "fm_ai_started", "action": "added", "decorations": deco, "columns": {"path": "/Applications/Slack.app/Contents/MacOS/Slack", "signing_id": "com.tinyspeck.slackmacgap"}},
    ]
    assert c.post("/api/v1/public/osquery/log", json={"node_key": node, "log_type": "result", "data": lines}).json() == {"node_invalid": False}
    [item] = c.get("/api/v1/shadow-ai/unknown-apps").json()["open"]
    assert item["name"] == "Read AI" and item["bundles"] == ["com.readai.desktop"] and item["sources"][0]["kinds"] == ["used"]
