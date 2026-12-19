"""P1 S5 supervisor: runs one leased suite attempt at a time in the sandbox and signs the result.

claim -> check the suite -> start -> (heartbeat throughout) fetch inputs -> sandbox -> final
heartbeat -> Ed25519 Passport signed in KMS -> complete. Anything that goes wrong becomes one of
the queue's fixed failure codes. The runner's stdout is hostile: only the parsed, allowlisted line
from the launcher reaches the Passport, and only its engine, status and metrics.

Runs as host user ``fmworker`` (docs/operations/rootless-docker-sandbox.md), never in the API.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import math
import tarfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar

from src.application.ports.evaluation_worker_queue import HEARTBEAT_INTERVAL_SECONDS
from src.application.services.eval_engines.model import accuracy_verdict
from src.domain.assurance.evaluation_v2 import canonical_json
from src.domain.assurance.evidence_passport_v2 import (
    evidence_passport_v2_content_hash,
    evidence_passport_v2_signature_bytes,
    expected_execution_binding_v2,
    normalize_evidence_passport_v2,
)
from src.infrastructure.sandbox.launcher import SandboxRefused, SandboxUnavailable
from src.infrastructure.worker.api_client import Claim, LeaseStop, WorkerApiClient, WorkerRetry
from src.infrastructure.worker.signer import SignerUnavailable

logger = logging.getLogger(__name__)

T = TypeVar("T")

EXECUTION_FAILED = "worker_execution_failed"
OUTPUT_INVALID = "worker_output_invalid"
RESOURCE_EXHAUSTED = "worker_resource_exhausted"
DEPENDENCY_UNAVAILABLE = "worker_dependency_unavailable"

_OUTCOME_FAILURES = {
    "timeout": RESOURCE_EXHAUSTED,
    "oom": RESOURCE_EXHAUSTED,
    "crashed": EXECUTION_FAILED,
    "output_invalid": OUTPUT_INVALID,
}
_RUNNER_ERROR_FAILURES = {"input_too_large": RESOURCE_EXHAUSTED, "output_too_large": RESOURCE_EXHAUSTED}
_REFUSAL_FAILURES = {"input_too_large": RESOURCE_EXHAUSTED, "budget_exceeds_host": RESOURCE_EXHAUSTED}
_RESULT_STATUS = {"passed": "passed", "failed": "failed", "insufficient": "insufficient_data"}

# The server caps a Passport's life at the trust policy's maximum evidence age and the key's end.
PASSPORT_LIFETIME = timedelta(days=30)


@dataclass(frozen=True)
class RunnerAdapter:
    """How one suite adapter (name, version) drives an apps/eval-runner engine."""

    name: str
    version: str
    result_contract: str
    engine: str
    slots: Mapping[str, str]  # envelope input role -> runner input slot
    metrics: frozenset[str]  # the only metric names that may reach a signed Passport
    # (metrics, suite configuration) -> (status, why): the engine's own verdict, run again on the host so the
    # container cannot choose its status; raises ValueError when the metrics are out of range or inconsistent.
    verdict: Callable[[dict[str, Any], dict[str, Any]], tuple[str, str]]


ADAPTERS: Mapping[tuple[str, str], RunnerAdapter] = {
    (adapter.name, adapter.version): adapter
    for adapter in (
        RunnerAdapter(
            "ev-tst-01", "1.0.0", "1.0.0", "EV-TST-01", {"predictions": "predictions"},
            frozenset({"rows", "errors", "value", "accuracy", "macroF1", "mae", "rmse", "r2",
                       "baseline", "lastRelease", "dropVsLastRelease"}),  # apps/eval-runner METRICS
            accuracy_verdict,
        ),
    )
}


@dataclass(frozen=True)
class SignerIdentity:
    """The registered issuer key and evaluator this worker host signs as."""

    issuer_id: str
    key_id: str
    evaluator_id: str


class AttemptFailed(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code


def _number(value: Any) -> bool:
    """A finite int or float, or None for a metric the engine leaves empty (r2, baseline, lastRelease)."""
    return value is None or (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value))


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _tar(request: dict[str, Any], files: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in (("request.json", json.dumps(request).encode()),
                           *((f"inputs/{slot}", data) for slot, data in files.items())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o444
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class _Heartbeat:
    """Keeps the lease alive from a thread while the attempt works; ``lost`` once the API says stop."""

    def __init__(self, api: WorkerApiClient, claim: Claim, interval: float) -> None:
        self.lost = False
        self._api, self._claim, self._interval = api, claim, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="lease-heartbeat", daemon=True)

    def __enter__(self) -> "_Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._api.heartbeat(self._claim)
            except LeaseStop as stop:
                if stop.status == 409:
                    self.lost = True
                    return
            except Exception:  # noqa: BLE001 - a thread that dies here would let the lease lapse
                logger.warning("heartbeat failed; retrying", exc_info=True)


class Supervisor:
    def __init__(
        self,
        api: WorkerApiClient,
        launcher: Any,
        signer: Any,
        identity: SignerIdentity,
        *,
        adapters: Mapping[tuple[str, str], RunnerAdapter] = ADAPTERS,
        heartbeat_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
        retry_seconds: float = 2.0,
        retries: int = 5,
    ) -> None:
        self.api, self.launcher, self.signer, self.identity = api, launcher, signer, identity
        self.adapters = adapters
        self.heartbeat_seconds = heartbeat_seconds
        self.retry_seconds = retry_seconds
        self.retries = retries

    def run_once(self) -> str | None:
        """Claim and finish one attempt. None when the queue is empty, else what happened.

        Raises SandboxUnavailable, before claiming, while the sandbox daemon fails its checks:
        a claimed attempt that then fails is terminal, so an outage must not drain the queue.
        """
        self.launcher.start()
        claim = self.api.claim()
        if claim is None:
            return None
        outcome = self._attempt(claim)
        logger.info("attempt %s: %s", claim.attempt_id, outcome)
        return outcome

    def _retrying(self, call: Callable[[], T]) -> T:
        for _ in range(self.retries - 1):
            try:
                return call()
            except WorkerRetry:
                time.sleep(self.retry_seconds)
        return call()

    def _attempt(self, claim: Claim) -> str:
        # An expired running lease is terminal on the server, so every exit after start either
        # completes, fails with a code, or has already been told the lease is gone.
        try:
            try:
                suite, adapter = self._suite(claim)
                self._retrying(lambda: self.api.start(claim))
                with _Heartbeat(self.api, claim, self.heartbeat_seconds) as beat:
                    payload = self._payload(claim, suite, adapter)
                    result = self._sandbox(suite, payload)
                    if beat.lost:
                        return "lease_lost"
                    passport = self._passport(claim, suite, self._result(adapter, result, suite.get("configuration") or {}))
                    if beat.lost:
                        return "lease_lost"
                    try:
                        self._retrying(lambda: self.api.complete(claim, passport))
                    except LeaseStop as stop:
                        # Validated before signing, so a refusal here is trust or chronology.
                        raise AttemptFailed(EXECUTION_FAILED, f"completion refused ({stop.status})") from stop
                return "completed"
            except WorkerRetry as error:
                raise AttemptFailed(DEPENDENCY_UNAVAILABLE, f"worker API unavailable: {error}") from error
            except LeaseStop as stop:
                if stop.status == 409:  # only stop means the lease is gone
                    raise
                raise AttemptFailed(DEPENDENCY_UNAVAILABLE, f"worker API refused ({stop.status})") from stop
            except AttemptFailed:
                raise
            except Exception as error:  # noqa: BLE001 - never leave a running lease to expire silently
                logger.exception("attempt %s: unexpected error", claim.attempt_id)
                raise AttemptFailed(EXECUTION_FAILED, f"unexpected {type(error).__name__}") from error
        except LeaseStop:
            return "lease_lost"
        except AttemptFailed as failure:
            code = failure.code
            logger.warning("attempt %s failed: %s (%s)", claim.attempt_id, code, failure)
            try:
                self._retrying(lambda: self.api.fail(claim, code))
            except Exception:  # noqa: BLE001 - expiry recovery settles it
                return "lease_lost"
            return code

    def _suite(self, claim: Claim) -> tuple[Mapping[str, Any], RunnerAdapter]:
        suite = next((s for s in claim.envelope.get("suites", [])
                      if s.get("suiteExecutionId") == claim.suite_execution_id), None)
        if suite is None:
            raise AttemptFailed(EXECUTION_FAILED, "the envelope has no suite for this attempt")
        adapter = self.adapters.get((suite.get("adapterName"), suite.get("adapterVersion")))
        if adapter is None or suite.get("resultContractVersion") != adapter.result_contract:
            raise AttemptFailed(EXECUTION_FAILED, "no runner adapter for this suite")
        if not suite.get("runnerImageDigest"):
            raise AttemptFailed(EXECUTION_FAILED, "the suite names no runner image")
        return suite, adapter

    def _payload(self, claim: Claim, suite: Mapping[str, Any], adapter: RunnerAdapter) -> bytes:
        inputs = suite.get("inputs") or {}
        files = {}
        for role, slot in adapter.slots.items():
            descriptor = inputs.get(role)
            if not isinstance(descriptor, Mapping) or not descriptor.get("sha256"):
                raise AttemptFailed(EXECUTION_FAILED, f"the suite has no {role} input")
            data = self._retrying(lambda role=role: self.api.read_input(claim, role))
            if _digest(data) != descriptor["sha256"]:
                raise AttemptFailed(EXECUTION_FAILED, f"the {role} input does not match its digest")
            files[slot] = data
        request = {"v": 1, "engine": adapter.engine, "params": dict(suite.get("configuration") or {})}
        return _tar(request, files)

    def _sandbox(self, suite: Mapping[str, Any], payload: bytes) -> Any:
        try:
            return self.launcher.run(suite["runnerImageDigest"], suite.get("budgets") or {}, payload)
        except SandboxRefused as refused:
            raise AttemptFailed(_REFUSAL_FAILURES.get(refused.code, EXECUTION_FAILED),
                                f"sandbox refused: {refused.code}") from refused
        except SandboxUnavailable as error:
            raise AttemptFailed(DEPENDENCY_UNAVAILABLE, f"sandbox unavailable: {error}") from error

    def _result(self, adapter: RunnerAdapter, result: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        if result.outcome != "completed":
            raise AttemptFailed(_OUTCOME_FAILURES.get(result.outcome, EXECUTION_FAILED),
                                f"sandbox {result.outcome}")
        output = result.output
        if "error" in output:
            raise AttemptFailed(_RUNNER_ERROR_FAILURES.get(output["error"], EXECUTION_FAILED),
                                f"runner error: {output['error']}")
        status = _RESULT_STATUS.get(output.get("status"))
        metrics = output.get("metrics")
        if (output.get("engine") != adapter.engine or status is None or not isinstance(metrics, dict)
                or not set(metrics) <= adapter.metrics):
            raise AttemptFailed(OUTPUT_INVALID, "runner output does not match the suite's engine")
        if not all(_number(v) for v in metrics.values()):
            raise AttemptFailed(OUTPUT_INVALID, "a metric is not a finite number")  # no text leaves through a metric
        try:
            expected, _ = adapter.verdict(dict(metrics), dict(params))
        except (ValueError, TypeError, KeyError) as error:
            raise AttemptFailed(OUTPUT_INVALID, f"runner metrics are inconsistent: {error}") from error
        if _RESULT_STATUS[expected] != status:
            raise AttemptFailed(OUTPUT_INVALID, f"runner reported {output['status']}, its metrics give {expected}")
        return {
            "technicalStatus": "succeeded",
            "evidenceResultStatus": status,
            "summary": {"engine": adapter.engine, "metrics": metrics},
        }

    def _passport(self, claim: Claim, suite: Mapping[str, Any], result: dict[str, Any]) -> bytes:
        # The final heartbeat's database time: after start, before the complete call, and it
        # renews the lease for the signing round trip.
        beat = self._retrying(lambda: self.api.heartbeat(claim))
        now = datetime.fromisoformat(beat["serverTime"]).astimezone(timezone.utc)
        envelope = claim.envelope
        identity = self.identity
        payload: dict[str, Any] = {
            "schemaVersion": "2.0.0",
            # The attempt id: completion refuses a Passport signed for any other attempt.
            "passportId": claim.attempt_id,
            "passportRevision": 1,
            "claimBoundary": "supporting_evidence_only",
            "organizationId": envelope["organizationId"],
            "workspaceId": envelope["workspaceId"],
            "systemId": envelope["systemId"],
            "executionBinding": expected_execution_binding_v2(envelope, claim.suite_execution_id),
            "evaluator": {
                "issuerId": identity.issuer_id,
                "evaluatorId": identity.evaluator_id,
                "sourceType": envelope["deliveryMode"],
                "adapterName": suite["adapterName"],
                "adapterVersion": suite["adapterVersion"],
                "resultContractVersion": suite["resultContractVersion"],
            },
            "result": result,
            "artifacts": [],
            "limitations": [],
            "capturedAt": now.isoformat(),
            "expiresAt": (now + PASSPORT_LIFETIME).isoformat(),
            "signature": {
                "algorithm": "Ed25519",
                "issuerId": identity.issuer_id,
                "keyId": identity.key_id,
                "signedAt": now.isoformat(),
                "value": _b64url(bytes(64)),  # excluded from both hashes; replaced below
            },
        }
        payload["contentHash"] = evidence_passport_v2_content_hash(payload)
        try:
            # The admission rules, run before KMS signs anything the server would refuse.
            normalize_evidence_passport_v2(payload)
        except ValueError as error:
            raise AttemptFailed(OUTPUT_INVALID, f"the Passport would be refused: {error}") from error
        try:
            signature = self.signer.sign(evidence_passport_v2_signature_bytes(payload))
        except SignerUnavailable as error:
            raise AttemptFailed(DEPENDENCY_UNAVAILABLE, f"signer unavailable: {error}") from error
        payload["signature"]["value"] = _b64url(signature)
        return canonical_json(payload).encode("utf-8")
