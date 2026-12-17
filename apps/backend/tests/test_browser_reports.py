"""The extension sends its token and per-site classifications as plain text."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.main import app
from tests.test_discovery_review import ORG, env  # noqa: F401

EXTENSION = "/api/v1/shadow-ai/browser-extension"
REPORT = "/api/v1/public/browser-report"


@pytest.fixture
def extension_env(env):
    client, factory, _ = env
    assert client.put("/api/v1/shadow-ai/laptop-script", json={"domains": "fairmind.xyz"}).status_code == 200
    token = client.post(f"{EXTENSION}/token").json()["token"]
    person = f"{uuid4().hex}@fairmind.xyz"
    return client, factory, {"token": token, "person": person, "browser": "edge"}


def _send(client, identity, sites):
    return client.post(REPORT, content=json.dumps({**identity, "sites": sites}), headers={"Content-Type": "text/plain"})


def test_browser_rejects_malformed_plain_text():
    response = TestClient(app).post(REPORT, content="{", headers={"Content-Type": "text/plain"})
    assert response.status_code == 422


def test_browser_rejects_laptop_token(extension_env):
    client, _, identity = extension_env
    token = client.post("/api/v1/shadow-ai/laptop-script/token").json()["token"]
    result = _send(client, {**identity, "token": token}, [{"site": "claude", "class": "work"}])
    assert result.status_code == 401
    assert client.get(EXTENSION).json()["browsers"] == 0


def test_browser_updates_only_the_revisited_site_for_the_same_person(extension_env):
    client, factory, identity = extension_env
    initial = [{"site": "claude", "class": "personal"}, {"site": "gemini", "class": "unknown"}]
    first = _send(client, identity, initial)
    assert first.status_code == 200 and first.json() == {"received": True}
    changed = {**identity, "person": f" {identity['person'].upper()} "}
    result = _send(client, changed, [{"site": "claude", "class": "work"}])
    assert result.status_code == 200 and result.json() == {"received": True}
    status = client.get(EXTENSION).json()
    assert status["browsers"] == 1
    with factory() as db:
        row = db.execute(text("SELECT org_id, browser_key, report_json, received_at FROM governance_browser_reports")).one()
    assert row.org_id == ORG and row.browser_key == f"{identity['person']}|edge"
    assert row.received_at == status["lastReportAt"]
    assert identity["token"] not in row.report_json
    record = json.loads(row.report_json)
    assert record["person"] == identity["person"]
    assert {site: value["class"] for site, value in record["sites"].items()} == {"claude": "work", "gemini": "unknown"}


def test_browser_rejects_entire_batch_on_invalid_classification(extension_env):
    client, _, identity = extension_env
    sites = [{"site": "claude", "class": "work"}, {"site": "gemini", "class": "unclassified"}]
    assert _send(client, identity, sites).status_code == 422
    assert client.get(EXTENSION).json()["browsers"] == 0
