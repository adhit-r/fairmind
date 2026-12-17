"""Ingestion and replacement of per-device laptop reports."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.main import app
from tests.test_discovery_review import ORG, env  # noqa: F401

SCRIPT = "/api/v1/shadow-ai/laptop-script"
REPORT = "/api/v1/public/laptop-report"


@pytest.fixture
def ingest(env):
    client, factory, _ = env
    setup = client.put(SCRIPT, json={"domains": "fairmind.xyz"})
    assert setup.status_code == 200, setup.text
    token = client.post(f"{SCRIPT}/token").json()["token"]
    return client, factory, {"Authorization": f"Bearer {token}"}


def test_laptop_requires_bearer_token():
    result = TestClient(app).post(REPORT, json={"serial": uuid4().hex})
    assert result.status_code == 401


def test_laptop_rejects_browser_token(ingest):
    client, _, _ = ingest
    token = client.post("/api/v1/shadow-ai/browser-extension/token").json()["token"]
    result = client.post(REPORT, headers={"Authorization": f"Bearer {token}"}, json={"serial": uuid4().hex})
    assert result.status_code == 401
    assert client.get(SCRIPT).json()["laptops"] == 0


def test_laptop_replaces_the_previous_inventory_for_the_same_serial(ingest):
    client, factory, headers = ingest
    serial = uuid4().hex
    first = client.post(REPORT, headers=headers, json={"serial": serial, "apps": [{"name": "Cursor"}]})
    assert first.status_code == 200 and first.json()["apps"] == 1
    report = {
        "serial": serial,
        "apps": [{"name": "Slack"}],
        "mcp_servers": [{"name": "postgres", "client": "Cursor", "command": "/usr/local/bin/npx"}],
    }
    updated = client.post(REPORT, headers=headers, json=report)
    assert updated.status_code == 200
    assert updated.json() == {"received": True, "apps": 0, "accounts": 0, "mcpServers": 1}
    status = client.get(SCRIPT).json()
    assert status["laptops"] == 1
    with factory() as db:
        row = db.execute(text("SELECT org_id, integration_id, device_key, report_json, received_at FROM governance_laptop_reports")).one()
    assert (row.org_id, row.integration_id, row.device_key, row.received_at) == (ORG, status["integrationId"], serial, status["lastReportAt"])
    saved = json.loads(row.report_json)
    assert saved["apps"] == []
    assert saved["mcp"] == [{"name": "postgres", "client": "Cursor", "command": "npx"}]


def test_laptop_requires_a_device_identity(ingest):
    client, _, headers = ingest
    result = client.post(REPORT, headers=headers, json={"serial": " ", "name": " ", "user": " "})
    assert result.status_code == 422
    assert client.get(SCRIPT).json()["lastReportAt"] is None
