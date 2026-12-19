"""P1 S5 end to end on PostgreSQL 14: the supervisor drives the real :8100 worker API, input broker,
Passport admission and completion. Only the sandbox and KMS are stood in (their own tests cover them),
except in the real-Docker test, which runs the built apps/eval-runner image through SandboxLauncher
when FAIRMIND_SANDBOX_IT_IMAGE names it as <repository>@sha256:<digest> (the CI sandbox job)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from sqlalchemy import text

from src.application.services.evaluation_artifact_service import SCAN_POLICY
from src.domain.assurance.evidence_passport_v2 import (
    evidence_passport_v2_signature_bytes,
    parse_evidence_passport_v2,
)
from src.infrastructure.db.repositories.evaluation_artifact_repository import (
    SqlAlchemyEvaluationArtifactRepository,
)
from src.infrastructure.sandbox.launcher import SandboxConfig, SandboxLauncher, SandboxResult
from src.infrastructure.security import Ed25519EvidenceVerifier
from src.infrastructure.worker import supervisor as supervisor_module
from src.infrastructure.worker.api_client import WorkerApiClient
from src.application.evaluation_worker_adapters import ADAPTERS as WORKER_ADAPTERS
from src.application.ports.evaluation_worker import RunnerAdapter
from src.infrastructure.worker.supervisor import SignerIdentity, Supervisor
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
from tests.test_eval_runner import CSV, runner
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
                                                 frozenset({"accuracy", "rows"}),
                                                 lambda metrics, params: ("passed", ""))}  # lifecycle only: tests/test_worker_supervisor.py checks verdicts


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


IT_IMAGE = os.environ.get("FAIRMIND_SANDBOX_IT_IMAGE", "")
# The fixture's adapter tuple, with the production EV-TST-01 metric allowlist the real runner meets.
IT_ADAPTERS = {key: RunnerAdapter(*key, "1.0.0", "EV-TST-01", {"scenario_set": "predictions"},
                                  WORKER_ADAPTERS[("ev-tst-01", "1.0.0")].metrics,
                                  WORKER_ADAPTERS[("ev-tst-01", "1.0.0")].verdict)
               for key in ADAPTERS}


class _CsvStore:
    """The brokered scenario_set input, as EV-TST-01 predictions the runner can score."""

    def get_verified(self, digest: str) -> bytes:
        assert digest == INPUT_DIGEST
        return CSV


@pytest.fixture
def ev_tst_suites(monkeypatch):
    """Seed the suites as EV-TST-01 on the real runner image (before ``worker`` seeds them)."""
    seeded = admission_fixtures._suite_payload
    monkeypatch.setattr(admission_fixtures, "_suite_payload", lambda name: {
        **seeded(name),
        "configurationSchema": {
            "type": "object",
            "required": ["baseline"],
            "properties": {"baseline": {"type": "number", "minimum": 0, "maximum": 1}},
            "additionalProperties": False,
        },
        "configurationDefaults": {"baseline": 0.6},
        "budgets": {"maxCases": 200, "maxDurationSeconds": 60, "maxMemoryMiB": 256},
        "runnerImageDigest": IT_IMAGE.split("@")[1],
    })


@pytest.mark.skipif("@sha256:" not in IT_IMAGE, reason="FAIRMIND_SANDBOX_IT_IMAGE is not set")
def test_real_docker_sandbox_end_to_end(ev_tst_suites, worker, monkeypatch) -> None:
    repository, digest = IT_IMAGE.split("@")
    factory, scenario, _, client, token = worker
    client.app.state.evaluation_artifact_store = _CsvStore()
    with factory() as session:  # the broker checks the stored size, so record the CSV's
        artifacts = SqlAlchemyEvaluationArtifactRepository(session)
        record = artifacts.insert_quarantined(
            organization_id=scenario.org_id, sha256=INPUT_DIGEST, media_type="text/csv",
            size_bytes=len(CSV), scan_policy=SCAN_POLICY,
        )
        artifacts.mark_available(organization_id=scenario.org_id, artifact_id=record.artifact_id)
        session.commit()
    # The seeded digest is a placeholder ("c" * 64), not the hash of the stored bytes.
    monkeypatch.setattr(supervisor_module, "_digest", lambda data: INPUT_DIGEST if data == CSV else "mismatch")
    launcher = SandboxLauncher(SandboxConfig(
        docker_cli=shutil.which("docker"),
        docker_host=os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock"),
        require_rootless=os.environ.get("FAIRMIND_SANDBOX_IT_ROOTLESS") == "1",
        repository=repository,
        allowed_digests=frozenset({digest}),
        seccomp_profile=str(Path(__file__).resolve().parents[2] / "eval-runner" / "seccomp" / "sandbox.json"),
        cpus=1.0,
        max_memory_mib=256,
        max_processes=32,
        max_duration_seconds=60,
        max_disk_mib=16,
        max_input_bytes=1024 * 1024,
        max_output_bytes=16 * 1024,
    ))
    api = WorkerApiClient(client, token)
    sent: list[bytes] = []
    complete = api.complete
    api.complete = lambda claim, passport: (sent.append(passport), complete(claim, passport))[1]
    supervisor = Supervisor(
        api,
        launcher,
        _Signer(scenario.signing.private_key),
        SignerIdentity(issuer_id=scenario.signing.issuer_key, key_id=scenario.signing.key_id,
                       evaluator_id="inspect-postgres-evaluator"),
        adapters=IT_ADAPTERS,
        heartbeat_seconds=3600,
        retry_seconds=0,
    )

    assert supervisor.run_once() == "completed"

    # The container's metrics match the runner's own code on the same request, and the signed
    # Passport verifies with the admission verifier and the scenario's registered key.
    passport = parse_evidence_passport_v2(sent[0])
    expected = runner.evaluate(supervisor_module._tar(
        {"v": 1, "engine": "EV-TST-01", "params": {"baseline": 0.6}}, {"predictions": CSV}))
    assert passport["result"]["summary"] == {"engine": "EV-TST-01", "metrics": expected["metrics"]}
    assert Ed25519EvidenceVerifier()(
        signing_input=evidence_passport_v2_signature_bytes(passport),
        signature_b64url=passport["signature"]["value"],
        public_jwk=scenario.signing.public_jwk,
    ) is True
    with factory() as session:
        attempt = session.execute(
            text("SELECT id FROM governance_evaluation_suite_attempts WHERE run_id=:run_id "
                 "ORDER BY created_at LIMIT 1"), {"run_id": scenario.run_id},
        ).scalar_one()
    assert _states(factory, str(attempt))[:2] == ("succeeded", "succeeded")
