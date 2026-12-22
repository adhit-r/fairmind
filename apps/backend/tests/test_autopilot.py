"""Release autopilot: data sources, who does each route step, and the agent's runs on the evidence ledger."""

import asyncio
import io
import uuid
from unittest.mock import AsyncMock

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.routes import autopilot, llm
from tests.auth_helpers import auth_headers

ROOT = "/api/v1/ai-governance"


def _csv(n: int = 600, seed: int = 7) -> bytes:
    rng = np.random.default_rng(seed)
    gender = rng.choice(["F", "M"], size=n)
    y_true = rng.integers(0, 2, size=n)
    score = np.clip(0.5 * y_true + rng.normal(0.25, 0.2, size=n), 0, 1)
    frame = pd.DataFrame({"gender": gender, "label": y_true, "prediction": (score >= 0.5).astype(int), "score": score.round(3)})
    buf = io.StringIO()
    frame.to_csv(buf, index=False)
    return buf.getvalue().encode()


def _system(client) -> str:
    ws = client.post(f"{ROOT}/workspaces", json={"name": "Autopilot ws", "owner": "owner"}).json()
    return client.post(f"{ROOT}/systems", json={"workspace_id": ws["id"], "name": "Scorer", "owner": "K. Mehta", "risk_tier": "medium", "lifecycle_stage": "operate"}).json()["id"]


def _confirmed_run(client, sid: str, data: bytes, **extra):
    base = f"{ROOT}/systems/{sid}"
    inspected = client.post(f"{base}/fairness-runs/inspect", files={"file": ("p.csv", data, "text/csv")}).json()
    fields = {"outcome": "label", "prediction": "prediction", "score": "score", "attributes": "gender", "confirm": "1",
              "confirm_sha256": inspected["fileSha256"], "uncovered_reason": "Not collected for this product", **extra}
    return client.post(f"{base}/fairness-runs", files={"file": ("p.csv", data, "text/csv")}, data=fields)


def _client():
    return TestClient(app, client=(f"ap-{uuid.uuid4().hex[:8]}", 50000), headers=auth_headers())


def _retire(client, sid):
    client.post(f"{ROOT}/systems/{sid}/retire", json={
        "reason": "not_needed", "lastDay": "2026-12-01", "retainYears": 3,
        "confirmed": ["stopped", "personal_data", "disconnected", "told"],
    }).raise_for_status()


def test_autopilot_routes_steps_keeps_sources_and_runs_the_measurable_ones(monkeypatch):
    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"

    view = client.get(f"{base}/autopilot").json()
    assert view["mode"] == "off" and view["canConnect"] is False and view["owner"] == "K. Mehta"
    assert view["steps"] and all(s["by"] == "person" for s in view["steps"])
    assert client.put(f"{base}/data-sources/monitoring", json={"url": "https://data.example.com/d.csv"}).status_code == 409  # no basis run yet

    ran = _confirmed_run(client, sid, _csv(), keep_for_agent="1")
    assert ran.status_code == 200, ran.text
    assert ran.json()["keptForAgent"] is True
    view = client.get(f"{base}/autopilot").json()
    assert view["canConnect"] is True and view["sources"]["fairness"]["kind"] == "upload"
    assert view["sources"]["fairness"]["attributes"] == ["gender"] and view["sources"]["monitoring"] is None

    assert client.put(f"{base}/data-sources/monitoring", json={"url": "http://data.example.com/d.csv"}).status_code == 422
    monkeypatch.setattr(llm, "_public_https", lambda url, what: url)

    async def fetch(url):
        return _csv(seed=11)

    monkeypatch.setattr(autopilot, "_fetch", fetch)
    view = client.put(f"{base}/data-sources/monitoring", json={"url": "https://data.example.com/d.csv"}).json()
    assert view["sources"]["monitoring"]["kind"] == "url"
    assert client.put(f"{base}/autopilot", json={"mode": "sometimes"}).status_code == 422

    for s in view["steps"]:
        assert s["by"] == ("agent" if s["action"] in ("fairness_run", "monitoring_snapshot") else "person"), view["steps"]
    agent_steps = [s for s in view["steps"] if s["by"] == "agent"]
    assert agent_steps, view["steps"]
    evidence_before = len(client.get(f"{base}/evidence").json())
    assert not client.post(f"{base}/autopilot/run").json()["events"]  # the run continues after the response
    out = client.get(f"{base}/autopilot").json()
    assert out["mode"] == "off" and out["lastRunAt"]  # never set a mode, yet the run is stamped for the card to see
    assert sorted(e["action"] for e in out["events"]) == sorted(s["action"] for s in agent_steps)
    assert all(e["status"] == "done" for e in out["events"]), out["events"]
    assert len(client.get(f"{base}/evidence").json()) == evidence_before + len(agent_steps)
    assert len(out["events"]) == len(agent_steps) and all(e["actor"] == "admin@test.invalid" for e in out["events"])

    on = client.put(f"{base}/autopilot", json={"mode": "run"}).json()
    assert on["mode"] == "run" and len(on["events"]) == len(agent_steps)  # the snapshot is fresh: turning it on repeats nothing
    assert not any(s["by"] == "agent" for s in on["steps"])
    estate = client.get(f"{ROOT}/estate/autopilot").json()
    assert estate["systems"] == 1 and estate["doneThisWeek"] >= len(agent_steps)


