"""Idempotency claims, verified replays, and audit receipts for the unit of work."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Mapping

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.governance_models import GovernanceEvaluationAuditEvent, GovernanceIdempotencyRecord
from src.application.ports.evaluation_workbench import (
    EvaluationWorkbenchError,
    MutationCommand,
    MutationOutcome,
    MutationResult,
)
from src.domain.assurance.evaluation_v2 import (
    MAX_MUTATION_DETAIL_BODY_BYTES,
    AssuranceContractValidationError,
    canonical_json,
    canonical_sha256,
    reject_sensitive_keys,
    validate_public_safe_values,
)
from src.infrastructure.db.repositories.evaluation_audit_chain import (
    EvaluationAuditAppend,
    EvaluationAuditChainIntegrityError,
    EvaluationAuditReceipt,
    append_evaluation_audit_event,
    verify_evaluation_audit_chain,
)

from ._shared import (
    _AUDIT_CHAIN_INTEGRITY_MESSAGE,
    _MAX_STORED_JSON_DEPTH,
    _exact_canonical_json_value,
    _iso,
    _parse_timestamp,
)

_REJECTED_IDEMPOTENCY_MARKER = "_fairmindEvaluationMutationRejected"
_REJECTED_AUDIT_SCHEMA_VERSION = "evaluation-v2.rejected-mutation-audit/v2"
_PRECLAIM_REJECTION_AUDIT_SCHEMA_VERSION = "evaluation-v2.preclaim-rejection-audit/v1"
_REJECTED_RESPONSE_SCHEMA_VERSION = "evaluation-v2.rejected-idempotency-response/v2"
_REJECTED_AUDIT_ACTION = "evaluation_v2.mutation.rejected"
_REJECTED_AUDIT_RESOURCE_TYPE = "evaluation_idempotency_key_hash"
_REJECTED_IDEMPOTENCY_RESOURCE_TYPE = "evaluation_rejected_audit_event"
_SUCCESS_IDEMPOTENCY_MARKER = "_fairmindEvaluationMutationSucceeded"
_SUCCESS_AUDIT_BINDING_KEY = "_fairmindEvaluationSuccessBinding"
_SUCCESS_AUDIT_SCHEMA_VERSION = "evaluation-v2.success-idempotency-audit/v1"
_SUCCESS_RESPONSE_SCHEMA_VERSION = "evaluation-v2.success-idempotency-response/v1"
_SUCCESS_NOOP_AUDIT_ACTION = "evaluation_v2.mutation.noop"
_GENERIC_REJECTION_CODE = "evaluation_rejected"
_GENERIC_REJECTION_MESSAGE = "The assurance mutation was rejected."
_MAX_REJECTION_RESPONSE_BYTES = 32 * 1024
_MAX_IDEMPOTENCY_RESPONSE_BODY_BYTES = MAX_MUTATION_DETAIL_BODY_BYTES
_MAX_IDEMPOTENCY_RESPONSE_BYTES = _MAX_IDEMPOTENCY_RESPONSE_BODY_BYTES + 4 * 1024
_MAX_IDEMPOTENCY_RESPONSE_ITEMS = (
    (_MAX_IDEMPOTENCY_RESPONSE_BYTES // 2) + _MAX_STORED_JSON_DEPTH + 16
)
_IDEMPOTENCY_RETENTION = timedelta(days=30)


def _audit_safe_code(value: object) -> str:
    if (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and value.isascii()
        and all(character.isalnum() or character in "_.-" for character in value)
    ):
        return value
    return "evaluation_rejected"


def _audit_safe_operation(value: object) -> str:
    if (
        isinstance(value, str)
        and 1 <= len(value) <= 160
        and value.isascii()
        and all(character.isalnum() or character in "_.-" for character in value)
    ):
        return value
    return "evaluation-v2.unknown"


def _audit_safe_request_hash(value: object) -> str:
    if (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    ):
        return value
    return hashlib.sha256(b"invalid-request-hash").hexdigest()


def _idempotency_key_hash(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _safe_rejection_status(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 400 <= value <= 499:
        return value
    return 500


def _safe_rejection_error(error: EvaluationWorkbenchError) -> EvaluationWorkbenchError:
    """Return an isolated public/idempotency-safe rejection without secret context."""

    try:
        if _audit_safe_code(error.code) != error.code:
            raise ValueError("unsafe rejection code")
        if (
            not isinstance(error.status_code, int)
            or isinstance(error.status_code, bool)
            or not 400 <= error.status_code <= 499
        ):
            raise ValueError("unsafe rejection status")
        status_code = error.status_code
        body = error.detail()
        reject_sensitive_keys(body)
        validate_public_safe_values(body)
        encoded = canonical_json(body)
        if len(encoded.encode("utf-8")) > _MAX_REJECTION_RESPONSE_BYTES:
            raise ValueError("rejection response exceeds its bounded contract")
        isolated = json.loads(encoded)
        if not isinstance(isolated, dict):
            raise ValueError("rejection response is not an object")
        code = isolated.get("code")
        message = isolated.get("message")
        details = isolated.get("details")
        if (
            not isinstance(code, str)
            or not isinstance(message, str)
            or (details is not None and not isinstance(details, dict))
        ):
            raise ValueError("rejection response has an invalid shape")
        safe = EvaluationWorkbenchError(
            code,
            message,
            status_code=status_code,
            details=details,
        )
    except (
        AssuranceContractValidationError,
        RecursionError,
        TypeError,
        UnicodeError,
        ValueError,
    ):
        safe = EvaluationWorkbenchError(
            _GENERIC_REJECTION_CODE,
            _GENERIC_REJECTION_MESSAGE,
            status_code=_safe_rejection_status(error.status_code),
        )
    safe.__cause__ = None
    safe.__context__ = None
    safe.__suppress_context__ = True
    return safe


def _validate_idempotency_generation(*, claimed_at: str, expires_at: str) -> None:
    if not isinstance(claimed_at, str) or not isinstance(expires_at, str):
        raise ValueError("idempotency generation timestamps must be text")
    claimed = _parse_timestamp(claimed_at)
    expiry = _parse_timestamp(expires_at)
    if (
        claimed.utcoffset() != timedelta(0)
        or expiry.utcoffset() != timedelta(0)
        or claimed.isoformat() != claimed_at
        or expiry.isoformat() != expires_at
        or expiry != claimed + _IDEMPOTENCY_RETENTION
    ):
        raise ValueError("idempotency generation timestamps are not exact")


def _rejected_response_material(
    error: EvaluationWorkbenchError,
    *,
    claimed_at: str,
    expires_at: str,
) -> tuple[dict[str, object], str, str]:
    _validate_idempotency_generation(
        claimed_at=claimed_at,
        expires_at=expires_at,
    )
    body: dict[str, object] = {
        _REJECTED_IDEMPOTENCY_MARKER: True,
        "error": error.detail(),
    }
    body_json = canonical_json(body)
    if len(body_json.encode("utf-8")) > _MAX_REJECTION_RESPONSE_BYTES:
        raise ValueError("rejection response exceeds its bounded contract")
    response_hash = canonical_sha256(
        {
            "schemaVersion": _REJECTED_RESPONSE_SCHEMA_VERSION,
            "claimedAt": claimed_at,
            "expiresAt": expires_at,
            "responseStatus": error.status_code,
            "responseBody": body,
        }
    )
    return body, body_json, response_hash


def _success_response_material(
    *,
    body: Mapping[str, object],
    status: object,
    audit_event_id: str,
    claimed_at: str,
    expires_at: str,
    resource_type: object,
    resource_id: object,
) -> tuple[dict[str, Any], str]:
    """Return one bounded public response and its semantic success digest."""

    try:
        if str(uuid.UUID(audit_event_id)) != audit_event_id:
            raise ValueError("success audit-event identity is not canonical")
    except (AttributeError, TypeError, ValueError):
        raise ValueError("success audit-event identity is invalid") from None
    _validate_idempotency_generation(
        claimed_at=claimed_at,
        expires_at=expires_at,
    )
    if (
        not isinstance(resource_type, str)
        or not resource_type
        or not isinstance(resource_id, str)
        or not resource_id
    ):
        raise ValueError("success resource identity is invalid")
    if not isinstance(status, int) or isinstance(status, bool) or not 200 <= status <= 299:
        raise ValueError("success response status is invalid")
    isolated_json = canonical_json(dict(body))
    isolated = _exact_canonical_json_value(
        isolated_json,
        maximum_bytes=_MAX_IDEMPOTENCY_RESPONSE_BODY_BYTES,
        expected_type=dict,
        maximum_items=_MAX_IDEMPOTENCY_RESPONSE_ITEMS,
    )
    if _REJECTED_IDEMPOTENCY_MARKER in isolated or _SUCCESS_IDEMPOTENCY_MARKER in isolated:
        raise ValueError("success response contains a reserved member")
    response_hash = canonical_sha256(
        {
            "schemaVersion": _SUCCESS_RESPONSE_SCHEMA_VERSION,
            "auditEventId": audit_event_id,
            "claimedAt": claimed_at,
            "expiresAt": expires_at,
            "resourceType": resource_type,
            "resourceId": resource_id,
            "responseStatus": status,
            "responseBody": isolated,
        }
    )
    return isolated, response_hash


def _success_idempotency_wrapper(
    *,
    response_body: Mapping[str, object],
    audit_event_id: str,
) -> tuple[dict[str, object], str]:
    try:
        if str(uuid.UUID(audit_event_id)) != audit_event_id:
            raise ValueError("success audit-event identity is not canonical")
    except (AttributeError, TypeError, ValueError):
        raise ValueError("success audit-event identity is invalid")
    wrapper: dict[str, object] = {
        _SUCCESS_IDEMPOTENCY_MARKER: True,
        "auditEventId": audit_event_id,
        "responseBody": dict(response_body),
    }
    wrapper_json = canonical_json(wrapper)
    _exact_canonical_json_value(
        wrapper_json,
        maximum_bytes=_MAX_IDEMPOTENCY_RESPONSE_BYTES,
        expected_type=dict,
        maximum_items=_MAX_IDEMPOTENCY_RESPONSE_ITEMS,
    )
    return wrapper, wrapper_json


class _IdempotencyAndAudit:
    db: Session

    @staticmethod
    def _error(
        code: str,
        message: str,
        status_code: int,
    ) -> EvaluationWorkbenchError:
        return EvaluationWorkbenchError(code, message, status_code=status_code)

    def _invalid_idempotency_response(self) -> EvaluationWorkbenchError:
        return self._error(
            "idempotency_response_invalid",
            "The stored idempotency response is invalid.",
            409,
        )

    def _verified_rejected_replay(
        self,
        *,
        command: MutationCommand,
        row: Mapping[str, Any],
        body: Mapping[str, Any],
    ) -> EvaluationWorkbenchError:
        """Return a rejection bound to the row's exact audit-event receipt."""

        key_hash = _idempotency_key_hash(command.idempotency_key)
        request_hash = _audit_safe_request_hash(command.request_hash)
        operation = _audit_safe_operation(command.operation)
        try:
            if row["resource_type"] != _REJECTED_IDEMPOTENCY_RESOURCE_TYPE or not isinstance(
                row["resource_id"], str
            ):
                raise ValueError("rejected receipt identity is invalid")
            event = (
                self.db.execute(
                    select(GovernanceEvaluationAuditEvent.__table__).where(
                        GovernanceEvaluationAuditEvent.org_id == command.organization_id,
                        GovernanceEvaluationAuditEvent.id == row["resource_id"],
                    )
                )
                .mappings()
                .one_or_none()
            )
            if event is None:
                raise ValueError("bound rejected audit event is missing")
            details = _exact_canonical_json_value(
                event["details_json"],
                maximum_bytes=_MAX_REJECTION_RESPONSE_BYTES,
                expected_type=dict,
            )
            if (
                set(body) != {_REJECTED_IDEMPOTENCY_MARKER, "error"}
                or body.get(_REJECTED_IDEMPOTENCY_MARKER) is not True
                or not isinstance(body.get("error"), Mapping)
            ):
                raise ValueError("rejected response wrapper is invalid")
            error_body = body["error"]
            assert isinstance(error_body, Mapping)
            if set(error_body) not in (
                {"code", "message"},
                {"code", "message", "details"},
            ):
                raise ValueError("rejected error body is invalid")
            code = error_body.get("code")
            message = error_body.get("message")
            error_details = error_body.get("details")
            status = row["response_status"]
            if (
                not isinstance(code, str)
                or not isinstance(message, str)
                or (error_details is not None and not isinstance(error_details, dict))
                or not isinstance(status, int)
                or isinstance(status, bool)
            ):
                raise ValueError("rejected error fields are invalid")
            stored_error = EvaluationWorkbenchError(
                code,
                message,
                status_code=status,
                details=error_details,
            )
            safe_error = _safe_rejection_error(stored_error)
            expected_body, expected_body_json, response_hash = _rejected_response_material(
                safe_error,
                claimed_at=row["created_at"],
                expires_at=row["expires_at"],
            )
            expected_audit_details = {
                "schemaVersion": _REJECTED_AUDIT_SCHEMA_VERSION,
                "operation": operation,
                "requestHash": request_hash,
                "claimedAt": row["created_at"],
                "expiresAt": row["expires_at"],
                "errorCode": _audit_safe_code(safe_error.code),
                "statusCode": safe_error.status_code,
                "responseHash": response_hash,
            }
            if (
                safe_error.detail() != stored_error.detail()
                or dict(body) != expected_body
                or row["response_body_json"] != expected_body_json
                or event["actor_id"] != command.actor_id
                or event["action"] != _REJECTED_AUDIT_ACTION
                or event["outcome"] != "rejected"
                or event["resource_type"] != _REJECTED_AUDIT_RESOURCE_TYPE
                or event["resource_id"] != key_hash
                or event["created_at"] != row["created_at"]
                or dict(details) != expected_audit_details
            ):
                raise ValueError("rejected response binding does not match")
            return safe_error
        except (
            AssuranceContractValidationError,
            OverflowError,
            RecursionError,
            TypeError,
            UnicodeError,
            ValueError,
        ):
            raise self._invalid_idempotency_response() from None

    def _verified_success_replay(
        self,
        *,
        command: MutationCommand,
        row: Mapping[str, Any],
        wrapper: Mapping[str, Any],
    ) -> MutationResult:
        """Return a response bound to one exact, chain-verified success event."""

        try:
            if (
                set(wrapper) != {_SUCCESS_IDEMPOTENCY_MARKER, "auditEventId", "responseBody"}
                or wrapper.get(_SUCCESS_IDEMPOTENCY_MARKER) is not True
                or not isinstance(wrapper.get("auditEventId"), str)
                or not isinstance(wrapper.get("responseBody"), Mapping)
            ):
                raise ValueError("success response wrapper is invalid")
            audit_event_id = wrapper["auditEventId"]
            response_body_value = wrapper["responseBody"]
            assert isinstance(audit_event_id, str)
            assert isinstance(response_body_value, Mapping)
            response_body, response_hash = _success_response_material(
                body=response_body_value,
                status=row["response_status"],
                audit_event_id=audit_event_id,
                claimed_at=row["created_at"],
                expires_at=row["expires_at"],
                resource_type=row["resource_type"],
                resource_id=row["resource_id"],
            )
            expected_wrapper, expected_wrapper_json = _success_idempotency_wrapper(
                response_body=response_body,
                audit_event_id=audit_event_id,
            )
            if (
                dict(wrapper) != expected_wrapper
                or row["response_body_json"] != expected_wrapper_json
            ):
                raise ValueError("success response wrapper is not exact")

            event = (
                self.db.execute(
                    select(GovernanceEvaluationAuditEvent.__table__).where(
                        GovernanceEvaluationAuditEvent.org_id == command.organization_id,
                        GovernanceEvaluationAuditEvent.id == audit_event_id,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if event is None:
                raise ValueError("bound success audit event is missing")
            details = _exact_canonical_json_value(
                event["details_json"],
                maximum_bytes=_MAX_IDEMPOTENCY_RESPONSE_BYTES,
                expected_type=dict,
            )
            if set(details) != {_SUCCESS_AUDIT_BINDING_KEY} or not isinstance(
                details.get(_SUCCESS_AUDIT_BINDING_KEY), Mapping
            ):
                raise ValueError("success audit details are not bound")
            binding = details[_SUCCESS_AUDIT_BINDING_KEY]
            assert isinstance(binding, Mapping)
            required_binding_members = {
                "schemaVersion",
                "auditEventId",
                "idempotencyRecordId",
                "idempotencyKeyHash",
                "operation",
                "requestHash",
                "claimedAt",
                "expiresAt",
                "resourceType",
                "resourceId",
                "responseStatus",
                "responseHash",
                "action",
                "domainDetails",
            }
            if set(binding) != required_binding_members or not isinstance(
                binding.get("domainDetails"), Mapping
            ):
                raise ValueError("success audit binding is invalid")
            expected_action = event["action"]
            expected_binding = {
                "schemaVersion": _SUCCESS_AUDIT_SCHEMA_VERSION,
                "auditEventId": audit_event_id,
                "idempotencyRecordId": row["id"],
                "idempotencyKeyHash": _idempotency_key_hash(command.idempotency_key),
                "operation": _audit_safe_operation(command.operation),
                "requestHash": _audit_safe_request_hash(command.request_hash),
                "claimedAt": row["created_at"],
                "expiresAt": row["expires_at"],
                "resourceType": row["resource_type"],
                "resourceId": row["resource_id"],
                "responseStatus": row["response_status"],
                "responseHash": response_hash,
                "action": expected_action,
                "domainDetails": dict(binding["domainDetails"]),
            }
            if (
                dict(binding) != expected_binding
                or event["actor_id"] != command.actor_id
                or event["outcome"] != "success"
                or event["resource_type"] != row["resource_type"]
                or event["resource_id"] != row["resource_id"]
                or event["created_at"] != row["created_at"]
                or not isinstance(expected_action, str)
                or not expected_action
            ):
                raise ValueError("success response binding does not match")
            return MutationResult.create(
                body=response_body,
                status=row["response_status"],
                replayed=True,
            )
        except (
            AssuranceContractValidationError,
            OverflowError,
            RecursionError,
            TypeError,
            UnicodeError,
            ValueError,
        ):
            raise self._invalid_idempotency_response() from None

    def _validated_completed_replay(
        self,
        *,
        command: MutationCommand,
        row: Mapping[str, Any],
    ) -> MutationResult | EvaluationWorkbenchError:
        try:
            response_status = row["response_status"]
            if (
                not isinstance(response_status, int)
                or isinstance(response_status, bool)
                or not 100 <= response_status <= 599
            ):
                raise ValueError("stored response status is invalid")
            body = _exact_canonical_json_value(
                row["response_body_json"],
                maximum_bytes=_MAX_IDEMPOTENCY_RESPONSE_BYTES,
                expected_type=dict,
                maximum_items=_MAX_IDEMPOTENCY_RESPONSE_ITEMS,
            )
        except (
            AssuranceContractValidationError,
            OverflowError,
            RecursionError,
            TypeError,
            UnicodeError,
            ValueError,
        ):
            raise self._invalid_idempotency_response() from None
        try:
            verify_evaluation_audit_chain(
                self.db,
                org_id=command.organization_id,
            )
        except EvaluationAuditChainIntegrityError:
            raise self._error(
                "audit_chain_integrity_error",
                _AUDIT_CHAIN_INTEGRITY_MESSAGE,
                409,
            ) from None
        if (
            set(body) in ({_REJECTED_IDEMPOTENCY_MARKER, "error"},)
            and body.get(_REJECTED_IDEMPOTENCY_MARKER) is True
        ):
            return self._verified_rejected_replay(
                command=command,
                row=row,
                body=body,
            )
        if (
            set(body) == {_SUCCESS_IDEMPOTENCY_MARKER, "auditEventId", "responseBody"}
            and body.get(_SUCCESS_IDEMPOTENCY_MARKER) is True
        ):
            return self._verified_success_replay(
                command=command,
                row=row,
                wrapper=body,
            )
        raise self._invalid_idempotency_response()

    def _claim_idempotency(
        self,
        *,
        command: MutationCommand,
        now: datetime,
    ) -> tuple[
        str,
        MutationResult | EvaluationWorkbenchError | None,
        datetime,
        datetime,
    ]:
        records = GovernanceIdempotencyRecord.__table__
        key_hash = _idempotency_key_hash(command.idempotency_key)

        def existing_row(lock: bool = False):
            statement = select(records).where(
                records.c.org_id == command.organization_id,
                records.c.actor_id == command.actor_id,
                records.c.operation == command.operation,
                records.c.key_hash == key_hash,
            )
            if lock:
                statement = statement.with_for_update()
            return self.db.execute(statement).mappings().one_or_none()

        row = existing_row(lock=True)
        if row is None:
            record_id = str(uuid.uuid4())
            try:
                with self.db.begin_nested():
                    claimed_row = (
                        self.db.execute(
                            insert(records)
                            .values(
                                id=record_id,
                                org_id=command.organization_id,
                                actor_id=command.actor_id,
                                operation=command.operation,
                                key_hash=key_hash,
                                request_hash=command.request_hash,
                                status="in_progress",
                                created_at=_iso(now),
                                updated_at=_iso(now),
                                expires_at=_iso(now + _IDEMPOTENCY_RETENTION),
                            )
                            .returning(records.c.created_at, records.c.expires_at)
                        )
                        .mappings()
                        .one()
                    )
                    self.db.flush()
                _validate_idempotency_generation(
                    claimed_at=claimed_row["created_at"],
                    expires_at=claimed_row["expires_at"],
                )
                return (
                    record_id,
                    None,
                    _parse_timestamp(claimed_row["created_at"]),
                    _parse_timestamp(claimed_row["expires_at"]),
                )
            except IntegrityError:
                row = existing_row(lock=True)
                if row is None:
                    raise
        assert row is not None
        try:
            _validate_idempotency_generation(
                claimed_at=row["created_at"],
                expires_at=row["expires_at"],
            )
            previous_claimed_at = _parse_timestamp(row["created_at"])
            previous_expires_at = _parse_timestamp(row["expires_at"])
        except (AttributeError, TypeError, ValueError):
            raise self._invalid_idempotency_response() from None
        expired = previous_expires_at <= now
        if row["status"] == "completed" and expired:
            stored_request_hash = row["request_hash"]
            if not isinstance(stored_request_hash, str):
                raise self._invalid_idempotency_response()
            historical_command = MutationCommand(
                organization_id=command.organization_id,
                actor_id=command.actor_id,
                operation=command.operation,
                idempotency_key=command.idempotency_key,
                request_hash=stored_request_hash,
            )
            self._validated_completed_replay(
                command=historical_command,
                row=row,
            )
        if expired:
            claimed_at = max(
                now,
                previous_claimed_at + timedelta(microseconds=1),
            )
            expires_at = claimed_at + _IDEMPOTENCY_RETENTION
            reclaimed_row = (
                self.db.execute(
                    update(records)
                    .where(
                        records.c.id == row["id"],
                        records.c.updated_at == row["updated_at"],
                    )
                    .values(
                        request_hash=command.request_hash,
                        status="in_progress",
                        response_status=None,
                        response_body_json=None,
                        resource_type=None,
                        resource_id=None,
                        created_at=_iso(claimed_at),
                        updated_at=_iso(claimed_at),
                        expires_at=_iso(expires_at),
                    )
                    .returning(records.c.created_at, records.c.expires_at)
                )
                .mappings()
                .one_or_none()
            )
            if reclaimed_row is None:
                raise self._error(
                    "idempotency_in_progress",
                    "Another request is reclaiming this expired idempotency key.",
                    409,
                )
            try:
                _validate_idempotency_generation(
                    claimed_at=reclaimed_row["created_at"],
                    expires_at=reclaimed_row["expires_at"],
                )
                claimed_at = _parse_timestamp(reclaimed_row["created_at"])
                expires_at = _parse_timestamp(reclaimed_row["expires_at"])
            except (AttributeError, TypeError, ValueError):
                raise self._invalid_idempotency_response() from None
            return row["id"], None, claimed_at, expires_at
        if row["request_hash"] != command.request_hash:
            raise self._error(
                "idempotency_conflict",
                "This Idempotency-Key is already bound to a different request.",
                409,
            )
        if row["status"] == "completed":
            return (
                row["id"],
                self._validated_completed_replay(
                    command=command,
                    row=row,
                ),
                previous_claimed_at,
                previous_expires_at,
            )
        raise self._error(
            "idempotency_in_progress",
            "A request with this Idempotency-Key is still in progress.",
            409,
        )

    def _complete_idempotency(
        self,
        *,
        record_id: str,
        outcome: MutationOutcome,
        audit_receipt: EvaluationAuditReceipt,
        claimed_at: datetime,
        expires_at: datetime,
        now: datetime,
    ) -> None:
        response_body, _ = _success_response_material(
            body=outcome.body.to_dict(),
            status=outcome.status,
            audit_event_id=audit_receipt.event_id,
            claimed_at=_iso(claimed_at),
            expires_at=_iso(expires_at),
            resource_type=outcome.resource_type,
            resource_id=outcome.resource_id,
        )
        _, response_body_json = _success_idempotency_wrapper(
            response_body=response_body,
            audit_event_id=audit_receipt.event_id,
        )
        result = self.db.execute(
            update(GovernanceIdempotencyRecord.__table__)
            .where(
                GovernanceIdempotencyRecord.id == record_id,
                GovernanceIdempotencyRecord.status == "in_progress",
            )
            .values(
                status="completed",
                response_status=outcome.status,
                response_body_json=response_body_json,
                resource_type=outcome.resource_type,
                resource_id=outcome.resource_id,
                updated_at=_iso(now),
            )
        )
        if result.rowcount != 1:
            raise self._error(
                "idempotency_state_changed",
                "The idempotency record changed before completion.",
                409,
            )

    def _complete_rejected_idempotency(
        self,
        *,
        record_id: str,
        error: EvaluationWorkbenchError,
        response_body_json: str,
        audit_receipt: EvaluationAuditReceipt,
        now: datetime,
    ) -> None:
        result = self.db.execute(
            update(GovernanceIdempotencyRecord.__table__)
            .where(
                GovernanceIdempotencyRecord.id == record_id,
                GovernanceIdempotencyRecord.status == "in_progress",
            )
            .values(
                status="completed",
                response_status=error.status_code,
                response_body_json=response_body_json,
                resource_type=_REJECTED_IDEMPOTENCY_RESOURCE_TYPE,
                resource_id=audit_receipt.event_id,
                updated_at=_iso(now),
            )
        )
        if result.rowcount != 1:
            raise self._error(
                "idempotency_state_changed",
                "The idempotency record changed before completion.",
                409,
            )

    def _append_audit(
        self,
        *,
        command: MutationCommand,
        record_id: str,
        outcome: MutationOutcome,
        claimed_at: datetime,
        expires_at: datetime,
    ) -> EvaluationAuditReceipt:
        action = outcome.audit_action or _SUCCESS_NOOP_AUDIT_ACTION
        domain_details = outcome.audit_details.to_dict()
        if _SUCCESS_AUDIT_BINDING_KEY in domain_details:
            raise ValueError("success audit details contain a reserved member")
        audit_event_id = str(uuid.uuid4())
        _, response_hash = _success_response_material(
            body=outcome.body.to_dict(),
            status=outcome.status,
            audit_event_id=audit_event_id,
            claimed_at=_iso(claimed_at),
            expires_at=_iso(expires_at),
            resource_type=outcome.resource_type,
            resource_id=outcome.resource_id,
        )
        details = {
            _SUCCESS_AUDIT_BINDING_KEY: {
                "schemaVersion": _SUCCESS_AUDIT_SCHEMA_VERSION,
                "auditEventId": audit_event_id,
                "idempotencyRecordId": record_id,
                "idempotencyKeyHash": _idempotency_key_hash(command.idempotency_key),
                "operation": _audit_safe_operation(command.operation),
                "requestHash": _audit_safe_request_hash(command.request_hash),
                "claimedAt": _iso(claimed_at),
                "expiresAt": _iso(expires_at),
                "resourceType": outcome.resource_type,
                "resourceId": outcome.resource_id,
                "responseStatus": outcome.status,
                "responseHash": response_hash,
                "action": action,
                "domainDetails": domain_details,
            }
        }
        _exact_canonical_json_value(
            canonical_json(details),
            maximum_bytes=_MAX_IDEMPOTENCY_RESPONSE_BYTES,
            expected_type=dict,
        )
        receipt = append_evaluation_audit_event(
            self.db,
            event=EvaluationAuditAppend(
                organization_id=command.organization_id,
                actor_id=command.actor_id,
                action=action,
                outcome="success",
                resource_type=outcome.resource_type,
                resource_id=outcome.resource_id,
                details=details,
                created_at=_iso(claimed_at),
                event_id=audit_event_id,
            ),
        )
        if receipt.event_id != audit_event_id:
            raise ValueError("success audit receipt identity changed")
        return receipt

    def _append_rejected_audit(
        self,
        *,
        command: MutationCommand,
        error: EvaluationWorkbenchError,
        response_hash: str,
        claimed_at: datetime,
        expires_at: datetime,
    ) -> EvaluationAuditReceipt:
        request_hash = _audit_safe_request_hash(command.request_hash)
        return append_evaluation_audit_event(
            self.db,
            event=EvaluationAuditAppend(
                organization_id=command.organization_id,
                actor_id=command.actor_id,
                action=_REJECTED_AUDIT_ACTION,
                outcome="rejected",
                resource_type=_REJECTED_AUDIT_RESOURCE_TYPE,
                resource_id=_idempotency_key_hash(command.idempotency_key),
                details={
                    "schemaVersion": _REJECTED_AUDIT_SCHEMA_VERSION,
                    "operation": _audit_safe_operation(command.operation),
                    "requestHash": request_hash,
                    "claimedAt": _iso(claimed_at),
                    "expiresAt": _iso(expires_at),
                    "errorCode": _audit_safe_code(error.code),
                    "statusCode": error.status_code,
                    "responseHash": response_hash,
                },
                created_at=_iso(claimed_at),
            ),
        )

    def _append_preclaim_rejected_audit(
        self,
        *,
        command: MutationCommand,
        error: EvaluationWorkbenchError,
        rejected_at: datetime,
    ) -> EvaluationAuditReceipt:
        return append_evaluation_audit_event(
            self.db,
            event=EvaluationAuditAppend(
                organization_id=command.organization_id,
                actor_id=command.actor_id,
                action=_REJECTED_AUDIT_ACTION,
                outcome="rejected",
                resource_type=_REJECTED_AUDIT_RESOURCE_TYPE,
                resource_id=_idempotency_key_hash(command.idempotency_key),
                details={
                    "schemaVersion": _PRECLAIM_REJECTION_AUDIT_SCHEMA_VERSION,
                    "operation": _audit_safe_operation(command.operation),
                    "requestHash": _audit_safe_request_hash(command.request_hash),
                    "errorCode": _audit_safe_code(error.code),
                    "statusCode": error.status_code,
                },
                created_at=_iso(rejected_at),
            ),
        )
