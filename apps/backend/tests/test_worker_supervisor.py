"""P1 S5 supervisor, signer and worker API client, without a database (tests/test_worker_supervisor_postgres.py
runs the same supervisor against the real worker API and admission)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from src.domain.assurance.evidence_passport_v2 import (
    evidence_passport_v2_content_hash,
    evidence_passport_v2_signature_bytes,
)
from src.infrastructure.sandbox.launcher import SandboxRefused, SandboxResult, SandboxUnavailable
from src.infrastructure.worker import supervisor as supervisor_module
from src.infrastructure.worker.api_client import Claim, LeaseStop, WorkerApiClient, WorkerRetry
from src.infrastructure.worker.signer import KmsEd25519Signer, SignerUnavailable, public_jwk
from src.application.evaluation_worker_adapters import ADAPTERS
from src.infrastructure.worker.supervisor import SignerIdentity, Supervisor

INPUT = b"y_true,y_pred\n1,1\n0,1\n"
DIGEST = "sha256:" + "a" * 64
IDENTITY = SignerIdentity(issuer_id="acme-worker", key_id="acme-key-1", evaluator_id="acme-ev-tst")
# What the runner returns for 200 rows, 10 wrong, against the suite's baseline of 0.4.
METRICS = {"rows": 200, "errors": 10, "value": 0.95, "accuracy": 0.95, "macroF1": 0.95, "baseline": 0.4, "lastRelease": None}
PASSED = SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": "passed", "metrics": METRICS})


def _claim(**suite_overrides) -> Claim:
    suite = {
        "suiteExecutionId": "suite-1", "adapterName": "ev-tst-01", "adapterVersion": "1.0.0",
        "resultContractVersion": "1.0.0", "runnerImageDigest": DIGEST,
        "budgets": {"maxDurationSeconds": 60}, "configuration": {"baseline": 0.4},
        "inputs": {"predictions": {"kind": "content_digest", "sha256": hashlib.sha256(INPUT).hexdigest()}},
        **suite_overrides,
    }
    envelope = {"organizationId": "org-1", "workspaceId": "ws-1", "systemId": "sys-1",
                "deliveryMode": "fairmind_worker", "suites": [suite]}
    return Claim("attempt-1", "suite-1", 1, envelope, "lease-token")


class FakeApi:
    def __init__(self, claim: Claim | None, *, heartbeat_stop=0, complete_retries=0, input_error=None,
                 complete_refused=False):
        self.complete_refused = complete_refused
        self._claim = claim
        self.calls: list[str] = []
        self.completed: list[bytes] = []
        self.failed: list[str] = []
        self.heartbeat_stop = heartbeat_stop
        self.complete_retries = complete_retries
        self.input_error = input_error

    def claim(self):
        self.calls.append("claim")
        return self._claim

    def start(self, claim):
        self.calls.append("start")
        return {}

    def heartbeat(self, claim):
        self.calls.append("heartbeat")
        if self.heartbeat_stop:
            raise LeaseStop(self.heartbeat_stop)
        return {"serverTime": "2026-12-14T10:00:00.123456+00:00"}

    def read_input(self, claim, role):
        self.calls.append(f"input:{role}")
        if self.input_error:
            raise self.input_error
        return INPUT

    def fail(self, claim, code):
        self.calls.append("fail")
        self.failed.append(code)
        return {}

    def complete(self, claim, passport):
        self.calls.append("complete")
        self.completed.append(passport)
        if self.complete_refused:
            raise LeaseStop(409)
        if self.complete_retries:
            self.complete_retries -= 1
            raise WorkerRetry("503")
        return {}


class FakeLauncher:
    def __init__(self, result=PASSED, error=None, host_error=None):
        self.result, self.error, self.host_error = result, error, host_error
        self.payloads: list[bytes] = []

    def start(self):
        if self.host_error:
            raise self.host_error
        return 0

    def run(self, digest, budgets, payload):
        self.payloads.append(payload)
        if self.error:
            raise self.error
        return self.result


class LocalSigner:
    def __init__(self):
        self.key = Ed25519PrivateKey.generate()

    def sign(self, message: bytes) -> bytes:
        return self.key.sign(message)


@pytest.fixture(autouse=True)
def _binding(monkeypatch):
    # The real binding and admission schema need a full server envelope; the PostgreSQL test covers them.
    monkeypatch.setattr(supervisor_module, "expected_execution_binding_v2",
                        lambda envelope, suite_execution_id: {"suite": {"suiteExecutionId": suite_execution_id}})
    monkeypatch.setattr(supervisor_module, "normalize_evidence_passport_v2", lambda payload: dict(payload))


def _supervisor(api, launcher=None, signer=None, **kwargs) -> Supervisor:
    kwargs.setdefault("adapters", ADAPTERS)
    return Supervisor(api, launcher or FakeLauncher(), signer or LocalSigner(), IDENTITY,
                      heartbeat_seconds=3600, retry_seconds=0, **kwargs)


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def test_a_completed_run_is_signed_and_completed():
    api, launcher, signer = FakeApi(_claim()), FakeLauncher(), LocalSigner()
    assert _supervisor(api, launcher, signer).run_once() == "completed"
    assert api.calls == ["claim", "start", "input:predictions", "heartbeat", "complete"]

    with tarfile.open(fileobj=io.BytesIO(launcher.payloads[0])) as archive:
        members = {m.name: archive.extractfile(m).read() for m in archive}
    assert json.loads(members["request.json"]) == {"v": 1, "engine": "EV-TST-01", "params": {"baseline": 0.4}}
    assert members["inputs/predictions"] == INPUT

    passport = json.loads(api.completed[0])
    assert passport["passportId"] == api._claim.attempt_id  # signed for this attempt only
    assert passport["result"] == {"technicalStatus": "succeeded", "evidenceResultStatus": "passed",
                                  "summary": {"engine": "EV-TST-01", "metrics": METRICS}}
    assert passport["evaluator"] == {"issuerId": "acme-worker", "evaluatorId": "acme-ev-tst",
                                     "sourceType": "fairmind_worker", "adapterName": "ev-tst-01",
                                     "adapterVersion": "1.0.0", "resultContractVersion": "1.0.0"}
    assert passport["artifacts"] == [] and passport["limitations"] == []
    assert passport["capturedAt"] == passport["signature"]["signedAt"] == "2026-12-14T10:00:00.123456+00:00"
    assert passport["contentHash"] == evidence_passport_v2_content_hash(passport)
    signer.key.public_key().verify(_b64url_decode(passport["signature"]["value"]),
                                   evidence_passport_v2_signature_bytes(passport))


def test_an_empty_queue_does_nothing():
    api = FakeApi(None)
    assert _supervisor(api).run_once() is None
    assert api.calls == ["claim"]


@pytest.mark.parametrize("claim", [
    _claim(adapterName="unknown"),
    _claim(resultContractVersion="2.0.0"),
    _claim(runnerImageDigest=None),
    _claim(inputs={}),
    Claim("attempt-1", "other-suite", 1, _claim().envelope, "lease-token"),
])
def test_a_suite_the_worker_cannot_run_fails_without_a_sandbox(claim):
    api, launcher = FakeApi(claim), FakeLauncher()
    assert _supervisor(api, launcher).run_once() == "worker_execution_failed"
    assert api.failed == ["worker_execution_failed"] and not launcher.payloads and not api.completed


@pytest.mark.parametrize(("launcher", "code"), [
    (FakeLauncher(SandboxResult("timeout")), "worker_resource_exhausted"),
    (FakeLauncher(SandboxResult("oom")), "worker_resource_exhausted"),
    (FakeLauncher(SandboxResult("crashed")), "worker_execution_failed"),
    (FakeLauncher(SandboxResult("output_invalid")), "worker_output_invalid"),
    (FakeLauncher(SandboxResult("completed", {"v": 1, "error": "engine_failed"})), "worker_execution_failed"),
    (FakeLauncher(SandboxResult("completed", {"v": 1, "error": "output_too_large"})), "worker_resource_exhausted"),
    (FakeLauncher(SandboxResult("completed", {"v": 1, "engine": "EV-TST-02", "status": "passed",
                                              "metrics": {}})), "worker_output_invalid"),
    (FakeLauncher(SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": "maybe",
                                              "metrics": {}})), "worker_output_invalid"),
    (FakeLauncher(SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": "passed",
                                              "metrics": {"apiToken": "x"}})), "worker_output_invalid"),
    (FakeLauncher(error=SandboxRefused("image_not_allowed")), "worker_execution_failed"),
    (FakeLauncher(error=SandboxRefused("budget_exceeds_host")), "worker_resource_exhausted"),
    (FakeLauncher(error=SandboxUnavailable("daemon gone")), "worker_dependency_unavailable"),
])
def test_sandbox_outcomes_map_to_failure_codes(launcher, code):
    api = FakeApi(_claim())
    assert _supervisor(api, launcher).run_once() == code
    assert api.failed == [code] and not api.completed


def test_insufficient_maps_to_insufficient_data():
    api = FakeApi(_claim())
    two_rows = {**METRICS, "rows": 2, "errors": 1, "value": 0.5, "accuracy": 0.5, "macroF1": 0.3333}  # 1 of 2 bounds nothing
    result = SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": "insufficient", "metrics": two_rows})
    assert _supervisor(api, FakeLauncher(result)).run_once() == "completed"
    assert json.loads(api.completed[0])["result"]["evidenceResultStatus"] == "insufficient_data"


def _reported(status, **metrics):
    return FakeLauncher(SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": status,
                                                    "metrics": {**METRICS, **metrics}}))


@pytest.mark.parametrize("launcher", [
    _reported("passed", errors=180, value=0.1, accuracy=0.1, macroF1=0.1),  # passed, but its metrics fail
    _reported("failed"),  # failed, but its metrics pass
    _reported("passed", rows=2, errors=0, value=1.0, accuracy=1.0),  # 2 rows cannot show a pass: insufficient
    _reported("passed", accuracy=1.0, value=1.0),  # accuracy that rows and errors do not give
    _reported("passed", baseline=0.05),  # a baseline other than the suite's
    _reported("passed", lastRelease=0.9),  # a last release the suite never set
    _reported("passed", accuracy=1.5, value=1.5, errors=-100),  # out of range
    _reported("passed", accuracy="CANARY_label_9f3e"),  # text in an allowlisted metric
    _reported("passed", value="x" * 64),  # a 64-character label
    _reported("passed", rows=True),  # a boolean is not a count
    _reported("passed", errors=None),  # a required metric left empty
], ids=["passed-with-failing-metrics", "failed-with-passing-metrics", "passed-on-two-rows", "accuracy-not-from-errors",
        "forged-baseline", "forged-last-release", "out-of-range", "text-metric", "64-char-label", "boolean", "missing"])
def test_a_status_or_metrics_the_host_cannot_reproduce_are_invalid_output(launcher):
    api = FakeApi(_claim())
    assert _supervisor(api, launcher).run_once() == "worker_output_invalid"
    assert api.failed == ["worker_output_invalid"] and not api.completed


def test_the_host_recomputes_regression_and_last_release_verdicts():
    claim = _claim(configuration={"task": "regression", "baseline": 2.0, "last_release": 1.5, "max_drop": 0.2})
    metrics = {"rows": 50, "value": 1.7, "mae": 1.7, "rmse": 2.1, "r2": 0.4, "baseline": 2.0, "lastRelease": 1.5,
               "dropVsLastRelease": 0.1333}
    for status, code in (("passed", "completed"), ("failed", "worker_output_invalid")):
        api = FakeApi(claim)
        result = SandboxResult("completed", {"v": 1, "engine": "EV-TST-01", "status": status, "metrics": metrics})
        assert _supervisor(api, FakeLauncher(result)).run_once() == code


def test_an_input_that_does_not_match_its_digest_is_never_run():
    api, launcher = FakeApi(_claim(inputs={"predictions": {"sha256": "0" * 64}})), FakeLauncher()
    assert _supervisor(api, launcher).run_once() == "worker_execution_failed"
    assert not launcher.payloads


def test_an_unreachable_input_is_a_dependency_failure():
    api = FakeApi(_claim(), input_error=WorkerRetry("503"))
    assert _supervisor(api, retries=3).run_once() == "worker_dependency_unavailable"
    assert api.calls.count("input:predictions") == 3


def test_a_signer_failure_is_a_dependency_failure():
    class BrokenSigner:
        def sign(self, message):
            raise SignerUnavailable("throttled")

    api = FakeApi(_claim())
    assert _supervisor(api, signer=BrokenSigner()).run_once() == "worker_dependency_unavailable"
    assert not api.completed


def test_a_lost_lease_abandons_the_attempt():
    api = FakeApi(_claim(), heartbeat_stop=409)
    sup = Supervisor(api, FakeLauncher(), LocalSigner(), IDENTITY, adapters=ADAPTERS, heartbeat_seconds=0.01, retry_seconds=0)

    class SlowLauncher(FakeLauncher):
        def run(self, digest, budgets, payload):
            import time
            time.sleep(0.1)  # long enough for the heartbeat thread to hear stop
            return super().run(digest, budgets, payload)

    sup.launcher = SlowLauncher()
    assert sup.run_once() == "lease_lost"
    assert not api.completed and not api.failed


def test_a_sandbox_outage_claims_nothing():
    api = FakeApi(_claim())
    with pytest.raises(SandboxUnavailable):
        _supervisor(api, FakeLauncher(host_error=SandboxUnavailable("daemon gone"))).run_once()
    assert api.calls == []


def test_a_passport_the_server_would_refuse_is_never_signed(monkeypatch):
    def refuse(payload):
        raise ValueError("unsafe summary value")

    monkeypatch.setattr(supervisor_module, "normalize_evidence_passport_v2", refuse)
    signed = []

    class CountingSigner(LocalSigner):
        def sign(self, message):
            signed.append(message)
            return super().sign(message)

    api = FakeApi(_claim())
    assert _supervisor(api, signer=CountingSigner()).run_once() == "worker_output_invalid"
    assert not signed and not api.completed


def test_a_refused_completion_fails_the_attempt():
    api = FakeApi(_claim(), complete_refused=True)
    assert _supervisor(api).run_once() == "worker_execution_failed"
    assert api.failed == ["worker_execution_failed"]


def test_an_unexpected_error_fails_the_attempt_instead_of_orphaning_it():
    class Broken(FakeLauncher):
        def run(self, digest, budgets, payload):
            raise OSError("docker: not found")

    api = FakeApi(_claim())
    assert _supervisor(api, Broken()).run_once() == "worker_execution_failed"
    assert api.failed == ["worker_execution_failed"]


def test_a_heartbeat_refused_by_the_edge_is_not_a_lost_lease():
    import time

    class SlowLauncher(FakeLauncher):
        def run(self, digest, budgets, payload):
            time.sleep(0.1)
            return super().run(digest, budgets, payload)

    api = FakeApi(_claim(), heartbeat_stop=403)
    sup = Supervisor(api, SlowLauncher(), LocalSigner(), IDENTITY, adapters=ADAPTERS, heartbeat_seconds=0.01, retry_seconds=0)
    # The thread keeps beating; the final heartbeat before signing is refused too, so the attempt
    # fails with a code rather than being dropped.
    assert sup.run_once() == "worker_dependency_unavailable"
    assert api.calls.count("heartbeat") > 2 and api.failed == ["worker_dependency_unavailable"]


def test_complete_is_retried_with_the_same_bytes():
    api = FakeApi(_claim(), complete_retries=2)
    assert _supervisor(api).run_once() == "completed"
    assert len(api.completed) == 3 and len(set(api.completed)) == 1


# ------------------------------------------------------------------ signer


class FakeKms:
    def __init__(self, key, *, key_spec="ECC_NIST_EDWARDS25519", signature=None):
        self.key, self.key_spec, self.signature = key, key_spec, signature
        self.requests = []

    def get_public_key(self, KeyId):
        der = self.key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        return {"KeySpec": self.key_spec, "SigningAlgorithms": ["ED25519_SHA_512", "ED25519_PH_SHA_512"],
                "PublicKey": der}

    def sign(self, **request):
        self.requests.append(request)
        return {"Signature": self.signature if self.signature is not None else self.key.sign(request["Message"])}


def test_kms_signer_signs_pure_ed25519_and_checks_the_signature():
    key = Ed25519PrivateKey.generate()
    kms = FakeKms(key)
    signer = KmsEd25519Signer(kms, "arn:aws:kms:us-east-1:111122223333:key/acme")
    signature = signer.sign(b"message")
    key.public_key().verify(signature, b"message")
    assert kms.requests[0]["MessageType"] == "RAW"
    assert kms.requests[0]["SigningAlgorithm"] == "ED25519_SHA_512"
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    assert _b64url_decode(public_jwk(signer.public_key)["x"]) == raw


def test_kms_signer_refuses_a_wrong_key_or_a_bad_signature():
    key = Ed25519PrivateKey.generate()
    with pytest.raises(SignerUnavailable):
        KmsEd25519Signer(FakeKms(key, key_spec="ECC_NIST_P256"), "key")
    with pytest.raises(SignerUnavailable):
        KmsEd25519Signer(FakeKms(key, signature=bytes(64)), "key").sign(b"message")


# ------------------------------------------------------------------ API client


@pytest.mark.parametrize(("status", "error"), [(409, LeaseStop), (401, LeaseStop), (503, WorkerRetry),
                                               (500, WorkerRetry), (429, WorkerRetry), (302, WorkerRetry)])
def test_client_maps_statuses(status, error):
    client = WorkerApiClient(httpx.Client(base_url="http://worker",
                                          transport=httpx.MockTransport(lambda r: httpx.Response(status))), "t")
    with pytest.raises(error):
        client.claim()


def test_client_sends_the_tokens_and_reads_a_claim():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, headers={"X-FairMind-Lease-Token": "lease"}, json={
                "attemptId": "a", "suiteExecutionId": "s", "attemptNumber": 1, "envelope": {}})
        return httpx.Response(200, content=b"bytes")

    client = WorkerApiClient(httpx.Client(base_url="http://worker", transport=httpx.MockTransport(handler)), "svc")
    claim = client.claim()
    assert claim == Claim("a", "s", 1, {}, "lease")
    assert client.read_input(claim, "predictions") == b"bytes"
    assert seen[0].headers["Authorization"] == "Bearer svc" and "X-FairMind-Lease-Token" not in seen[0].headers
    assert seen[1].headers["X-FairMind-Lease-Token"] == "lease"
    assert seen[1].url.path == "/worker/v1/attempts/a/inputs/predictions"


def test_client_treats_a_page_that_is_not_the_api_as_retryable():
    client = WorkerApiClient(httpx.Client(base_url="http://worker", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text="<html>sign in</html>"))), "t")
    with pytest.raises(WorkerRetry):
        client.claim()


def test_client_transport_errors_are_retryable():
    def handler(request):
        raise httpx.ConnectError("down")

    client = WorkerApiClient(httpx.Client(base_url="http://worker", transport=httpx.MockTransport(handler)), "t")
    with pytest.raises(WorkerRetry):
        client.claim()
