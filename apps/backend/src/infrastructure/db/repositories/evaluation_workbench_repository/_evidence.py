"""Shared evidence locks, snapshot checks, and relational constraints."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.governance_models import GovernanceEvaluationRun
from src.application.ports.evidence_link import PersistVerifiedEvidenceLinkCommand
from src.application.ports.imported_evidence import PersistUnverifiedImportedEvidenceCommand
from src.infrastructure.db.repositories.evaluation_worker_queue_repository import lock_run_arbiter

from ._bindings import _BindingReads
from ._runs import _RunRecords

_EVIDENCE_OCCUPIED_MESSAGE = "The suite execution or evidence identity is already occupied."
_EVIDENCE_INTEGRITY_MESSAGE = "The verified evidence graph failed its relational integrity checks."
_SUITE_PROJECTION_CONFLICT_MESSAGE = "The suite execution changed before evidence could be linked."
_RUN_PROJECTION_CONFLICT_MESSAGE = "The evaluation run changed before evidence could be linked."
_EVIDENCE_OCCUPANCY_CONSTRAINTS = frozenset(
    {
        "uq_governance_evidence_run",
        "uq_evidence_passport_number",
        "uq_evidence_run_passport_number",
        "uq_evidence_run_canonical_hash",
        "uq_governance_evidence_admission_policy",
        "uq_governance_evidence_verification_receipt_admission",
        "uq_governance_evidence_nonce_claim_admission",
        "uq_governance_evidence_nonce_claim_replay",
        "uq_governance_evaluation_suite_evidence_link_suite_execution",
        "uq_governance_evaluation_suite_evidence_link_admission",
        "uq_governance_evaluation_suite_evidence_link_nonce_claim",
    }
)
_EVIDENCE_P0001_INTEGRITY_MESSAGES = frozenset(
    {
        "verified admission trust eligibility failed",
        "nonce claim requires an eligible exact admission",
        "nonce claim admission is not policy-eligible",
        "nonce claim timestamp is not causal",
        "evidence link requires an eligible claimed admission",
        "evidence link timestamp is not causal",
        "verified evidence link requires an exact current authority chain",
        "verification receipt relational binding failed",
        "verified admission requires exact verification receipt",
        "verification receipt requires exact verified admission",
    }
)
_EVIDENCE_23514_INTEGRITY_MESSAGES = frozenset(
    {
        "unverified evidence delivery binding failed",
    }
)


class _EvidenceOperations(_BindingReads, _RunRecords):
    def refuse_worker_owned_suite(
        self,
        *,
        organization_id: str,
        run_id: str,
        suite_execution_id: str,
    ) -> None:
        """Hold the run arbiter and refuse ordinary evidence for a worker job.

        Only signed worker completion may finalize a queued, leased, running,
        attempted, cancelled, or ``fairmind_worker`` suite. It runs before the
        authority loaders, so the lock order stays org, arbiter, system, run.
        An unknown scope is left to the loader's own not-found answer.
        """

        postgres = self.db.get_bind().dialect.name == "postgresql"
        if postgres:
            lock_run_arbiter(self.db, organization_id, run_id)
        # Pre-013m schemas have no attempts or cancellations to consult.
        worker_tables = postgres and self.db.scalar(
            text("SELECT to_regclass('governance_evaluation_cancellations') IS NOT NULL")
        )
        worker_owned = (
            "execution.attempt_count > 0 OR EXISTS ("
            "SELECT 1 FROM governance_evaluation_cancellations AS cancellation "
            "WHERE cancellation.org_id=execution.org_id "
            "AND cancellation.run_id=execution.run_id "
            "AND (cancellation.suite_execution_id IS NULL "
            "OR cancellation.suite_execution_id=execution.id))"
            if worker_tables
            else "false"
        )
        row = (
            self.db.execute(
                text(
                    "SELECT execution.technical_status, plan.delivery_mode, "
                    f"({worker_owned}) AS worker_owned "
                    "FROM governance_evaluation_run_suite_executions AS execution "
                    "JOIN governance_evaluation_runs AS run "
                    "ON run.id=execution.run_id AND run.org_id=execution.org_id "
                    "JOIN governance_evaluation_plans AS plan "
                    "ON plan.id=run.plan_id AND plan.org_id=run.org_id "
                    "WHERE execution.id=:suite_execution_id "
                    "AND execution.run_id=:run_id AND execution.org_id=:org_id"
                ),
                {
                    "suite_execution_id": suite_execution_id,
                    "run_id": run_id,
                    "org_id": organization_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is not None and (
            row["worker_owned"]
            or row["delivery_mode"] == "fairmind_worker"
            or row["technical_status"] in {"queued", "leased", "running"}
        ):
            raise self._error(
                "evidence_worker_job_owned",
                "Only worker completion may finalize this evaluation job.",
                409,
            )

    @staticmethod
    def _evidence_database_error_kind(error: DBAPIError) -> str | None:
        """Classify only known relational failures; operational errors propagate."""

        original = getattr(error, "orig", None)
        sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
        constraint_name = getattr(getattr(original, "diag", None), "constraint_name", None)
        first_line = str(original).partition("\n")[0].strip().lower()
        if (
            sqlstate == "23505"
            and isinstance(constraint_name, str)
            and constraint_name in _EVIDENCE_OCCUPANCY_CONSTRAINTS
        ):
            return "occupied"
        if sqlstate == "P0001" and first_line in _EVIDENCE_P0001_INTEGRITY_MESSAGES:
            return "integrity"
        if sqlstate == "23514" and first_line in _EVIDENCE_23514_INTEGRITY_MESSAGES:
            return "integrity"
        return None

    def _raise_evidence_database_error(self, error: DBAPIError) -> None:
        kind = self._evidence_database_error_kind(error)
        if kind == "occupied":
            raise self._error(
                "evidence_admission_occupied",
                _EVIDENCE_OCCUPIED_MESSAGE,
                409,
            ) from error
        if kind == "integrity":
            raise self._error(
                "evidence_admission_integrity_conflict",
                _EVIDENCE_INTEGRITY_MESSAGE,
                409,
            ) from error
        raise error

    def _exact_run_snapshot_predicates(
        self,
        command: PersistUnverifiedImportedEvidenceCommand
        | PersistVerifiedEvidenceLinkCommand,
    ) -> tuple[Any, ...]:
        run = command.authority.run
        table = GovernanceEvaluationRun.__table__
        return (
            table.c.id == run.id,
            table.c.org_id == run.organization_id,
            table.c.workspace_id == run.workspace_id,
            table.c.system_id == run.system_id,
            table.c.plan_id == run.plan_id,
            table.c.contract_version == run.contract_version,
            table.c.technical_status == run.technical_status,
            table.c.evidence_outcome == run.evidence_outcome,
            table.c.overall_verdict == run.overall_verdict,
            table.c.layer_verdicts_schema_version == run.layer_verdicts_schema_version,
            self._layer_verdicts_snapshot_predicate(
                table.c.layer_verdicts_json,
                run.layer_verdicts,
            ),
            table.c.envelope_id == run.envelope_id,
            table.c.envelope_hash == run.envelope_hash,
            table.c.envelope_nonce == run.envelope_nonce,
            table.c.verdict_version == run.verdict_version,
            table.c.requested_by == run.requested_by,
            table.c.started_at == run.started_at,
            table.c.completed_at == run.completed_at,
            table.c.failure_code == run.failure_code,
            table.c.failure_message == run.failure_message,
            table.c.created_at == run.created_at,
            table.c.updated_at == run.updated_at,
        )

    def force_evidence_admission_constraints(self) -> None:
        """Force all deferred receipt/admission bindings before success is returned."""

        if self.db.get_bind().dialect.name != "postgresql":
            return
        try:
            self.db.execute(
                text(
                    "SET CONSTRAINTS "
                    "fk_governance_evidence_receipt_evaluator_registration, "
                    "fk_governance_evidence_verification_receipt_admission, "
                    "governance_evidence_admissions_require_receipt_013c, "
                    "governance_evidence_receipts_require_verified_admission_013c "
                    "IMMEDIATE"
                )
            )
        except DBAPIError as error:
            self._raise_evidence_database_error(error)
