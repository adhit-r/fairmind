"""SQLAlchemy adapter for the immutable assurance-contract v2 workbench.

The operations share one repository instance and its Session. Only the unit
of work owns the transaction. Preserve the original module's public imports
and the helpers used by the freshness and idempotency contracts.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from sqlalchemy import Text, cast, insert, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from database.governance_models import (
    GovernanceAISystem,
    GovernanceEvaluationAuditEvent,
    GovernanceEvaluationDecision,
    GovernanceEvaluationPlan,
    GovernanceEvaluationPlanSuite,
    GovernanceEvaluationRun,
    GovernanceEvaluationRunSuiteExecution,
    GovernanceEvaluationSuiteEvidenceLink,
    GovernanceEvaluationSuiteVersion,
    GovernanceEvaluationTargetVersion,
    GovernanceEvaluatorRegistration,
    GovernanceEvidenceAdmission,
    GovernanceEvidenceIssuer,
    GovernanceEvidenceNonceClaim,
    GovernanceEvidencePassportRevision,
    GovernanceEvidenceReview,
    GovernanceEvidenceRun,
    GovernanceEvidenceSigningKey,
    GovernanceEvidenceTrustPolicyVersion,
    GovernanceEvidenceVerificationReceipt,
    GovernanceIdempotencyRecord,
    GovernanceSeparationOverrideGrant,
    GovernanceWorkspace,
)
from src.application import evidence_freshness as freshness
from src.application.evaluation_workbench_contracts import verify_stored_suite_link_projection
from src.application.evaluator_catalog_contracts import evaluator_binding_hash
from src.application.evaluator_registration import (
    EvaluatorIdentityBinding,
    EvaluatorRegistrationCeremonyError,
    EvaluatorRegistrationRecord,
)
from src.application.ports.evaluation_workbench import (
    EvaluationWorkbenchError,
    EvidenceTrustMetadataRecord,
    FrozenJsonObject,
    MutationCommand,
    MutationOutcome,
    MutationResult,
    PersistPlanCommand,
    PersistRunCommand,
    PersistSuiteCommand,
    PersistTargetCommand,
    PlanBindingRecord,
    PlanCreationBindings,
    PlanGraphRecord,
    PlanSuiteBindingRecord,
    RunRecord,
    SuiteBindingRecord,
    SuiteExecutionRecord,
    SystemScopeRecord,
    TargetBindingRecord,
    TrustPolicyBindingRecord,
)
from src.application.ports.evaluator_catalog import EvaluatorCatalogRecord
from src.application.ports.evidence_admission import (
    ApprovedEvaluatorRegistration,
    EvidenceAdmissionAuthorityRecord,
    EvidenceAdmissionScope,
    PersistVerifiedPassportV2SubmissionCommand,
    VerifiedPassportV2SubmissionRecord,
)
from src.application.ports.evidence_freshness import EvidenceFreshnessClassification
from src.application.ports.evidence_link import (
    EvidenceLinkScope,
    PersistVerifiedEvidenceLinkCommand,
    VerifiedEvidenceLinkAuthorityRecord,
    VerifiedEvidenceLinkRecord,
)
from src.application.ports.evidence_review import (
    EvidenceReviewAuthorityRecord,
    EvidenceReviewScope,
    PersistEvidenceReviewCommand,
    ReviewedEvidenceRecord,
)
from src.application.ports.governance_decision import (
    GovernanceDecisionAuthorityRecord,
    GovernanceDecisionRecord,
    GovernanceDecisionScope,
    PersistGovernanceDecisionCommand,
    PersistSeparationOverrideGrantCommand,
    SeparationOverrideGrantRecord,
)
from src.application.ports.imported_evidence import (
    ImportedEvidenceAuthorityRecord,
    ImportedEvidenceRecord,
    PersistUnverifiedImportedEvidenceCommand,
)
from src.domain.assurance.evaluation_v2 import (
    CONTRACT_VERSION,
    LAYER_VERDICTS_SCHEMA_VERSION,
    MAX_BUDGETS_BYTES,
    MAX_CONFIGURATION_DEFAULTS_BYTES,
    MAX_CONFIGURATION_SCHEMA_BYTES,
    MAX_EXECUTION_ENVELOPE_BYTES,
    MAX_MUTATION_DETAIL_BODY_BYTES,
    MAX_SAFE_ARRAY_ITEMS,
    MAX_SUITE_CONFIGURATION_BYTES,
    MAX_SUITE_LIMITATIONS_BYTES,
    MAX_SUITE_MANIFEST_BYTES,
    MAX_TARGET_MANIFEST_BYTES,
    AssuranceContractValidationError,
    canonical_json,
    canonical_sha256,
    reject_sensitive_keys,
    validate_public_safe_values,
)
from src.domain.assurance.evidence_passport_v2 import MAX_PASSPORT_BYTES
from src.infrastructure.db.repositories.evaluation_audit_chain import (
    EvaluationAuditAppend,
    EvaluationAuditChainIntegrityError,
    EvaluationAuditReceipt,
    append_evaluation_audit_event,
    verify_evaluation_audit_chain,
)
from src.infrastructure.db.repositories.evaluation_worker_queue_repository import lock_run_arbiter

from . import _idempotency, _shared
from ._admission import _Admission
from ._catalog import (
    EvaluatorCatalogRepositoryError,
    SqlAlchemyEvaluatorCatalogRepository,
    _VersionCatalog,
)
from ._decisions import _Decisions
from ._evidence_links import _EvidenceLinks
from ._idempotency import (
    _IdempotencyAndAudit,
    _rejected_response_material,
    _safe_rejection_error,
)
from ._imported_evidence import _ImportedEvidence
from ._planning import _Planning
from ._review import _Review
from ._runs import _Runs
from ._shared import _iso, _now

_validate_idempotency_generation = _idempotency._validate_idempotency_generation
_parse_evidence_freshness_classification = _shared._parse_evidence_freshness_classification


class SqlAlchemyEvaluationWorkbenchRepository(
    _VersionCatalog,
    _Planning,
    _Runs,
    _Admission,
    _EvidenceLinks,
    _ImportedEvidence,
    _Review,
    _Decisions,
):
    """Implements scoped loads, CAS transitions, and atomic graph inserts."""


class SqlAlchemyEvaluationWorkbenchUnitOfWork(_IdempotencyAndAudit):
    """SQLAlchemy transaction adapter for one application-orchestrated mutation."""

    def __init__(
        self,
        session: Session,
        *,
        repository: SqlAlchemyEvaluationWorkbenchRepository | None = None,
    ) -> None:
        if not isinstance(session, Session):
            raise TypeError("SQLAlchemy Session required")
        self.db = session
        self._repository = repository or SqlAlchemyEvaluationWorkbenchRepository(session)
        self._clock_repository = SqlAlchemyEvaluationWorkbenchRepository(session)

    @property
    def repository(self) -> SqlAlchemyEvaluationWorkbenchRepository:
        return self._repository

    def _lock_org(self, org_id: str) -> None:
        if self.db.bind is not None and self.db.bind.dialect.name == "postgresql":
            self.db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:org_id, 0))"),
                {"org_id": org_id},
            )

    def _mutation_lock(self):
        return nullcontext()

    def mutate(
        self,
        command: MutationCommand,
        callback: Callable[[datetime], MutationOutcome],
    ) -> MutationResult:
        with self._mutation_lock():
            try:
                self._lock_org(command.organization_id)
                request_now = (
                    self._clock_repository.read_fresh_utc_now()
                    if self.db.get_bind().dialect.name == "postgresql"
                    else _now()
                )
                try:
                    record_id, replay, claimed_at, expires_at = self._claim_idempotency(
                        command=command,
                        now=request_now,
                    )
                except EvaluationWorkbenchError as error:
                    if error.code not in {"idempotency_conflict", "idempotency_in_progress"}:
                        raise
                    safe_error = _safe_rejection_error(error)
                    try:
                        self._append_preclaim_rejected_audit(
                            command=command,
                            error=safe_error,
                            rejected_at=request_now,
                        )
                        self.db.commit()
                    except Exception:
                        self.db.rollback()
                        raise self._error(
                            "evaluation_persistence_failed",
                            "The assurance workflow could not be persisted atomically.",
                            500,
                        ) from None
                    raise safe_error from None
                if replay is not None:
                    self.db.rollback()
                    if isinstance(replay, EvaluationWorkbenchError):
                        raise replay
                    return replay
                now = claimed_at
                rejected_error: EvaluationWorkbenchError | None = None
                try:
                    with self.db.begin_nested():
                        outcome = callback(now)
                except EvaluationWorkbenchError as error:
                    safe_error = _safe_rejection_error(error)
                    try:
                        _, response_body_json, response_hash = _rejected_response_material(
                            safe_error,
                            claimed_at=_iso(claimed_at),
                            expires_at=_iso(expires_at),
                        )
                        audit_receipt = self._append_rejected_audit(
                            command=command,
                            error=safe_error,
                            response_hash=response_hash,
                            claimed_at=claimed_at,
                            expires_at=expires_at,
                        )
                        self._complete_rejected_idempotency(
                            record_id=record_id,
                            error=safe_error,
                            response_body_json=response_body_json,
                            audit_receipt=audit_receipt,
                            now=now,
                        )
                        self.db.commit()
                    except Exception:
                        self.db.rollback()
                        raise self._error(
                            "evaluation_persistence_failed",
                            "The assurance workflow could not be persisted atomically.",
                            500,
                        ) from None
                    rejected_error = safe_error
                if rejected_error is not None:
                    raise rejected_error from None
                audit_receipt = self._append_audit(
                    command=command,
                    record_id=record_id,
                    outcome=outcome,
                    claimed_at=claimed_at,
                    expires_at=expires_at,
                )
                self._complete_idempotency(
                    record_id=record_id,
                    outcome=outcome,
                    audit_receipt=audit_receipt,
                    claimed_at=claimed_at,
                    expires_at=expires_at,
                    now=now,
                )
                self.db.commit()
                return MutationResult.create(
                    body=outcome.body.to_dict(),
                    status=outcome.status,
                )
            except EvaluationWorkbenchError:
                self.db.rollback()
                raise
            except Exception:
                self.db.rollback()
                raise self._error(
                    "evaluation_persistence_failed",
                    "The assurance workflow could not be persisted atomically.",
                    500,
                ) from None


class SqlAlchemyEvaluatorCatalogUnitOfWork(SqlAlchemyEvaluationWorkbenchUnitOfWork):
    """Reuse the audited mutation/idempotency boundary for catalog ceremonies."""

    def __init__(self, session: Session) -> None:
        super().__init__(
            session,
            repository=SqlAlchemyEvaluatorCatalogRepository(session),
        )


__all__ = [
    "Any",
    "ApprovedEvaluatorRegistration",
    "AssuranceContractValidationError",
    "CONTRACT_VERSION",
    "Callable",
    "DBAPIError",
    "EvaluationAuditAppend",
    "EvaluationAuditChainIntegrityError",
    "EvaluationAuditReceipt",
    "EvaluationWorkbenchError",
    "EvaluatorCatalogRecord",
    "EvaluatorCatalogRepositoryError",
    "EvaluatorIdentityBinding",
    "EvaluatorRegistrationCeremonyError",
    "EvaluatorRegistrationRecord",
    "EvidenceAdmissionAuthorityRecord",
    "EvidenceAdmissionScope",
    "EvidenceFreshnessClassification",
    "EvidenceLinkScope",
    "EvidenceReviewAuthorityRecord",
    "EvidenceReviewScope",
    "EvidenceTrustMetadataRecord",
    "FrozenJsonObject",
    "GovernanceAISystem",
    "GovernanceDecisionAuthorityRecord",
    "GovernanceDecisionRecord",
    "GovernanceDecisionScope",
    "GovernanceEvaluationAuditEvent",
    "GovernanceEvaluationDecision",
    "GovernanceEvaluationPlan",
    "GovernanceEvaluationPlanSuite",
    "GovernanceEvaluationRun",
    "GovernanceEvaluationRunSuiteExecution",
    "GovernanceEvaluationSuiteEvidenceLink",
    "GovernanceEvaluationSuiteVersion",
    "GovernanceEvaluationTargetVersion",
    "GovernanceEvaluatorRegistration",
    "GovernanceEvidenceAdmission",
    "GovernanceEvidenceIssuer",
    "GovernanceEvidenceNonceClaim",
    "GovernanceEvidencePassportRevision",
    "GovernanceEvidenceReview",
    "GovernanceEvidenceRun",
    "GovernanceEvidenceSigningKey",
    "GovernanceEvidenceTrustPolicyVersion",
    "GovernanceEvidenceVerificationReceipt",
    "GovernanceIdempotencyRecord",
    "GovernanceSeparationOverrideGrant",
    "GovernanceWorkspace",
    "ImportedEvidenceAuthorityRecord",
    "ImportedEvidenceRecord",
    "IntegrityError",
    "JSONB",
    "LAYER_VERDICTS_SCHEMA_VERSION",
    "MAX_BUDGETS_BYTES",
    "MAX_CONFIGURATION_DEFAULTS_BYTES",
    "MAX_CONFIGURATION_SCHEMA_BYTES",
    "MAX_EXECUTION_ENVELOPE_BYTES",
    "MAX_MUTATION_DETAIL_BODY_BYTES",
    "MAX_PASSPORT_BYTES",
    "MAX_SAFE_ARRAY_ITEMS",
    "MAX_SUITE_CONFIGURATION_BYTES",
    "MAX_SUITE_LIMITATIONS_BYTES",
    "MAX_SUITE_MANIFEST_BYTES",
    "MAX_TARGET_MANIFEST_BYTES",
    "Mapping",
    "MutationCommand",
    "MutationOutcome",
    "MutationResult",
    "PersistEvidenceReviewCommand",
    "PersistGovernanceDecisionCommand",
    "PersistPlanCommand",
    "PersistRunCommand",
    "PersistSeparationOverrideGrantCommand",
    "PersistSuiteCommand",
    "PersistTargetCommand",
    "PersistUnverifiedImportedEvidenceCommand",
    "PersistVerifiedEvidenceLinkCommand",
    "PersistVerifiedPassportV2SubmissionCommand",
    "PlanBindingRecord",
    "PlanCreationBindings",
    "PlanGraphRecord",
    "PlanSuiteBindingRecord",
    "ReviewedEvidenceRecord",
    "RunRecord",
    "SeparationOverrideGrantRecord",
    "Session",
    "SqlAlchemyEvaluationWorkbenchRepository",
    "SqlAlchemyEvaluationWorkbenchUnitOfWork",
    "SqlAlchemyEvaluatorCatalogRepository",
    "SqlAlchemyEvaluatorCatalogUnitOfWork",
    "SuiteBindingRecord",
    "SuiteExecutionRecord",
    "SystemScopeRecord",
    "TargetBindingRecord",
    "Text",
    "TrustPolicyBindingRecord",
    "VerifiedEvidenceLinkAuthorityRecord",
    "VerifiedEvidenceLinkRecord",
    "VerifiedPassportV2SubmissionRecord",
    "annotations",
    "append_evaluation_audit_event",
    "canonical_json",
    "canonical_sha256",
    "cast",
    "dataclass",
    "datetime",
    "evaluator_binding_hash",
    "freshness",
    "hashlib",
    "insert",
    "json",
    "lock_run_arbiter",
    "nullcontext",
    "reject_sensitive_keys",
    "select",
    "text",
    "timedelta",
    "timezone",
    "update",
    "uuid",
    "validate_public_safe_values",
    "verify_evaluation_audit_chain",
    "verify_stored_suite_link_projection",
]
