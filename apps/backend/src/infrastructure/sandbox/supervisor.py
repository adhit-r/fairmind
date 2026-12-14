"""Evaluation worker supervisor (P1 S5): lease an attempt, run it in the sandbox, sign the result.

One loop, one attempt at a time, on the worker host as `fmworker`
(docs/operations/rootless-docker-sandbox.md):

  claim -> start -> read each input through the lease-bound broker -> one sandbox run
  (tar in on stdin, one JSON line out) -> sign an Evidence Passport V2 -> complete

or `fail` with one of the queue's fixed codes. Nothing from the sandbox is trusted beyond the
launcher's closed parse; the Passport carries only the runner's allowlisted metrics. It talks to
the internal :8100 worker API only, never to the database, and it never logs a token.

Run: ``python -m src.infrastructure.sandbox.supervisor`` with WorkerHostSettings in the environment.
``--public-jwk`` prints the signing key's public JWK for the trust administration API.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import logging
import sys
import tarfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Protocol

import httpx
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from src.domain.assurance.evaluation_v2 import canonical_json_bytes
from src.domain.assurance.evidence_passport_v2 import (
    CLAIM_BOUNDARY,
    PASSPORT_REVISION,
    SCHEMA_VERSION,
    EvidencePassportV2ValidationError,
    evidence_passport_v2_content_hash,
    evidence_passport_v2_signature_bytes,
    expected_execution_binding_v2,
    parse_evidence_passport_v2,
)
from src.infrastructure.sandbox.launcher import SandboxRefused, SandboxResult, SandboxUnavailable

logger = logging.getLogger("fairmind.worker_supervisor")

LEASE_TOKEN_HEADER = "X-FairMind-Lease-Token"
INPUT_DIGEST_HEADER = "X-FairMind-Input-Sha256"
HEARTBEAT_SECONDS = 20  # the queue's HEARTBEAT_INTERVAL_SECONDS; the lease lasts 60

# Runner status -> Passport evidence result. technicalStatus is always "succeeded" here:
# the queue completes only a signed succeeded result, and every other ending is a fail code.
_EVIDENCE_RESULT = {"passed": "passed", "failed": "failed", "insufficient": "insufficient_data"}
_OUTCOME_FAILURE = {
    "timeout": "worker_resource_exhausted",
    "oom": "worker_resource_exhausted",
    "crashed": "worker_execution_failed",
    "output_invalid": "worker_output_invalid",
}
_RUNNER_ERROR_FAILURE = {"output_too_large": "worker_output_invalid"}  # the rest: execution failed
_REFUSED_FAILURE = {
    "image_not_allowed": "worker_dependency_unavailable",
    "budget_exceeds_host": "worker_dependency_unavailable",
    "input_too_large": "worker_resource_exhausted",
}


class WorkerStop(Exception):
    """The API answered stop: the lease is gone, foreign or the request was refused."""


class WorkerRetry(Exception):
    """The API or the network could not answer now; the lease may still be live."""


class Sandbox(Protocol):
    """The slice of SandboxLauncher the supervisor uses; tests fake it."""

    def start(self) -> int: ...

    def run(self, digest: str, budgets: Mapping[str, Any], payload: bytes) -> SandboxResult: ...


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class WorkerApi:
    """The internal worker API over one httpx client; tokens travel only in headers."""

    def __init__(self, client: httpx.Client, service_token: str) -> None:
        self._client = client
        self._auth = {"Authorization": f"Bearer {service_token}"}

    def _call(self, method: str, path: str, lease: str | None = None, content: bytes | None = None) -> httpx.Response:
        headers = dict(self._auth)
        if lease is not None:
            headers[LEASE_TOKEN_HEADER] = lease
        try:
            response = self._client.request(method, path, headers=headers, content=content)
        except httpx.HTTPError:
            raise WorkerRetry from None
        if response.status_code == 409:
            raise WorkerStop
        if response.status_code not in (200, 204):
            raise WorkerRetry
        return response

    def claim(self) -> tuple[dict[str, Any], str] | None:
        response = self._call("POST", "/worker/v1/claim")
        if response.status_code == 204:
            return None
        return response.json(), response.headers[LEASE_TOKEN_HEADER]

    def start(self, attempt_id: str, lease: str) -> None:
        self._call("POST", f"/worker/v1/attempts/{attempt_id}/start", lease)

    def heartbeat(self, attempt_id: str, lease: str) -> dict[str, Any]:
        return self._call("POST", f"/worker/v1/attempts/{attempt_id}/heartbeat", lease).json()

    def fail(self, attempt_id: str, lease: str, failure_code: str) -> None:
        body = json.dumps({"failureCode": failure_code}).encode()
        self._call("POST", f"/worker/v1/attempts/{attempt_id}/fail", lease, body)

    def complete(self, attempt_id: str, lease: str, raw_passport: bytes) -> dict[str, Any]:
        return self._call("POST", f"/worker/v1/attempts/{attempt_id}/complete", lease, raw_passport).json()

    def read_input(self, attempt_id: str, lease: str, role: str) -> tuple[bytes, str]:
        response = self._call("GET", f"/worker/v1/attempts/{attempt_id}/inputs/{role}", lease)
        return response.content, response.headers.get(INPUT_DIGEST_HEADER, "")


class PassportSigner:
    """Signs Evidence Passport V2 with an Ed25519 worker key, in the exact form admission verifies."""

    def __init__(self, private_key: Ed25519PrivateKey, *, issuer_id: str, key_id: str) -> None:
        self._key = private_key
        self.issuer_id = issuer_id
        self.key_id = key_id

    @classmethod
    def from_pem_file(cls, path: str, *, issuer_id: str, key_id: str) -> "PassportSigner":
        with open(path, "rb") as handle:
            key = serialization.load_pem_private_key(handle.read(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("the worker signing key must be Ed25519")
        return cls(key, issuer_id=issuer_id, key_id=key_id)

    def public_jwk(self) -> dict[str, str]:
        raw = self._key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return {"crv": "Ed25519", "kty": "OKP", "x": _b64url(raw)}

    def sign(self, passport: dict[str, Any], signed_at: str) -> bytes:
        passport["signature"] = {
            "algorithm": "Ed25519",
            "issuerId": self.issuer_id,
            "keyId": self.key_id,
            "signedAt": signed_at,
            "value": "",
        }
        passport["contentHash"] = evidence_passport_v2_content_hash(passport)
        passport["signature"]["value"] = _b64url(self._key.sign(evidence_passport_v2_signature_bytes(passport)))
        raw = canonical_json_bytes(passport)
        parse_evidence_passport_v2(raw)  # the closed contract, checked before anything leaves
        return raw


def runner_payload(engine: str, params: Mapping[str, Any], files: Mapping[str, bytes]) -> bytes:
    """The runner's stdin: an uncompressed tar of request.json and one inputs/<slot> per input."""
    request = json.dumps({"v": 1, "engine": engine, "params": dict(params)}, allow_nan=False).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in (("request.json", request), *((f"inputs/{role}", data) for role, data in files.items())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o444
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class _Heartbeat(threading.Thread):
    """Renews the lease while the sandbox runs; records a lost lease instead of raising."""

    def __init__(self, beat: Callable[[], Any], interval: float) -> None:
        super().__init__(daemon=True)
        self._beat = beat
        self._interval = interval
        self._stopped = threading.Event()
        self.lost = False

    def run(self) -> None:
        while not self._stopped.wait(self._interval):
            try:
                self._beat()
            except WorkerStop:
                self.lost = True
                return
            except WorkerRetry:
                continue  # the next beat may land; the lease outlives two missed beats

    def stop(self) -> None:
        self._stopped.set()
        self.join()


class _Failed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Supervisor:
    def __init__(
        self,
        api: WorkerApi,
        sandbox: Sandbox,
        signer: PassportSigner,
        *,
        evaluator_id: str,
        evidence_ttl: timedelta,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        retries: int = 3,
        retry_delay: float = 2.0,
    ) -> None:
        self._api = api
        self._sandbox = sandbox
        self._signer = signer
        self._evaluator_id = evaluator_id
        self._ttl = evidence_ttl
        self._heartbeat_seconds = heartbeat_seconds
        self._retries = retries
        self._retry_delay = retry_delay

    def run_forever(self, poll_seconds: float) -> None:
        self._sandbox.start()
        while True:
            try:
                handled = self.run_once()
            except WorkerRetry:
                handled = False
            if not handled:
                time.sleep(poll_seconds)

    def _retrying(self, call: Callable[[], Any]) -> Any:
        for attempt in range(self._retries):
            try:
                return call()
            except WorkerRetry:
                if attempt == self._retries - 1:
                    raise
                time.sleep(self._retry_delay)

    def run_once(self) -> bool:
        """Handles one leased attempt; False when there was none to claim.

        A stop at any point means the lease is no longer ours: nothing more is sent for it.
        SandboxUnavailable fails the attempt and propagates, so a broken host stops the loop.
        """
        claimed = self._api.claim()
        if claimed is None:
            return False
        lease, token = claimed
        attempt = str(lease["attemptId"])
        try:
            self._retrying(lambda: self._api.start(attempt, token))
            beat = _Heartbeat(lambda: self._api.heartbeat(attempt, token), self._heartbeat_seconds)
            beat.start()
            try:
                result = self._execute(lease, attempt, token)
            except _Failed as failed:
                result = failed
            except SandboxUnavailable:
                self._retrying(lambda: self._api.fail(attempt, token, "worker_dependency_unavailable"))
                raise
            finally:
                beat.stop()
            # shortcut: a lease lost mid-run still lets the sandbox finish (its own wall clock
            # bounds it); only the completion is skipped. Kill on loss if runs grow long.
            if beat.lost:
                logger.warning("Attempt %s lost its lease during the run", attempt)
                return True
            if isinstance(result, _Failed):
                self._retrying(lambda: self._api.fail(attempt, token, result.code))
                logger.info("Attempt %s failed: %s", attempt, result.code)
                return True
            signed_at = str(self._retrying(lambda: self._api.heartbeat(attempt, token))["serverTime"])
            try:
                raw = self._signer.sign(self._passport(result, signed_at), signed_at)
            except EvidencePassportV2ValidationError as error:
                logger.warning("Attempt %s produced an unsignable Passport: %s", attempt, error.code)
                self._retrying(lambda: self._api.fail(attempt, token, "worker_output_invalid"))
                return True
            receipt = self._retrying(lambda: self._api.complete(attempt, token, raw))
            logger.info("Attempt %s completed: %s", attempt, receipt.get("evidenceResultStatus"))
            return True
        except WorkerStop:
            logger.warning("Attempt %s: the worker API answered stop; the lease is no longer held", attempt)
            return True

    def _execute(self, lease: Mapping[str, Any], attempt: str, token: str) -> dict[str, Any]:
        envelope = lease["envelope"]
        suite_execution_id = str(lease["suiteExecutionId"])
        try:
            binding = expected_execution_binding_v2(envelope, suite_execution_id)
        except EvidencePassportV2ValidationError:
            raise _Failed("worker_execution_failed") from None
        suite = next(s for s in envelope["suites"] if s["suiteExecutionId"] == suite_execution_id)
        configuration = dict(suite["configuration"])
        engine = configuration.pop("engine", None)
        if not isinstance(engine, str):
            raise _Failed("worker_execution_failed")  # the suite names no sandbox engine

        files: dict[str, bytes] = {}
        for role in suite["inputRoles"]:
            expected = suite["inputs"][role]["sha256"]
            try:
                data, digest = self._retrying(lambda role=role: self._api.read_input(attempt, token, role))
            except WorkerStop:
                # The broker's one opaque stop: input unavailable, or a lost lease. If the
                # lease is gone, the fail below answers stop too and nothing more is sent.
                raise _Failed("worker_dependency_unavailable") from None
            if digest != expected or hashlib.sha256(data).hexdigest() != expected:
                raise _Failed("worker_dependency_unavailable")
            files[role] = data

        try:
            outcome = self._sandbox.run(suite["runnerImageDigest"], suite["budgets"], runner_payload(engine, configuration, files))
        except SandboxRefused as refused:
            raise _Failed(_REFUSED_FAILURE.get(refused.code, "worker_execution_failed")) from None
        if outcome.outcome != "completed" or outcome.output is None:
            raise _Failed(_OUTCOME_FAILURE.get(outcome.outcome, "worker_execution_failed"))
        output = outcome.output
        if "error" in output:
            raise _Failed(_RUNNER_ERROR_FAILURE.get(output["error"], "worker_execution_failed"))
        if output["engine"] != engine:
            raise _Failed("worker_output_invalid")
        return {"binding": binding, "suite": suite, "engine": engine, "status": output["status"], "metrics": output["metrics"]}

    def _passport(self, result: Mapping[str, Any], captured_at: str) -> dict[str, Any]:
        binding, suite = result["binding"], result["suite"]
        expires_at = (datetime.fromisoformat(captured_at) + self._ttl).isoformat()
        return {
            "schemaVersion": SCHEMA_VERSION,
            "passportId": str(uuid.uuid4()),
            "passportRevision": PASSPORT_REVISION,
            "claimBoundary": CLAIM_BOUNDARY,
            "organizationId": binding["organizationId"],
            "workspaceId": binding["workspaceId"],
            "systemId": binding["systemId"],
            "executionBinding": binding,
            "evaluator": {
                "issuerId": self._signer.issuer_id,
                "evaluatorId": self._evaluator_id,
                "sourceType": binding["deliveryMode"],
                "adapterName": suite["adapterName"],
                "adapterVersion": suite["adapterVersion"],
                "resultContractVersion": suite["resultContractVersion"],
            },
            "result": {
                "technicalStatus": "succeeded",
                "evidenceResultStatus": _EVIDENCE_RESULT[result["status"]],
                "summary": {"engine": result["engine"], "metrics": result["metrics"]},
            },
            "artifacts": [],  # output artifact storage is not built; completion refuses artifacts
            "limitations": [],
            "capturedAt": captured_at,
            "expiresAt": expires_at,
        }


class WorkerHostSettings(BaseSettings):
    """Worker host settings, from the environment only (/etc/fairmind/worker.env under systemd).

    Deliberately not config.settings: the worker host holds no database URL or app secrets.
    """

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    # Sandbox launcher; setup and the memory budget are in docs/operations/rootless-docker-sandbox.md.
    sandbox_launcher_enabled: bool = False
    sandbox_docker_cli: str = "/usr/bin/docker"
    sandbox_docker_host: str = ""  # the rootless daemon, e.g. unix:///run/user/<uid>/docker.sock
    sandbox_require_rootless: bool = True
    sandbox_runner_repository: str = ""  # registry path of apps/eval-runner, without tag or digest
    sandbox_runner_digests: str = ""  # comma-separated sha256:<hex> allowlist
    sandbox_seccomp_profile: str = ""  # absolute path to apps/eval-runner/seccomp/sandbox.json
    sandbox_cpus: float = 1.0
    sandbox_max_memory_mib: int = 512
    sandbox_max_processes: int = 64
    sandbox_max_duration_seconds: int = 300
    sandbox_max_disk_mib: int = 64
    sandbox_max_input_bytes: int = 32 * 1024 * 1024
    sandbox_max_output_bytes: int = 16 * 1024
    # Supervisor
    worker_supervisor_api_url: str = ""  # the worker API base URL
    worker_supervisor_service_token: SecretStr | None = None  # from scripts/mint_worker_token.py
    worker_supervisor_signing_key_path: str = ""  # Ed25519 PKCS#8 PEM, readable only by fmworker
    worker_supervisor_issuer_id: str = ""
    worker_supervisor_key_id: str = ""
    worker_supervisor_evaluator_id: str = ""  # an approved evaluator registration for this key
    worker_supervisor_poll_seconds: int = Field(default=10, ge=1, le=300)
    worker_supervisor_evidence_ttl_seconds: int = Field(default=86400, ge=60, le=30 * 86400)


def build_supervisor_from_settings(settings: WorkerHostSettings) -> tuple[Supervisor, int]:
    from src.infrastructure.sandbox.launcher import SandboxConfig, SandboxLauncher

    token = settings.worker_supervisor_service_token
    required = (
        settings.worker_supervisor_api_url,
        token.get_secret_value() if token else "",
        settings.worker_supervisor_signing_key_path,
        settings.worker_supervisor_issuer_id,
        settings.worker_supervisor_key_id,
        settings.worker_supervisor_evaluator_id,
    )
    if not all(required):
        raise SandboxUnavailable("the worker supervisor settings are incomplete")
    client = httpx.Client(base_url=settings.worker_supervisor_api_url, timeout=30.0)
    supervisor = Supervisor(
        WorkerApi(client, token.get_secret_value()),
        SandboxLauncher(SandboxConfig.from_settings(settings)),
        PassportSigner.from_pem_file(
            settings.worker_supervisor_signing_key_path,
            issuer_id=settings.worker_supervisor_issuer_id,
            key_id=settings.worker_supervisor_key_id,
        ),
        evaluator_id=settings.worker_supervisor_evaluator_id,
        evidence_ttl=timedelta(seconds=settings.worker_supervisor_evidence_ttl_seconds),
    )
    return supervisor, settings.worker_supervisor_poll_seconds


def main(argv: list[str] | None = None) -> int:
    settings = WorkerHostSettings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--public-jwk", action="store_true", help="print the signing key's public JWK and exit")
    args = parser.parse_args(argv)
    if args.public_jwk:
        signer = PassportSigner.from_pem_file(settings.worker_supervisor_signing_key_path, issuer_id="", key_id="")
        print(json.dumps(signer.public_jwk(), sort_keys=True))
        return 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    supervisor, poll_seconds = build_supervisor_from_settings(settings)
    supervisor.run_forever(poll_seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "PassportSigner",
    "Sandbox",
    "Supervisor",
    "WorkerApi",
    "WorkerRetry",
    "WorkerHostSettings",
    "WorkerStop",
    "build_supervisor_from_settings",
    "runner_payload",
]
