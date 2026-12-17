"""Run and suite execution records, immutable envelopes, and audit checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from sqlalchemy import insert, select, update

from database.governance_models import (
    GovernanceEvaluationRun,
    GovernanceEvaluationRunSuiteExecution,
    GovernanceEvaluationSuiteEvidenceLink,
    GovernanceEvidenceAdmission,
    GovernanceEvidenceIssuer,
    GovernanceEvidenceReview,
    GovernanceEvidenceRun,
    GovernanceEvidenceSigningKey,
)
from src.application.evaluation_workbench_contracts import verify_stored_suite_link_projection
from src.application.ports.evaluation_workbench import (
    EvidenceTrustMetadataRecord,
    FrozenJsonObject,
    PersistRunCommand,
    RunRecord,
    SuiteExecutionRecord,
)
from src.application.ports.evidence_freshness import EvidenceFreshnessClassification
from src.domain.assurance.evaluation_v2 import (
    CONTRACT_VERSION,
    LAYER_VERDICTS_SCHEMA_VERSION,
    MAX_EXECUTION_ENVELOPE_BYTES,
    MAX_SUITE_LIMITATIONS_BYTES,
    canonical_json,
)
from src.infrastructure.db.repositories.evaluation_audit_chain import (
    EvaluationAuditChainIntegrityError,
    verify_evaluation_audit_chain,
)

from ._shared import (
    _AUDIT_CHAIN_INTEGRITY_MESSAGE,
    _BINDING_INTEGRITY_MESSAGE,
    _MAX_BINDING_LIST_BYTES,
    _iso,
    _WorkbenchBase,
)

_MAX_SUITE_RESULT_SUMMARY_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class _EvidenceReadBinding:
    admission_id: str
    trust: EvidenceTrustMetadataRecord


class _RunRecords(_WorkbenchBase):
    def _suite_execution_record(
        self,
        row: Mapping[str, Any],
        *,
        evidence_trust: EvidenceTrustMetadataRecord | None = None,
        operational_freshness: EvidenceFreshnessClassification | None = None,
    ) -> SuiteExecutionRecord:
        frozen_result_summary = (
            None
            if row["result_summary_json"] is None
            else self._stored_json_object(
                row["result_summary_json"],
                maximum_bytes=_MAX_SUITE_RESULT_SUMMARY_BYTES,
            )
        )
        frozen_limitations = (
            None
            if row["limitations_json"] is None
            else self._stored_json_array(
                row["limitations_json"],
                maximum_bytes=MAX_SUITE_LIMITATIONS_BYTES,
            )
        )
        return SuiteExecutionRecord(
            id=row["id"],
            suite_version_id=row["suite_version_id"],
            owner_scope=row["suite_owner_scope"],
            ordinal=row["ordinal"],
            technical_status=row["technical_status"],
            evidence_result_status=row["evidence_result_status"],
            admission_status=row["admission_status"],
            review_status=row["review_status"],
            freshness_status=row["freshness_status"],
            evidence_run_id=row["evidence_run_id"],
            passport_revision_id=row["passport_revision_id"],
            linked_by=row["linked_by"],
            linked_at=row["linked_at"],
            result_summary=frozen_result_summary,
            limitations=frozen_limitations,
            failure_code=row["failure_code"],
            failure_message=row["failure_message"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            evidence_trust=evidence_trust,
            operational_freshness=operational_freshness,
        )

    def _stored_envelope(self, raw: Any) -> FrozenJsonObject:
        return self._stored_json_object(
            raw,
            maximum_bytes=MAX_EXECUTION_ENVELOPE_BYTES,
        )

    def _run_record_from_rows(
        self,
        row: Mapping[str, Any],
        executions: list[Mapping[str, Any]],
        *,
        freshness_as_of: datetime | None = None,
    ) -> RunRecord:
        for execution in executions:
            verify_stored_suite_link_projection(
                self._suite_execution_record(execution)
            )
        linked_executions = [
            execution for execution in executions if execution["evidence_run_id"] is not None
        ]
        if linked_executions and freshness_as_of is None:
            self._acquire_operational_freshness_read_lock(
                organization_id=row["org_id"],
            )
            freshness_as_of = self.read_fresh_utc_now()
        evidence_bindings = self._evidence_read_bindings_by_execution(row, executions)
        operational_freshness: dict[str, EvidenceFreshnessClassification] = {}
        for execution in linked_executions:
            binding = evidence_bindings.get(execution["id"])
            if binding is None or freshness_as_of is None:
                raise self._error(
                    "binding_integrity_error",
                    _BINDING_INTEGRITY_MESSAGE,
                    409,
                )
            operational_freshness[execution["id"]] = self._classify_evidence_freshness(
                organization_id=row["org_id"],
                workspace_id=row["workspace_id"],
                system_id=row["system_id"],
                run_id=row["id"],
                suite_execution_id=execution["id"],
                admission_id=binding.admission_id,
                recorded_freshness_status=execution["freshness_status"],
                as_of=freshness_as_of,
            )
        return RunRecord(
            id=row["id"],
            organization_id=row["org_id"],
            workspace_id=row["workspace_id"],
            system_id=row["system_id"],
            plan_id=row["plan_id"],
            contract_version=row["contract_version"],
            trigger=row["trigger"],
            lifecycle_phase=row["lifecycle_phase"],
            technical_status=row["technical_status"],
            evidence_outcome=row["evidence_outcome"],
            overall_verdict=row["overall_verdict"],
            layer_verdicts_schema_version=row["layer_verdicts_schema_version"],
            layer_verdicts=self._layer_verdicts_object(row["layer_verdicts_json"]),
            suite_executions=tuple(
                self._suite_execution_record(
                    execution,
                    evidence_trust=(
                        None
                        if evidence_bindings.get(execution["id"]) is None
                        else evidence_bindings[execution["id"]].trust
                    ),
                    operational_freshness=operational_freshness.get(execution["id"]),
                )
                for execution in executions
            ),
            envelope_id=row["envelope_id"],
            envelope_nonce=row["envelope_nonce"],
            envelope=self._stored_envelope(row["envelope_json"]),
            envelope_hash=row["envelope_hash"],
            verdict_version=row["verdict_version"],
            requested_by=row["requested_by"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            failure_code=row["failure_code"],
            failure_message=row["failure_message"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _evidence_read_bindings_by_execution(
        self,
        run: Mapping[str, Any],
        executions: list[Mapping[str, Any]],
    ) -> dict[str, _EvidenceReadBinding]:
        """Project only scope-bound, persisted provenance for this exact run."""

        execution_ids = tuple(
            execution["id"]
            for execution in executions
            if execution["evidence_run_id"] is not None
            and execution["passport_revision_id"] is not None
        )
        if not execution_ids:
            return {}

        links = GovernanceEvaluationSuiteEvidenceLink.__table__
        admissions = GovernanceEvidenceAdmission.__table__
        evidence_runs = GovernanceEvidenceRun.__table__
        issuers = GovernanceEvidenceIssuer.__table__
        signing_keys = GovernanceEvidenceSigningKey.__table__
        rows = self.db.execute(
            select(
                links.c.suite_execution_id.label("suite_execution_id"),
                links.c.admission_id.label("admission_id"),
                evidence_runs.c.source_type.label("source_type"),
                issuers.c.issuer_key.label("issuer_key"),
                signing_keys.c.key_id.label("signing_key_id"),
                admissions.c.signer_key_id.label("signer_key_id"),
                admissions.c.signer_algorithm.label("signer_algorithm"),
                admissions.c.effective_expires_at.label("effective_expires_at"),
                admissions.c.reasons_json.label("admission_reasons_json"),
                signing_keys.c.revocation_reason.label("signing_key_revocation_reason"),
            )
            .select_from(
                links.join(
                    admissions,
                    (links.c.admission_id == admissions.c.id)
                    & (links.c.admission_contract_version == admissions.c.contract_version)
                    & (links.c.org_id == admissions.c.org_id)
                    & (links.c.workspace_id == admissions.c.workspace_id)
                    & (links.c.system_id == admissions.c.system_id)
                    & (links.c.run_id == admissions.c.run_id)
                    & (links.c.suite_execution_id == admissions.c.suite_execution_id)
                    & (links.c.evidence_run_id == admissions.c.evidence_run_id)
                    & (links.c.passport_revision_id == admissions.c.passport_revision_id),
                )
                .join(
                    evidence_runs,
                    (admissions.c.evidence_run_id == evidence_runs.c.id)
                    & (admissions.c.org_id == evidence_runs.c.org_id)
                    & (admissions.c.workspace_id == evidence_runs.c.workspace_id)
                    & (admissions.c.system_id == evidence_runs.c.system_id),
                )
                .outerjoin(
                    issuers,
                    (admissions.c.issuer_id == issuers.c.id)
                    & (admissions.c.org_id == issuers.c.org_id),
                )
                .outerjoin(
                    signing_keys,
                    (admissions.c.signing_key_id == signing_keys.c.id)
                    & (admissions.c.issuer_id == signing_keys.c.issuer_id)
                    & (admissions.c.org_id == signing_keys.c.org_id),
                )
            )
            .where(
                links.c.org_id == run["org_id"],
                links.c.workspace_id == run["workspace_id"],
                links.c.system_id == run["system_id"],
                links.c.run_id == run["id"],
                links.c.admission_contract_version == CONTRACT_VERSION,
                admissions.c.contract_version == CONTRACT_VERSION,
                links.c.suite_execution_id.in_(execution_ids),
            )
        ).mappings().all()

        reviews = GovernanceEvidenceReview.__table__
        review_rows = self.db.execute(
            select(
                reviews.c.suite_execution_id.label("suite_execution_id"),
                reviews.c.admission_id.label("admission_id"),
                reviews.c.reviewed_by.label("reviewed_by"),
                reviews.c.reviewed_at.label("reviewed_at"),
            )
            .where(
                reviews.c.org_id == run["org_id"],
                reviews.c.workspace_id == run["workspace_id"],
                reviews.c.system_id == run["system_id"],
                reviews.c.run_id == run["id"],
                reviews.c.admission_contract_version == CONTRACT_VERSION,
                reviews.c.suite_execution_id.in_(execution_ids),
            )
            .order_by(
                reviews.c.suite_execution_id,
                reviews.c.admission_id,
                reviews.c.review_version.desc(),
                reviews.c.id.desc(),
            )
        ).mappings().all()
        latest_reviews: dict[tuple[str, str], Mapping[str, Any]] = {}
        for review in review_rows:
            latest_reviews.setdefault(
                (review["suite_execution_id"], review["admission_id"]), review
            )

        result: dict[str, _EvidenceReadBinding] = {}
        for metadata in rows:
            suite_execution_id = metadata["suite_execution_id"]
            if suite_execution_id in result:
                raise self._error(
                    "binding_integrity_error",
                    _BINDING_INTEGRITY_MESSAGE,
                    409,
                )
            review = latest_reviews.get((suite_execution_id, metadata["admission_id"]))
            result[suite_execution_id] = _EvidenceReadBinding(
                admission_id=metadata["admission_id"],
                trust=EvidenceTrustMetadataRecord(
                    source_type=metadata["source_type"],
                    issuer_key=metadata["issuer_key"],
                    signing_key_id=metadata["signing_key_id"],
                    signer_key_id=metadata["signer_key_id"],
                    signer_algorithm=metadata["signer_algorithm"],
                    effective_expires_at=metadata["effective_expires_at"],
                    reviewed_by=None if review is None else review["reviewed_by"],
                    reviewed_at=None if review is None else review["reviewed_at"],
                    admission_reasons=self._stored_string_array(
                        metadata["admission_reasons_json"],
                        maximum_bytes=_MAX_BINDING_LIST_BYTES,
                        allow_empty=True,
                    ),
                    signing_key_revocation_reason=metadata[
                        "signing_key_revocation_reason"
                    ],
                ),
            )
        return result

    def _run_record(self, row: Mapping[str, Any]) -> RunRecord:
        executions = list(
            self.db.execute(
                select(GovernanceEvaluationRunSuiteExecution.__table__)
                .where(
                    GovernanceEvaluationRunSuiteExecution.run_id == row["id"],
                    GovernanceEvaluationRunSuiteExecution.org_id == row["org_id"],
                    GovernanceEvaluationRunSuiteExecution.workspace_id == row["workspace_id"],
                    GovernanceEvaluationRunSuiteExecution.system_id == row["system_id"],
                )
                .order_by(GovernanceEvaluationRunSuiteExecution.ordinal)
            )
            .mappings()
            .all()
        )
        return self._run_record_from_rows(row, executions)


class _Runs(_RunRecords):
    def persist_run(self, command: PersistRunCommand) -> RunRecord:
        scope = command.graph.scope
        if command.layer_verdicts_schema_version != LAYER_VERDICTS_SCHEMA_VERSION:
            raise self._error(
                "binding_integrity_error",
                _BINDING_INTEGRITY_MESSAGE,
                409,
            )
        self.db.execute(
            insert(GovernanceEvaluationRun.__table__).values(
                id=command.run_id,
                org_id=scope.organization_id,
                workspace_id=scope.workspace_id,
                system_id=scope.system_id,
                plan_id=command.graph.plan.id,
                contract_version=CONTRACT_VERSION,
                trigger=command.trigger,
                technical_status=command.technical_status,
                overall_verdict=command.overall_verdict,
                layer_verdicts_schema_version=command.layer_verdicts_schema_version,
                layer_verdicts_json=canonical_json(command.layer_verdicts.to_dict()),
                requested_by=command.actor_id,
                created_at=command.created_at,
                updated_at=command.created_at,
                lifecycle_phase=command.lifecycle_phase,
                envelope_id=command.envelope_id,
                envelope_nonce=command.envelope_nonce,
                envelope_json=canonical_json(command.envelope.to_dict()),
                envelope_hash=command.envelope_hash,
                evidence_outcome=command.evidence_outcome,
                verdict_version=0,
            )
        )
        retry_limits = {
            selection.suite.id: min(
                int(selection.suite.budgets.to_dict().get("maxAttempts", 1)),
                3,
            )
            for selection in command.graph.suites
        }
        for execution in command.suites:
            max_attempts = retry_limits.get(execution.suite_version_id)
            if max_attempts is None or not 1 <= max_attempts <= 3:
                raise self._error(
                    "binding_integrity_error",
                    _BINDING_INTEGRITY_MESSAGE,
                    409,
                )
            self.db.execute(
                insert(GovernanceEvaluationRunSuiteExecution.__table__).values(
                    id=execution.execution_id,
                    org_id=scope.organization_id,
                    workspace_id=scope.workspace_id,
                    system_id=scope.system_id,
                    run_id=command.run_id,
                    suite_version_id=execution.suite_version_id,
                    suite_owner_scope=execution.suite_owner_scope,
                    ordinal=execution.ordinal,
                    technical_status=command.technical_status,
                    evidence_result_status=command.evidence_outcome,
                    admission_status="pending",
                    review_status="pending",
                    freshness_status="current",
                    available_at=command.created_at,
                    max_attempts=max_attempts,
                    attempt_count=0,
                    created_at=command.created_at,
                    updated_at=command.created_at,
                )
            )
        # Executions are inserted in the run's status (013a); the frozen
        # transition awaiting_evidence -> queued then hands worker suites to the queue.
        queued = [e.execution_id for e in command.suites if e.queue_for_worker]
        if queued:
            self.db.execute(
                update(GovernanceEvaluationRunSuiteExecution.__table__)
                .where(
                    GovernanceEvaluationRunSuiteExecution.id.in_(queued),
                    GovernanceEvaluationRunSuiteExecution.org_id == scope.organization_id,
                    GovernanceEvaluationRunSuiteExecution.run_id == command.run_id,
                )
                # 013b requires updated_at to move strictly forward on a transition.
                .values(technical_status="queued", updated_at=_iso(self.read_fresh_utc_now()))
            )
        row = (
            self.db.execute(
                select(GovernanceEvaluationRun.__table__).where(
                    GovernanceEvaluationRun.id == command.run_id,
                    GovernanceEvaluationRun.org_id == scope.organization_id,
                    GovernanceEvaluationRun.workspace_id == scope.workspace_id,
                    GovernanceEvaluationRun.system_id == scope.system_id,
                    GovernanceEvaluationRun.contract_version == CONTRACT_VERSION,
                )
            )
            .mappings()
            .one()
        )
        return self._run_record(row)

    def list_run_records(
        self,
        *,
        org_id: str,
        system_id: str,
    ) -> list[RunRecord] | None:
        scope = self._system_scope(org_id, system_id)
        if scope is None:
            return None
        self._verify_audit_chain(org_id=org_id)
        rows = (
            self.db.execute(
                select(GovernanceEvaluationRun.__table__)
                .where(
                    GovernanceEvaluationRun.org_id == org_id,
                    GovernanceEvaluationRun.workspace_id == scope["workspace_id"],
                    GovernanceEvaluationRun.system_id == system_id,
                    GovernanceEvaluationRun.contract_version == CONTRACT_VERSION,
                )
                .order_by(GovernanceEvaluationRun.created_at.desc())
            )
            .mappings()
            .all()
        )
        if not rows:
            return []
        run_ids = tuple(row["id"] for row in rows)
        execution_rows = list(
            self.db.execute(
                select(GovernanceEvaluationRunSuiteExecution.__table__)
                .where(
                    GovernanceEvaluationRunSuiteExecution.run_id.in_(run_ids),
                    GovernanceEvaluationRunSuiteExecution.org_id == org_id,
                    GovernanceEvaluationRunSuiteExecution.workspace_id
                    == scope["workspace_id"],
                    GovernanceEvaluationRunSuiteExecution.system_id == system_id,
                )
                .order_by(
                    GovernanceEvaluationRunSuiteExecution.run_id,
                    GovernanceEvaluationRunSuiteExecution.ordinal,
                )
            )
            .mappings()
            .all()
        )
        executions_by_run: dict[str, list[Mapping[str, Any]]] = {
            run_id: [] for run_id in run_ids
        }
        for execution in execution_rows:
            run_executions = executions_by_run.get(execution["run_id"])
            if run_executions is None:
                raise self._error(
                    "binding_integrity_error", _BINDING_INTEGRITY_MESSAGE, 409
                )
            run_executions.append(execution)
            verify_stored_suite_link_projection(
                self._suite_execution_record(execution)
            )
        has_linked_evidence = any(
            execution["evidence_run_id"] is not None for execution in execution_rows
        )
        if has_linked_evidence:
            self._acquire_operational_freshness_read_lock(organization_id=org_id)
            freshness_as_of = self.read_fresh_utc_now()
        else:
            freshness_as_of = None
        return [
            self._run_record_from_rows(
                row,
                executions_by_run[row["id"]],
                freshness_as_of=freshness_as_of,
            )
            for row in rows
        ]

    def get_run_record(
        self,
        *,
        org_id: str,
        system_id: str,
        run_id: str,
    ) -> RunRecord | None:
        scope = self._system_scope(org_id, system_id)
        if scope is None:
            return None
        self._verify_audit_chain(org_id=org_id)
        row = (
            self.db.execute(
                select(GovernanceEvaluationRun.__table__).where(
                    GovernanceEvaluationRun.id == run_id,
                    GovernanceEvaluationRun.org_id == org_id,
                    GovernanceEvaluationRun.workspace_id == scope["workspace_id"],
                    GovernanceEvaluationRun.system_id == system_id,
                    GovernanceEvaluationRun.contract_version == CONTRACT_VERSION,
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        executions = list(
            self.db.execute(
                select(GovernanceEvaluationRunSuiteExecution.__table__)
                .where(
                    GovernanceEvaluationRunSuiteExecution.run_id == row["id"],
                    GovernanceEvaluationRunSuiteExecution.org_id == row["org_id"],
                    GovernanceEvaluationRunSuiteExecution.workspace_id
                    == row["workspace_id"],
                    GovernanceEvaluationRunSuiteExecution.system_id == row["system_id"],
                )
                .order_by(GovernanceEvaluationRunSuiteExecution.ordinal)
            )
            .mappings()
            .all()
        )
        for execution in executions:
            verify_stored_suite_link_projection(
                self._suite_execution_record(execution)
            )
        if any(execution["evidence_run_id"] is not None for execution in executions):
            self._acquire_operational_freshness_read_lock(organization_id=org_id)
            freshness_as_of = self.read_fresh_utc_now()
        else:
            freshness_as_of = None
        return self._run_record_from_rows(
            row,
            executions,
            freshness_as_of=freshness_as_of,
        )

    def _verify_audit_chain(self, *, org_id: str) -> None:
        try:
            verify_evaluation_audit_chain(self.db, org_id=org_id)
        except EvaluationAuditChainIntegrityError:
            raise self._error(
                "audit_chain_integrity_error",
                _AUDIT_CHAIN_INTEGRITY_MESSAGE,
                409,
            ) from None
