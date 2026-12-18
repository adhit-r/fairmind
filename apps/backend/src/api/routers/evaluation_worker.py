"""Evaluation worker job API, served only by api.worker_main on the internal :8100 listener.

It is never mounted on the :8000 app: the frontend proxy forwards any path there.
Organization and principal come only from the verified service token. The lease
token travels only in the ``X-FairMind-Lease-Token`` header, in both directions,
and is never logged. Every rejection is the same opaque ``stop``, so a caller
cannot tell a foreign, expired, or cancelled lease apart. Only a database outage
or a deployment drain answers ``retry``.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from config.auth import auth_manager
from config.settings import settings
from src.api.evaluation_admission import EvaluationAdmissionPaused, evaluation_admission
from src.api.evaluation_permissions import require_evaluation_worker_principal
from src.application.ports.evaluation_artifacts import ArtifactStoreError
from src.application.ports.evaluation_worker_queue import (
    MAX_COMPLETION_BYTES,
    EvaluationWorkerQueuePort,
    LeaseCredential,
    WorkerQueueError,
    WorkerQueuePrincipal,
)

LEASE_TOKEN_HEADER = "X-FairMind-Lease-Token"
INPUT_DIGEST_HEADER = "X-FairMind-Input-Sha256"
_RETRY_CODES = frozenset({"queue_persistence_error", "postgres_required"})


class WorkerStop(Exception):
    """Any rejection; rendered as the single opaque stop response."""


class WorkerRetry(Exception):
    """The database could not answer in time; the lease may still be live."""


def stop_response(*_args: object) -> JSONResponse:
    return JSONResponse(status_code=409, content={"code": "stop"})


def retry_response(*_args: object) -> JSONResponse:
    return JSONResponse(status_code=503, content={"code": "retry"})


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _queue(request: Request) -> EvaluationWorkerQueuePort:
    queue = getattr(request.app.state, "evaluation_worker_queue", None)
    if queue is None or not (settings.assurance_v2_enabled and settings.evaluation_worker_api_enabled):
        raise WorkerStop
    return queue


async def _principal(request: Request) -> WorkerQueuePrincipal:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise WorkerStop
    try:
        principal = await auth_manager.verify_token(token)
        # The token's org is signed; the queue then requires a persisted active
        # worker identity for exactly (org, subject), so request input never picks it.
        require_evaluation_worker_principal(
            principal, expected_org_id=str(principal.organization_id or "")
        )
    except Exception:
        raise WorkerStop from None
    return WorkerQueuePrincipal(str(principal.organization_id), principal.user_id)


def _credential(request: Request, attempt_id: str) -> LeaseCredential:
    return LeaseCredential(attempt_id, request.headers.get(LEASE_TOKEN_HEADER, ""))


async def _body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise WorkerStop
    return bytes(body)


async def _run(call: Callable[[], Any]) -> Any:
    try:
        return await run_in_threadpool(call)
    except WorkerQueueError as error:
        if error.code in _RETRY_CODES:
            raise WorkerRetry from None
        raise WorkerStop from None


evaluation_worker_router = APIRouter(prefix="/worker/v1", tags=["evaluation-worker"])


@evaluation_worker_router.post("/claim")
async def claim(
    request: Request,
    queue: EvaluationWorkerQueuePort = Depends(_queue),
    principal: WorkerQueuePrincipal = Depends(_principal),
):
    """Lease the next job. The request body is ignored; scope comes from the token."""

    def claim_if_open():
        try:
            with evaluation_admission():
                return queue.claim(principal)
        except EvaluationAdmissionPaused:
            raise WorkerRetry from None

    lease = await _run(claim_if_open)
    request.app.state.last_worker_contact = time.monotonic()
    if lease is None:
        return Response(status_code=204)
    return JSONResponse(
        content={
            "attemptId": lease.credential.attempt_id,
            "suiteExecutionId": lease.suite_execution_id,
            "attemptNumber": lease.attempt_number,
            "envelope": lease.envelope.to_dict(),
            "leasedAt": _iso(lease.leased_at),
            "heartbeatDueAt": _iso(lease.heartbeat_due_at),
            "leaseExpiresAt": _iso(lease.lease_expires_at),
            "serverTime": _iso(lease.leased_at),
        },
        headers={LEASE_TOKEN_HEADER: lease.credential.raw_token, "Cache-Control": "no-store"},
    )


def _transition(receipt) -> dict[str, str]:
    return {
        "attemptId": receipt.attempt_id,
        "suiteExecutionId": receipt.suite_execution_id,
        "technicalStatus": receipt.technical_status,
        "serverTime": _iso(receipt.transitioned_at),
    }


@evaluation_worker_router.post("/attempts/{attempt_id}/start")
async def start(
    attempt_id: str,
    request: Request,
    queue: EvaluationWorkerQueuePort = Depends(_queue),
    principal: WorkerQueuePrincipal = Depends(_principal),
):
    credential = _credential(request, attempt_id)
    return _transition(await _run(lambda: queue.start(principal, credential)))


@evaluation_worker_router.post("/attempts/{attempt_id}/heartbeat")
async def heartbeat(
    attempt_id: str,
    request: Request,
    queue: EvaluationWorkerQueuePort = Depends(_queue),
    principal: WorkerQueuePrincipal = Depends(_principal),
):
    """``serverTime`` is the database clock; the signer uses the final one."""

    credential = _credential(request, attempt_id)
    receipt = await _run(lambda: queue.heartbeat(principal, credential))
    request.app.state.last_worker_contact = time.monotonic()
    return {
        "serverTime": _iso(receipt.heartbeat_at),
        "nextHeartbeatAt": _iso(receipt.next_heartbeat_at),
        "leaseExpiresAt": _iso(receipt.lease_expires_at),
    }


@evaluation_worker_router.post("/attempts/{attempt_id}/fail")
async def fail(
    attempt_id: str,
    request: Request,
    queue: EvaluationWorkerQueuePort = Depends(_queue),
    principal: WorkerQueuePrincipal = Depends(_principal),
):
    """Only ``failureCode`` is read; the queue accepts only its fixed codes."""

    try:
        body = json.loads(await _body(request, 1024))
    except ValueError:
        raise WorkerStop from None
    failure_code = body.get("failureCode") if isinstance(body, dict) else None
    if not isinstance(failure_code, str):
        raise WorkerStop
    credential = _credential(request, attempt_id)
    return _transition(await _run(lambda: queue.fail(principal, credential, failure_code)))


@evaluation_worker_router.post("/attempts/{attempt_id}/complete")
async def complete(
    attempt_id: str,
    request: Request,
    queue: EvaluationWorkerQueuePort = Depends(_queue),
    principal: WorkerQueuePrincipal = Depends(_principal),
):
    """The body is the raw signed Passport. An exact retry returns the same receipt."""

    raw = await _body(request, MAX_COMPLETION_BYTES)
    credential = _credential(request, attempt_id)
    receipt = await _run(lambda: queue.complete(principal, credential, raw))
    return {
        "attemptId": receipt.attempt_id,
        "suiteExecutionId": receipt.suite_execution_id,
        "admissionId": receipt.admission_id,
        "evidenceRunId": receipt.evidence_run_id,
        "passportRevisionId": receipt.passport_revision_id,
        "suiteEvidenceLinkId": receipt.suite_evidence_link_id,
        "evidenceResultStatus": receipt.evidence_result_status,
        "serverTime": _iso(receipt.completed_at),
    }


@evaluation_worker_router.get("/attempts/{attempt_id}/inputs/{role}")
async def read_input(
    attempt_id: str,
    role: str,
    request: Request,
    queue: EvaluationWorkerQueuePort = Depends(_queue),
    principal: WorkerQueuePrincipal = Depends(_principal),
):
    """Input broker: verified bytes of an admitted input named by the job envelope.

    The worker never holds object-store credentials or a URL; each read needs a
    live running lease, and the store re-checks the digest before any byte leaves.
    """

    store = getattr(request.app.state, "evaluation_artifact_store", None)
    if store is None:
        raise WorkerStop
    credential = _credential(request, attempt_id)
    grant = await _run(lambda: queue.resolve_input(principal, credential, role))
    try:
        data = await run_in_threadpool(store.get_verified, grant.sha256)
    except ArtifactStoreError as error:
        if error.code == "store_unavailable":
            raise WorkerRetry from None
        raise WorkerStop from None
    if len(data) != grant.size_bytes:
        raise WorkerStop
    return Response(
        content=data,
        media_type=grant.media_type,
        headers={INPUT_DIGEST_HEADER: grant.sha256, "Cache-Control": "no-store"},
    )


__all__ = [
    "INPUT_DIGEST_HEADER",
    "LEASE_TOKEN_HEADER",
    "WorkerRetry",
    "WorkerStop",
    "evaluation_worker_router",
    "retry_response",
    "stop_response",
]
