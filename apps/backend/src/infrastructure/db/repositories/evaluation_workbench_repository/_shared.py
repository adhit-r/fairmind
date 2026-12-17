"""Session, scoped reads, freshness, and validation of stored workbench values."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import Text, cast, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from database.governance_models import GovernanceAISystem, GovernanceWorkspace
from src.application import evidence_freshness as freshness
from src.application.ports.evaluation_workbench import EvaluationWorkbenchError, FrozenJsonObject
from src.application.ports.evidence_freshness import EvidenceFreshnessClassification
from src.domain.assurance.evaluation_v2 import (
    MAX_SAFE_ARRAY_ITEMS,
    AssuranceContractValidationError,
    canonical_json,
)

_BINDING_INTEGRITY_MESSAGE = "Stored assurance bindings failed integrity verification."
_AUDIT_CHAIN_INTEGRITY_MESSAGE = "Stored evaluation audit chain failed integrity verification."
_MAX_LAYER_VERDICTS_BYTES = 8 * 1024
_MAX_BINDING_LIST_BYTES = 8 * 1024
_MAX_TRUST_POLICY_BYTES = 64 * 1024
_MAX_PUBLIC_JWK_BYTES = 4 * 1024
_MAX_STORED_JSON_DEPTH = 32
_MAX_STORED_JSON_ITEMS = MAX_SAFE_ARRAY_ITEMS
_FRESHNESS_CLASSIFIER_COLUMNS = frozenset(
    {
        "classification_status",
        "freshness_contract_version",
        "recorded_freshness_status",
        "effective_freshness_status",
        "evaluated_at",
        "effective_at",
        "expiring_at",
        "reason_codes_json",
        "decision_eligible",
    }
)
_FRESHNESS_CLASSIFIER_SQL = text(
    "SELECT * FROM fairmind_classify_evidence_freshness_013g("
    ":org_id, :workspace_id, :system_id, :run_id, "
    ":suite_execution_id, :admission_id, :as_of)"
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _classifier_timestamp(value: object, *, optional: bool) -> datetime | None:
    if value is None and optional:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise EvaluationWorkbenchError(
            "binding_integrity_error",
            _BINDING_INTEGRITY_MESSAGE,
            status_code=409,
        )
    return value.astimezone(timezone.utc)


def _parse_evidence_freshness_classification(
    row: Mapping[str, Any],
    *,
    expected_recorded_status: str,
) -> EvidenceFreshnessClassification:
    """Parse and validate one exact native PostgreSQL classifier row."""

    try:
        if set(row) != _FRESHNESS_CLASSIFIER_COLUMNS:
            raise ValueError("classifier columns are not exact")
        reason_codes = _exact_canonical_json_value(
            row["reason_codes_json"],
            maximum_bytes=_MAX_BINDING_LIST_BYTES,
            expected_type=list,
        )
        if any(not isinstance(reason, str) for reason in reason_codes):
            raise ValueError("classifier reason codes are malformed")
        classification = EvidenceFreshnessClassification(
            classification_status=row["classification_status"],
            freshness_contract_version=row["freshness_contract_version"],
            recorded_freshness_status=row["recorded_freshness_status"],
            effective_freshness_status=row["effective_freshness_status"],
            evaluated_at=_classifier_timestamp(row["evaluated_at"], optional=False),
            effective_at=_classifier_timestamp(row["effective_at"], optional=True),
            expiring_at=_classifier_timestamp(row["expiring_at"], optional=True),
            reason_codes=tuple(reason_codes),
            decision_eligible=row["decision_eligible"],
        )
        freshness.public_projection(
            classification,
            expected_recorded_status=expected_recorded_status,
        )
        return classification
    except EvaluationWorkbenchError:
        raise
    except (AttributeError, TypeError, UnicodeError, ValueError) as error:
        raise EvaluationWorkbenchError(
            "binding_integrity_error",
            _BINDING_INTEGRITY_MESSAGE,
            status_code=409,
        ) from error


def _json_load(value: str | None, fallback: Any) -> Any:
    if value is None:
        return fallback
    return json.loads(value)


def _thaw_json_array(values: tuple[Any, ...]) -> list[Any]:
    thawed = FrozenJsonObject.from_mapping({"items": values}).to_dict()["items"]
    if not isinstance(thawed, list):
        raise TypeError("frozen JSON array required")
    return thawed


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object name")
        result[key] = value
    return result


def _reject_json_constant(_value: str) -> None:
    raise ValueError("non-finite JSON number")


def _validate_stored_json_shape(
    value: object,
    *,
    maximum_items: int = _MAX_STORED_JSON_ITEMS,
) -> None:
    if not isinstance(maximum_items, int) or isinstance(maximum_items, bool) or maximum_items < 1:
        raise ValueError("stored JSON item limit is invalid")
    pending: list[tuple[object, int]] = [(value, 1)]
    item_count = -1
    while pending:
        current, depth = pending.pop()
        if depth > _MAX_STORED_JSON_DEPTH:
            raise ValueError("stored JSON exceeds its depth limit")
        item_count += 1
        if item_count > maximum_items:
            raise ValueError("stored JSON exceeds its aggregate item limit")
        if isinstance(current, dict):
            pending.extend((child, depth + 1) for child in current.values())
        elif isinstance(current, list):
            pending.extend((child, depth + 1) for child in current)


def _exact_canonical_json_value(
    raw: object,
    *,
    maximum_bytes: int,
    expected_type: type[dict] | type[list],
    maximum_items: int = _MAX_STORED_JSON_ITEMS,
) -> dict[str, Any] | list[Any]:
    """Decode bounded persisted JSON without accepting alternate serializations."""

    if not isinstance(raw, str) or maximum_bytes < 1:
        raise ValueError("stored JSON must be bounded text")
    encoded = raw.encode("utf-8")
    if len(encoded) > maximum_bytes:
        raise ValueError("stored JSON exceeds its byte budget")
    decoded = json.loads(
        encoded,
        object_pairs_hook=_unique_json_object,
        parse_constant=_reject_json_constant,
    )
    if not isinstance(decoded, expected_type):
        raise ValueError("stored JSON has the wrong root type")
    _validate_stored_json_shape(decoded, maximum_items=maximum_items)
    if canonical_json(decoded) != raw:
        raise ValueError("stored JSON is not exact canonical JSON")
    return decoded


class _WorkbenchBase:
    def __init__(self, session: Session) -> None:
        if not isinstance(session, Session):
            raise TypeError("SQLAlchemy Session required")
        self.db = session

    def read_fresh_utc_now(self) -> datetime:
        """Read the authority timestamp from the current database transaction."""

        dialect = self.db.get_bind().dialect.name
        if dialect == "postgresql":
            value = self.db.execute(text("SELECT clock_timestamp()")).scalar_one()
            if isinstance(value, datetime) and value.tzinfo is not None:
                return value.astimezone(timezone.utc)
        else:
            value = self.db.execute(
                text("SELECT strftime('%Y-%m-%dT%H:%M:%f000+00:00', " "'now', '+0 seconds')")
            ).scalar_one()
        if not isinstance(value, str):
            raise TypeError("database UTC timestamp required")
        return _parse_timestamp(value).astimezone(timezone.utc)

    def _error(
        self,
        code: str,
        message: str,
        status_code: int,
        *,
        details: dict[str, Any] | None = None,
    ) -> EvaluationWorkbenchError:
        return EvaluationWorkbenchError(code, message, status_code=status_code, details=details)

    def _system_scope(
        self, org_id: str, system_id: str, *, lock: bool = False
    ) -> Mapping[str, Any] | None:
        systems = GovernanceAISystem.__table__
        workspaces = GovernanceWorkspace.__table__
        statement = (
            select(
                systems.c.id.label("system_id"),
                systems.c.workspace_id,
                systems.c.org_id,
            )
            .select_from(
                systems.join(
                    workspaces,
                    (workspaces.c.id == systems.c.workspace_id)
                    & (workspaces.c.org_id == systems.c.org_id),
                )
            )
            .where(
                systems.c.id == system_id,
                systems.c.org_id == org_id,
                workspaces.c.org_id == org_id,
            )
        )
        if lock:
            statement = statement.with_for_update()
        return self.db.execute(statement).mappings().one_or_none()

    @staticmethod
    def _timestamp_value(value: datetime | None) -> str | None:
        return None if value is None else value.astimezone(timezone.utc).isoformat()

    def _layer_verdicts_snapshot_predicate(
        self,
        column: Any,
        layer_verdicts: FrozenJsonObject,
    ) -> Any:
        expected = canonical_json(layer_verdicts.to_dict())
        if self.db.get_bind().dialect.name == "postgresql":
            return cast(column, JSONB) == cast(cast(expected, Text), JSONB)
        return column == expected

    def _stored_json_value(
        self,
        raw: Any,
        *,
        maximum_bytes: int,
        expected_type: type[dict] | type[list],
    ) -> Any:
        try:
            return _exact_canonical_json_value(
                raw,
                maximum_bytes=maximum_bytes,
                expected_type=expected_type,
            )
        except (
            AssuranceContractValidationError,
            OverflowError,
            RecursionError,
            TypeError,
            UnicodeError,
            ValueError,
        ) as error:
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            ) from error

    def _stored_json_object(
        self,
        raw: Any,
        *,
        maximum_bytes: int,
    ) -> FrozenJsonObject:
        decoded = self._stored_json_value(
            raw,
            maximum_bytes=maximum_bytes,
            expected_type=dict,
        )
        return FrozenJsonObject.from_mapping(decoded)

    def _layer_verdicts_object(self, raw: Any) -> FrozenJsonObject:
        if self.db.get_bind().dialect.name != "postgresql":
            return self._stored_json_object(
                raw,
                maximum_bytes=_MAX_LAYER_VERDICTS_BYTES,
            )
        try:
            if not isinstance(raw, str):
                raise ValueError("stored layer verdicts must be text")
            encoded = raw.encode("utf-8")
            if len(encoded) > _MAX_LAYER_VERDICTS_BYTES:
                raise ValueError("stored layer verdicts exceed their byte budget")
            decoded = json.loads(
                encoded,
                object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
            if not isinstance(decoded, dict):
                raise ValueError("stored layer verdicts must be an object")
            _validate_stored_json_shape(decoded)
            canonical = json.loads(
                canonical_json(decoded),
                object_pairs_hook=_unique_json_object,
                parse_constant=_reject_json_constant,
            )
            return FrozenJsonObject.from_mapping(canonical)
        except (
            AssuranceContractValidationError,
            json.JSONDecodeError,
            OverflowError,
            RecursionError,
            TypeError,
            UnicodeError,
            ValueError,
        ) as error:
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            ) from error

    def _stored_json_array(
        self,
        raw: Any,
        *,
        maximum_bytes: int,
    ) -> tuple[Any, ...]:
        decoded = self._stored_json_value(
            raw,
            maximum_bytes=maximum_bytes,
            expected_type=list,
        )
        frozen = FrozenJsonObject.from_mapping({"items": decoded})["items"]
        if not isinstance(frozen, tuple):
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            )
        return frozen

    def _stored_string_array(
        self,
        raw: Any,
        *,
        maximum_bytes: int,
        allow_empty: bool = False,
    ) -> tuple[str, ...]:
        values = self._stored_json_array(raw, maximum_bytes=maximum_bytes)
        try:
            if (
                (not values and not allow_empty)
                or len(values) > 64
                or any(
                    not isinstance(value, str) or not value or len(value.encode("utf-8")) > 200
                    for value in values
                )
                or len(set(values)) != len(values)
            ):
                raise ValueError("stored string array violates its closed contract")
        except (TypeError, UnicodeError, ValueError) as error:
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            ) from error
        return values

    def _require_postgres_freshness_authority(self) -> None:
        if self.db.get_bind().dialect.name != "postgresql":
            raise self._error(
                "operational_freshness_postgresql_required",
                "Operational evidence freshness requires the PostgreSQL authority.",
                409,
            )

    def _acquire_operational_freshness_read_lock(
        self,
        *,
        organization_id: str,
    ) -> None:
        """Serialize an operational freshness snapshot with authority mutations."""

        self._require_postgres_freshness_authority()
        self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:org_id, 0))"),
            {"org_id": organization_id},
        )

    def _classify_evidence_freshness(
        self,
        *,
        organization_id: str,
        workspace_id: str,
        system_id: str,
        run_id: str,
        suite_execution_id: str,
        admission_id: str,
        recorded_freshness_status: str,
        as_of: datetime,
    ) -> EvidenceFreshnessClassification:
        """Load exactly one database classification for one exact linked admission."""

        self._require_postgres_freshness_authority()
        rows = (
            self.db.execute(
                _FRESHNESS_CLASSIFIER_SQL,
                {
                    "org_id": organization_id,
                    "workspace_id": workspace_id,
                    "system_id": system_id,
                    "run_id": run_id,
                    "suite_execution_id": suite_execution_id,
                    "admission_id": admission_id,
                    "as_of": as_of,
                },
            )
            .mappings()
            .all()
        )
        if len(rows) != 1:
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            )
        classification = _parse_evidence_freshness_classification(
            rows[0],
            expected_recorded_status=recorded_freshness_status,
        )
        if classification.evaluated_at != as_of.astimezone(timezone.utc):
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            )
        return classification
