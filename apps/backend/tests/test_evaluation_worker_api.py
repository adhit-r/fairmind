"""Worker API on the internal :8100 app, the recovery sweep, and the token CLI (PostgreSQL 14 or 18)."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.composition.evaluation_worker_jobs import build_evaluation_worker_queue
from api.main import app as public_app
from api.worker_main import create_worker_app, recovery_loop
from config.auth import PrincipalKind, TokenType, UserRole, auth_manager
from config.settings import settings
from src.application.ports.evaluation_artifacts import ArtifactStoreError
from src.application.ports.evaluation_worker_queue import LeaseCredential
from src.application.services.evaluation_artifact_service import SCAN_POLICY
from src.infrastructure.db.repositories.evaluation_artifact_repository import (
    SqlAlchemyEvaluationArtifactRepository,
)
from src.infrastructure.db.repositories.evaluation_worker_queue_repository import (
    _RECOVERY_SWEEP_LOCK,
    build_worker_session_factory,
)
from tests.auth_helpers import auth_headers
from tests.test_evaluation_worker_job_lifecycle_postgres import (
    ARBITER,
    _audits,
    _cancel_now,
    _insert_attempt,
    _job,
    _passport,
    _project_leased_run,
    _sleep_past_expiry,
    _states,
)
from tests.test_evaluation_worker_queue_postgres import (
    _queue_scenario,
    _register_worker,
    worker_queue_session_factory,
)
from tests.test_verified_evidence_admission_postgres import (
    POSTGRES_URL,
    postgres_013k_session_factory,
    postgres_session_factory,
)

__all__ = [
    "postgres_013k_session_factory",
    "postgres_session_factory",
    "worker_queue_session_factory",
]

pytestmark = pytest.mark.skipif(
    not os.getenv("FAIRMIND_TEST_POSTGRES_URL"),
    reason="requires FAIRMIND_TEST_POSTGRES_URL pointing to disposable PostgreSQL 14 or 18",
)

LEASE = "X-FairMind-Lease-Token"
STOP = (409, {"code": "stop"})
WORKER_PATHS = {
    "/worker/v1/claim",
    "/worker/v1/attempts/{attempt_id}/start",
    "/worker/v1/attempts/{attempt_id}/heartbeat",
    "/worker/v1/attempts/{attempt_id}/fail",
    "/worker/v1/attempts/{attempt_id}/complete",
    "/worker/v1/attempts/{attempt_id}/inputs/{role}",
}


def _token(org_id: str, subject: str, **overrides) -> str:
    claims = {
        "sub": subject,
        "user_id": subject,
        "email": subject,
        "roles": [UserRole.API_USER.value],
        "permissions": ["evaluation:worker"],
        "token_type": TokenType.ACCESS.value,
        "principal_kind": PrincipalKind.SERVICE.value,
        "organization_id": org_id,
    }
    claims.update(overrides)
    return auth_manager.jwt_manager.create_token(claims)


def _bearer(token: str, lease: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if lease is not None:
        headers[LEASE] = lease
    return headers


def _answer(response) -> tuple[int, object]:
    return response.status_code, response.json()


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "assurance_v2_enabled", True)
    monkeypatch.setattr(settings, "evaluation_worker_api_enabled", True)


@pytest.fixture
def worker(worker_queue_session_factory, enabled):
    factory = worker_queue_session_factory
    scenario, worker_id, queue, principal = _job(factory, suite_count=2)
    app = create_worker_app()
    app.state.evaluation_worker_queue = queue
    client = TestClient(app)  # no lifespan: the test supplies the queue
    token = _token(scenario.org_id, principal.principal_subject)
    return factory, scenario, worker_id, client, token


def _claim(client, token, **kwargs):
    response = client.post("/worker/v1/claim", headers=_bearer(token), **kwargs)
    assert response.status_code == 200, response.text
    return response.json(), response.headers[LEASE]


# --------------------------------------------------------------- isolation


def test_worker_routes_are_never_on_the_public_app() -> None:
    public_paths = set(public_app.openapi()["paths"])
    # Control: the public schema is populated and the worker app has every route.
    assert any(path.startswith("/api/v1/") for path in public_paths)
    assert WORKER_PATHS == set(create_worker_app().openapi()["paths"])
    assert not any(path.startswith("/worker") for path in public_paths)
    assert not any(getattr(route, "path", "").startswith("/worker")
                   for route in public_app.routes)
    client = TestClient(public_app, headers=auth_headers())  # past the auth middleware
    for path in ("/worker/v1/claim", f"/worker/v1/attempts/{uuid.uuid4()}/heartbeat"):
        assert client.post(path).status_code == 404


def test_disabled_worker_api_answers_stop(worker_queue_session_factory) -> None:
    assert settings.evaluation_worker_api_enabled is False
    app = create_worker_app()
    app.state.evaluation_worker_queue = build_evaluation_worker_queue(worker_queue_session_factory)
    assert _answer(TestClient(app).post("/worker/v1/claim")) == STOP


def test_worker_readiness_tracks_recent_successful_contact(worker, monkeypatch):
    _, _, _, client, token = worker
    assert client.get("/health/ready").status_code == 503
    assert client.post("/worker/v1/claim").status_code == 409
    assert client.get("/health/ready").status_code == 503
    lease, raw = _claim(client, token)
    assert _answer(client.get("/health/ready")) == (200, {"status": "ready"})
    client.app.state.last_worker_contact -= 180
    assert client.get("/health/ready").status_code == 503
    started = client.post(
        f"/worker/v1/attempts/{lease['attemptId']}/start", headers=_bearer(token, raw)
    )
    assert started.status_code == 200
    beat = client.post(
        f"/worker/v1/attempts/{lease['attemptId']}/heartbeat", headers=_bearer(token, raw)
    )
    assert beat.status_code == 200
    assert client.get("/health/ready").status_code == 200
    monkeypatch.setattr(settings, "evaluation_worker_api_enabled", False)
    assert _answer(client.get("/health/ready")) == (200, {"status": "disabled"})


def test_deploy_lock_blocks_new_claims_without_interrupting_leased_work(worker, monkeypatch, tmp_path):
    fcntl = pytest.importorskip("fcntl")
    _, _, _, client, token = worker
    lock = tmp_path / "drain"
    monkeypatch.setenv("FAIRMIND_DRAIN_LOCK", str(lock))
    assert _answer(client.post("/worker/v1/claim", headers=_bearer(token))) == (503, {"code": "retry"})
    with lock.open("w") as stream:
        lease, raw = _claim(client, token)
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert _answer(client.post("/worker/v1/claim", headers=_bearer(token))) == (503, {"code": "retry"})
        assert client.post(
            f"/worker/v1/attempts/{lease['attemptId']}/start", headers=_bearer(token, raw)
        ).status_code == 200
    next_lease, _ = _claim(client, token)
    assert next_lease["attemptId"] != lease["attemptId"]


# ----------------------------------------------------------- full lifecycle


def test_claim_start_heartbeat_complete_and_replay(worker) -> None:
    factory, scenario, _, client, token = worker
    lease, raw_token = _claim(client, token)
    assert raw_token not in str(lease) and len(raw_token) == 43
    attempt = lease["attemptId"]
    started = client.post(f"/worker/v1/attempts/{attempt}/start",
                          headers=_bearer(token, raw_token))
    assert started.status_code == 200 and started.json()["technicalStatus"] == "running"

    beat = client.post(f"/worker/v1/attempts/{attempt}/heartbeat",
                       headers=_bearer(token, raw_token)).json()
    server_time = datetime.fromisoformat(beat["serverTime"])
    assert server_time.tzinfo is not None
    assert datetime.fromisoformat(beat["leaseExpiresAt"]) > server_time

    raw = _passport(factory, scenario, lease["suiteExecutionId"])
    done = client.post(f"/worker/v1/attempts/{attempt}/complete",
                       headers=_bearer(token, raw_token), content=raw)
    assert done.status_code == 200, done.text
    assert _states(factory, attempt)[:2] == ("succeeded", "succeeded")
    replay = client.post(f"/worker/v1/attempts/{attempt}/complete",
                         headers=_bearer(token, raw_token), content=raw)
    assert replay.json() == done.json()


# ------------------------------------------------------------ input broker

INPUT_DIGEST = "c" * 64  # the scenario_set digest frozen in the seeded target manifest
INPUT_BYTES = b'{"cases":[]}'


class _Store:
    """Stands in for S3ArtifactStore, whose own tests cover digest verification."""

    def __init__(self, error: str | None = None) -> None:
        self.error = error
        self.reads: list[str] = []

    def get_verified(self, digest: str) -> bytes:
        self.reads.append(digest)
        if self.error:
            raise ArtifactStoreError(self.error)
        return INPUT_BYTES


def _artifact(factory, org_id: str, *, available: bool = True) -> None:
    session = factory()
    try:
        repository = SqlAlchemyEvaluationArtifactRepository(session)
        record = repository.insert_quarantined(
            organization_id=org_id, sha256=INPUT_DIGEST, media_type="application/json",
            size_bytes=len(INPUT_BYTES), scan_policy=SCAN_POLICY,
        )
        if available:
            repository.mark_available(organization_id=org_id, artifact_id=record.artifact_id)
        session.commit()
    finally:
        session.close()


def _running_lease(client, token):
    lease, raw_token = _claim(client, token)
    attempt = lease["attemptId"]
    assert client.post(f"/worker/v1/attempts/{attempt}/start",
                       headers=_bearer(token, raw_token)).status_code == 200
    return attempt, raw_token


def test_input_broker_serves_an_admitted_input_to_its_running_lease(worker) -> None:
    factory, scenario, _, client, token = worker
    store = _Store()
    client.app.state.evaluation_artifact_store = store
    _artifact(factory, scenario.org_id)
    lease, raw_token = _claim(client, token)
    url = f"/worker/v1/attempts/{lease['attemptId']}/inputs/scenario_set"
    # Leased but not started: no bytes yet.
    assert _answer(client.get(url, headers=_bearer(token, raw_token))) == STOP
    client.post(f"/worker/v1/attempts/{lease['attemptId']}/start",
                headers=_bearer(token, raw_token))
    response = client.get(url, headers=_bearer(token, raw_token))
    assert response.status_code == 200, response.text
    assert response.content == INPUT_BYTES
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["X-FairMind-Input-Sha256"] == INPUT_DIGEST
    assert response.headers["Cache-Control"] == "no-store"
    assert store.reads == [INPUT_DIGEST]
    assert _audits(factory, scenario.org_id, "evaluation_v2.worker.input_granted") == 1


def test_input_broker_refuses_everything_else_with_one_response(worker) -> None:
    factory, scenario, _, client, token = worker
    store = _Store()
    client.app.state.evaluation_artifact_store = store
    attempt, raw_token = _running_lease(client, token)
    url = f"/worker/v1/attempts/{attempt}/inputs/scenario_set"
    # Another tenant admitted the same digest; this tenant has only a quarantined copy.
    other, *_ = _job(factory)
    _artifact(factory, other.org_id)
    answers = [_answer(client.get(url, headers=_bearer(token, raw_token)))]
    _artifact(factory, scenario.org_id, available=False)
    answers += [
        _answer(client.get(url, headers=_bearer(token, raw_token))),
        _answer(client.get(url, headers=_bearer(token, "B" * 43))),
        _answer(client.get(url, headers=_bearer(token))),
        _answer(client.get(f"/worker/v1/attempts/{attempt}/inputs/other_role",
                           headers=_bearer(token, raw_token))),
    ]
    assert answers == [STOP] * len(answers)
    assert store.reads == []


def test_input_broker_store_failures(worker) -> None:
    factory, scenario, _, client, token = worker
    _artifact(factory, scenario.org_id)
    attempt, raw_token = _running_lease(client, token)
    url = f"/worker/v1/attempts/{attempt}/inputs/scenario_set"
    headers = _bearer(token, raw_token)
    client.app.state.evaluation_artifact_store = None
    assert _answer(client.get(url, headers=headers)) == STOP
    client.app.state.evaluation_artifact_store = _Store("stored_digest_mismatch")
    assert _answer(client.get(url, headers=headers)) == STOP
    client.app.state.evaluation_artifact_store = _Store("store_unavailable")
    assert _answer(client.get(url, headers=headers)) == (503, {"code": "retry"})
    # Cancellation ends input access like every other lease operation.
    client.app.state.evaluation_artifact_store = _Store()
    _cancel_now(factory, scenario)
    assert _answer(client.get(url, headers=headers)) == STOP


def test_explicit_failure_of_the_last_suite_terminalizes_the_run(worker) -> None:
    factory, _, _, client, token = worker
    for _ in range(2):
        lease, raw_token = _claim(client, token)
        headers = _bearer(token, raw_token)
        attempt = lease["attemptId"]
        assert _answer(client.post(f"/worker/v1/attempts/{attempt}/fail", headers=headers,
                                   json={"failureCode": "not_a_code"})) == STOP
        failed = client.post(f"/worker/v1/attempts/{attempt}/fail", headers=headers,
                             json={"failureCode": "worker_execution_failed"})
        assert failed.status_code == 200
    assert _states(factory, attempt) == ("failed",) * 3


# ------------------------------------------------------------ trust boundary


def test_forged_organization_in_the_body_is_ignored(worker) -> None:
    factory, scenario, _, client, token = worker
    other = _queue_scenario(factory)
    lease, _ = _claim(client, token, json={"organizationId": other.org_id,
                                            "orgId": other.org_id})
    assert lease["suiteExecutionId"] in {str(row["id"]) for row in scenario.suite_executions}
    # A token for the other org has no worker identity there.
    other_token = _token(other.org_id, f"service:forged:{uuid.uuid4()}")
    assert _answer(client.post("/worker/v1/claim", headers=_bearer(other_token))) == STOP


@pytest.mark.parametrize("credential", [
    None,
    "Bearer not-a-jwt",
    "human",
    "wildcard",
    "no-org",
])
def test_unauthenticated_and_non_worker_principals_get_stop(worker, credential) -> None:
    _, scenario, _, client, token = worker
    subject = auth_manager.jwt_manager.decode_token_unsafe(token)["sub"]
    headers = {}
    if credential == "Bearer not-a-jwt":
        headers = {"Authorization": credential}
    elif credential == "human":
        headers = _bearer(_token(scenario.org_id, subject,
                                 principal_kind=PrincipalKind.HUMAN.value))
    elif credential == "wildcard":
        headers = _bearer(_token(scenario.org_id, subject, permissions=["*"]))
    elif credential == "no-org":
        headers = _bearer(_token(scenario.org_id, subject, organization_id=None))
    assert _answer(client.post("/worker/v1/claim", headers=headers)) == STOP


def test_foreign_expired_and_cancelled_leases_get_one_response(worker) -> None:
    factory, scenario, worker_id, client, token = worker
    lease, raw_token = _claim(client, token)
    attempt = lease["attemptId"]
    url = f"/worker/v1/attempts/{attempt}/heartbeat"
    foreign_subject = f"service:foreign:{uuid.uuid4()}"
    _register_worker(factory, org_id=scenario.org_id, subject=foreign_subject,
                     worker_type="external_provider")
    answers = [
        _answer(client.post(url, headers=_bearer(token, "B" * 43))),
        _answer(client.post(url, headers=_bearer(token))),
        _answer(client.post(url, headers=_bearer(_token(scenario.org_id, foreign_subject),
                                                 raw_token))),
        _answer(client.post(f"/worker/v1/attempts/{uuid.uuid4()}/heartbeat",
                            headers=_bearer(token, raw_token))),
    ]
    # Expired: the other suite gets a short lease directly, then runs out.
    other_suite = next(str(row["id"]) for row in scenario.suite_executions
                       if str(row["id"]) != lease["suiteExecutionId"])
    expired = _insert_attempt(factory, scenario=scenario, worker_id=worker_id,
                              suite_execution_id=other_suite, attempt_number=1,
                              max_attempts=3, expires_in_seconds=2)
    _sleep_past_expiry(factory, expired)
    answers.append(_answer(client.post(f"/worker/v1/attempts/{expired}/heartbeat",
                                       headers=_bearer(token, "A" * 43))))
    # Cancelled: the live lease holder learns nothing more than a stranger.
    _cancel_now(factory, scenario)
    answers.append(_answer(client.post(url, headers=_bearer(token, raw_token))))
    assert answers == [STOP] * len(answers)


def test_lease_token_is_never_logged(worker, caplog) -> None:
    _, _, _, client, token = worker
    caplog.set_level(logging.DEBUG)
    lease, raw_token = _claim(client, token)
    client.post(f"/worker/v1/attempts/{lease['attemptId']}/heartbeat",
                headers=_bearer(token, raw_token))
    client.post(f"/worker/v1/attempts/{lease['attemptId']}/heartbeat",
                headers=_bearer(token, "C" * 43))
    assert raw_token not in caplog.text


# --------------------------------------------------------- database limits


def _worker_factory(factory, **caps):
    with factory() as session:
        schema = session.scalar(text("SELECT current_schema()"))
    return build_worker_session_factory(
        POSTGRES_URL,
        trusted_schema=schema,
        connect_timeout_seconds=caps.get("connect", 5),
        statement_timeout_ms=caps.get("statement", 10000),
        lock_timeout_ms=caps.get("lock", 3000),
    )


def test_worker_sessions_carry_transaction_local_timeouts(worker_queue_session_factory) -> None:
    worker_factory = _worker_factory(worker_queue_session_factory, statement=4321, lock=1234)
    try:
        for _ in range(2):  # every transaction, including on a reused pooled connection
            with worker_factory.begin() as session:
                assert session.scalar(text("SHOW statement_timeout")) == "4321ms"
                assert session.scalar(text("SHOW lock_timeout")) == "1234ms"
    finally:
        worker_factory.kw["bind"].dispose()


def test_a_lock_wait_past_lock_timeout_answers_retry(worker) -> None:
    factory, scenario, _, client, token = worker
    lease, raw_token = _claim(client, token)
    worker_factory = _worker_factory(factory, lock=200)
    client.app.state.evaluation_worker_queue = build_evaluation_worker_queue(worker_factory)
    holder = factory()
    try:
        holder.execute(text(ARBITER), {"org_id": scenario.org_id, "run_id": scenario.run_id})
        response = client.post(f"/worker/v1/attempts/{lease['attemptId']}/heartbeat",
                               headers=_bearer(token, raw_token))
    finally:
        holder.rollback()
        holder.close()
        worker_factory.kw["bind"].dispose()
    assert _answer(response) == (503, {"code": "retry"})


# --------------------------------------------------------- recovery sweep


def _expired_running(factory):
    scenario, worker_id, queue, principal = _job(factory, max_attempts=1)
    suite_id = str(scenario.suite_executions[0]["id"])
    attempt = _insert_attempt(factory, scenario=scenario, worker_id=worker_id,
                              suite_execution_id=suite_id, attempt_number=1,
                              max_attempts=1, expires_in_seconds=2)
    _project_leased_run(factory, scenario)
    queue.start(principal, LeaseCredential(attempt, "A" * 43))
    _sleep_past_expiry(factory, attempt)
    return queue, attempt


def test_sweep_recovers_running_attempts_and_terminalizes_the_run(
    worker_queue_session_factory,
) -> None:
    factory = worker_queue_session_factory
    queue, attempt = _expired_running(factory)
    assert queue.recover_all_expired(limit=10) == 1
    assert _states(factory, attempt) == ("timed_out",) * 3
    assert queue.recover_all_expired(limit=10) == 0


def test_two_sweepers_never_double_run(worker_queue_session_factory) -> None:
    factory = worker_queue_session_factory
    queue, attempt = _expired_running(factory)
    holder = factory()
    try:
        assert holder.scalar(text(_RECOVERY_SWEEP_LOCK)) is True
        assert queue.recover_all_expired(limit=10) is None
        assert _states(factory, attempt)[0] == "running"
    finally:
        holder.rollback()
        holder.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: queue.recover_all_expired(limit=10), range(4)))
    assert sum(result or 0 for result in results) == 1
    assert _states(factory, attempt)[0] == "timed_out"


def test_recovery_loop_runs_the_sweep_on_its_interval(worker_queue_session_factory) -> None:
    factory = worker_queue_session_factory
    queue, attempt = _expired_running(factory)

    async def run_until_recovered() -> None:
        task = asyncio.create_task(recovery_loop(queue, interval_seconds=0.05, limit=10))
        try:
            for _ in range(200):
                await asyncio.sleep(0.05)
                if _states(factory, attempt)[0] == "timed_out":
                    return
            raise AssertionError("recovery loop never swept")
        finally:
            task.cancel()

    asyncio.run(run_until_recovered())


# ------------------------------------------------------------- token CLI


def _cli():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import mint_worker_token

    return mint_worker_token


def test_cli_mints_only_for_an_active_registered_identity(worker_queue_session_factory) -> None:
    cli = _cli()
    factory = worker_queue_session_factory
    scenario = _queue_scenario(factory)
    subject = f"service:cli:{uuid.uuid4()}"
    with pytest.raises(cli.MintRefused):
        cli.mint_worker_token(factory, org_id=scenario.org_id, subject=subject, ttl_hours=24)
    _register_worker(factory, org_id=scenario.org_id, subject=subject,
                     worker_type="external_provider")
    for bad in ({"ttl_hours": 0}, {"ttl_hours": cli.MAX_TTL_HOURS + 1},
                {"ttl_hours": 24, "subject": f" {subject}"}):
        arguments = {"org_id": scenario.org_id, "subject": subject, **bad}
        with pytest.raises(cli.MintRefused):
            cli.mint_worker_token(factory, **arguments)

    token = cli.mint_worker_token(factory, org_id=scenario.org_id, subject=subject,
                                  ttl_hours=24)
    principal = asyncio.run(auth_manager.verify_token(token))
    assert (principal.principal_kind, principal.organization_id, principal.user_id) == (
        PrincipalKind.SERVICE, scenario.org_id, subject)
    assert principal.permissions == ["evaluation:worker"]


def test_register_cli_creates_one_active_identity_the_mint_accepts(worker_queue_session_factory) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import register_worker_identity as register

    factory = worker_queue_session_factory
    scenario = _queue_scenario(factory)
    subject = f"service:register:{uuid.uuid4()}"
    arguments = {"org_id": scenario.org_id, "subject": subject,
                 "worker_type": "fairmind_worker", "created_by": "operator"}
    for bad in ({"worker_type": "not-a-worker"}, {"subject": f" {subject}"}, {"created_by": ""}):
        with pytest.raises(register.RegisterRefused):
            register.register_worker_identity(factory, **{**arguments, **bad})

    identity_id = register.register_worker_identity(factory, **arguments)
    with pytest.raises(register.RegisterRefused):
        register.register_worker_identity(factory, **arguments)
    with factory() as session:
        row = session.execute(text(
            "SELECT id, worker_type, status, created_by FROM governance_evaluation_worker_identities "
            "WHERE org_id=:org AND principal_subject=:subject"),
            {"org": scenario.org_id, "subject": subject}).one()
    assert tuple(row) == (identity_id, "fairmind_worker", "active", "operator")
    assert _cli().mint_worker_token(factory, org_id=scenario.org_id, subject=subject, ttl_hours=1)
