"""Client for the internal worker API (api/worker_main.py), used only by the supervisor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

LEASE_HEADER = "X-FairMind-Lease-Token"


class LeaseStop(Exception):
    """The API refused: 409 stop, or a 4xx no retry fixes (401, 403, 404, 413...)."""

    def __init__(self, status: int) -> None:
        super().__init__(f"worker API refused with {status}")
        self.status = status


class WorkerRetry(Exception):
    """503 retry, another 5xx, 408/425/429, a redirect, a transport failure, or a body that is not
    the API's (an edge page): the same call may succeed later."""


_RETRYABLE = frozenset({408, 425, 429})


@dataclass(frozen=True)
class Claim:
    attempt_id: str
    suite_execution_id: str
    attempt_number: int
    envelope: dict[str, Any]
    lease_token: str


class WorkerApiClient:
    def __init__(self, http: httpx.Client, service_token: str) -> None:
        self._http = http
        self._token = service_token

    def _call(self, method: str, path: str, lease: str | None = None, **kwargs: Any) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._token}", **kwargs.pop("headers", {})}
        if lease is not None:
            headers[LEASE_HEADER] = lease
        try:
            response = self._http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as error:
            raise WorkerRetry(type(error).__name__) from error
        status = response.status_code
        if status >= 500 or status in _RETRYABLE or 300 <= status < 400:
            raise WorkerRetry(str(status))
        if status >= 400:
            raise LeaseStop(status)
        return response

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError as error:
            raise WorkerRetry("the response is not JSON") from error
        if not isinstance(body, dict):
            raise WorkerRetry("the response is not a JSON object")
        return body

    def claim(self) -> Claim | None:
        response = self._call("POST", "/worker/v1/claim")
        if response.status_code == 204:
            return None
        body = self._json(response)
        try:
            return Claim(
                attempt_id=body["attemptId"],
                suite_execution_id=body["suiteExecutionId"],
                attempt_number=body["attemptNumber"],
                envelope=body["envelope"],
                lease_token=response.headers[LEASE_HEADER],
            )
        except KeyError as error:
            raise WorkerRetry(f"the claim has no {error}") from error

    def _attempt(self, claim: Claim, action: str, **kwargs: Any) -> httpx.Response:
        return self._call("POST", f"/worker/v1/attempts/{claim.attempt_id}/{action}",
                          lease=claim.lease_token, **kwargs)

    def start(self, claim: Claim) -> dict[str, Any]:
        return self._json(self._attempt(claim, "start"))

    def heartbeat(self, claim: Claim) -> dict[str, Any]:
        return self._json(self._attempt(claim, "heartbeat"))

    def fail(self, claim: Claim, failure_code: str) -> dict[str, Any]:
        return self._json(self._attempt(claim, "fail", json={"failureCode": failure_code}))

    def complete(self, claim: Claim, passport: bytes) -> dict[str, Any]:
        return self._json(self._attempt(claim, "complete", content=passport,
                                        headers={"Content-Type": "application/json"}))

    def read_input(self, claim: Claim, role: str) -> bytes:
        return self._call("GET", f"/worker/v1/attempts/{claim.attempt_id}/inputs/{role}",
                          lease=claim.lease_token).content
