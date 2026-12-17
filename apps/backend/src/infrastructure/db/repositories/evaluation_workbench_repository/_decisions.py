"""Governance decisions and separation override grants."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta, timezone
from typing import Any, Mapping

from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import DBAPIError

from database.governance_models import (
    GovernanceEvaluationDecision,
    GovernanceEvaluationRun,
    GovernanceEvaluationRunSuiteExecution,
    GovernanceEvaluationSuiteEvidenceLink,
    GovernanceEvidenceAdmission,
    GovernanceSeparationOverrideGrant,
)
from src.application.ports.evaluation_workbench import EvaluationWorkbenchError
from src.application.ports.governance_decision import (
    GovernanceDecisionAuthorityRecord,
    GovernanceDecisionRecord,
    GovernanceDecisionScope,
    PersistGovernanceDecisionCommand,
    PersistSeparationOverrideGrantCommand,
    SeparationOverrideGrantRecord,
)
from src.domain.assurance.evaluation_v2 import (
    CONTRACT_VERSION,
    LAYER_VERDICTS_SCHEMA_VERSION,
    AssuranceContractValidationError,
    canonical_json,
    canonical_sha256,
)

from ._shared import (
    _BINDING_INTEGRITY_MESSAGE,
    _MAX_LAYER_VERDICTS_BYTES,
    _iso,
    _parse_timestamp,
    _WorkbenchBase,
)

_MAX_GOVERNANCE_DECISION_EVIDENCE_SET_BYTES = 256 * 1024
_GOVERNANCE_DECISION_VERSION_CONSTRAINTS = frozenset(
    {
        "uq_governance_evaluation_decision_tenant",
        "uq_governance_evaluation_decision_run_version",
    }
)
_GOVERNANCE_DECISION_TRIGGER_MESSAGES = {
    "decision does not match the current exact run graph": (
        "governance_decision_version_conflict",
        "The governance verdict version is stale.",
    ),
    "decision requires the exact hashed evidence set": (
        "governance_decision_evidence_conflict",
        "The reviewed evidence set changed before the decision was recorded.",
    ),
    "decision requires every suite to have current reviewed verified evidence": (
        "governance_decision_evidence_not_ready",
        "Every suite requires current, accepted, verified evidence.",
    ),
    "decider must differ from requester": (
        "governance_decision_separation_required",
        "The decider must be independent from the run requester, evidence submitters, "
        "and evidence linkers.",
    ),
    "decider must differ from submitter": (
        "governance_decision_separation_required",
        "The decider must be independent from the run requester, evidence submitters, "
        "and evidence linkers.",
    ),
    "decider must differ from evidence linker": (
        "governance_decision_separation_required",
        "The decider must be independent from the run requester, evidence submitters, "
        "and evidence linkers.",
    ),
    "owner override is not enabled": (
        "governance_decision_owner_override_unavailable",
        "Owner override is not available.",
    ),
    "decision timestamp is not causal": (
        "governance_decision_chronology_invalid",
        "The governance-decision chronology is invalid.",
    ),
}


class _Decisions(_WorkbenchBase):
    # ------------------------------------------------------------------
    # Normal governance decisions.  The application never accepts an
    # evidence set from the caller: PostgreSQL reconstructs it from the exact
    # locked run graph and the adapter persists those canonical server bytes.
    # Non-PostgreSQL binds cannot write this authority-bearing record.
    # ------------------------------------------------------------------

    def _require_postgres_governance_decisions(self) -> None:
        if self.db.get_bind().dialect.name != "postgresql":
            raise self._error(
                "governance_decision_postgresql_required",
                "Governance decisions require the PostgreSQL integrity boundary.",
                409,
            )

    def authorize_owner_decision_override_for_update(
        self,
        *,
        organization_id: str,
        actor_id: str,
    ) -> bool:
        self._require_postgres_governance_decisions()
        value = self.db.execute(
            text(
                "SELECT fairmind_owner_decision_override_authorized_013j"
                "(:organization_id, :actor_id)"
            ),
            {"organization_id": organization_id, "actor_id": actor_id},
        ).scalar_one()
        return value is True

    def authorize_governance_decision_actor_for_update(
        self,
        *,
        organization_id: str,
        actor_id: str,
    ) -> bool:
        self._require_postgres_governance_decisions()
        value = self.db.execute(
            text(
                "SELECT fairmind_governance_decision_actor_authorized_013l"
                "(:organization_id, :actor_id)"
            ),
            {"organization_id": organization_id, "actor_id": actor_id},
        ).scalar_one()
        return value is True

    def load_governance_decision_authority_for_update(
        self,
        *,
        scope: GovernanceDecisionScope,
    ) -> GovernanceDecisionAuthorityRecord | None:
        """Lock the exact run and load its decision evidence from PostgreSQL."""

        self._require_postgres_governance_decisions()
        system_scope = self._system_scope(
            scope.organization_id,
            scope.system_id,
            lock=True,
        )
        if system_scope is None or system_scope["workspace_id"] != scope.workspace_id:
            return None

        runs = GovernanceEvaluationRun.__table__
        run = (
            self.db.execute(
                select(runs)
                .where(
                    runs.c.id == scope.run_id,
                    runs.c.org_id == scope.organization_id,
                    runs.c.workspace_id == scope.workspace_id,
                    runs.c.system_id == scope.system_id,
                    runs.c.contract_version == CONTRACT_VERSION,
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if run is None:
            return None

        executions = GovernanceEvaluationRunSuiteExecution.__table__
        execution_rows = (
            self.db.execute(
                select(executions.c.id)
                .where(
                    executions.c.run_id == scope.run_id,
                    executions.c.org_id == scope.organization_id,
                    executions.c.workspace_id == scope.workspace_id,
                    executions.c.system_id == scope.system_id,
                )
                .order_by(executions.c.ordinal, executions.c.id)
                .with_for_update()
            )
            .mappings()
            .all()
        )
        suite_execution_ids = tuple(row["id"] for row in execution_rows)
        if not suite_execution_ids or len(set(suite_execution_ids)) != len(
            suite_execution_ids
        ):
            raise self._error(
                "governance_decision_integrity_conflict",
                "The locked governance-decision authority is inconsistent.",
                409,
            )

        links = GovernanceEvaluationSuiteEvidenceLink.__table__
        admissions = GovernanceEvidenceAdmission.__table__
        admission_rows = (
            self.db.execute(
                select(
                    executions.c.id.label("suite_execution_id"),
                    admissions.c.id.label("admission_id"),
                    admissions.c.submitted_by.label("submitted_by"),
                    links.c.linked_by.label("linked_by"),
                    admissions.c.freshness_status.label("freshness_status"),
                )
                .select_from(
                    executions.join(
                        links,
                        (links.c.suite_execution_id == executions.c.id)
                        & (links.c.run_id == executions.c.run_id)
                        & (links.c.workspace_id == executions.c.workspace_id)
                        & (links.c.system_id == executions.c.system_id)
                        & (links.c.org_id == executions.c.org_id),
                    ).join(
                        admissions,
                        (admissions.c.id == links.c.admission_id)
                        & (
                            admissions.c.contract_version
                            == links.c.admission_contract_version
                        )
                        & (admissions.c.run_id == links.c.run_id)
                        & (
                            admissions.c.suite_execution_id
                            == links.c.suite_execution_id
                        )
                        & (admissions.c.evidence_run_id == links.c.evidence_run_id)
                        & (
                            admissions.c.passport_revision_id
                            == links.c.passport_revision_id
                        )
                        & (admissions.c.workspace_id == links.c.workspace_id)
                        & (admissions.c.system_id == links.c.system_id)
                        & (admissions.c.org_id == links.c.org_id),
                    )
                )
                .where(
                    executions.c.run_id == scope.run_id,
                    executions.c.org_id == scope.organization_id,
                    executions.c.workspace_id == scope.workspace_id,
                    executions.c.system_id == scope.system_id,
                )
                .order_by(executions.c.ordinal, executions.c.id)
            )
            .mappings()
            .all()
        )

        evidence_set_raw = self.db.execute(
            text(
                "SELECT fairmind_expected_decision_evidence_set_013b"
                "(:run_id)::text"
            ),
            {"run_id": scope.run_id},
        ).scalar_one_or_none()
        if evidence_set_raw is None:
            raise self._error(
                "governance_decision_evidence_not_ready",
                "Every suite requires current, accepted, verified evidence.",
                409,
            )

        try:
            if (
                not isinstance(run["envelope_id"], str)
                or not run["envelope_id"]
                or not isinstance(run["envelope_hash"], str)
                or not isinstance(run["requested_by"], str)
                or not run["requested_by"]
                or isinstance(run["verdict_version"], bool)
                or not isinstance(run["verdict_version"], int)
                or run["verdict_version"] < 0
                or not isinstance(run["technical_status"], str)
                or not isinstance(run["overall_verdict"], str)
                or len(admission_rows) != len(suite_execution_ids)
                or tuple(row["suite_execution_id"] for row in admission_rows)
                != suite_execution_ids
                or any(
                    not isinstance(row["submitted_by"], str)
                    or not row["submitted_by"]
                    or not isinstance(row["linked_by"], str)
                    or not row["linked_by"]
                    or not isinstance(row["admission_id"], str)
                    or not row["admission_id"]
                    or not isinstance(row["freshness_status"], str)
                    or not row["freshness_status"]
                    for row in admission_rows
                )
            ):
                raise ValueError("governance decision authority is malformed")
            evidence_value = json.loads(evidence_set_raw)
            if not isinstance(evidence_value, dict):
                raise ValueError("decision evidence set must be an object")
            evidence_set = self._stored_json_object(
                canonical_json(evidence_value),
                maximum_bytes=_MAX_GOVERNANCE_DECISION_EVIDENCE_SET_BYTES,
            )
            current_layers = self._layer_verdicts_object(run["layer_verdicts_json"])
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
                "governance_decision_integrity_conflict",
                "The locked governance-decision authority is inconsistent.",
                409,
            ) from error

        classified_at = self.read_fresh_utc_now()
        operational_freshness = tuple(
            self._classify_evidence_freshness(
                organization_id=scope.organization_id,
                workspace_id=scope.workspace_id,
                system_id=scope.system_id,
                run_id=scope.run_id,
                suite_execution_id=row["suite_execution_id"],
                admission_id=row["admission_id"],
                recorded_freshness_status=row["freshness_status"],
                as_of=classified_at,
            )
            for row in admission_rows
        )

        return GovernanceDecisionAuthorityRecord.create(
            scope=scope,
            run_contract_version=run["contract_version"],
            envelope_id=run["envelope_id"],
            envelope_hash=run["envelope_hash"],
            technical_status=run["technical_status"],
            current_verdict_version=run["verdict_version"],
            current_overall_verdict=run["overall_verdict"],
            current_layer_verdicts=current_layers.to_dict(),
            requested_by=run["requested_by"],
            evidence_submitters=tuple(
                dict.fromkeys(row["submitted_by"] for row in admission_rows)
            ),
            evidence_linkers=tuple(
                dict.fromkeys(row["linked_by"] for row in admission_rows)
            ),
            admission_submitters=tuple(
                row["submitted_by"] for row in admission_rows
            ),
            admission_linkers=tuple(row["linked_by"] for row in admission_rows),
            suite_execution_ids=suite_execution_ids,
            admission_ids=tuple(row["admission_id"] for row in admission_rows),
            evidence_set=evidence_set.to_dict(),
            evidence_set_hash=canonical_sha256(evidence_set.to_dict()),
            operational_freshness=operational_freshness,
        )

    def persist_separation_override_grant(
        self,
        command: PersistSeparationOverrideGrantCommand,
    ) -> SeparationOverrideGrantRecord:
        """Append one immutable exact-graph delegation grant."""

        self._require_postgres_governance_decisions()
        authority = command.authority
        scope = command.scope
        if (
            authority.scope != scope
            or authority.run_contract_version != CONTRACT_VERSION
            or authority.current_verdict_version != command.expected_verdict_version
            or authority.technical_status != "succeeded"
            or command.granted_by == command.grantee_actor_id
            or command.expires_at - command.granted_at != timedelta(minutes=30)
        ):
            raise self._error(
                "governance_decision_integrity_conflict",
                "The separation-override grant authority is inconsistent.",
                409,
            )
        grants = GovernanceSeparationOverrideGrant.__table__
        evidence_set_json = canonical_json(authority.evidence_set.to_dict())
        if hashlib.sha256(evidence_set_json.encode("utf-8")).hexdigest() != (
            authority.evidence_set_hash
        ):
            raise self._error(
                "governance_decision_integrity_conflict",
                "The separation-override grant authority is inconsistent.",
                409,
            )
        try:
            row = (
                self.db.execute(
                    insert(grants)
                    .values(
                        id=command.grant_id,
                        org_id=scope.organization_id,
                        workspace_id=scope.workspace_id,
                        system_id=scope.system_id,
                        run_id=scope.run_id,
                        run_contract_version=authority.run_contract_version,
                        envelope_id=authority.envelope_id,
                        envelope_hash=authority.envelope_hash,
                        evidence_set_json=evidence_set_json,
                        evidence_set_hash=authority.evidence_set_hash,
                        expected_verdict_version=command.expected_verdict_version,
                        granted_by=command.granted_by,
                        grantee_actor_id=command.grantee_actor_id,
                        reason=command.reason,
                        granted_at=_iso(command.granted_at),
                        expires_at=_iso(command.expires_at),
                    )
                    .returning(*grants.c)
                )
                .mappings()
                .one()
            )
        except DBAPIError as error:
            mapped = self._governance_decision_database_error(error)
            if mapped is not None:
                raise mapped from error
            raise
        return self._separation_override_grant_record(row)

    def load_separation_override_grant_for_update(
        self,
        *,
        scope: GovernanceDecisionScope,
        grant_id: str,
        actor_id: str,
    ) -> SeparationOverrideGrantRecord | None:
        """Lock one currently authorized grant for its named actor at decision time."""

        self._require_postgres_governance_decisions()
        grants = GovernanceSeparationOverrideGrant.__table__
        row = (
            self.db.execute(
                select(grants)
                .where(
                    grants.c.id == grant_id,
                    grants.c.org_id == scope.organization_id,
                    grants.c.workspace_id == scope.workspace_id,
                    grants.c.system_id == scope.system_id,
                    grants.c.run_id == scope.run_id,
                )
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        authorized = self.db.execute(
            text(
                "SELECT fairmind_delegated_separation_override_authorized_013l"
                "(:grant_id, :organization_id, :actor_id)"
            ),
            {
                "grant_id": grant_id,
                "organization_id": scope.organization_id,
                "actor_id": actor_id,
            },
        ).scalar_one()
        if authorized is not True:
            return None
        return self._separation_override_grant_record(row)

    @staticmethod
    def _separation_override_grant_record(
        row: Mapping[str, Any],
    ) -> SeparationOverrideGrantRecord:
        return SeparationOverrideGrantRecord.create(
            grant_id=row["id"],
            scope=GovernanceDecisionScope(
                organization_id=row["org_id"],
                workspace_id=row["workspace_id"],
                system_id=row["system_id"],
                run_id=row["run_id"],
            ),
            run_contract_version=row["run_contract_version"],
            envelope_id=row["envelope_id"],
            envelope_hash=row["envelope_hash"],
            evidence_set_hash=row["evidence_set_hash"],
            expected_verdict_version=row["expected_verdict_version"],
            granted_by=row["granted_by"],
            grantee_actor_id=row["grantee_actor_id"],
            reason=row["reason"],
            granted_at=_parse_timestamp(row["granted_at"]).astimezone(timezone.utc),
            expires_at=_parse_timestamp(row["expires_at"]).astimezone(timezone.utc),
        )

    @staticmethod
    def _governance_decision_database_error(
        error: DBAPIError,
    ) -> EvaluationWorkbenchError | None:
        original = getattr(error, "orig", None)
        sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
        constraint_name = getattr(getattr(original, "diag", None), "constraint_name", None)
        first_line = str(original).partition("\n")[0].strip().lower()
        if (
            sqlstate == "23505"
            and constraint_name in _GOVERNANCE_DECISION_VERSION_CONSTRAINTS
        ):
            return EvaluationWorkbenchError(
                "governance_decision_version_conflict",
                "The governance verdict version is stale.",
                status_code=409,
            )
        freshness_trigger_messages = {
            "evidence freshness classification integrity error": (
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
            ),
            "evidence is not decision-eligible at database time": (
                "governance_decision_evidence_not_ready",
                "Every suite requires current, accepted, verified evidence.",
            ),
        }
        if sqlstate == "23514" and first_line in freshness_trigger_messages:
            code, message = freshness_trigger_messages[first_line]
            return EvaluationWorkbenchError(code, message, status_code=409)
        owner_override_trigger_messages = {
            "owner decision override authority failed": (
                "evaluation_separation_override_forbidden",
                "Owner decision override authority is not available.",
                403,
            ),
            "owner decision override is not required": (
                "governance_decision_override_not_required",
                "The canonical owner has no decision-separation conflict to override.",
                409,
            ),
        }
        if sqlstate == "23514" and first_line in owner_override_trigger_messages:
            code, message, status_code = owner_override_trigger_messages[first_line]
            return EvaluationWorkbenchError(code, message, status_code=status_code)
        separation_override_trigger_messages = {
            "separation override grant authority failed": (
                "evaluation_separation_override_forbidden",
                "Separation-override grant authority is not available.",
                403,
            ),
            "separation override grant exact run failed": (
                "governance_decision_integrity_conflict",
                "The evaluation run changed before the grant was recorded.",
                409,
            ),
            "separation override grant evidence binding failed": (
                "governance_decision_integrity_conflict",
                "The reviewed evidence set changed before the grant was recorded.",
                409,
            ),
            "separation override grant is not required": (
                "governance_decision_override_not_required",
                "The named grantee has no decision-separation conflict to override.",
                409,
            ),
            "delegated separation override authority failed": (
                "evaluation_separation_override_grant_forbidden",
                "The delegated separation-override grant is not available.",
                403,
            ),
            "delegated separation override exact grant failed": (
                "evaluation_separation_override_grant_forbidden",
                "The delegated separation-override grant is not available.",
                403,
            ),
            "separation override grant audit binding failed": (
                "governance_decision_integrity_conflict",
                "The separation-override grant integrity binding failed.",
                409,
            ),
            "delegated separation override audit binding failed": (
                "governance_decision_integrity_conflict",
                "The delegated governance-decision integrity binding failed.",
                409,
            ),
        }
        if sqlstate == "23514" and first_line in separation_override_trigger_messages:
            code, message, status_code = separation_override_trigger_messages[first_line]
            return EvaluationWorkbenchError(code, message, status_code=status_code)
        if sqlstate in {"P0001", "23514"} and first_line in (
            _GOVERNANCE_DECISION_TRIGGER_MESSAGES
        ):
            code, message = _GOVERNANCE_DECISION_TRIGGER_MESSAGES[first_line]
            return EvaluationWorkbenchError(code, message, status_code=409)
        if sqlstate == "P0001" and first_line in {
            "decision history is not projected by run",
            "decision history does not match run projection",
        }:
            return EvaluationWorkbenchError(
                "governance_decision_projection_conflict",
                "The governance decision does not match the run projection.",
                status_code=409,
            )
        return None

    def persist_governance_decision(
        self,
        command: PersistGovernanceDecisionCommand,
    ) -> GovernanceDecisionRecord:
        """Append the decision and CAS its exact run projection atomically."""

        self._require_postgres_governance_decisions()
        scope = command.scope
        authority = command.authority
        evidence_set_json = canonical_json(authority.evidence_set.to_dict())
        evidence_set_hash = hashlib.sha256(evidence_set_json.encode("utf-8")).hexdigest()
        layer_verdicts_json = canonical_json(command.layer_verdicts.to_dict())
        if (
            authority.scope != scope
            or authority.run_contract_version != CONTRACT_VERSION
            or authority.technical_status != "succeeded"
            or command.expected_verdict_version != authority.current_verdict_version
            or command.next_verdict_version != command.expected_verdict_version + 1
            or evidence_set_hash != authority.evidence_set_hash
            or len(evidence_set_json.encode("utf-8"))
            > _MAX_GOVERNANCE_DECISION_EVIDENCE_SET_BYTES
            or len(layer_verdicts_json.encode("utf-8")) > _MAX_LAYER_VERDICTS_BYTES
        ):
            raise self._error(
                "governance_decision_integrity_conflict",
                "The locked governance-decision authority is inconsistent.",
                409,
            )
        decided_at = self._timestamp_value(command.decided_at)
        if decided_at is None:
            raise self._error(
                "governance_decision_chronology_invalid",
                "The governance-decision chronology is invalid.",
                409,
            )

        decisions = GovernanceEvaluationDecision.__table__
        runs = GovernanceEvaluationRun.__table__
        try:
            persisted = (
                self.db.execute(
                    insert(decisions)
                    .values(
                        id=command.decision_id,
                        org_id=scope.organization_id,
                        workspace_id=scope.workspace_id,
                        system_id=scope.system_id,
                        run_id=scope.run_id,
                        run_contract_version=CONTRACT_VERSION,
                        envelope_id=authority.envelope_id,
                        envelope_hash=authority.envelope_hash,
                        verdict_version=command.next_verdict_version,
                        overall_verdict=command.overall_verdict,
                        layer_verdicts_schema_version=LAYER_VERDICTS_SCHEMA_VERSION,
                        layer_verdicts_json=layer_verdicts_json,
                        rationale=command.rationale,
                        decided_by=command.actor_id,
                        owner_override_reason=command.owner_override_reason,
                        separation_override_grant_id=(
                            command.separation_override_grant_id
                        ),
                        evidence_set_json=evidence_set_json,
                        evidence_set_hash=evidence_set_hash,
                        decided_at=decided_at,
                    )
                    .returning(
                        decisions.c.decided_at,
                        decisions.c.owner_override_reason,
                        decisions.c.separation_override_grant_id,
                    )
                )
                .mappings()
                .one()
            )
            persisted_decided_at_raw = persisted["decided_at"]
            if not isinstance(persisted_decided_at_raw, str):
                raise self._error(
                    "governance_decision_chronology_invalid",
                    "The governance-decision chronology is invalid.",
                    409,
                )
            persisted_decided_at = _parse_timestamp(persisted_decided_at_raw).astimezone(
                timezone.utc
            )
            updated = self.db.execute(
                update(runs)
                .where(
                    runs.c.id == scope.run_id,
                    runs.c.org_id == scope.organization_id,
                    runs.c.workspace_id == scope.workspace_id,
                    runs.c.system_id == scope.system_id,
                    runs.c.contract_version == CONTRACT_VERSION,
                    runs.c.envelope_id == authority.envelope_id,
                    runs.c.envelope_hash == authority.envelope_hash,
                    runs.c.technical_status == "succeeded",
                    runs.c.verdict_version == command.expected_verdict_version,
                    runs.c.overall_verdict == authority.current_overall_verdict,
                    runs.c.layer_verdicts_schema_version
                    == LAYER_VERDICTS_SCHEMA_VERSION,
                    self._layer_verdicts_snapshot_predicate(
                        runs.c.layer_verdicts_json,
                        authority.current_layer_verdicts,
                    ),
                )
                .values(
                    overall_verdict=command.overall_verdict,
                    layer_verdicts_json=layer_verdicts_json,
                    layer_verdicts_schema_version=LAYER_VERDICTS_SCHEMA_VERSION,
                    verdict_version=command.next_verdict_version,
                    updated_at=persisted_decided_at_raw,
                )
            )
            if updated.rowcount != 1:
                raise self._error(
                    "governance_decision_version_conflict",
                    "The governance verdict version is stale.",
                    409,
                )
            self.db.execute(
                text(
                    "SET CONSTRAINTS "
                    "governance_evaluation_decisions_guard_run_projection IMMEDIATE"
                )
            )
            if len(authority.admission_ids) != len(authority.suite_execution_ids):
                raise self._error(
                    "governance_decision_integrity_conflict",
                    "The locked governance-decision authority is inconsistent.",
                    409,
                )
            operational_freshness = tuple(
                self._classify_evidence_freshness(
                    organization_id=scope.organization_id,
                    workspace_id=scope.workspace_id,
                    system_id=scope.system_id,
                    run_id=scope.run_id,
                    suite_execution_id=suite_execution_id,
                    admission_id=admission_id,
                    recorded_freshness_status="current",
                    as_of=persisted_decided_at,
                )
                for suite_execution_id, admission_id in zip(
                    authority.suite_execution_ids,
                    authority.admission_ids,
                    strict=True,
                )
            )
        except DBAPIError as error:
            mapped = self._governance_decision_database_error(error)
            if mapped is not None:
                raise mapped from error
            raise

        return GovernanceDecisionRecord.create(
            decision_id=command.decision_id,
            scope=scope,
            run_contract_version=CONTRACT_VERSION,
            envelope_id=authority.envelope_id,
            envelope_hash=authority.envelope_hash,
            verdict_version=command.next_verdict_version,
            overall_verdict=command.overall_verdict,
            layer_verdicts=command.layer_verdicts.to_dict(),
            rationale=command.rationale,
            decided_by=command.actor_id,
            evidence_set_hash=evidence_set_hash,
            decided_at=persisted_decided_at,
            suite_execution_ids=authority.suite_execution_ids,
            operational_freshness=operational_freshness,
            owner_override_reason=persisted["owner_override_reason"],
            separation_override_grant_id=persisted[
                "separation_override_grant_id"
            ],
        )
