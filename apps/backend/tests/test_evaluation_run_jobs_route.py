"""Run jobs projection on PostgreSQL 14: attempts, retry budget and cancellations, read-only."""

from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes.evaluation_workbench import runs_router
from config.settings import settings
from database.connection import get_db
from src.api.routers.governance_assurance import organization_membership
from src.application.services.governance_assurance_service import OrgMembership
from tests.test_evaluation_worker_api import (
    _bearer,
    _claim,
    enabled,
    postgres_013k_session_factory,
    postgres_session_factory,
    worker,
    worker_queue_session_factory,
)
from tests.test_evaluation_worker_job_lifecycle_postgres import _cancel_now

__all__ = ["enabled", "postgres_013k_session_factory", "postgres_session_factory", "worker",
           "worker_queue_session_factory"]

pytestmark = pytest.mark.skipif(
    not os.getenv("FAIRMIND_TEST_POSTGRES_URL"),
    reason="requires FAIRMIND_TEST_POSTGRES_URL pointing to disposable PostgreSQL 14",
)


def _public(factory, org_id: str, monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "assurance_v2_runs_enabled", True)
    app = FastAPI()
    app.include_router(runs_router, prefix="/api/v1/ai-governance")
    app.dependency_overrides[organization_membership] = lambda: OrgMembership(
        org_id=org_id, user_id="viewer-a", role="viewer", permissions=()
    )

    def db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = db
    return TestClient(app)


def _jobs(client, scenario, *, run_id=None):
    return client.get(
        f"/api/v1/ai-governance/organizations/{scenario.org_id}/systems/{scenario.system_id}"
        f"/evaluation-v2/runs/{run_id or scenario.run_id}/jobs"
    )


def test_jobs_show_attempts_budget_and_cancellation_without_the_reason(worker, monkeypatch):
    factory, scenario, _worker_id, worker_client, token = worker
    lease, raw = _claim(worker_client, token)
    assert worker_client.post(f"/worker/v1/attempts/{lease['attemptId']}/start",
                              headers=_bearer(token, raw)).status_code == 200
    _cancel_now(factory, scenario, reason="Wrong system version picked")

    response = _jobs(_public(factory, scenario.org_id, monkeypatch), scenario)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["runId"] == scenario.run_id
    claimed = next(s for s in body["suites"] if s["suiteExecutionId"] == lease["suiteExecutionId"])
    assert claimed["attemptCount"] == 1 and claimed["maxAttempts"] >= 1
    (attempt,) = claimed["attempts"]
    assert attempt["attemptNumber"] == 1
    assert attempt["startedAt"] is not None and attempt["leaseExpiresAt"]
    assert set(attempt) == {"attemptNumber", "technicalStatus", "workerType", "leasedAt",
                            "lastHeartbeatAt", "leaseExpiresAt", "startedAt", "completedAt",
                            "failureCode"}
    other = next(s for s in body["suites"] if s["suiteExecutionId"] != lease["suiteExecutionId"])
    assert other["attempts"] == []
    (cancellation,) = body["cancellations"]
    assert cancellation["scopeKind"] == "run" and cancellation["requestedBy"]
    assert "Wrong system version picked" not in response.text
    assert raw not in response.text


def test_jobs_are_scoped_to_the_organization_and_run(worker, monkeypatch):
    factory, scenario, *_ = worker
    assert _jobs(_public(factory, "org-foreign", monkeypatch), scenario).status_code == 404
    client = _public(factory, scenario.org_id, monkeypatch)
    assert _jobs(client, scenario, run_id="run-missing").status_code == 404


def test_jobs_route_is_hidden_while_runs_are_off(worker, monkeypatch):
    factory, scenario, *_ = worker
    client = _public(factory, scenario.org_id, monkeypatch)
    monkeypatch.setattr(settings, "assurance_v2_runs_enabled", False)
    assert _jobs(client, scenario).status_code == 404
