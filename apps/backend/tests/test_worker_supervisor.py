"""P1 S5 worker supervisor end to end: the real worker API, queue, input broker and admission on
PostgreSQL 14, with the sandbox behind a fake that runs apps/eval-runner/runner.py in process.

One test runs the real SandboxLauncher against Docker when FAIRMIND_SANDBOX_IT_IMAGE names the
built runner image as <repository>@sha256:<digest> (see tests/test_sandbox_docker.py).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tarfile
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import tests.test_verified_evidence_admission_postgres as admission_fixtures
from api.worker_main import create_worker_app
from src.domain.assurance.evidence_passport_v2 import (
    evidence_passport_v2_signature_bytes,
    parse_evidence_passport_v2,
)
from src.infrastructure.sandbox.launcher import (
    SandboxConfig,
    SandboxLauncher,
    SandboxRefused,
    SandboxResult,
    SandboxUnavailable,
    parse_runner_output,
)
from src.infrastructure.sandbox.supervisor import (
    PassportSigner,
    Supervisor,
    WorkerApi,
    WorkerHostSettings,
    build_supervisor_from_settings,
    runner_payload,
)
from src.infrastructure.security import Ed25519EvidenceVerifier
from src.infrastructure.db.repositories.evaluation_artifact_repository import (
    SqlAlchemyEvaluationArtifactRepository,
)
from src.application.services.evaluation_artifact_service import SCAN_POLICY
from tests.test_eval_runner import CSV, runner
from tests.test_evaluation_worker_api import _token, enabled
from tests.test_evaluation_worker_job_lifecycle_postgres import _audits, _cancel_now, _job, _states
from tests.test_evaluation_worker_queue_postgres import worker_queue_session_factory
from tests.test_verified_evidence_admission_postgres import (
    postgres_013k_session_factory,
    postgres_session_factory,
)

__all__ = [
    "enabled",
    "postgres_013k_session_factory",
    "postgres_session_factory",
    "worker_queue_session_factory",
]

IMAGE = os.environ.get("FAIRMIND_SANDBOX_IT_IMAGE", "")
FAKE_DIGEST = "sha256:" + "d" * 64
CSV_DIGEST = hashlib.sha256(CSV).hexdigest()
EVALUATOR_ID = "inspect-postgres-evaluator"  # the approved registration the scenario seeds
PG = pytest.mark.skipif(
    not os.getenv("FAIRMIND_TEST_POSTGRES_URL"),
    reason="requires FAIRMIND_TEST_POSTGRES_URL pointing to disposable PostgreSQL 14",
)


def test_runner_accepts_the_supervisor_payload() -> None:
    payload = runner_payload("EV-TST-01", {"baseline": 0.6}, {"predictions": CSV})
    line = runner._line(runner.evaluate(payload))
    result = parse_runner_output(line)
    assert result["engine"] == "EV-TST-01" and result["status"] in {"passed", "failed", "insufficient"}
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
        assert [(m.name, m.isreg()) for m in archive] == [("request.json", True), ("inputs/predictions", True)]


def test_worker_host_settings_need_no_app_secrets_and_fail_closed(monkeypatch) -> None:
    monkeypatch.delenv("WORKER_SUPERVISOR_API_URL", raising=False)
    monkeypatch.setenv("SANDBOX_LAUNCHER_ENABLED", "true")
    settings = WorkerHostSettings()  # no DATABASE_URL or JWT_SECRET needed
    assert settings.sandbox_launcher_enabled is True
    with pytest.raises(SandboxUnavailable):
        build_supervisor_from_settings(settings)


# ------------------------------------------------------------------ PostgreSQL end to end


def _suite_payload(digest):
    def payload(name):
        return {
            **_original_suite_payload(name),
            "configurationSchema": {
                "type": "object",
                "required": ["engine", "baseline"],
                "properties": {
                    "engine": {"type": "string", "const": "EV-TST-01", "x-fairmind-valueType": "symbol"},
                    "baseline": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "additionalProperties": False,
            },
            "configurationDefaults": {"engine": "EV-TST-01", "baseline": 0.6},
            "requiredInputRoles": ["predictions"],
            "budgets": {"maxCases": 200, "maxDurationSeconds": 60, "maxMemoryMiB": 256},
            "runnerImageDigest": digest,
        }

    return payload


_original_suite_payload = admission_fixtures._suite_payload
_original_target_payload = admission_fixtures._target_payload


def _target_payload(key):
    target = _original_target_payload(key)
    target["manifest"]["inputs"] = {"predictions": {"kind": "content_digest", "sha256": CSV_DIGEST}}
    return target


class _Store:
    def get_verified(self, digest: str) -> bytes:
        assert digest == CSV_DIGEST
        return CSV


class InProcessSandbox:
    """The runner's own code in process, behind the launcher's closed parse; or a scripted answer."""

    def __init__(self, answer=None) -> None:
        self.answer = answer
        self.payloads: list[bytes] = []
        self.calls: list[tuple[str, dict]] = []

    def start(self) -> int:
        return 0

    def run(self, digest, budgets, payload):
        self.calls.append((digest, dict(budgets)))
        self.payloads.append(payload)
        if callable(self.answer):
            return self.answer()
        if self.answer is not None:
            return self.answer
        return SandboxResult("completed", parse_runner_output(runner._line(runner.evaluate(payload))))


def _scenario(factory, monkeypatch, digest=FAKE_DIGEST, *, with_input=True):
    monkeypatch.setattr(admission_fixtures, "_suite_payload", _suite_payload(digest))
    monkeypatch.setattr(admission_fixtures, "_target_payload", _target_payload)
    scenario, _, queue, principal = _job(factory, suite_count=1)
    if with_input:
        with factory() as session:
            repository = SqlAlchemyEvaluationArtifactRepository(session)
            record = repository.insert_quarantined(
                organization_id=scenario.org_id, sha256=CSV_DIGEST, media_type="text/csv",
                size_bytes=len(CSV), scan_policy=SCAN_POLICY,
            )
            repository.mark_available(organization_id=scenario.org_id, artifact_id=record.artifact_id)
            session.commit()
    app = create_worker_app()
    app.state.evaluation_worker_queue = queue
    app.state.evaluation_artifact_store = _Store()
    api = WorkerApi(TestClient(app), _token(scenario.org_id, principal.principal_subject))
    signing = scenario.signing
    signer = PassportSigner(signing.private_key, issuer_id=signing.issuer_key, key_id=signing.key_id)
    return scenario, api, signer


def _supervisor(api, sandbox, signer, **kwargs):
    return Supervisor(api, sandbox, signer, evaluator_id=EVALUATOR_ID, evidence_ttl=timedelta(hours=12),
                      retry_delay=0, **kwargs)


def _attempt(factory, scenario):
    with factory() as session:
        return session.execute(
            text("SELECT id, technical_status, failure_code FROM governance_evaluation_suite_attempts "
                 "WHERE run_id=:run_id"),
            {"run_id": scenario.run_id},
        ).mappings().one()


def _capture_completions(api):
    sent: list[bytes] = []
    complete = api.complete

    def spy(attempt, lease, raw):
        sent.append(raw)
        return complete(attempt, lease, raw)

    api.complete = spy
    return sent


@PG
def test_supervisor_runs_signs_and_completes(worker_queue_session_factory, enabled, monkeypatch) -> None:
    factory = worker_queue_session_factory
    scenario, api, signer = _scenario(factory, monkeypatch)
    sent = _capture_completions(api)
    sandbox = InProcessSandbox()
    supervisor = _supervisor(api, sandbox, signer)

    assert supervisor.run_once() is True
    attempt = _attempt(factory, scenario)
    assert _states(factory, attempt["id"]) == ("succeeded",) * 3
    assert _audits(factory, scenario.org_id, "evaluation_v2.worker.completion_succeeded") == 1
    assert _audits(factory, scenario.org_id, "evaluation_v2.worker.input_granted") == 1

    # The sandbox got the suite's image and budgets, and exactly the brokered input.
    assert sandbox.calls == [(FAKE_DIGEST, {"maxCases": 200, "maxDurationSeconds": 60, "maxMemoryMiB": 256})]
    with tarfile.open(fileobj=io.BytesIO(sandbox.payloads[0]), mode="r:") as archive:
        request = json.loads(archive.extractfile("request.json").read())
        assert request == {"v": 1, "engine": "EV-TST-01", "params": {"baseline": 0.6}}
        assert archive.extractfile("inputs/predictions").read() == CSV

    # The signature verifies with the existing verifier and the scenario's registered key.
    passport = parse_evidence_passport_v2(sent[0])
    assert Ed25519EvidenceVerifier()(
        signing_input=evidence_passport_v2_signature_bytes(passport),
        signature_b64url=passport["signature"]["value"],
        public_jwk=scenario.signing.public_jwk,
    ) is True
    assert signer.public_jwk() == scenario.signing.public_jwk
    assert passport["evaluator"]["evaluatorId"] == EVALUATOR_ID
    assert passport["result"]["summary"]["engine"] == "EV-TST-01"
    assert set(passport["result"]["summary"]["metrics"]) <= runner.METRICS["EV-TST-01"]
    assert passport["artifacts"] == [] and passport["capturedAt"] == passport["signature"]["signedAt"]

    assert supervisor.run_once() is False  # nothing left to claim


def _timeout():
    return SandboxResult("timeout")


def _refused():
    raise SandboxRefused("image_not_allowed")


@PG
@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (_timeout, "worker_resource_exhausted"),
        (SandboxResult("oom"), "worker_resource_exhausted"),
        (SandboxResult("crashed"), "worker_execution_failed"),
        (SandboxResult("output_invalid"), "worker_output_invalid"),
        (SandboxResult("completed", {"v": 1, "error": "engine_failed"}), "worker_execution_failed"),
        (SandboxResult("completed", {"v": 1, "error": "output_too_large"}), "worker_output_invalid"),
        (SandboxResult("completed", {"v": 1, "engine": "EV-TST-02", "status": "passed", "metrics": {}}),
         "worker_output_invalid"),
        (_refused, "worker_dependency_unavailable"),
    ],
)
def test_every_other_ending_fails_with_a_fixed_code(
    worker_queue_session_factory, enabled, monkeypatch, answer, code
) -> None:
    factory = worker_queue_session_factory
    scenario, api, signer = _scenario(factory, monkeypatch)
    sent = _capture_completions(api)
    assert _supervisor(api, InProcessSandbox(answer), signer).run_once() is True
    attempt = _attempt(factory, scenario)
    assert (attempt["technical_status"], attempt["failure_code"]) == ("failed", code)
    assert sent == []


@PG
def test_an_unavailable_input_fails_before_any_sandbox_run(worker_queue_session_factory, enabled, monkeypatch) -> None:
    factory = worker_queue_session_factory
    scenario, api, signer = _scenario(factory, monkeypatch, with_input=False)
    sandbox = InProcessSandbox()
    assert _supervisor(api, sandbox, signer).run_once() is True
    attempt = _attempt(factory, scenario)
    assert (attempt["technical_status"], attempt["failure_code"]) == ("failed", "worker_dependency_unavailable")
    assert sandbox.payloads == []


@PG
def test_a_broken_host_fails_the_attempt_and_stops_the_loop(worker_queue_session_factory, enabled, monkeypatch) -> None:
    factory = worker_queue_session_factory
    scenario, api, signer = _scenario(factory, monkeypatch)

    def unavailable():
        raise SandboxUnavailable("docker daemon is not reachable")

    with pytest.raises(SandboxUnavailable):
        _supervisor(api, InProcessSandbox(unavailable), signer).run_once()
    attempt = _attempt(factory, scenario)
    assert (attempt["technical_status"], attempt["failure_code"]) == ("failed", "worker_dependency_unavailable")


@PG
def test_a_lease_lost_mid_run_sends_nothing_more(worker_queue_session_factory, enabled, monkeypatch) -> None:
    factory = worker_queue_session_factory
    scenario, api, signer = _scenario(factory, monkeypatch)
    sent = _capture_completions(api)
    beat_refused = threading.Event()
    heartbeat = api.heartbeat

    def watched(attempt, lease):
        try:
            return heartbeat(attempt, lease)
        except Exception:
            beat_refused.set()
            raise

    api.heartbeat = watched

    def cancelled_during_run():
        _cancel_now(factory, scenario)
        assert beat_refused.wait(10), "the heartbeat never saw the cancellation"
        return SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": "passed", "metrics": {}})

    assert _supervisor(api, InProcessSandbox(cancelled_during_run), signer, heartbeat_seconds=0.05).run_once()
    assert sent == []
    assert _attempt(factory, scenario)["technical_status"] == "cancelled"
    assert _audits(factory, scenario.org_id, "evaluation_v2.worker.completion_succeeded") == 0


@PG
@pytest.mark.skipif("@sha256:" not in IMAGE, reason="FAIRMIND_SANDBOX_IT_IMAGE is not set")
def test_real_docker_sandbox_end_to_end(worker_queue_session_factory, enabled, monkeypatch) -> None:
    factory = worker_queue_session_factory
    repository, digest = IMAGE.split("@")
    scenario, api, signer = _scenario(factory, monkeypatch, digest)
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
    launcher.start()
    sent = _capture_completions(api)
    assert _supervisor(api, launcher, signer).run_once() is True
    attempt = _attempt(factory, scenario)
    assert _states(factory, attempt["id"]) == ("succeeded",) * 3
    in_process = runner.evaluate(runner_payload("EV-TST-01", {"baseline": 0.6}, {"predictions": CSV}))
    assert parse_evidence_passport_v2(sent[0])["result"]["summary"]["metrics"] == in_process["metrics"]
