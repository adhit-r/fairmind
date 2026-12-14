"""P1 S5 end to end on PostgreSQL 14: the supervisor drives the real :8100 worker API, input broker,
Passport admission and completion. Only the sandbox and KMS are stood in (their own tests cover them)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from src.infrastructure.sandbox.launcher import SandboxResult
from src.infrastructure.worker import supervisor as supervisor_module
from src.infrastructure.worker.api_client import WorkerApiClient
from src.infrastructure.worker.supervisor import RunnerAdapter, SignerIdentity, Supervisor
from tests.test_evaluation_worker_api import (
    INPUT_BYTES,
    INPUT_DIGEST,
    _artifact,
    _Store,
    enabled,
    postgres_013k_session_factory,
    postgres_session_factory,
    worker,
    worker_queue_session_factory,
)
from tests import test_verified_evidence_admission_postgres as admission_fixtures
from tests.test_evaluation_worker_job_lifecycle_postgres import _audits, _states

__all__ = ["enabled", "postgres_013k_session_factory", "postgres_session_factory", "worker",
           "worker_queue_session_factory"]

pytestmark = pytest.mark.skipif(
    not os.getenv("FAIRMIND_TEST_POSTGRES_URL"),
    reason="requires FAIRMIND_TEST_POSTGRES_URL pointing to disposable PostgreSQL 14",
)

# The seeded suites use the admission fixture's adapter tuple and its scenario_set input.
ADAPTERS = {("inspect", "0.3.0"): RunnerAdapter("inspect", "0.3.0", "1.0.0", "EV-TST-01",
                                                 {"scenario_set": "predictions"},
                                                 frozenset({"accuracy", "rows"}))}


RUNNER_IMAGE = "sha256:" + "d" * 64


@pytest.fixture
def runner_suites(monkeypatch):
    """Seed the suites with a runner image, which a sandboxed suite needs and the fixture omits."""
    seeded = admission_fixtures._suite_payload
    monkeypatch.setattr(admission_fixtures, "_suite_payload",
                        lambda name: {**seeded(name), "runnerImageDigest": RUNNER_IMAGE})


class _Launcher:
    def __init__(self, *results: SandboxResult) -> None:
        self.results = list(results)
        self.digests: list[str] = []

    def start(self) -> int:
        return 0

    def run(self, digest, budgets, payload):
        self.digests.append(digest)
        return self.results.pop(0)


class _Signer:
    def __init__(self, private_key) -> None:
        self.private_key = private_key

    def sign(self, message: bytes) -> bytes:
        return self.private_key.sign(message)


def test_supervisor_completes_one_suite_and_fails_the_next(runner_suites, worker, monkeypatch) -> None:
    factory, scenario, _, client, token = worker
    client.app.state.evaluation_artifact_store = _Store()
    _artifact(factory, scenario.org_id)
    # The seeded digest is a placeholder ("c" * 64), not the hash of the stored bytes.
    monkeypatch.setattr(supervisor_module, "_digest",
                        lambda data: INPUT_DIGEST if data == INPUT_BYTES else "mismatch")
    launcher = _Launcher(
        SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": "passed",
                                    "metrics": {"accuracy": 0.91, "rows": 200}}),
        SandboxResult("timeout"),
    )
    supervisor = Supervisor(
        WorkerApiClient(client, token),
        launcher,
        _Signer(scenario.signing.private_key),
        SignerIdentity(issuer_id=scenario.signing.issuer_key, key_id=scenario.signing.key_id,
                       evaluator_id="inspect-postgres-evaluator"),
        adapters=ADAPTERS,
        heartbeat_seconds=3600,
        retry_seconds=0,
    )

    assert supervisor.run_once() == "completed"
    assert supervisor.run_once() == "worker_resource_exhausted"
    assert supervisor.run_once() is None
    assert launcher.digests == [RUNNER_IMAGE, RUNNER_IMAGE]

    with factory() as session:
        attempts = session.execute(
            text("SELECT id FROM governance_evaluation_suite_attempts WHERE run_id=:run_id "
                 "ORDER BY created_at"), {"run_id": scenario.run_id},
        ).scalars().all()
    assert _states(factory, str(attempts[0]))[:2] == ("succeeded", "succeeded")
    assert _states(factory, str(attempts[1]))[0] == "failed"
    assert _audits(factory, scenario.org_id, "evaluation_v2.worker.input_granted") == 2