def test_a_failing_fetch_is_recorded_and_the_step_stays_on_the_route(monkeypatch):
    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"
    assert _confirmed_run(client, sid, _csv()).json()["keptForAgent"] is False  # not asked to keep it
    monkeypatch.setattr(llm, "_public_https", lambda url, what: url)

    async def broken(url):
        raise autopilot.AutopilotError("The data URL answered 503")

    monkeypatch.setattr(autopilot, "_fetch", broken)
    for purpose in ("fairness", "monitoring"):
        assert client.put(f"{base}/data-sources/{purpose}", json={"url": "https://data.example.com/d.csv"}).status_code == 200
    client.post(f"{base}/autopilot/run")
    out = client.get(f"{base}/autopilot").json()
    assert out["events"] and all(e["status"] == "failed" and e["detail"] == "The data URL answered 503" for e in out["events"])
    assert client.delete(f"{base}/data-sources/monitoring").json()["sources"]["monitoring"] is None


def test_autopilot_needs_a_current_fairness_baseline_after_model_change(monkeypatch):
    from database.connection import db_manager

    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"
    _confirmed_run(client, sid, _csv()).raise_for_status()
    monkeypatch.setattr(llm, "_public_https", lambda url, what: url)
    monkeypatch.setattr(autopilot, "_fetch", AsyncMock(return_value=_csv()))
    source = {"url": "https://data.example.com/d.csv"}
    client.put(f"{base}/data-sources/monitoring", json=source).raise_for_status()
    client.post(f"{base}/changes", json={"parts": ["model"], "toVersion": "v2"}).raise_for_status()

    def snapshot():
        with db_manager.SessionLocal() as db:
            system = autopilot._system(db, sid)
            return asyncio.run(autopilot.RUNNERS["monitoring_snapshot"](db, system.org_id, sid))

    with pytest.raises(autopilot.AutopilotError, match="fairness|baseline"):
        snapshot()
    assert client.get(f"{base}/monitoring-runs").raise_for_status().json() == []

    replacement = _confirmed_run(client, sid, _csv()).raise_for_status().json()
    evidence_id, _ = snapshot()
    latest, = client.get(f"{base}/monitoring-runs").raise_for_status().json()
    assert latest["evidenceId"] == evidence_id and latest["baselineEvidenceId"] == replacement["evidenceId"]
    assert latest["comparisonStatus"] == "current" and latest["driftStatus"] == "stable"


