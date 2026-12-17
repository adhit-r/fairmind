"""Readings are stored against the evidence of an open Shadow AI finding."""

import json
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text

from api.main import app
from api.routes import llm
from database.governance_models import OrgAIProvider
from tests.test_discovery_review import ORG, env  # noqa: F401

SHADOW = "/api/v1/shadow-ai"
READING = f"{SHADOW}/reading"


def test_reading_requires_authentication():
    client = TestClient(app)
    key = uuid4().hex
    assert client.get(READING, params={"key": key}).status_code == 401
    assert client.post(READING, json={"key": key}).status_code == 401


def test_reading_rejects_invalid_subject_keys(env):
    client, factory, _ = env
    for key in ("", "x" * 501):
        assert client.post(READING, json={"key": key}).status_code == 422
    assert client.get(READING, params={"key": uuid4().hex}).status_code == 404
    with factory() as db:
        assert db.execute(text("SELECT count(*) FROM governance_shadow_readings")).scalar_one() == 0


def test_reading_saves_cited_evidence_and_replaces_an_outdated_reading(env, monkeypatch):
    client, factory, _ = env
    assert client.put(f"{SHADOW}/tools/deepseek", json={"status": "not_allowed"}).status_code == 200
    assert client.put(f"{SHADOW}/laptop-script", json={"domains": "fairmind.xyz"}).status_code == 200
    token = client.post(f"{SHADOW}/browser-extension/token").json()["token"]
    person = f"{uuid4().hex}@fairmind.xyz"

    def visit(browser):
        report = {"token": token, "person": person, "browser": browser, "sites": [{"site": "deepseek", "class": "unknown"}]}
        assert client.post("/api/v1/public/browser-report", json=report).status_code == 200

    visit("chrome")
    [finding] = client.get(SHADOW).json()["findings"]
    subject = {"key": finding["key"]}
    with factory() as db:
        db.add(OrgAIProvider(org_id=ORG, provider="anthropic", model=llm.BY_ID["anthropic"].default_model))
        db.commit()

    async def cite_first_evidence(conn, system, user, schema):
        # Exercise the full storage path offline, quoting the evidence produced by the router.
        payload = json.loads(user)
        evidence = payload["evidence"][0]
        paragraph = {"text": evidence["says"], "cites": [evidence["n"]]}
        next_step = {"text": payload["findings"][0]["rule_says"], "cites": [evidence["n"]]}
        return {"paragraphs": [paragraph], "next_step": next_step, "nudge": ""}, {"model": conn.model}

    monkeypatch.setattr(llm, "complete", cite_first_evidence)
    first = client.post(READING, json=subject)
    assert first.status_code == 200, first.text
    reading = first.json()["reading"]
    assert reading["paragraphs"] == [{"text": finding["evidence"][0]["detail"], "cites": [reading["evidence"][0]["id"]]}]
    assert reading["stale"] is False
    assert client.get(READING, params=subject).json() == first.json()

    visit("edge")
    assert client.get(READING, params=subject).json()["reading"]["stale"] is True
    refreshed = client.post(READING, json=subject).json()["reading"]
    assert refreshed["stale"] is False and "Edge" in refreshed["paragraphs"][0]["text"]
    with factory() as db:
        row = db.execute(text("SELECT org_id, subject_key, reading_json FROM governance_shadow_readings")).one()
    assert (row.org_id, row.subject_key) == (ORG, subject["key"])
    assert json.loads(row.reading_json)["paragraphs"] == refreshed["paragraphs"]