def test_retirement_stops_due_monitoring_and_queued_runs_but_preserves_the_trace(monkeypatch):
    from database.connection import db_manager

    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"
    _confirmed_run(client, sid, _csv()).raise_for_status()
    monkeypatch.setattr(llm, "_public_https", lambda url, what: url)
    fetch = AsyncMock(return_value=_csv(seed=11))
    monkeypatch.setattr(autopilot, "_fetch", fetch)
    source = {"url": "https://data.example.com/d.csv"}
    client.put(f"{base}/data-sources/monitoring", json=source).raise_for_status()
    client.put(f"{base}/autopilot", json={"mode": "run"}).raise_for_status()
    fetch.assert_awaited_once()
    fetch.reset_mock()
    monkeypatch.setattr(autopilot, "_monitoring_due", lambda db, system_id: True)
    before = client.get(f"{base}/autopilot").json()
    assert before["lastRunAt"] and before["events"][0]["status"] == "done"
    assert any(s["action"] == "monitoring_snapshot" for s in before["steps"])
    assert client.get(f"{ROOT}/estate/autopilot").json()["doneThisWeek"] == 1

    _retire(client, sid)
    closed = client.get(f"{base}/autopilot").json()
    assert closed["mode"] == "off" and closed["canConnect"] is False
    assert closed["steps"] == [] and closed["target"] is None
    assert closed["events"] == before["events"] and closed["lastRunAt"] == before["lastRunAt"]
    assert client.get(f"{ROOT}/estate/autopilot").json() == {"systems": 0, "needsPerson": 0, "doneThisWeek": 0}
    assert client.put(f"{base}/autopilot", json={"mode": "run"}).status_code == 409
    assert client.post(f"{base}/autopilot/run?action=monitoring_snapshot").status_code == 409
    assert client.put(f"{base}/data-sources/monitoring", json=source).status_code == 409
    assert client.delete(f"{base}/data-sources/monitoring").status_code == 409

    # Work may have been queued before retirement, including a task calling the runner directly.
    asyncio.run(autopilot._run_later(db_manager.engine, sid, "someone"))
    with autopilot._system_lock(db_manager.engine, sid) as got:
        assert got
        asyncio.run(autopilot._run_later(db_manager.engine, sid, "someone"))
    with db_manager.SessionLocal() as db:
        system = autopilot._system(db, sid)
        assert asyncio.run(autopilot.run_steps(db, sid, autopilot.AUTOPILOT_ACTOR, scheduled=True)) == []
        with pytest.raises(autopilot.AutopilotError, match="retired"):
            asyncio.run(autopilot.RUNNERS["monitoring_snapshot"](db, system.org_id, sid))
    fetch.assert_not_awaited()
    assert client.get(f"{base}/autopilot").json() == closed


def test_retirement_during_url_validation_prevents_saving_the_source(monkeypatch):
    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"
    _confirmed_run(client, sid, _csv()).raise_for_status()

    def validate(url, what):
        _retire(client, sid)
        return url

    monkeypatch.setattr(llm, "_public_https", validate)
    response = client.put(f"{base}/data-sources/monitoring", json={"url": "https://data.example.com/d.csv"})
    assert response.status_code == 409
    assert client.get(f"{base}/autopilot").json()["sources"]["monitoring"] is None


def test_a_runner_rechecks_retirement_after_fetching_the_source(monkeypatch):
    from database.connection import db_manager

    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"
    _confirmed_run(client, sid, _csv()).raise_for_status()
    monkeypatch.setattr(llm, "_public_https", lambda url, what: url)
    client.put(f"{base}/data-sources/monitoring", json={"url": "https://data.example.com/d.csv"}).raise_for_status()
    before = client.get(f"{base}/evidence").json()

    async def fetch(url):
        _retire(client, sid)
        return _csv(seed=11)

    monkeypatch.setattr(autopilot, "_fetch", fetch)
    with db_manager.SessionLocal() as db:
        system = autopilot._system(db, sid)
        with pytest.raises(autopilot.AutopilotError, match="retired"):
            asyncio.run(autopilot.RUNNERS["monitoring_snapshot"](db, system.org_id, sid))
    assert client.get(f"{base}/evidence").json() == before


def test_an_unexpected_error_in_a_background_run_is_recorded_and_stamps_the_run(monkeypatch):
    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"

    async def boom(db, system_id, actor, **kw):
        db.execute(autopilot.text("SELECT 1"))  # leave a transaction open, as a step failing mid-way would
        raise RuntimeError("a runner raised something other than AutopilotError")

    monkeypatch.setattr(autopilot, "run_steps", boom)
    assert client.post(f"{base}/autopilot/run").status_code == 200
    out = client.get(f"{base}/autopilot").json()
    assert out["lastRunAt"]
    assert [(e["status"], e["detail"]) for e in out["events"]] == [("failed", "The autopilot run stopped on an unexpected error")]


def test_only_a_measured_snapshot_keeps_monitoring_off_the_due_list():
    from sqlalchemy import text

    from database.connection import db_manager

    client = _client()
    sid = _system(client)
    attested = {"evidence_type": "monitoring", "title": "Drift monitoring: completed", "source": "fairmind.workflows", "status": "collected"}
    assert client.post(f"{ROOT}/systems/{sid}/evidence", json=attested).status_code == 200
    with db_manager.SessionLocal() as session:
        assert autopilot._monitoring_due(session, sid)  # a workflow attestation is not a snapshot
        session.execute(text("UPDATE governance_evidence SET source = 'fairmind.monitoring' WHERE system_id = :s"), {"s": sid})
        assert not autopilot._monitoring_due(session, sid)


def test_a_run_in_progress_answers_409_and_starts_no_second_run(monkeypatch):
    from database.connection import db_manager

    client = _client()
    sid = _system(client)
    base = f"{ROOT}/systems/{sid}"
    started = []

    async def record(bind, system_id, actor, **kw):
        started.append(system_id)

    monkeypatch.setattr(autopilot, "_run_later", record)
    with autopilot._system_lock(db_manager.engine, sid) as got:  # another worker's run holds the system
        assert got
        for call in (lambda: client.post(f"{base}/autopilot/run"), lambda: client.put(f"{base}/autopilot", json={"mode": "run"})):
            res = call()
            assert res.status_code == 409 and res.json()["detail"] == autopilot.RUN_IN_PROGRESS
    assert not started and client.get(f"{base}/autopilot").json()["mode"] == "off"
    assert client.post(f"{base}/autopilot/run").status_code == 200 and started == [sid]  # released, so the next run starts


def test_the_sweep_skips_busy_and_retired_systems(monkeypatch):
    from database.connection import db_manager

    client = _client()
    busy, free, retired = _system(client), _system(client), _system(client)
    monkeypatch.setattr(autopilot, "_run_later", lambda *a, **kw: None)  # turning the mode on starts nothing here
    for sid in (busy, free, retired):
        assert client.put(f"{ROOT}/systems/{sid}/autopilot", json={"mode": "run"}).status_code == 200
    _retire(client, retired)
    swept = []

    async def record(db, system_id, actor, **kw):
        swept.append(system_id)
        return []

    monkeypatch.setattr(autopilot, "run_steps", record)
    with autopilot._system_lock(db_manager.engine, busy) as got:
        assert got
        asyncio.run(autopilot.sweep(db_manager.SessionLocal))
    assert free in swept and busy not in swept and retired not in swept
    with autopilot._system_lock(db_manager.engine, busy) as again:
        assert again  # leaving the block released it


def test_a_requested_run_that_loses_the_lock_leaves_a_skipped_event():
    from sqlalchemy import text

    from database.connection import db_manager

    client = _client()
    sid = _system(client)
    with autopilot._system_lock(db_manager.engine, sid) as got:
        assert got
        asyncio.run(autopilot._run_later(db_manager.engine, sid, "someone", only="fairness_run"))
    with db_manager.SessionLocal() as session:
        rows = session.execute(text("SELECT action, status, detail FROM autopilot_events WHERE system_id = :s"), {"s": sid}).fetchall()
    assert [tuple(r) for r in rows] == [("fairness_run", "skipped", autopilot.RUN_IN_PROGRESS)]
