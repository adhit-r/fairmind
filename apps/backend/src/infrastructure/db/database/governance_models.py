"""
Canonical governance data models for AI system management.

Tables: governance_workspaces, governance_ai_systems, governance_framework_controls,
governance_evidence, governance_evidence_links, governance_approval_workflows,
governance_approval_requests, governance_approval_decisions, governance_policies,
governance_risks, governance_remediation_tasks, governance_audit_reports.
"""

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from .connection import Base


class PeriodicSweep(Base):
    """Last successful completion per advisory lock, shared by all replicas."""

    __tablename__ = "periodic_sweeps"

    lock_key = Column(BigInteger, primary_key=True, autoincrement=False)
    last_success_at = Column(DateTime(timezone=True), nullable=False)


def _new_id() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# CHECK constraints are emitted as DDL, so their identifiers cannot be parameters.
_HASH_COLUMNS = {
    "binding_hash", "canonical_content_hash", "capabilities_hash", "configuration_hash",
    "content_hash", "envelope_hash", "evaluator_projection_hash",
    "evaluator_registration_binding_hash", "event_hash", "evidence_set_hash",
    "execution_binding_hash", "key_hash", "last_event_hash", "lease_token_hash",
    "manifest_digest", "passport_content_hash", "passport_snapshot_hash", "plan_content_hash",
    "policy_hash", "previous_hash", "previous_revision_hash", "public_key_fingerprint",
    "request_hash", "sha256", "signature_input_hash", "subject_digest", "trust_policy_hash",
}
_TIMESTAMP_COLUMNS = {
    "activated_at", "available_at", "captured_at", "completed_at", "created_at",
    "effective_expires_at", "expires_at", "granted_at", "last_heartbeat_at",
    "lease_expires_at", "leased_at", "rejected_at", "requested_at", "retired_at",
    "reviewed_at", "revoked_at", "signed_at", "started_at", "submitted_at", "updated_at",
    "valid_from", "valid_until", "verified_at",
}


def _lower_hex64(column: str) -> str:
    """PostgreSQL predicate for exactly 64 lower-hex characters."""
    if column not in _HASH_COLUMNS:
        raise ValueError("Unsupported hash column")
    stripped = column
    for character in "0123456789abcdef":
        stripped = f"replace({stripped}, '{character}', '')"
    return f"length({column}) = 64 AND length({stripped}) = 0"


def _canonical_envelope_nonce(column: str) -> str:
    """Portable predicate for canonical unpadded base64url encoding of 32 bytes."""
    if column != "envelope_nonce":
        raise ValueError("Unsupported nonce column")
    stripped = column
    for character in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-":
        stripped = f"replace({stripped}, '{character}', '')"
    return (
        f"length({column}) = 43 AND length({stripped}) = 0 "
        f"AND substr({column}, 43, 1) IN "
        "('A', 'E', 'I', 'M', 'Q', 'U', 'Y', 'c', 'g', 'k', 'o', 's', 'w', "
        "'0', '4', '8')"
    )


def _canonical_utc_timestamp(column: str, *, nullable: bool = True) -> str:
    """Portable calendar-valid check for canonical UTC ISO-8601 text timestamps."""
    if column not in _TIMESTAMP_COLUMNS:
        raise ValueError("Unsupported timestamp column")

    # Only the seven numeric fields of the canonical format need digit checks.
    digits = {}
    for start, width in ((1, 4), (6, 2), (9, 2), (12, 2), (15, 2), (18, 2), (21, 6)):
        expression = f"substr({column}, {start}, {width})"
        stripped = expression
        for character in "0123456789":
            stripped = f"replace({stripped}, '{character}', '')"
        digits[start] = f"length({expression}) = {width} AND length({stripped}) = 0"

    year = f"CAST(substr({column}, 1, 4) AS INTEGER)"
    month = f"CAST(substr({column}, 6, 2) AS INTEGER)"
    day = f"CAST(substr({column}, 9, 2) AS INTEGER)"
    hour = f"CAST(substr({column}, 12, 2) AS INTEGER)"
    minute = f"CAST(substr({column}, 15, 2) AS INTEGER)"
    second = f"CAST(substr({column}, 18, 2) AS INTEGER)"
    maximum_day = (
        f"CASE WHEN {month} IN (1, 3, 5, 7, 8, 10, 12) THEN 31 "
        f"WHEN {month} IN (4, 6, 9, 11) THEN 30 "
        f"WHEN {month} = 2 AND "
        f"((({year} % 4) = 0 AND ({year} % 100) <> 0) OR ({year} % 400) = 0) "
        f"THEN 29 WHEN {month} = 2 THEN 28 ELSE 0 END"
    )
    predicate = (
        f"length({column}) IN (25, 32) "
        f"AND ({digits[1]}) "
        f"AND ({digits[6]}) "
        f"AND ({digits[9]}) "
        f"AND ({digits[12]}) "
        f"AND ({digits[15]}) "
        f"AND ({digits[18]}) "
        f"AND substr({column}, 5, 1) = '-' "
        f"AND substr({column}, 8, 1) = '-' "
        f"AND substr({column}, 11, 1) = 'T' "
        f"AND substr({column}, 14, 1) = ':' "
        f"AND substr({column}, 17, 1) = ':' "
        f"AND substr({column}, length({column}) - 5, 6) = '+00:00' "
        f"AND {year} BETWEEN 1 AND 9999 "
        f"AND {month} BETWEEN 1 AND 12 "
        f"AND {day} BETWEEN 1 AND ({maximum_day}) "
        f"AND {hour} BETWEEN 0 AND 23 "
        f"AND {minute} BETWEEN 0 AND 59 "
        f"AND {second} BETWEEN 0 AND 59 "
        f"AND ((length({column}) = 25 AND substr({column}, 20, 1) = '+') "
        f"OR (length({column}) = 32 AND substr({column}, 20, 1) = '.' "
        f"AND ({digits[21]}) "
        f"AND substr({column}, 27, 1) = '+'))"
    )
    return f"{column} IS NULL OR ({predicate})" if nullable else predicate


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class RiskTier(str, enum.Enum):
    UNACCEPTABLE = "unacceptable"
    HIGH = "high"
    LIMITED = "limited"
    MINIMAL = "minimal"


class LifecycleStage(str, enum.Enum):
    DESIGN = "design"
    DEVELOPMENT = "development"
    TESTING = "testing"
    DEPLOYMENT = "deployment"
    MONITORING = "monitoring"
    RETIRED = "retired"


class ControlStatus(str, enum.Enum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    IMPLEMENTED = "implemented"
    VERIFIED = "verified"
    NOT_APPLICABLE = "not_applicable"


class EvidenceStatus(str, enum.Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class PolicyStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"
    PENDING_APPROVAL = "pending_approval"


class RiskSeverity(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RemediationStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    DEFERRED = "deferred"


class IncidentSeverity(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class IncidentStatus(str, enum.Enum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    CONTAINED = "contained"
    RESOLVED = "resolved"
    CLOSED = "closed"


class IncidentSource(str, enum.Enum):
    BIAS_SCAN = "bias_scan"
    COMPLIANCE_AUDIT = "compliance_audit"
    MONITORING_ALERT = "monitoring_alert"
    MANUAL = "manual"


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class GovernanceWorkspace(Base):
    """Tenant-level container (org/team workspace)."""

    __tablename__ = "governance_workspaces"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=True, index=True)
    name = Column(String, nullable=False)
    owner = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    ai_systems = relationship(
        "GovernanceAISystem",
        back_populates="workspace",
        cascade="all, delete-orphan",
        foreign_keys="GovernanceAISystem.workspace_id",
    )

    __table_args__ = (UniqueConstraint("id", "org_id", name="uq_governance_workspace_org"),)

    def __repr__(self) -> str:
        return f"<GovernanceWorkspace(id={self.id}, name={self.name})>"


class GovernanceFrameworkVersion(Base):
    """An immutable version of a governance framework."""

    __tablename__ = "governance_framework_versions"

    id = Column(String, primary_key=True, default=_new_id)
    framework_key = Column(String, nullable=False)
    name = Column(String, nullable=False)
    version_label = Column(String, nullable=False)
    source_hash = Column(String, nullable=False)
    source_filename = Column(String, nullable=False, default="")
    source_uri = Column(Text, nullable=True)
    imported_by = Column(String, nullable=False, default="")
    imported_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    requirements_json = Column(Text, nullable=False, default="[]")
    metadata_json = Column(Text, nullable=False, default="{}")
    status = Column(String, nullable=False, default="draft")
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "framework_key",
            "version_label",
            "source_hash",
            name="uq_governance_framework_version",
        ),
    )


class GovernanceControlDefinition(Base):
    """A control defined by a specific framework version."""

    __tablename__ = "governance_control_definitions"

    id = Column(String, primary_key=True, default=_new_id)
    framework_version_id = Column(
        String,
        ForeignKey("governance_framework_versions.id"),
        nullable=False,
        index=True,
    )
    external_id = Column(String, nullable=False)
    title = Column(String, nullable=False)
    statement = Column(Text, nullable=False)
    parent_requirement_id = Column(String, nullable=False, default="")
    parent_requirement_title = Column(Text, nullable=False, default="")
    principle = Column(String, nullable=False, default="")
    obligation = Column(String, nullable=False, default="")
    application = Column(String, nullable=False, default="")
    frequency = Column(String, nullable=False, default="")
    capabilities_json = Column(Text, nullable=False, default="[]")
    evidence_kind = Column(String, nullable=False, default="")
    evidence_title = Column(Text, nullable=False, default="")
    evidence_guidance = Column(Text, nullable=False, default="")
    evidence_category = Column(String, nullable=False, default="")
    locations_json = Column(Text, nullable=False, default="[]")
    source_cell = Column(String, nullable=False, default="")
    metadata_json = Column(Text, nullable=False, default="{}")
    active = Column(Integer, nullable=False, default=1)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "framework_version_id",
            "external_id",
            name="uq_governance_control_definition",
        ),
    )


class GovernanceFrameworkAssignment(Base):
    """A framework version assigned to an AI system within an organization."""

    __tablename__ = "governance_framework_assignments"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(
        String,
        ForeignKey("governance_ai_systems.id"),
        nullable=False,
        index=True,
    )
    framework_version_id = Column(
        String,
        ForeignKey("governance_framework_versions.id"),
        nullable=False,
        index=True,
    )
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint("id", "system_id", "org_id", name="uq_governance_assignment_tenant"),
        UniqueConstraint(
            "org_id",
            "system_id",
            "framework_version_id",
            name="uq_governance_framework_assignment",
        ),
        ForeignKeyConstraint(
            ["system_id", "org_id"],
            ["governance_ai_systems.id", "governance_ai_systems.org_id"],
        ),
    )


class GovernanceControlAssessment(Base):
    """The organization-specific assessment state for a control."""

    __tablename__ = "governance_control_assessments"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(
        String,
        ForeignKey("governance_ai_systems.id"),
        nullable=False,
        index=True,
    )
    framework_assignment_id = Column(
        String,
        ForeignKey("governance_framework_assignments.id"),
        nullable=False,
        index=True,
    )
    control_definition_id = Column(
        String,
        ForeignKey("governance_control_definitions.id"),
        nullable=False,
        index=True,
    )
    applicability = Column(String, nullable=False, default="applicable")
    status = Column(String, nullable=False, default="not_started")
    owner = Column(String, nullable=True)
    # Why a not_applicable control is excluded: the Statement of Applicability (ISO/IEC 42001 6.1.3).
    justification = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint("id", "system_id", "org_id", name="uq_governance_assessment_tenant"),
        UniqueConstraint(
            "framework_assignment_id",
            "control_definition_id",
            name="uq_governance_control_assessment",
        ),
        ForeignKeyConstraint(
            ["framework_assignment_id", "system_id", "org_id"],
            [
                "governance_framework_assignments.id",
                "governance_framework_assignments.system_id",
                "governance_framework_assignments.org_id",
            ],
        ),
    )


class GovernanceEvidenceRun(Base):
    """A deduplicated evidence-collection run for an organization."""

    __tablename__ = "governance_evidence_runs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(
        String,
        ForeignKey("governance_ai_systems.id"),
        nullable=False,
        index=True,
    )
    source_type = Column(String, nullable=False)
    source_identifier = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    content_hash = Column(String, nullable=False)
    workspace_id = Column(String, nullable=False, index=True)
    passport_id = Column(String, nullable=False, index=True)
    schema_version = Column(String, nullable=False, index=True)
    capability_state = Column(String, nullable=False, index=True)
    assurance_source = Column(String, nullable=False, index=True)
    result = Column(String, nullable=False, default="unknown")
    provenance_json = Column(Text, nullable=False, default="{}")
    artifact_refs_json = Column(Text, nullable=False, default="[]")
    limitations_json = Column(Text, nullable=False, default="[]")
    captured_at = Column(String, nullable=True)
    expires_at = Column(String, nullable=True)
    evidence_id = Column(String, nullable=True, index=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint("id", "system_id", "org_id", name="uq_governance_evidence_run_tenant"),
        UniqueConstraint(
            "id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evidence_run_workspace_tenant",
        ),
        UniqueConstraint(
            "org_id",
            "system_id",
            "source_type",
            "source_identifier",
            "run_id",
            name="uq_governance_evidence_run",
        ),
        ForeignKeyConstraint(
            ["system_id", "org_id"],
            ["governance_ai_systems.id", "governance_ai_systems.org_id"],
        ),
        ForeignKeyConstraint(
            ["workspace_id", "org_id"],
            ["governance_workspaces.id", "governance_workspaces.org_id"],
        ),
        CheckConstraint(
            _lower_hex64("content_hash"), name="ck_governance_evidence_run_content_hash"
        ),
        Index(
            "idx_governance_evidence_runs_org_system_schema_created",
            "org_id",
            "system_id",
            "schema_version",
            "created_at",
        ),
    )


class GovernanceEvidenceArtifact(Base):
    """Ordered immutable metadata pointer for one evidence run artifact."""

    __tablename__ = "governance_evidence_artifacts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    evidence_run_id = Column(String, nullable=False, index=True)
    artifact_id = Column(String, nullable=False)
    ordinal = Column(Integer, nullable=False)
    role = Column(String, nullable=False)
    uri = Column(Text, nullable=False)
    sha256 = Column(String, nullable=False)
    media_type = Column(String, nullable=False)
    size_bytes = Column(BigInteger, nullable=True)
    contains_sensitive_data = Column(Boolean, nullable=False, default=False)
    retention_policy = Column(String, nullable=True)
    redaction_note = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "evidence_run_id", "artifact_id", name="uq_governance_evidence_artifact_id"
        ),
        UniqueConstraint(
            "evidence_run_id", "ordinal", name="uq_governance_evidence_artifact_ordinal"
        ),
        CheckConstraint(
            "ordinal >= 0 AND ordinal <= 49", name="ck_governance_evidence_artifact_ordinal"
        ),
        CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0", name="ck_governance_evidence_artifact_size"
        ),
        CheckConstraint(_lower_hex64("sha256"), name="ck_governance_evidence_artifact_sha256"),
        ForeignKeyConstraint(
            ["evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_runs.id",
                "governance_evidence_runs.system_id",
                "governance_evidence_runs.org_id",
            ],
        ),
    )


class GovernanceEvidencePassportRevision(Base):
    """Append-only complete canonical Evidence Passport snapshot."""

    __tablename__ = "governance_evidence_passport_revisions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    evidence_run_id = Column(String, nullable=False, index=True)
    passport_id = Column(String, nullable=False, index=True)
    passport_revision = Column(Integer, nullable=False)
    previous_revision_hash = Column(String, nullable=True)
    canonical_content_hash = Column(String, nullable=False)
    snapshot_json = Column(Text, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "id",
            "evidence_run_id",
            "system_id",
            "org_id",
            name="uq_governance_passport_revision_tenant",
        ),
        UniqueConstraint(
            "org_id",
            "passport_id",
            "passport_revision",
            name="uq_governance_passport_revision",
        ),
        UniqueConstraint(
            "evidence_run_id",
            "passport_revision",
            name="uq_governance_passport_run_revision",
        ),
        UniqueConstraint(
            "evidence_run_id",
            "canonical_content_hash",
            name="uq_governance_passport_run_hash",
        ),
        CheckConstraint("passport_revision >= 1", name="ck_governance_passport_revision_positive"),
        CheckConstraint(
            "(passport_revision = 1 AND previous_revision_hash IS NULL) OR "
            f"(passport_revision > 1 AND previous_revision_hash IS NOT NULL AND "
            f"{_lower_hex64('previous_revision_hash')})",
            name="ck_governance_passport_revision_link",
        ),
        CheckConstraint(
            _lower_hex64("canonical_content_hash"),
            name="ck_governance_passport_canonical_hash",
        ),
        ForeignKeyConstraint(
            ["evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_runs.id",
                "governance_evidence_runs.system_id",
                "governance_evidence_runs.org_id",
            ],
        ),
    )


class GovernanceEvaluationTargetVersion(Base):
    """Immutable tenant-scoped evaluated-target identity."""

    __tablename__ = "governance_evaluation_target_versions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    target_key = Column(String, nullable=False)
    target_kind = Column(String, nullable=False)
    version = Column(String, nullable=False)
    system_version = Column(String, nullable=False)
    subject_kind = Column(String, nullable=False)
    subject_id = Column(String, nullable=False)
    subject_version = Column(String, nullable=False)
    subject_digest = Column(String, nullable=False)
    deployment_id = Column(String, nullable=True)
    connector_binding_id = Column(String, nullable=True)
    manifest_json = Column(Text, nullable=False)
    manifest_digest = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")
    supersedes_id = Column(String, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_target_tenant",
        ),
        UniqueConstraint(
            "id",
            "target_kind",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_target_kind_tenant",
        ),
        UniqueConstraint(
            "org_id",
            "system_id",
            "target_key",
            "version",
            name="uq_governance_evaluation_target_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "org_id"],
            ["governance_workspaces.id", "governance_workspaces.org_id"],
        ),
        ForeignKeyConstraint(
            ["system_id", "workspace_id", "org_id"],
            [
                "governance_ai_systems.id",
                "governance_ai_systems.workspace_id",
                "governance_ai_systems.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["supersedes_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_target_versions.id",
                "governance_evaluation_target_versions.workspace_id",
                "governance_evaluation_target_versions.system_id",
                "governance_evaluation_target_versions.org_id",
            ],
        ),
        CheckConstraint(
            "target_kind IN ('predictive_model', 'llm_application', 'agent', "
            "'code_generator', 'image_generator', 'audio_model', 'video_model', "
            "'multimodal_system', 'vision_model')",
            name="ck_governance_evaluation_target_kind",
        ),
        CheckConstraint(
            "status IN ('active', 'superseded', 'retired')",
            name="ck_governance_evaluation_target_status",
        ),
        CheckConstraint(
            "length(trim(target_key)) > 0 AND length(trim(version)) > 0 "
            "AND length(trim(system_version)) > 0 AND length(trim(subject_kind)) > 0 "
            "AND length(trim(subject_id)) > 0 AND length(trim(subject_version)) > 0",
            name="ck_governance_evaluation_target_identity",
        ),
        CheckConstraint(
            _lower_hex64("subject_digest"),
            name="ck_governance_evaluation_target_subject_digest",
        ),
        CheckConstraint(
            _lower_hex64("manifest_digest"),
            name="ck_governance_evaluation_target_manifest_digest",
        ),
        Index(
            "idx_governance_evaluation_targets_scope_created_keyset",
            "org_id",
            "workspace_id",
            "system_id",
            created_at.desc(),
            id.desc(),
        ),
    )


class GovernanceEvaluationSuiteVersion(Base):
    """Immutable platform or organization-owned suite identity."""

    __tablename__ = "governance_evaluation_suite_versions"

    id = Column(String, primary_key=True, default=_new_id)
    owner_org_id = Column(String, nullable=True, index=True)
    owner_scope = Column(String, nullable=False)
    namespace = Column(String, nullable=False)
    name = Column(String, nullable=False)
    version = Column(String, nullable=False)
    suite_ref = Column(String, nullable=False)
    manifest_json = Column(Text, nullable=False)
    manifest_digest = Column(String, nullable=False)
    target_kinds_json = Column(Text, nullable=False)
    subject_kinds_json = Column(Text, nullable=False)
    lifecycle_phases_json = Column(Text, nullable=False)
    execution_depths_json = Column(Text, nullable=False)
    delivery_modes_json = Column(Text, nullable=False)
    worker_type = Column(String, nullable=False)
    runner_image_digest = Column(String, nullable=True)
    adapter_name = Column(String, nullable=False)
    adapter_version = Column(String, nullable=False)
    configuration_schema_json = Column(Text, nullable=False)
    configuration_defaults_json = Column(Text, nullable=False)
    required_input_roles_json = Column(Text, nullable=False)
    default_budgets_json = Column(Text, nullable=False)
    result_contract_version = Column(String, nullable=False)
    status = Column(String, nullable=False, default="draft")
    created_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "owner_scope",
            "namespace",
            "name",
            "version",
            name="uq_governance_evaluation_suite_owner_identity",
        ),
        UniqueConstraint("id", "owner_scope", name="uq_governance_evaluation_suite_scope"),
        CheckConstraint(
            "(owner_org_id IS NULL AND owner_scope = 'platform') OR "
            "(owner_org_id IS NOT NULL AND owner_scope = owner_org_id)",
            name="ck_governance_evaluation_suite_owner_scope",
        ),
        CheckConstraint(
            "length(trim(namespace)) > 0 AND length(trim(name)) > 0 "
            "AND length(trim(version)) > 0 AND length(trim(suite_ref)) > 0",
            name="ck_governance_evaluation_suite_identity",
        ),
        CheckConstraint(
            "suite_ref = namespace || '/' || name || '@' || version",
            name="ck_governance_evaluation_suite_canonical_ref",
        ),
        CheckConstraint(
            _lower_hex64("manifest_digest"),
            name="ck_governance_evaluation_suite_manifest_digest",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'deprecated', 'revoked')",
            name="ck_governance_evaluation_suite_status",
        ),
        Index(
            "idx_governance_evaluation_suites_owner_identity_keyset",
            "owner_scope",
            "namespace",
            "name",
            "version",
            "id",
        ),
    )


class GovernanceEvidenceIssuer(Base):
    __tablename__ = "governance_evidence_issuers"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    issuer_key = Column(String, nullable=False)
    name = Column(String, nullable=False)
    issuer_type = Column(String, nullable=False)
    source_restrictions_json = Column(Text, nullable=False, default="[]")
    suite_restrictions_json = Column(Text, nullable=False, default="[]")
    target_restrictions_json = Column(Text, nullable=False, default="[]")
    status = Column(String, nullable=False, default="active")
    created_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    revoked_by = Column(String, nullable=True)
    revoked_at = Column(String, nullable=True)
    revocation_reason = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_governance_evidence_issuer_tenant"),
        UniqueConstraint("org_id", "issuer_key", name="uq_governance_evidence_issuer_key"),
        CheckConstraint(
            "status IN ('active', 'revoked')",
            name="ck_governance_evidence_issuer_status",
        ),
        CheckConstraint(
            "issuer_type IN ('fairmind_worker', 'external_provider')",
            name="ck_governance_evidence_issuer_type_013f",
        ),
        CheckConstraint(
            "(status = 'active' AND revoked_by IS NULL AND revoked_at IS NULL "
            "AND revocation_reason IS NULL) OR "
            "(status = 'revoked' AND revoked_by IS NOT NULL AND revoked_at IS NOT NULL "
            "AND revocation_reason IS NOT NULL "
            "AND length(trim(revoked_by)) BETWEEN 1 AND 200 "
            "AND length(trim(revocation_reason)) BETWEEN 1 AND 2000)",
            name="ck_governance_evidence_issuer_revocation_013f",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("revoked_at"),
            name="ck_governance_evidence_issuer_revoked_at_013f",
        ),
        Index(
            "idx_governance_evidence_issuers_org_status",
            "org_id",
            "status",
        ),
    )


class GovernanceEvidenceSigningKey(Base):
    __tablename__ = "governance_evidence_signing_keys"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    issuer_id = Column(String, nullable=False, index=True)
    key_id = Column(String, nullable=False)
    algorithm = Column(String, nullable=False)
    public_jwk_json = Column(Text, nullable=False)
    public_key_fingerprint = Column(String, nullable=False)
    valid_from = Column(String, nullable=False)
    valid_until = Column(String, nullable=False)
    revoked_at = Column(String, nullable=True)
    revocation_reason = Column(Text, nullable=True)
    revoked_by = Column(String, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "id",
            "issuer_id",
            "org_id",
            name="uq_governance_evidence_signing_key_tenant",
        ),
        UniqueConstraint(
            "org_id",
            "issuer_id",
            "key_id",
            name="uq_governance_evidence_signing_key_id",
        ),
        UniqueConstraint(
            "public_key_fingerprint",
            name="uq_governance_evidence_signing_key_fingerprint",
        ),
        ForeignKeyConstraint(
            ["issuer_id", "org_id"],
            ["governance_evidence_issuers.id", "governance_evidence_issuers.org_id"],
        ),
        CheckConstraint(
            "algorithm = 'Ed25519'",
            name="ck_governance_evidence_signing_key_algorithm",
        ),
        CheckConstraint(
            "valid_until > valid_from",
            name="ck_governance_evidence_signing_key_validity",
        ),
        CheckConstraint(
            "(revoked_at IS NULL AND revocation_reason IS NULL AND revoked_by IS NULL) OR "
            "(revoked_at IS NOT NULL AND revocation_reason IS NOT NULL "
            "AND revoked_by IS NOT NULL "
            "AND length(trim(revoked_by)) BETWEEN 1 AND 200 "
            "AND length(trim(revocation_reason)) BETWEEN 1 AND 2000)",
            name="ck_governance_evidence_signing_key_revocation",
        ),
        CheckConstraint(
            _lower_hex64("public_key_fingerprint"),
            name="ck_governance_evidence_signing_key_fingerprint_013f",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("valid_from", nullable=False)
            + " AND "
            + _canonical_utc_timestamp("valid_until", nullable=False)
            + " AND "
            + _canonical_utc_timestamp("revoked_at"),
            name="ck_governance_evidence_signing_key_timestamps_013f",
        ),
        Index(
            "idx_governance_evidence_signing_keys_org_issuer_key_revoked",
            "org_id",
            "issuer_id",
            "key_id",
            "revoked_at",
        ),
    )


class GovernanceEvaluatorRegistration(Base):
    """Structural projection; migration 013d owns lifecycle authority.

    A row authorizes an exact evaluator identity tuple only.  It is not a
    provider certification, execution-readiness record, or outcome claim.
    """

    __tablename__ = "governance_evaluator_registrations"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    evaluator_id = Column(String, nullable=False)
    source_type = Column(String, nullable=False)
    adapter_name = Column(String, nullable=False)
    adapter_version = Column(String, nullable=False)
    result_contract_version = Column(String, nullable=False)
    issuer_id = Column(String, nullable=False)
    signing_key_id = Column(String, nullable=False)
    authority_issuer_id = Column(String, nullable=False)
    authority_signing_key_id = Column(String, nullable=False)
    binding_hash = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending")
    submitted_by = Column(String, nullable=False)
    submitted_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    reviewed_by = Column(String, nullable=True)
    reviewed_at = Column(String, nullable=True)
    review_rationale = Column(Text, nullable=True)
    revoked_by = Column(String, nullable=True)
    revoked_at = Column(String, nullable=True)
    revocation_rationale = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_governance_evaluator_registration_tenant"),
        UniqueConstraint(
            "org_id",
            "binding_hash",
            name="uq_governance_evaluator_registration_binding_hash",
        ),
        UniqueConstraint(
            "org_id",
            "evaluator_id",
            "source_type",
            "adapter_name",
            "adapter_version",
            "result_contract_version",
            "issuer_id",
            "signing_key_id",
            name="uq_governance_evaluator_registration_exact_binding",
        ),
        ForeignKeyConstraint(
            ["authority_issuer_id", "org_id"],
            ["governance_evidence_issuers.id", "governance_evidence_issuers.org_id"],
            name="fk_governance_evaluator_registration_issuer",
        ),
        ForeignKeyConstraint(
            ["authority_signing_key_id", "authority_issuer_id", "org_id"],
            [
                "governance_evidence_signing_keys.id",
                "governance_evidence_signing_keys.issuer_id",
                "governance_evidence_signing_keys.org_id",
            ],
            name="fk_governance_evaluator_registration_signing_key",
        ),
        CheckConstraint(
            "source_type IN ('fairmind_worker', 'external_provider')",
            name="ck_governance_evaluator_registration_source",
        ),
        CheckConstraint(
            _lower_hex64("binding_hash"),
            name="ck_governance_evaluator_registration_hash",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("submitted_at", nullable=False),
            name="ck_governance_evaluator_registration_submitted_at",
        ),
        CheckConstraint(
            "(reviewed_at IS NULL OR "
            f"({_canonical_utc_timestamp('reviewed_at', nullable=False)}) AND "
            "reviewed_at >= submitted_at) AND "
            "(revoked_at IS NULL OR "
            f"({_canonical_utc_timestamp('revoked_at', nullable=False)}) AND "
            "reviewed_at IS NOT NULL AND revoked_at >= reviewed_at)",
            name="ck_governance_evaluator_registration_timestamps",
        ),
        CheckConstraint(
            "(status = 'pending' AND reviewed_by IS NULL AND reviewed_at IS NULL "
            "AND review_rationale IS NULL AND revoked_by IS NULL AND revoked_at IS NULL "
            "AND revocation_rationale IS NULL) OR "
            "(status IN ('approved', 'rejected') AND reviewed_by IS NOT NULL "
            "AND reviewed_by <> submitted_by AND reviewed_at IS NOT NULL "
            "AND review_rationale IS NOT NULL AND length(trim(review_rationale)) BETWEEN 1 AND 2000 "
            "AND revoked_by IS NULL AND revoked_at IS NULL AND revocation_rationale IS NULL) OR "
            "(status = 'revoked' AND reviewed_by IS NOT NULL "
            "AND reviewed_by <> submitted_by AND reviewed_at IS NOT NULL "
            "AND review_rationale IS NOT NULL AND length(trim(review_rationale)) BETWEEN 1 AND 2000 "
            "AND revoked_by IS NOT NULL AND revoked_at IS NOT NULL "
            "AND revocation_rationale IS NOT NULL "
            "AND length(trim(revocation_rationale)) BETWEEN 1 AND 2000)",
            name="ck_governance_evaluator_registration_lifecycle",
        ),
        Index(
            "idx_governance_evaluator_registrations_org_status",
            "org_id",
            "status",
            "id",
        ),
    )


class GovernanceEvidenceTrustPolicyVersion(Base):
    __tablename__ = "governance_evidence_trust_policy_versions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    version = Column(String, nullable=False)
    policy_json = Column(Text, nullable=False)
    policy_hash = Column(String, nullable=False)
    maximum_evidence_age_seconds = Column(Integer, nullable=False)
    unsigned_import_policy = Column(String, nullable=False)
    status = Column(String, nullable=False, default="draft")
    created_by = Column(String, nullable=False)
    policy_schema_version = Column(String, nullable=False, default="1.0.0")
    supersedes_id = Column(String, nullable=True)
    activated_by = Column(String, nullable=True)
    activated_at = Column(String, nullable=True)
    retired_by = Column(String, nullable=True)
    retired_at = Column(String, nullable=True)
    retirement_reason = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_governance_evidence_trust_policy_tenant"),
        UniqueConstraint("org_id", "version", name="uq_governance_evidence_trust_policy_version"),
        ForeignKeyConstraint(
            ["supersedes_id", "org_id"],
            [
                "governance_evidence_trust_policy_versions.id",
                "governance_evidence_trust_policy_versions.org_id",
            ],
            name="fk_governance_evidence_trust_policy_supersedes",
        ),
        CheckConstraint(
            _lower_hex64("policy_hash"),
            name="ck_governance_evidence_trust_policy_hash",
        ),
        CheckConstraint(
            "maximum_evidence_age_seconds > 0",
            name="ck_governance_evidence_trust_policy_age",
        ),
        CheckConstraint(
            "unsigned_import_policy IN ('reject', 'manual_review')",
            name="ck_governance_evidence_trust_policy_unsigned",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'retired')",
            name="ck_governance_evidence_trust_policy_status",
        ),
        CheckConstraint(
            "policy_schema_version = '1.0.0'",
            name="ck_governance_evidence_trust_policy_schema_013f",
        ),
        CheckConstraint(
            "length(version) BETWEEN 5 AND 32",
            name="ck_governance_evidence_trust_policy_version_bound_013f",
        ),
        CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="ck_governance_evidence_trust_policy_supersedes_013f",
        ),
        CheckConstraint(
            "(status = 'draft' AND activated_by IS NULL AND activated_at IS NULL "
            "AND retired_by IS NULL AND retired_at IS NULL AND retirement_reason IS NULL) OR "
            "(status = 'active' AND activated_by IS NOT NULL AND activated_at IS NOT NULL "
            "AND length(trim(activated_by)) BETWEEN 1 AND 200 "
            "AND retired_by IS NULL AND retired_at IS NULL AND retirement_reason IS NULL) OR "
            "(status = 'retired' AND retired_by IS NOT NULL AND retired_at IS NOT NULL "
            "AND retirement_reason IS NOT NULL "
            "AND length(trim(retired_by)) BETWEEN 1 AND 200 "
            "AND length(trim(retirement_reason)) BETWEEN 1 AND 2000 "
            "AND ((activated_by IS NULL AND activated_at IS NULL) OR "
            "(activated_by IS NOT NULL AND activated_at IS NOT NULL "
            "AND length(trim(activated_by)) BETWEEN 1 AND 200)))",
            name="ck_governance_evidence_trust_policy_lifecycle_013f",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("activated_at")
            + " AND "
            + _canonical_utc_timestamp("retired_at"),
            name="ck_governance_evidence_trust_policy_timestamps_013f",
        ),
        Index(
            "uq_governance_evidence_trust_policy_active_org",
            "org_id",
            unique=True,
            postgresql_where=(status == "active"),
        ),
        Index(
            "idx_governance_evidence_trust_policies_org_status_version",
            "org_id",
            "status",
            "version",
        ),
    )


class GovernanceEvaluationPlanSuite(Base):
    __tablename__ = "governance_evaluation_plan_suites"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    plan_id = Column(String, nullable=False, index=True)
    suite_version_id = Column(String, nullable=False, index=True)
    suite_owner_scope = Column(String, nullable=False)
    ordinal = Column(Integer, nullable=False)
    configuration_json = Column(Text, nullable=False)
    configuration_hash = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "id",
            "plan_id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_plan_suite_tenant",
        ),
        UniqueConstraint(
            "plan_id",
            "ordinal",
            name="uq_governance_evaluation_plan_suite_ordinal",
        ),
        UniqueConstraint(
            "plan_id",
            "suite_version_id",
            name="uq_governance_evaluation_plan_suite_version",
        ),
        ForeignKeyConstraint(
            ["plan_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_plans.id",
                "governance_evaluation_plans.workspace_id",
                "governance_evaluation_plans.system_id",
                "governance_evaluation_plans.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["suite_version_id", "suite_owner_scope"],
            [
                "governance_evaluation_suite_versions.id",
                "governance_evaluation_suite_versions.owner_scope",
            ],
        ),
        CheckConstraint(
            "suite_owner_scope IN ('platform', org_id)",
            name="ck_governance_evaluation_plan_suite_owner",
        ),
        CheckConstraint("ordinal >= 0", name="ck_governance_evaluation_plan_suite_ordinal"),
        CheckConstraint(
            _lower_hex64("configuration_hash"),
            name="ck_governance_evaluation_plan_suite_configuration_hash",
        ),
    )


class GovernanceEvaluationRunSuiteExecution(Base):
    __tablename__ = "governance_evaluation_run_suite_executions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    run_id = Column(String, nullable=False, index=True)
    suite_version_id = Column(String, nullable=False, index=True)
    suite_owner_scope = Column(String, nullable=False)
    ordinal = Column(Integer, nullable=False)
    technical_status = Column(String, nullable=False, default="awaiting_evidence")
    evidence_result_status = Column(String, nullable=False, default="pending")
    admission_status = Column(String, nullable=False, default="pending")
    review_status = Column(String, nullable=False, default="pending")
    freshness_status = Column(String, nullable=False, default="current")
    evidence_run_id = Column(String, nullable=True)
    passport_revision_id = Column(String, nullable=True)
    linked_by = Column(String, nullable=True)
    linked_at = Column(String, nullable=True)
    result_summary_json = Column(Text, nullable=True)
    limitations_json = Column(Text, nullable=True)
    started_at = Column(String, nullable=True)
    completed_at = Column(String, nullable=True)
    failure_code = Column(String, nullable=True)
    failure_message = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    available_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    max_attempts = Column(Integer, nullable=False, default=1)
    attempt_count = Column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "run_id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_suite_execution_tenant",
        ),
        UniqueConstraint(
            "id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_suite_execution_scope",
        ),
        UniqueConstraint(
            "run_id",
            "ordinal",
            name="uq_governance_evaluation_suite_execution_ordinal",
        ),
        UniqueConstraint(
            "run_id",
            "suite_version_id",
            name="uq_governance_evaluation_suite_execution_suite",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["suite_version_id", "suite_owner_scope"],
            [
                "governance_evaluation_suite_versions.id",
                "governance_evaluation_suite_versions.owner_scope",
            ],
        ),
        ForeignKeyConstraint(
            ["evidence_run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evidence_runs.id",
                "governance_evidence_runs.workspace_id",
                "governance_evidence_runs.system_id",
                "governance_evidence_runs.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["passport_revision_id", "evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
        ),
        CheckConstraint(
            "suite_owner_scope IN ('platform', org_id)",
            name="ck_governance_evaluation_suite_execution_owner",
        ),
        CheckConstraint("ordinal >= 0", name="ck_governance_evaluation_suite_execution_ordinal"),
        CheckConstraint(
            "technical_status IN ('awaiting_evidence', 'queued', 'leased', 'running', "
            "'succeeded', 'failed', 'timed_out', 'cancelled')",
            name="ck_governance_evaluation_suite_execution_technical",
        ),
        CheckConstraint(
            "(technical_status IN ('awaiting_evidence', 'queued', 'leased') "
            "AND started_at IS NULL AND completed_at IS NULL) OR "
            "(technical_status = 'running' AND started_at IS NOT NULL "
            "AND completed_at IS NULL) OR "
            "(technical_status = 'succeeded' AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL) OR "
            "(technical_status IN ('failed', 'timed_out', 'cancelled') "
            "AND completed_at IS NOT NULL)",
            name="ck_governance_evaluation_suite_execution_timestamps",
        ),
        CheckConstraint(
            "evidence_result_status IN ('pending', 'passed', 'passed_with_limitations', "
            "'failed', 'informational', 'error', 'unavailable', 'insufficient_data', "
            "'unknown')",
            name="ck_governance_evaluation_suite_execution_result",
        ),
        CheckConstraint(
            "admission_status IN ('pending', 'verified', 'unverified', 'expired', "
            "'superseded', 'rejected', 'trust_error')",
            name="ck_governance_evaluation_suite_execution_admission",
        ),
        CheckConstraint(
            "review_status IN ('pending', 'accepted', 'rejected')",
            name="ck_governance_evaluation_suite_execution_review",
        ),
        CheckConstraint(
            "freshness_status IN ('current', 'expiring', 'stale', 'superseded')",
            name="ck_governance_evaluation_suite_execution_freshness",
        ),
        CheckConstraint(
            "(evidence_run_id IS NULL AND passport_revision_id IS NULL "
            "AND linked_by IS NULL AND linked_at IS NULL) OR "
            "(evidence_run_id IS NOT NULL AND passport_revision_id IS NOT NULL "
            "AND linked_by IS NOT NULL AND linked_at IS NOT NULL)",
            name="ck_governance_evaluation_suite_execution_evidence_link",
        ),
        CheckConstraint(
            "((technical_status IN ('awaiting_evidence', 'queued', 'leased', 'running') "
            "AND evidence_result_status = 'pending') "
            "OR (technical_status = 'succeeded' AND evidence_result_status IN "
            "('passed', 'passed_with_limitations', 'failed', 'informational', "
            "'insufficient_data', 'unknown')) "
            "OR (technical_status IN ('failed', 'timed_out') "
            "AND evidence_result_status IN "
            "('error', 'unavailable', 'insufficient_data', 'unknown')) "
            "OR (technical_status = 'cancelled' AND evidence_result_status IN "
            "('pending', 'unavailable', 'unknown'))) "
            "AND ((admission_status = 'pending' "
            "AND review_status = 'pending' "
            "AND freshness_status = 'current' "
            "AND evidence_run_id IS NULL AND passport_revision_id IS NULL "
            "AND linked_by IS NULL AND linked_at IS NULL "
            "AND result_summary_json IS NULL AND limitations_json IS NULL) "
            "OR (admission_status IN "
            "('verified', 'unverified', 'expired', 'superseded') "
            "AND evidence_run_id IS NOT NULL AND passport_revision_id IS NOT NULL "
            "AND linked_by IS NOT NULL AND linked_at IS NOT NULL "
            "AND result_summary_json IS NOT NULL AND limitations_json IS NOT NULL))",
            name="ck_governance_evaluation_suite_execution_projection_coherence",
        ),
        CheckConstraint(
            f"({_canonical_utc_timestamp('created_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('updated_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('started_at')}) AND "
            f"({_canonical_utc_timestamp('completed_at')})",
            name="ck_governance_evaluation_suite_execution_timestamp_canonical",
        ),
        CheckConstraint(
            "created_at <= updated_at "
            "AND (started_at IS NULL OR "
            "(created_at <= started_at AND started_at <= updated_at)) "
            "AND (completed_at IS NULL OR "
            "(created_at <= completed_at AND completed_at <= updated_at "
            "AND (started_at IS NULL OR started_at <= completed_at)))",
            name="ck_governance_evaluation_suite_execution_timestamp_order",
        ),
        CheckConstraint(
            "max_attempts BETWEEN 1 AND 3",
            name="ck_governance_evaluation_suite_execution_max_attempts_013m",
        ),
        CheckConstraint(
            "attempt_count BETWEEN 0 AND max_attempts",
            name="ck_governance_evaluation_suite_execution_attempt_count_013m",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("available_at", nullable=False),
            name="ck_governance_evaluation_suite_execution_available_at_013m",
        ),
        Index(
            "idx_governance_evaluation_suite_execution_queue_013m",
            "org_id",
            "technical_status",
            "available_at",
            "created_at",
            "id",
            postgresql_where=(technical_status == "queued"),
            sqlite_where=(technical_status == "queued"),
        ),
    )


class GovernanceEvaluationWorkerIdentity(Base):
    """Tenant-bound service identity; credentials are never persisted here."""

    __tablename__ = "governance_evaluation_worker_identities"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    principal_subject = Column(String, nullable=False)
    worker_type = Column(String, nullable=False)
    capabilities_json = Column(Text, nullable=False)
    capabilities_hash = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")
    created_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    revoked_by = Column(String, nullable=True)
    revoked_at = Column(String, nullable=True)
    revocation_reason = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "id", "org_id", name="uq_governance_evaluation_worker_identity_tenant"
        ),
        UniqueConstraint(
            "org_id",
            "principal_subject",
            name="uq_governance_evaluation_worker_principal",
        ),
        CheckConstraint(
            "principal_subject = trim(principal_subject) "
            "AND length(principal_subject) BETWEEN 1 AND 200",
            name="ck_governance_evaluation_worker_identity_subject",
        ),
        CheckConstraint(
            "worker_type = trim(worker_type) "
            "AND length(worker_type) BETWEEN 1 AND 100",
            name="ck_governance_evaluation_worker_identity_type",
        ),
        CheckConstraint(
            "substr(trim(capabilities_json), 1, 1) = '{' "
            "AND substr(trim(capabilities_json), -1, 1) = '}' "
            "AND length(capabilities_json) BETWEEN 2 AND 65536",
            name="ck_governance_evaluation_worker_capabilities",
        ),
        CheckConstraint(
            _lower_hex64("capabilities_hash"),
            name="ck_governance_evaluation_worker_capabilities_hash",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("created_at", nullable=False),
            name="ck_governance_evaluation_worker_created_at",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("revoked_at"),
            name="ck_governance_evaluation_worker_revoked_at",
        ),
        CheckConstraint(
            "(status IN ('active', 'disabled') AND revoked_by IS NULL "
            "AND revoked_at IS NULL AND revocation_reason IS NULL) OR "
            "(status = 'revoked' AND revoked_by IS NOT NULL "
            "AND revoked_at IS NOT NULL AND revocation_reason IS NOT NULL "
            "AND revocation_reason = trim(revocation_reason) "
            "AND length(revocation_reason) BETWEEN 1 AND 2000)",
            name="ck_governance_evaluation_worker_identity_status",
        ),
    )


class GovernanceEvaluationSuiteAttempt(Base):
    """One leased execution attempt with only the lease-token digest stored."""

    __tablename__ = "governance_evaluation_suite_attempts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    suite_execution_id = Column(String, nullable=False, index=True)
    attempt_number = Column(Integer, nullable=False)
    worker_identity_id = Column(String, nullable=False)
    technical_status = Column(String, nullable=False, default="leased")
    lease_token_hash = Column(String, nullable=False)
    leased_at = Column(String, nullable=False)
    last_heartbeat_at = Column(String, nullable=False)
    lease_expires_at = Column(String, nullable=False)
    started_at = Column(String, nullable=True)
    completed_at = Column(String, nullable=True)
    evidence_run_id = Column(String, nullable=True)
    passport_revision_id = Column(String, nullable=True)
    failure_code = Column(String, nullable=True)
    failure_message = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    # 013o: the suite evidence link a succeeded attempt produced.
    suite_evidence_link_id = Column(String, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "suite_execution_id",
            "org_id",
            name="uq_governance_evaluation_suite_attempt_tenant",
        ),
        CheckConstraint(
            "(technical_status = 'succeeded') = (suite_evidence_link_id IS NOT NULL)",
            name="ck_governance_evaluation_suite_attempt_link_013o",
        ),
        UniqueConstraint(
            "suite_execution_id",
            "attempt_number",
            name="uq_governance_evaluation_suite_attempt_number",
        ),
        ForeignKeyConstraint(
            ["suite_execution_id", "run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_run_suite_executions.id",
                "governance_evaluation_run_suite_executions.run_id",
                "governance_evaluation_run_suite_executions.workspace_id",
                "governance_evaluation_run_suite_executions.system_id",
                "governance_evaluation_run_suite_executions.org_id",
            ],
            name="fk_governance_evaluation_suite_attempt_execution",
        ),
        ForeignKeyConstraint(
            ["worker_identity_id", "org_id"],
            [
                "governance_evaluation_worker_identities.id",
                "governance_evaluation_worker_identities.org_id",
            ],
            name="fk_governance_evaluation_suite_attempt_worker",
        ),
        ForeignKeyConstraint(
            ["passport_revision_id", "evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
            name="fk_governance_evaluation_suite_attempt_passport",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "attempt_number BETWEEN 1 AND 3",
            name="ck_governance_evaluation_suite_attempt_number",
        ),
        CheckConstraint(
            "technical_status IN ('leased', 'running', 'succeeded', 'failed', "
            "'timed_out', 'cancelled')",
            name="ck_governance_evaluation_suite_attempt_status",
        ),
        CheckConstraint(
            _lower_hex64("lease_token_hash"),
            name="ck_governance_evaluation_suite_attempt_lease_token",
        ),
        CheckConstraint(
            "(evidence_run_id IS NULL AND passport_revision_id IS NULL) OR "
            "(evidence_run_id IS NOT NULL AND passport_revision_id IS NOT NULL)",
            name="ck_governance_evaluation_suite_attempt_evidence",
        ),
        CheckConstraint(
            "leased_at <= last_heartbeat_at AND last_heartbeat_at < lease_expires_at",
            name="ck_governance_evaluation_suite_attempt_lease",
        ),
        CheckConstraint(
            "(technical_status = 'leased' AND started_at IS NULL "
            "AND completed_at IS NULL) OR "
            "(technical_status = 'running' AND started_at IS NOT NULL "
            "AND completed_at IS NULL) OR "
            "(technical_status = 'succeeded' AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL AND evidence_run_id IS NOT NULL "
            "AND passport_revision_id IS NOT NULL AND failure_code IS NULL "
            "AND failure_message IS NULL) OR "
            "(technical_status IN ('failed', 'timed_out', 'cancelled') "
            "AND completed_at IS NOT NULL)",
            name="ck_governance_evaluation_suite_attempt_state",
        ),
        CheckConstraint(
            "(failure_code IS NULL AND failure_message IS NULL) OR "
            "(failure_code IS NOT NULL AND failure_message IS NOT NULL "
            "AND failure_code = trim(failure_code) "
            "AND length(failure_code) BETWEEN 1 AND 200 "
            "AND failure_message = trim(failure_message) "
            "AND length(failure_message) BETWEEN 1 AND 4000)",
            name="ck_governance_evaluation_suite_attempt_failure",
        ),
        CheckConstraint(
            f"({_canonical_utc_timestamp('leased_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('last_heartbeat_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('lease_expires_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('started_at')}) AND "
            f"({_canonical_utc_timestamp('completed_at')}) AND "
            f"({_canonical_utc_timestamp('created_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('updated_at', nullable=False)})",
            name="ck_governance_evaluation_suite_attempt_timestamps",
        ),
        Index(
            "uq_governance_evaluation_suite_active_attempt_013m",
            "suite_execution_id",
            unique=True,
            postgresql_where=technical_status.in_(("leased", "running")),
            sqlite_where=technical_status.in_(("leased", "running")),
        ),
        Index(
            "idx_governance_evaluation_suite_attempt_lease_expiry_013m",
            "technical_status",
            "lease_expires_at",
            "suite_execution_id",
            postgresql_where=technical_status.in_(("leased", "running")),
            sqlite_where=technical_status.in_(("leased", "running")),
        ),
    )


class GovernanceEvaluationArtifact(Base):
    """Immutable content-addressed metadata for one quarantined worker artifact."""

    __tablename__ = "governance_evaluation_artifacts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    sha256 = Column(String, nullable=False)
    media_type = Column(String, nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    storage_key = Column(Text, nullable=False)
    state = Column(String, nullable=False, default="quarantined")
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    available_at = Column(String, nullable=True)
    rejected_at = Column(String, nullable=True)
    rejection_reason = Column(Text, nullable=True)
    # 013n: the scan policy that admitted these bytes; fixed per row.
    scan_policy = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "id", "org_id", name="uq_governance_evaluation_artifact_tenant"
        ),
        UniqueConstraint(
            "org_id", "sha256", name="uq_governance_evaluation_artifact_digest"
        ),
        UniqueConstraint(
            "org_id",
            "storage_key",
            name="uq_governance_evaluation_artifact_storage",
        ),
        CheckConstraint(
            _lower_hex64("sha256"),
            name="ck_governance_evaluation_artifact_sha256",
        ),
        CheckConstraint(
            "media_type = trim(media_type) AND length(media_type) BETWEEN 1 AND 200",
            name="ck_governance_evaluation_artifact_media_type",
        ),
        CheckConstraint(
            "size_bytes BETWEEN 0 AND 1073741824",
            name="ck_governance_evaluation_artifact_size",
        ),
        CheckConstraint(
            "storage_key = trim(storage_key) "
            "AND length(storage_key) BETWEEN 1 AND 512",
            name="ck_governance_evaluation_artifact_storage_key",
        ),
        CheckConstraint(
            "(state = 'quarantined' AND available_at IS NULL "
            "AND rejected_at IS NULL AND rejection_reason IS NULL) OR "
            "(state = 'available' AND available_at IS NOT NULL "
            "AND rejected_at IS NULL AND rejection_reason IS NULL) OR "
            "(state = 'rejected' AND available_at IS NULL "
            "AND rejected_at IS NOT NULL AND rejection_reason IS NOT NULL "
            "AND rejection_reason = trim(rejection_reason) "
            "AND length(rejection_reason) BETWEEN 1 AND 2000)",
            name="ck_governance_evaluation_artifact_state",
        ),
        CheckConstraint(
            f"({_canonical_utc_timestamp('created_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('available_at')}) AND "
            f"({_canonical_utc_timestamp('rejected_at')})",
            name="ck_governance_evaluation_artifact_timestamps",
        ),
        CheckConstraint(
            "scan_policy = 'fairmind-input-scan-v1' "
            "AND media_type IN ('text/csv', 'application/json')",
            name="ck_governance_evaluation_artifact_scan_policy_013n",
        ),
        CheckConstraint(
            "rejection_reason IS NULL OR rejection_reason IN ("
            "'credential_detected', 'private_key_detected', "
            "'chain_of_thought_detected', 'undecodable_content', "
            "'stored_object_missing', 'stored_digest_mismatch', "
            "'stored_size_mismatch')",
            name="ck_governance_evaluation_artifact_rejection_reason_013n",
        ),
        CheckConstraint(
            "storage_key = 'sha256/' || sha256",
            name="ck_governance_evaluation_artifact_content_address_013n",
        ),
    )


class GovernanceEvaluationAttemptArtifact(Base):
    """Ordered binding from a signed Passport descriptor to stored content."""

    __tablename__ = "governance_evaluation_attempt_artifacts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    suite_execution_id = Column(String, nullable=False)
    attempt_id = Column(String, nullable=False, index=True)
    artifact_id = Column(String, nullable=False)
    passport_artifact_id = Column(String, nullable=False)
    ordinal = Column(Integer, nullable=False)
    role = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "id", "org_id", name="uq_governance_evaluation_attempt_artifact_tenant"
        ),
        UniqueConstraint(
            "attempt_id",
            "passport_artifact_id",
            name="uq_governance_evaluation_attempt_artifact_id",
        ),
        UniqueConstraint(
            "attempt_id",
            "ordinal",
            name="uq_governance_evaluation_attempt_artifact_ordinal",
        ),
        ForeignKeyConstraint(
            ["attempt_id", "suite_execution_id", "org_id"],
            [
                "governance_evaluation_suite_attempts.id",
                "governance_evaluation_suite_attempts.suite_execution_id",
                "governance_evaluation_suite_attempts.org_id",
            ],
            name="fk_governance_evaluation_attempt_artifact_attempt",
        ),
        ForeignKeyConstraint(
            ["artifact_id", "org_id"],
            [
                "governance_evaluation_artifacts.id",
                "governance_evaluation_artifacts.org_id",
            ],
            name="fk_governance_evaluation_attempt_artifact_blob",
        ),
        CheckConstraint(
            "passport_artifact_id = trim(passport_artifact_id) "
            "AND length(passport_artifact_id) BETWEEN 1 AND 200",
            name="ck_governance_evaluation_attempt_artifact_passport_id",
        ),
        CheckConstraint(
            "ordinal BETWEEN 0 AND 49",
            name="ck_governance_evaluation_attempt_artifact_ordinal",
        ),
        CheckConstraint(
            "role = trim(role) AND length(role) BETWEEN 1 AND 100",
            name="ck_governance_evaluation_attempt_artifact_role",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("created_at", nullable=False),
            name="ck_governance_evaluation_attempt_artifact_created_at",
        ),
    )


class GovernanceEvaluationCancellation(Base):
    """Immutable run- or suite-level cancellation request."""

    __tablename__ = "governance_evaluation_cancellations"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    suite_execution_id = Column(String, nullable=True)
    scope_kind = Column(String, nullable=False)
    requested_by = Column(String, nullable=False)
    requested_at = Column(String, nullable=False)
    reason = Column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "id", "org_id", name="uq_governance_evaluation_cancellation_tenant"
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
            name="fk_governance_evaluation_cancellation_run",
        ),
        ForeignKeyConstraint(
            ["suite_execution_id", "run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_run_suite_executions.id",
                "governance_evaluation_run_suite_executions.run_id",
                "governance_evaluation_run_suite_executions.workspace_id",
                "governance_evaluation_run_suite_executions.system_id",
                "governance_evaluation_run_suite_executions.org_id",
            ],
            name="fk_governance_evaluation_cancellation_execution",
        ),
        CheckConstraint(
            "(scope_kind = 'run' AND suite_execution_id IS NULL) OR "
            "(scope_kind = 'suite' AND suite_execution_id IS NOT NULL)",
            name="ck_governance_evaluation_cancellation_scope",
        ),
        CheckConstraint(
            "requested_by = trim(requested_by) "
            "AND length(requested_by) BETWEEN 1 AND 200",
            name="ck_governance_evaluation_cancellation_requester",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("requested_at", nullable=False),
            name="ck_governance_evaluation_cancellation_requested_at",
        ),
        CheckConstraint(
            "reason = trim(reason) AND length(reason) BETWEEN 1 AND 2000",
            name="ck_governance_evaluation_cancellation_reason",
        ),
        Index(
            "uq_governance_evaluation_run_cancellation_013m",
            "run_id",
            unique=True,
            postgresql_where=suite_execution_id.is_(None),
            sqlite_where=suite_execution_id.is_(None),
        ),
        Index(
            "uq_governance_evaluation_suite_cancellation_013m",
            "suite_execution_id",
            unique=True,
            postgresql_where=suite_execution_id.is_not(None),
            sqlite_where=suite_execution_id.is_not(None),
        ),
        Index(
            "idx_governance_evaluation_cancellation_scope_013m",
            "org_id",
            "system_id",
            "run_id",
        ),
    )


class GovernanceEvidenceAdmission(Base):
    __tablename__ = "governance_evidence_admissions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    evidence_run_id = Column(String, nullable=False, index=True)
    passport_revision_id = Column(String, nullable=False, index=True)
    trust_policy_version_id = Column(String, nullable=False, index=True)
    suite_execution_id = Column(String, nullable=False, index=True)
    envelope_hash = Column(String, nullable=False)
    admission_status = Column(String, nullable=False)
    freshness_status = Column(String, nullable=False)
    issuer_id = Column(String, nullable=True)
    signing_key_id = Column(String, nullable=True)
    signer_key_id = Column(String, nullable=True)
    signer_algorithm = Column(String, nullable=True)
    reasons_json = Column(Text, nullable=False, default="[]")
    checked_by = Column(String, nullable=False)
    checked_at = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    contract_version = Column(String, nullable=False, default="1.0.0")
    run_id = Column(String, nullable=False)
    envelope_id = Column(String, nullable=True)
    envelope_nonce = Column(String, nullable=True)
    submitted_by = Column(String, nullable=True)
    captured_at = Column(String, nullable=True)
    signed_at = Column(String, nullable=True)
    effective_expires_at = Column(String, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "evidence_run_id",
            "passport_revision_id",
            "system_id",
            "org_id",
            name="uq_governance_evidence_admission_tenant",
        ),
        UniqueConstraint(
            "passport_revision_id",
            "trust_policy_version_id",
            name="uq_governance_evidence_admission_policy",
        ),
        UniqueConstraint(
            "id",
            "contract_version",
            "run_id",
            "suite_execution_id",
            "evidence_run_id",
            "passport_revision_id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evidence_admission_v2_scope",
        ),
        UniqueConstraint(
            "id",
            "contract_version",
            "run_id",
            "suite_execution_id",
            "envelope_id",
            "envelope_hash",
            "envelope_nonce",
            "evidence_run_id",
            "passport_revision_id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evidence_admission_v2_nonce_binding",
        ),
        ForeignKeyConstraint(
            ["passport_revision_id", "evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["trust_policy_version_id", "org_id"],
            [
                "governance_evidence_trust_policy_versions.id",
                "governance_evidence_trust_policy_versions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "suite_execution_id",
                "run_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_run_suite_executions.id",
                "governance_evaluation_run_suite_executions.run_id",
                "governance_evaluation_run_suite_executions.workspace_id",
                "governance_evaluation_run_suite_executions.system_id",
                "governance_evaluation_run_suite_executions.org_id",
            ],
            name="fk_governance_evidence_admission_suite_execution_run_scope",
        ),
        ForeignKeyConstraint(
            [
                "run_id",
                "contract_version",
                "envelope_id",
                "envelope_hash",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.contract_version",
                "governance_evaluation_runs.envelope_id",
                "governance_evaluation_runs.envelope_hash",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
            name="fk_governance_evidence_admission_run_envelope_scope",
        ),
        ForeignKeyConstraint(
            ["signing_key_id", "issuer_id", "org_id"],
            [
                "governance_evidence_signing_keys.id",
                "governance_evidence_signing_keys.issuer_id",
                "governance_evidence_signing_keys.org_id",
            ],
        ),
        CheckConstraint(
            "admission_status IN ('pending', 'verified', 'unverified', 'expired', "
            "'superseded', 'rejected', 'trust_error')",
            name="ck_governance_evidence_admission_status",
        ),
        CheckConstraint(
            "freshness_status IN ('current', 'expiring', 'stale', 'superseded')",
            name="ck_governance_evidence_admission_freshness",
        ),
        CheckConstraint(
            _lower_hex64("envelope_hash"),
            name="ck_governance_evidence_admission_envelope_hash",
        ),
        CheckConstraint(
            "(issuer_id IS NULL AND signing_key_id IS NULL AND signer_key_id IS NULL "
            "AND signer_algorithm IS NULL) OR "
            "(issuer_id IS NOT NULL AND signing_key_id IS NOT NULL "
            "AND signer_key_id IS NOT NULL AND signer_algorithm = 'Ed25519')",
            name="ck_governance_evidence_admission_signer",
        ),
        CheckConstraint(
            "contract_version IN ('1.0.0', '2.0.0')",
            name="ck_governance_evidence_admission_contract_version",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR "
            "(run_id IS NOT NULL AND envelope_id IS NOT NULL "
            "AND envelope_hash IS NOT NULL AND envelope_nonce IS NOT NULL "
            "AND submitted_by IS NOT NULL "
            "AND length(trim(submitted_by)) BETWEEN 1 AND 256 "
            "AND captured_at IS NOT NULL "
            "AND effective_expires_at IS NOT NULL)",
            name="ck_governance_evidence_admission_v2_binding",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR "
            f"(envelope_nonce IS NOT NULL AND ({_canonical_envelope_nonce('envelope_nonce')}))",
            name="ck_governance_evidence_admission_envelope_nonce",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR ("
            "(admission_status = 'verified' AND issuer_id IS NOT NULL "
            "AND signing_key_id IS NOT NULL AND signer_key_id IS NOT NULL "
            "AND signer_algorithm = 'Ed25519' AND signed_at IS NOT NULL) OR "
            "(admission_status = 'unverified' "
            "AND issuer_id IS NULL AND signing_key_id IS NULL "
            "AND signer_key_id IS NULL AND signer_algorithm IS NULL "
            "AND signed_at IS NULL) OR "
            "(admission_status IN "
            "('pending', 'expired', 'superseded', 'rejected', 'trust_error') "
            "AND ((issuer_id IS NULL AND signing_key_id IS NULL "
            "AND signer_key_id IS NULL AND signer_algorithm IS NULL "
            "AND signed_at IS NULL) OR (issuer_id IS NOT NULL "
            "AND signing_key_id IS NOT NULL AND signer_key_id IS NOT NULL "
            "AND signer_algorithm = 'Ed25519' AND signed_at IS NOT NULL))))",
            name="ck_governance_evidence_admission_v2_signer",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR ("
            f"({_canonical_utc_timestamp('captured_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('signed_at')}) AND "
            f"({_canonical_utc_timestamp('effective_expires_at', nullable=False)}))",
            name="ck_governance_evidence_admission_v2_timestamps",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR ("
            "captured_at <= effective_expires_at AND "
            "(signed_at IS NULL OR (captured_at <= signed_at "
            "AND signed_at <= effective_expires_at)))",
            name="ck_governance_evidence_admission_v2_timestamp_order",
        ),
        Index(
            "idx_governance_evidence_admissions_scope_execution_created",
            "org_id",
            "system_id",
            "suite_execution_id",
            "created_at",
        ),
    )


class GovernanceEvidenceVerificationReceipt(Base):
    """Structural ORM projection; migration 013c owns closed receipt authority."""

    __tablename__ = "governance_evidence_verification_receipts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False, index=True)
    run_id = Column(String, nullable=False, index=True)
    suite_execution_id = Column(String, nullable=False, index=True)
    evidence_run_id = Column(String, nullable=False, index=True)
    passport_revision_id = Column(String, nullable=False, index=True)
    admission_id = Column(String, nullable=False)
    admission_contract_version = Column(String, nullable=False)
    passport_content_hash = Column(String, nullable=False)
    passport_snapshot_hash = Column(String, nullable=False)
    signature_input_hash = Column(String, nullable=False)
    execution_binding_hash = Column(String, nullable=False)
    execution_binding_json = Column(Text, nullable=False)
    trust_policy_version_id = Column(String, nullable=False)
    trust_policy_hash = Column(String, nullable=False)
    issuer_id = Column(String, nullable=False)
    issuer_key = Column(String, nullable=False)
    signing_key_id = Column(String, nullable=False)
    signer_key_id = Column(String, nullable=False)
    signer_algorithm = Column(String, nullable=False)
    public_jwk_json = Column(Text, nullable=False)
    public_key_fingerprint = Column(String, nullable=False)
    evaluator_issuer_id = Column(String, nullable=False)
    evaluator_id = Column(String, nullable=False)
    source_type = Column(String, nullable=False)
    adapter_name = Column(String, nullable=False)
    adapter_version = Column(String, nullable=False)
    result_contract_version = Column(String, nullable=False)
    evaluator_projection_json = Column(Text, nullable=False)
    evaluator_projection_hash = Column(String, nullable=False)
    evaluator_registration_id = Column(String, nullable=True)
    evaluator_registration_binding_hash = Column(String, nullable=True)
    verifier_contract = Column(String, nullable=False)
    verifier_version = Column(String, nullable=False)
    verified_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "admission_id",
            name="uq_governance_evidence_verification_receipt_admission",
        ),
        ForeignKeyConstraint(
            ["evidence_run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evidence_runs.id",
                "governance_evidence_runs.workspace_id",
                "governance_evidence_runs.system_id",
                "governance_evidence_runs.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["passport_revision_id", "evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["trust_policy_version_id", "org_id"],
            [
                "governance_evidence_trust_policy_versions.id",
                "governance_evidence_trust_policy_versions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["issuer_id", "org_id"],
            ["governance_evidence_issuers.id", "governance_evidence_issuers.org_id"],
        ),
        ForeignKeyConstraint(
            ["signing_key_id", "issuer_id", "org_id"],
            [
                "governance_evidence_signing_keys.id",
                "governance_evidence_signing_keys.issuer_id",
                "governance_evidence_signing_keys.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["evaluator_registration_id", "org_id"],
            [
                "governance_evaluator_registrations.id",
                "governance_evaluator_registrations.org_id",
            ],
            name="fk_governance_evidence_receipt_evaluator_registration",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "suite_execution_id",
                "run_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_run_suite_executions.id",
                "governance_evaluation_run_suite_executions.run_id",
                "governance_evaluation_run_suite_executions.workspace_id",
                "governance_evaluation_run_suite_executions.system_id",
                "governance_evaluation_run_suite_executions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "admission_id",
                "admission_contract_version",
                "run_id",
                "suite_execution_id",
                "evidence_run_id",
                "passport_revision_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_admissions.id",
                "governance_evidence_admissions.contract_version",
                "governance_evidence_admissions.run_id",
                "governance_evidence_admissions.suite_execution_id",
                "governance_evidence_admissions.evidence_run_id",
                "governance_evidence_admissions.passport_revision_id",
                "governance_evidence_admissions.workspace_id",
                "governance_evidence_admissions.system_id",
                "governance_evidence_admissions.org_id",
            ],
            name="fk_governance_evidence_verification_receipt_admission",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint(
            "admission_contract_version = '2.0.0'",
            name="ck_governance_evidence_verification_receipt_contract",
        ),
        CheckConstraint(
            "signer_algorithm = 'Ed25519'",
            name="ck_governance_evidence_verification_receipt_algorithm",
        ),
        CheckConstraint(
            "source_type IN ('fairmind_worker', 'external_provider')",
            name="ck_governance_evidence_verification_receipt_source",
        ),
        CheckConstraint(
            "verifier_contract = 'fairmind/evidence-passport-v2/verified-admission' "
            "AND verifier_version = '2.0.0'",
            name="ck_governance_evidence_verification_receipt_verifier",
        ),
        CheckConstraint(
            "evaluator_issuer_id = issuer_key",
            name="ck_governance_evidence_verification_receipt_evaluator_issuer",
        ),
        CheckConstraint(
            f"{_lower_hex64('passport_content_hash')} AND "
            f"{_lower_hex64('passport_snapshot_hash')} AND "
            f"{_lower_hex64('signature_input_hash')} AND "
            f"{_lower_hex64('execution_binding_hash')} AND "
            f"{_lower_hex64('trust_policy_hash')} AND "
            f"{_lower_hex64('public_key_fingerprint')} AND "
            f"{_lower_hex64('evaluator_projection_hash')}",
            name="ck_governance_evidence_verification_receipt_hashes",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("verified_at", nullable=False),
            name="ck_governance_evidence_verification_receipt_timestamp",
        ),
        CheckConstraint(
            "(evaluator_registration_id IS NULL AND "
            "evaluator_registration_binding_hash IS NULL) OR "
            "(evaluator_registration_id IS NOT NULL AND "
            "evaluator_registration_binding_hash IS NOT NULL AND "
            f"({_lower_hex64('evaluator_registration_binding_hash')}))",
            name="ck_governance_evidence_receipt_evaluator_registration",
        ),
        Index(
            "idx_governance_evidence_verification_receipts_scope",
            "org_id",
            "system_id",
            "run_id",
            "suite_execution_id",
        ),
    )


class GovernanceEvidenceReview(Base):
    __tablename__ = "governance_evidence_reviews"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    evidence_run_id = Column(String, nullable=False, index=True)
    passport_revision_id = Column(String, nullable=False, index=True)
    admission_id = Column(String, nullable=False, index=True)
    decision = Column(String, nullable=False)
    rationale = Column(Text, nullable=False)
    reviewed_by = Column(String, nullable=False)
    review_version = Column(Integer, nullable=False)
    separation_override_reason = Column(Text, nullable=True)
    reviewed_at = Column(String, nullable=False)
    workspace_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    suite_execution_id = Column(String, nullable=False)
    admission_contract_version = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_governance_evidence_review_tenant"),
        UniqueConstraint(
            "passport_revision_id",
            "admission_id",
            "review_version",
            name="uq_governance_evidence_review_version",
        ),
        UniqueConstraint(
            "admission_id",
            "review_version",
            name="uq_governance_evidence_review_admission_version",
        ),
        ForeignKeyConstraint(
            ["passport_revision_id", "evidence_run_id", "system_id", "org_id"],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "admission_id",
                "evidence_run_id",
                "passport_revision_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_admissions.id",
                "governance_evidence_admissions.evidence_run_id",
                "governance_evidence_admissions.passport_revision_id",
                "governance_evidence_admissions.system_id",
                "governance_evidence_admissions.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "admission_id",
                "admission_contract_version",
                "run_id",
                "suite_execution_id",
                "evidence_run_id",
                "passport_revision_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_admissions.id",
                "governance_evidence_admissions.contract_version",
                "governance_evidence_admissions.run_id",
                "governance_evidence_admissions.suite_execution_id",
                "governance_evidence_admissions.evidence_run_id",
                "governance_evidence_admissions.passport_revision_id",
                "governance_evidence_admissions.workspace_id",
                "governance_evidence_admissions.system_id",
                "governance_evidence_admissions.org_id",
            ],
            name="fk_governance_evidence_review_admission_v2_scope",
        ),
        CheckConstraint(
            "decision IN ('accepted', 'rejected')",
            name="ck_governance_evidence_review_decision",
        ),
        CheckConstraint("review_version >= 1", name="ck_governance_evidence_review_version"),
        CheckConstraint(
            "separation_override_reason IS NULL",
            name="ck_governance_evidence_review_no_override_013j",
        ),
        Index(
            "idx_governance_evidence_reviews_admission_version",
            "admission_id",
            review_version.desc(),
        ),
    )


class GovernanceEvidenceNonceClaim(Base):
    """Immutable replay claim for one admitted Passport and suite execution."""

    __tablename__ = "governance_evidence_nonce_claims"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    run_contract_version = Column(String, nullable=False)
    suite_execution_id = Column(String, nullable=False)
    admission_id = Column(String, nullable=False)
    admission_contract_version = Column(String, nullable=False)
    evidence_run_id = Column(String, nullable=False)
    passport_revision_id = Column(String, nullable=False)
    envelope_id = Column(String, nullable=False)
    envelope_hash = Column(String, nullable=False)
    envelope_nonce = Column(String, nullable=False)
    claimed_by = Column(String, nullable=False)
    claimed_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "admission_id",
            name="uq_governance_evidence_nonce_claim_admission",
        ),
        UniqueConstraint(
            "suite_execution_id",
            "envelope_id",
            "envelope_nonce",
            name="uq_governance_evidence_nonce_claim_replay",
        ),
        UniqueConstraint(
            "id",
            "admission_id",
            "admission_contract_version",
            "run_id",
            "suite_execution_id",
            "evidence_run_id",
            "passport_revision_id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evidence_nonce_claim_tenant",
        ),
        ForeignKeyConstraint(
            [
                "admission_id",
                "admission_contract_version",
                "run_id",
                "suite_execution_id",
                "envelope_id",
                "envelope_hash",
                "envelope_nonce",
                "evidence_run_id",
                "passport_revision_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_admissions.id",
                "governance_evidence_admissions.contract_version",
                "governance_evidence_admissions.run_id",
                "governance_evidence_admissions.suite_execution_id",
                "governance_evidence_admissions.envelope_id",
                "governance_evidence_admissions.envelope_hash",
                "governance_evidence_admissions.envelope_nonce",
                "governance_evidence_admissions.evidence_run_id",
                "governance_evidence_admissions.passport_revision_id",
                "governance_evidence_admissions.workspace_id",
                "governance_evidence_admissions.system_id",
                "governance_evidence_admissions.org_id",
            ],
            name="fk_governance_evidence_nonce_claim_admission",
        ),
        ForeignKeyConstraint(
            [
                "run_id",
                "run_contract_version",
                "envelope_id",
                "envelope_hash",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.contract_version",
                "governance_evaluation_runs.envelope_id",
                "governance_evaluation_runs.envelope_hash",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
            name="fk_governance_evidence_nonce_claim_run_envelope",
        ),
        ForeignKeyConstraint(
            [
                "suite_execution_id",
                "run_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_run_suite_executions.id",
                "governance_evaluation_run_suite_executions.run_id",
                "governance_evaluation_run_suite_executions.workspace_id",
                "governance_evaluation_run_suite_executions.system_id",
                "governance_evaluation_run_suite_executions.org_id",
            ],
            name="fk_governance_evidence_nonce_claim_suite_execution",
        ),
        CheckConstraint(
            "run_contract_version = '2.0.0' " "AND admission_contract_version = '2.0.0'",
            name="ck_governance_evidence_nonce_claim_contract_versions",
        ),
        CheckConstraint(
            _lower_hex64("envelope_hash"),
            name="ck_governance_evidence_nonce_claim_envelope_hash",
        ),
        CheckConstraint(
            _canonical_envelope_nonce("envelope_nonce"),
            name="ck_governance_evidence_nonce_claim_envelope_nonce",
        ),
        Index(
            "idx_governance_evidence_nonce_claims_scope_admission",
            "org_id",
            "system_id",
            "admission_id",
        ),
    )


class GovernanceEvaluationSuiteEvidenceLink(Base):
    """Authoritative immutable link from one suite execution to admitted evidence."""

    __tablename__ = "governance_evaluation_suite_evidence_links"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    suite_execution_id = Column(String, nullable=False)
    admission_id = Column(String, nullable=False)
    admission_contract_version = Column(String, nullable=False)
    evidence_run_id = Column(String, nullable=False)
    passport_revision_id = Column(String, nullable=False)
    nonce_claim_id = Column(String, nullable=False)
    linked_by = Column(String, nullable=False)
    linked_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "run_id",
            "suite_execution_id",
            "admission_id",
            "admission_contract_version",
            "evidence_run_id",
            "passport_revision_id",
            "nonce_claim_id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_suite_evidence_link_tenant",
        ),
        UniqueConstraint(
            "suite_execution_id",
            name="uq_governance_evaluation_suite_evidence_link_suite_execution",
        ),
        UniqueConstraint(
            "admission_id",
            name="uq_governance_evaluation_suite_evidence_link_admission",
        ),
        UniqueConstraint(
            "nonce_claim_id",
            name="uq_governance_evaluation_suite_evidence_link_nonce_claim",
        ),
        ForeignKeyConstraint(
            [
                "suite_execution_id",
                "run_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_run_suite_executions.id",
                "governance_evaluation_run_suite_executions.run_id",
                "governance_evaluation_run_suite_executions.workspace_id",
                "governance_evaluation_run_suite_executions.system_id",
                "governance_evaluation_run_suite_executions.org_id",
            ],
            name="fk_governance_evaluation_suite_evidence_link_execution",
        ),
        ForeignKeyConstraint(
            [
                "admission_id",
                "admission_contract_version",
                "run_id",
                "suite_execution_id",
                "evidence_run_id",
                "passport_revision_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_admissions.id",
                "governance_evidence_admissions.contract_version",
                "governance_evidence_admissions.run_id",
                "governance_evidence_admissions.suite_execution_id",
                "governance_evidence_admissions.evidence_run_id",
                "governance_evidence_admissions.passport_revision_id",
                "governance_evidence_admissions.workspace_id",
                "governance_evidence_admissions.system_id",
                "governance_evidence_admissions.org_id",
            ],
            name="fk_governance_evaluation_suite_evidence_link_admission",
        ),
        ForeignKeyConstraint(
            [
                "nonce_claim_id",
                "admission_id",
                "admission_contract_version",
                "run_id",
                "suite_execution_id",
                "evidence_run_id",
                "passport_revision_id",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_nonce_claims.id",
                "governance_evidence_nonce_claims.admission_id",
                "governance_evidence_nonce_claims.admission_contract_version",
                "governance_evidence_nonce_claims.run_id",
                "governance_evidence_nonce_claims.suite_execution_id",
                "governance_evidence_nonce_claims.evidence_run_id",
                "governance_evidence_nonce_claims.passport_revision_id",
                "governance_evidence_nonce_claims.workspace_id",
                "governance_evidence_nonce_claims.system_id",
                "governance_evidence_nonce_claims.org_id",
            ],
            name="fk_governance_evaluation_suite_evidence_link_nonce_claim",
        ),
        CheckConstraint(
            "admission_contract_version = '2.0.0'",
            name="ck_governance_evaluation_suite_evidence_link_contract",
        ),
        Index(
            "idx_governance_evaluation_suite_evidence_links_scope",
            "org_id",
            "system_id",
            "run_id",
            "suite_execution_id",
        ),
    )


class GovernanceSeparationOverrideGrant(Base):
    """Immutable, named, exact-run authority for one delegated decision."""

    __tablename__ = "governance_separation_override_grants"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    run_contract_version = Column(String, nullable=False)
    envelope_id = Column(String, nullable=False)
    envelope_hash = Column(String, nullable=False)
    evidence_set_json = Column(Text, nullable=False)
    evidence_set_hash = Column(String, nullable=False)
    expected_verdict_version = Column(Integer, nullable=False)
    granted_by = Column(String, nullable=False)
    grantee_actor_id = Column(String, nullable=False)
    reason = Column(Text, nullable=False)
    granted_at = Column(String, nullable=False)
    expires_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "id", "org_id", "workspace_id", "system_id", "run_id",
            "run_contract_version", "envelope_id", "envelope_hash",
            "evidence_set_hash",
            name="uq_governance_separation_override_grant_exact_graph",
        ),
        ForeignKeyConstraint(
            [
                "run_id", "run_contract_version", "envelope_id", "envelope_hash",
                "workspace_id", "system_id", "org_id",
            ],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.contract_version",
                "governance_evaluation_runs.envelope_id",
                "governance_evaluation_runs.envelope_hash",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
            name="fk_governance_separation_override_grant_run",
        ),
        CheckConstraint(
            "run_contract_version = '2.0.0'",
            name="ck_governance_separation_override_grant_contract",
        ),
        CheckConstraint(
            "expected_verdict_version >= 0",
            name="ck_governance_separation_override_grant_verdict_version",
        ),
        CheckConstraint(
            "granted_by <> grantee_actor_id",
            name="ck_governance_separation_override_grant_distinct_actors",
        ),
        CheckConstraint(
            "reason = trim(reason) AND length(reason) BETWEEN 1 AND 2000",
            name="ck_governance_separation_override_grant_reason",
        ),
        CheckConstraint(
            _lower_hex64("envelope_hash"),
            name="ck_governance_separation_override_grant_envelope_hash",
        ),
        CheckConstraint(
            _lower_hex64("evidence_set_hash"),
            name="ck_governance_separation_override_grant_evidence_hash",
        ),
        CheckConstraint(
            "substr(trim(evidence_set_json), 1, 1) = '{' "
            "AND substr(trim(evidence_set_json), -1, 1) = '}' "
            "AND length(evidence_set_json) BETWEEN 2 AND 1048576",
            name="ck_governance_separation_override_grant_evidence_set",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("granted_at", nullable=False),
            name="ck_governance_separation_override_grant_granted_at",
        ),
        CheckConstraint(
            _canonical_utc_timestamp("expires_at", nullable=False),
            name="ck_governance_separation_override_grant_expires_at",
        ),
        Index(
            "idx_governance_separation_override_grants_scope",
            "org_id", "system_id", "run_id", "grantee_actor_id",
        ),
    )


class GovernanceEvaluationDecision(Base):
    """Immutable CAS decision history for one v2 evaluation run."""

    __tablename__ = "governance_evaluation_decisions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False)
    workspace_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    run_id = Column(String, nullable=False)
    run_contract_version = Column(String, nullable=False)
    envelope_id = Column(String, nullable=False)
    envelope_hash = Column(String, nullable=False)
    verdict_version = Column(Integer, nullable=False)
    overall_verdict = Column(String, nullable=False)
    layer_verdicts_schema_version = Column(String, nullable=False)
    layer_verdicts_json = Column(Text, nullable=False)
    rationale = Column(Text, nullable=False)
    decided_by = Column(String, nullable=False)
    owner_override_reason = Column(Text, nullable=True)
    separation_override_grant_id = Column(String, nullable=True)
    evidence_set_json = Column(Text, nullable=False)
    evidence_set_hash = Column(String, nullable=False)
    decided_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "run_id",
            "verdict_version",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_decision_tenant",
        ),
        UniqueConstraint(
            "run_id",
            "verdict_version",
            name="uq_governance_evaluation_decision_run_version",
        ),
        UniqueConstraint(
            "separation_override_grant_id",
            name="uq_governance_evaluation_decision_separation_override_grant",
        ),
        ForeignKeyConstraint(
            [
                "run_id",
                "run_contract_version",
                "envelope_id",
                "envelope_hash",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_runs.id",
                "governance_evaluation_runs.contract_version",
                "governance_evaluation_runs.envelope_id",
                "governance_evaluation_runs.envelope_hash",
                "governance_evaluation_runs.workspace_id",
                "governance_evaluation_runs.system_id",
                "governance_evaluation_runs.org_id",
            ],
            name="fk_governance_evaluation_decision_run_envelope",
        ),
        ForeignKeyConstraint(
            [
                "separation_override_grant_id", "org_id", "workspace_id",
                "system_id", "run_id", "run_contract_version", "envelope_id",
                "envelope_hash", "evidence_set_hash",
            ],
            [
                "governance_separation_override_grants.id",
                "governance_separation_override_grants.org_id",
                "governance_separation_override_grants.workspace_id",
                "governance_separation_override_grants.system_id",
                "governance_separation_override_grants.run_id",
                "governance_separation_override_grants.run_contract_version",
                "governance_separation_override_grants.envelope_id",
                "governance_separation_override_grants.envelope_hash",
                "governance_separation_override_grants.evidence_set_hash",
            ],
            name="fk_governance_evaluation_decision_separation_override_grant",
        ),
        CheckConstraint(
            "run_contract_version = '2.0.0'",
            name="ck_governance_evaluation_decision_contract",
        ),
        CheckConstraint(
            "verdict_version >= 1",
            name="ck_governance_evaluation_decision_verdict_version",
        ),
        CheckConstraint(
            "overall_verdict IN ('approved', 'conditional', 'review', 'blocked', "
            "'insufficient')",
            name="ck_governance_evaluation_decision_overall_verdict",
        ),
        CheckConstraint(
            "layer_verdicts_schema_version = '1.0.0'",
            name="ck_governance_evaluation_decision_layer_schema",
        ),
        CheckConstraint(
            "length(trim(layer_verdicts_json)) BETWEEN 2 AND 1048576 "
            "AND layer_verdicts_json LIKE '%\"suites\"%' "
            "AND layer_verdicts_json LIKE '%\"modalities\"%' "
            "AND layer_verdicts_json LIKE '%\"components\"%' "
            "AND layer_verdicts_json LIKE '%\"riskDimensions\"%'",
            name="ck_governance_evaluation_decision_layer_verdicts",
        ),
        CheckConstraint(
            "length(trim(rationale)) BETWEEN 1 AND 4000",
            name="ck_governance_evaluation_decision_rationale",
        ),
        CheckConstraint(
            "owner_override_reason IS NULL OR "
            "owner_override_reason = trim(owner_override_reason) AND "
            "length(trim(owner_override_reason)) BETWEEN 1 AND 2000",
            name="ck_governance_evaluation_decision_owner_override",
        ),
        CheckConstraint(
            "owner_override_reason IS NULL OR separation_override_grant_id IS NULL",
            name="ck_governance_evaluation_decision_override_kind",
        ),
        CheckConstraint(
            _lower_hex64("evidence_set_hash"),
            name="ck_governance_evaluation_decision_evidence_set_hash",
        ),
        CheckConstraint(
            "substr(trim(evidence_set_json), 1, 1) = '{' "
            "AND substr(trim(evidence_set_json), -1, 1) = '}'",
            name="ck_governance_evaluation_decision_evidence_set_object",
        ),
        CheckConstraint(
            "length(evidence_set_json) BETWEEN 2 AND 1048576",
            name="ck_governance_evaluation_decision_evidence_set_size",
        ),
        Index(
            "idx_governance_evaluation_decisions_scope_version",
            "org_id",
            "system_id",
            "run_id",
            verdict_version.desc(),
        ),
    )


class GovernanceEvaluationAuditChainHead(Base):
    """Anchored relational tail for one organization's evaluation audit chain."""

    __tablename__ = "governance_evaluation_audit_chain_heads"

    org_id = Column(String, primary_key=True)
    last_sequence_number = Column(Integer, nullable=False)
    last_event_hash = Column(String, nullable=False)
    updated_at = Column(String, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "last_sequence_number"],
            [
                "governance_evaluation_audit_events.org_id",
                "governance_evaluation_audit_events.sequence_number",
            ],
            name="fk_governance_evaluation_audit_chain_head_tail",
        ),
        CheckConstraint(
            "last_sequence_number >= 1",
            name="ck_governance_evaluation_audit_chain_head_sequence",
        ),
        CheckConstraint(
            _lower_hex64("last_event_hash"),
            name="ck_governance_evaluation_audit_chain_head_hash",
        ),
    )


class GovernanceIdempotencyRecord(Base):
    __tablename__ = "governance_idempotency_records"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    actor_id = Column(String, nullable=False)
    operation = Column(String, nullable=False)
    key_hash = Column(String, nullable=False)
    request_hash = Column(String, nullable=False)
    status = Column(String, nullable=False, default="in_progress")
    response_status = Column(Integer, nullable=True)
    response_body_json = Column(Text, nullable=True)
    resource_type = Column(String, nullable=True)
    resource_id = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    expires_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "actor_id",
            "operation",
            "key_hash",
            name="uq_governance_idempotency_identity",
        ),
        CheckConstraint(_lower_hex64("key_hash"), name="ck_governance_idempotency_key_hash"),
        CheckConstraint(
            _lower_hex64("request_hash"), name="ck_governance_idempotency_request_hash"
        ),
        CheckConstraint(
            "status IN ('in_progress', 'completed')",
            name="ck_governance_idempotency_status",
        ),
        CheckConstraint(
            "(status = 'in_progress' AND response_status IS NULL "
            "AND response_body_json IS NULL) OR status = 'completed'",
            name="ck_governance_idempotency_response",
        ),
    )


class GovernanceEvaluationAuditEvent(Base):
    __tablename__ = "governance_evaluation_audit_events"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    sequence_number = Column(Integer, nullable=False)
    actor_id = Column(String, nullable=False)
    action = Column(String, nullable=False)
    outcome = Column(String, nullable=False)
    resource_type = Column(String, nullable=False)
    resource_id = Column(String, nullable=False)
    details_json = Column(Text, nullable=False)
    previous_hash = Column(String, nullable=True)
    event_hash = Column(String, nullable=False)
    request_id = Column(String, nullable=True)
    correlation_id = Column(String, nullable=True)
    source_ip = Column(String, nullable=True)
    user_agent = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "sequence_number",
            name="uq_governance_evaluation_audit_sequence",
        ),
        UniqueConstraint(
            "org_id",
            "event_hash",
            name="uq_governance_evaluation_audit_hash",
        ),
        CheckConstraint(
            "sequence_number >= 1",
            name="ck_governance_evaluation_audit_sequence",
        ),
        CheckConstraint(
            _lower_hex64("event_hash"),
            name="ck_governance_evaluation_audit_event_hash",
        ),
        CheckConstraint(
            "(sequence_number = 1 AND previous_hash IS NULL) OR "
            f"(sequence_number > 1 AND previous_hash IS NOT NULL "
            f"AND {_lower_hex64('previous_hash')})",
            name="ck_governance_evaluation_audit_previous_hash",
        ),
    )


class GovernanceEvaluationPlan(Base):
    """Tenant-bound configuration for a versioned evaluation suite."""

    __tablename__ = "governance_evaluation_plans"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    target_kind = Column(String, nullable=False)
    lifecycle_phases_json = Column(Text, nullable=False)
    execution_depth = Column(String, nullable=False, default="hybrid")
    enforcement_mode = Column(String, nullable=False, default="human_approval")
    delivery_mode = Column(String, nullable=False)
    suite_refs_json = Column(Text, nullable=False)
    status = Column(String, nullable=False, default="draft")
    created_by = Column(String, nullable=False)
    updated_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    contract_version = Column(String, nullable=False, default="1.0.0")
    target_version_id = Column(String, nullable=True)
    plan_content_hash = Column(String, nullable=True)
    trust_policy_version_id = Column(String, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_plan_tenant",
        ),
        UniqueConstraint(
            "id",
            "contract_version",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_plan_contract_tenant",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "org_id"],
            ["governance_workspaces.id", "governance_workspaces.org_id"],
        ),
        ForeignKeyConstraint(
            ["system_id", "workspace_id", "org_id"],
            [
                "governance_ai_systems.id",
                "governance_ai_systems.workspace_id",
                "governance_ai_systems.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "target_version_id",
                "target_kind",
                "workspace_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evaluation_target_versions.id",
                "governance_evaluation_target_versions.target_kind",
                "governance_evaluation_target_versions.workspace_id",
                "governance_evaluation_target_versions.system_id",
                "governance_evaluation_target_versions.org_id",
            ],
            name="fk_governance_evaluation_plan_target_version",
        ),
        ForeignKeyConstraint(
            ["trust_policy_version_id", "org_id"],
            [
                "governance_evidence_trust_policy_versions.id",
                "governance_evidence_trust_policy_versions.org_id",
            ],
        ),
        CheckConstraint(
            "target_kind IN ('predictive_model', 'llm_application', 'agent', "
            "'code_generator', 'image_generator', 'audio_model', 'video_model', "
            "'multimodal_system', 'vision_model')",
            name="ck_governance_evaluation_plan_target_kind",
        ),
        CheckConstraint(
            "execution_depth IN ('inline', 'deep', 'hybrid')",
            name="ck_governance_evaluation_plan_execution_depth",
        ),
        CheckConstraint(
            "enforcement_mode IN ('advisory', 'human_approval', 'automatic')",
            name="ck_governance_evaluation_plan_enforcement_mode",
        ),
        CheckConstraint(
            "delivery_mode IN ('fairmind_worker', 'external_provider', 'imported_report')",
            name="ck_governance_evaluation_plan_delivery_mode",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_governance_evaluation_plan_status",
        ),
        CheckConstraint(
            "contract_version IN ('1.0.0', '2.0.0')",
            name="ck_governance_evaluation_plan_contract_version",
        ),
        CheckConstraint(
            "contract_version <> '2.0.0'",
            name="ck_governance_evaluation_plan_v2_requires_013a_migration",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR "
            "(contract_version = '2.0.0' AND target_version_id IS NOT NULL "
            "AND plan_content_hash IS NOT NULL AND trust_policy_version_id IS NOT NULL)",
            name="ck_governance_evaluation_plan_v2_bindings",
        ),
        CheckConstraint(
            f"plan_content_hash IS NULL OR ({_lower_hex64('plan_content_hash')})",
            name="ck_governance_evaluation_plan_content_hash",
        ),
        Index("idx_governance_evaluation_plans_scope_status", "org_id", "system_id", "status"),
        Index(
            "idx_governance_evaluation_plans_scope_contract_created_keyset",
            "org_id",
            "workspace_id",
            "system_id",
            "contract_version",
            created_at.desc(),
            id.desc(),
        ),
    )


class GovernanceEvaluationRun(Base):
    """Mutable execution state linked to one exact Evidence Passport revision."""

    __tablename__ = "governance_evaluation_runs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workspace_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False, index=True)
    plan_id = Column(String, nullable=False, index=True)
    contract_version = Column(String, nullable=False, default="1.0.0")
    trigger = Column(String, nullable=False)
    technical_status = Column(String, nullable=False, default="awaiting_evidence")
    overall_verdict = Column(String, nullable=False, default="insufficient")
    layer_verdicts_json = Column(Text, nullable=False, default="{}")
    linked_evidence_run_id = Column(String, nullable=True)
    linked_passport_revision_id = Column(String, nullable=True)
    linked_by = Column(String, nullable=True)
    linked_at = Column(String, nullable=True)
    requested_by = Column(String, nullable=False)
    started_at = Column(String, nullable=True)
    completed_at = Column(String, nullable=True)
    failure_code = Column(String, nullable=True)
    failure_message = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    lifecycle_phase = Column(String, nullable=True)
    envelope_id = Column(String, nullable=True)
    envelope_json = Column(Text, nullable=True)
    envelope_hash = Column(String, nullable=True)
    envelope_nonce = Column(String, nullable=True)
    evidence_outcome = Column(String, nullable=False, default="pending")
    verdict_version = Column(Integer, nullable=False, default=0)
    layer_verdicts_schema_version = Column(String, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "id",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_run_tenant",
        ),
        UniqueConstraint(
            "org_id",
            "envelope_id",
            name="uq_governance_evaluation_run_envelope",
        ),
        UniqueConstraint(
            "id",
            "contract_version",
            "envelope_id",
            "envelope_hash",
            "workspace_id",
            "system_id",
            "org_id",
            name="uq_governance_evaluation_run_v2_envelope_scope",
        ),
        UniqueConstraint(
            "org_id",
            "envelope_nonce",
            name="uq_governance_evaluation_run_org_envelope_nonce",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "org_id"],
            ["governance_workspaces.id", "governance_workspaces.org_id"],
        ),
        ForeignKeyConstraint(
            ["system_id", "workspace_id", "org_id"],
            [
                "governance_ai_systems.id",
                "governance_ai_systems.workspace_id",
                "governance_ai_systems.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["plan_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_plans.id",
                "governance_evaluation_plans.workspace_id",
                "governance_evaluation_plans.system_id",
                "governance_evaluation_plans.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["plan_id", "contract_version", "workspace_id", "system_id", "org_id"],
            [
                "governance_evaluation_plans.id",
                "governance_evaluation_plans.contract_version",
                "governance_evaluation_plans.workspace_id",
                "governance_evaluation_plans.system_id",
                "governance_evaluation_plans.org_id",
            ],
            name="fk_governance_evaluation_run_plan_contract",
        ),
        ForeignKeyConstraint(
            ["linked_evidence_run_id", "workspace_id", "system_id", "org_id"],
            [
                "governance_evidence_runs.id",
                "governance_evidence_runs.workspace_id",
                "governance_evidence_runs.system_id",
                "governance_evidence_runs.org_id",
            ],
        ),
        ForeignKeyConstraint(
            [
                "linked_passport_revision_id",
                "linked_evidence_run_id",
                "system_id",
                "org_id",
            ],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
        ),
        CheckConstraint(
            "trigger IN ('manual', 'ci', 'scheduled', 'release_gate', 'incident', "
            "'integration_sync')",
            name="ck_governance_evaluation_run_trigger",
        ),
        CheckConstraint(
            "technical_status IN ('awaiting_evidence', 'queued', 'leased', 'running', "
            "'succeeded', 'failed', 'timed_out', 'cancelled') AND "
            "(contract_version = '2.0.0' OR technical_status IN "
            "('awaiting_evidence', 'running', 'succeeded', 'failed', 'cancelled'))",
            name="ck_governance_evaluation_run_technical_status",
        ),
        CheckConstraint(
            "contract_version IN ('1.0.0', '2.0.0')",
            name="ck_governance_evaluation_run_contract_version",
        ),
        CheckConstraint(
            "contract_version <> '2.0.0'",
            name="ck_governance_evaluation_run_v2_requires_013a_migration",
        ),
        CheckConstraint(
            "overall_verdict IN ('approved', 'conditional', 'review', 'blocked', "
            "'insufficient')",
            name="ck_governance_evaluation_run_overall_verdict",
        ),
        CheckConstraint(
            "lifecycle_phase IS NULL OR lifecycle_phase IN "
            "('pre_deploy', 'realtime', 'post_deploy')",
            name="ck_governance_evaluation_run_lifecycle_phase",
        ),
        CheckConstraint(
            "(linked_passport_revision_id IS NULL AND linked_evidence_run_id IS NULL) OR "
            "(linked_passport_revision_id IS NOT NULL AND linked_evidence_run_id IS NOT NULL)",
            name="ck_governance_evaluation_run_complete_passport_link",
        ),
        CheckConstraint(
            "(contract_version = '2.0.0' AND linked_passport_revision_id IS NULL "
            "AND linked_evidence_run_id IS NULL AND linked_by IS NULL AND linked_at IS NULL "
            "AND envelope_id IS NOT NULL AND envelope_json IS NOT NULL "
            "AND envelope_hash IS NOT NULL AND envelope_nonce IS NOT NULL) "
            "OR (contract_version = '1.0.0' AND "
            "((technical_status IN ('succeeded', 'failed') "
            "AND linked_passport_revision_id IS NOT NULL "
            "AND linked_evidence_run_id IS NOT NULL AND linked_by IS NOT NULL "
            "AND linked_at IS NOT NULL AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL) OR "
            "(technical_status NOT IN ('succeeded', 'failed') "
            "AND linked_passport_revision_id IS NULL "
            "AND linked_evidence_run_id IS NULL AND linked_by IS NULL "
            "AND linked_at IS NULL)))",
            name="ck_governance_evaluation_run_evidence_link_state",
        ),
        CheckConstraint(
            "(technical_status IN ('awaiting_evidence', 'queued', 'leased') "
            "AND started_at IS NULL AND completed_at IS NULL) OR "
            "(technical_status = 'running' AND started_at IS NOT NULL "
            "AND completed_at IS NULL) OR "
            "(technical_status = 'succeeded' AND started_at IS NOT NULL "
            "AND completed_at IS NOT NULL) OR "
            "(technical_status IN ('failed', 'timed_out', 'cancelled') "
            "AND completed_at IS NOT NULL)",
            name="ck_governance_evaluation_run_timestamps",
        ),
        CheckConstraint(
            "evidence_outcome IN ('pending', 'passed', 'passed_with_limitations', "
            "'failed', 'informational', 'error', 'unavailable', 'insufficient_data', "
            "'unknown')",
            name="ck_governance_evaluation_run_evidence_outcome",
        ),
        CheckConstraint(
            "verdict_version >= 0",
            name="ck_governance_evaluation_run_verdict_version",
        ),
        CheckConstraint(
            "(contract_version = '1.0.0' "
            "AND layer_verdicts_schema_version IS NULL) OR "
            "(contract_version = '2.0.0' "
            "AND layer_verdicts_schema_version = '1.0.0' "
            "AND layer_verdicts_json LIKE '%\"suites\"%' "
            "AND layer_verdicts_json LIKE '%\"modalities\"%' "
            "AND layer_verdicts_json LIKE '%\"components\"%' "
            "AND layer_verdicts_json LIKE '%\"riskDimensions\"%' "
            "AND ((verdict_version = 0 "
            "AND overall_verdict IN ('review', 'insufficient') "
            "AND layer_verdicts_json NOT LIKE '%\"approved\"%' "
            "AND layer_verdicts_json NOT LIKE '%\"conditional\"%' "
            "AND layer_verdicts_json NOT LIKE '%\"blocked\"%') "
            "OR verdict_version >= 1))",
            name="ck_governance_evaluation_run_v2_projection_coherence",
        ),
        CheckConstraint(
            "(envelope_id IS NULL AND envelope_json IS NULL AND envelope_hash IS NULL) OR "
            "(envelope_id IS NOT NULL AND envelope_json IS NOT NULL "
            f"AND envelope_hash IS NOT NULL AND {_lower_hex64('envelope_hash')})",
            name="ck_governance_evaluation_run_envelope",
        ),
        CheckConstraint(
            "contract_version <> '2.0.0' OR "
            f"(envelope_nonce IS NOT NULL AND ({_canonical_envelope_nonce('envelope_nonce')}))",
            name="ck_governance_evaluation_run_envelope_nonce",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR ("
            f"({_canonical_utc_timestamp('created_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('updated_at', nullable=False)}) AND "
            f"({_canonical_utc_timestamp('started_at')}) AND "
            f"({_canonical_utc_timestamp('completed_at')}))",
            name="ck_governance_evaluation_run_timestamp_canonical",
        ),
        CheckConstraint(
            "contract_version = '1.0.0' OR (created_at <= updated_at "
            "AND (started_at IS NULL OR "
            "(created_at <= started_at AND started_at <= updated_at)) "
            "AND (completed_at IS NULL OR "
            "(created_at <= completed_at AND completed_at <= updated_at "
            "AND (started_at IS NULL OR started_at <= completed_at))))",
            name="ck_governance_evaluation_run_timestamp_order",
        ),
        Index("idx_governance_evaluation_runs_scope_created", "org_id", "system_id", "created_at"),
        Index(
            "idx_governance_evaluation_runs_scope_contract_created_keyset",
            "org_id",
            "workspace_id",
            "system_id",
            "contract_version",
            created_at.desc(),
            id.desc(),
        ),
        Index(
            "idx_governance_evaluation_runs_status_verdict",
            "org_id",
            "technical_status",
            "overall_verdict",
        ),
    )


class GovernanceControlEvidence(Base):
    """A reviewable mapping between evidence and a control assessment."""

    __tablename__ = "governance_control_evidence"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(
        String,
        ForeignKey("governance_ai_systems.id"),
        nullable=False,
        index=True,
    )
    evidence_id = Column(
        String,
        ForeignKey("governance_evidence_runs.id"),
        nullable=False,
        index=True,
    )
    control_assessment_id = Column(
        String,
        ForeignKey("governance_control_assessments.id"),
        nullable=False,
        index=True,
    )
    state = Column(String, nullable=False, default="candidate")
    mapping_rationale = Column(Text, nullable=True)
    artifact_evidence_id = Column(String, nullable=True, index=True)
    passport_revision_id = Column(String, nullable=True, index=True)
    source_mapping_id = Column(String, nullable=True)
    relation = Column(String, nullable=False, default="supports")
    suggested_by_json = Column(Text, nullable=False, default="{}")
    reviewed_by = Column(String, nullable=True)
    reviewed_at = Column(String, nullable=True)
    review_history_json = Column(Text, nullable=False, default="[]")
    review_version = Column(Integer, nullable=False, default=0)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        UniqueConstraint(
            "evidence_id",
            "control_assessment_id",
            name="uq_governance_control_evidence",
        ),
        UniqueConstraint(
            "evidence_id",
            "source_mapping_id",
            name="uq_governance_control_evidence_source_mapping",
        ),
        ForeignKeyConstraint(
            ["system_id", "org_id"],
            ["governance_ai_systems.id", "governance_ai_systems.org_id"],
        ),
        ForeignKeyConstraint(
            ["evidence_id", "system_id", "org_id"],
            [
                "governance_evidence_runs.id",
                "governance_evidence_runs.system_id",
                "governance_evidence_runs.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["control_assessment_id", "system_id", "org_id"],
            [
                "governance_control_assessments.id",
                "governance_control_assessments.system_id",
                "governance_control_assessments.org_id",
            ],
        ),
        ForeignKeyConstraint(
            ["passport_revision_id", "evidence_id", "system_id", "org_id"],
            [
                "governance_evidence_passport_revisions.id",
                "governance_evidence_passport_revisions.evidence_run_id",
                "governance_evidence_passport_revisions.system_id",
                "governance_evidence_passport_revisions.org_id",
            ],
        ),
    )


class GovernanceAISystem(Base):
    """A registered AI system/model within a workspace."""

    __tablename__ = "governance_ai_systems"

    id = Column(String, primary_key=True, default=_new_id)
    workspace_id = Column(String, ForeignKey("governance_workspaces.id"), nullable=False, index=True)
    org_id = Column(String, nullable=True, index=True)
    name = Column(String, nullable=False)
    system_type = Column(String, nullable=True)
    version = Column(String, nullable=True)
    owner = Column(String, nullable=True)
    status = Column(String, nullable=True, default="active")
    risk_tier = Column(String, nullable=False, default="minimal")
    lifecycle_stage = Column(String, nullable=False, default="design")
    framework = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=False, default="{}")
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    workspace = relationship(
        "GovernanceWorkspace",
        back_populates="ai_systems",
        foreign_keys=[workspace_id],
    )
    evidence_items = relationship(
        "GovernanceEvidence",
        back_populates="ai_system",
        cascade="all, delete-orphan",
        foreign_keys="GovernanceEvidence.system_id",
    )
    environmental_assessments = relationship(
        "GovernanceEnvironmentalAssessment",
        back_populates="ai_system",
        cascade="all, delete-orphan",
        foreign_keys=(
            "[GovernanceEnvironmentalAssessment.system_id, "
            "GovernanceEnvironmentalAssessment.org_id]"
        ),
    )
    risks = relationship("GovernanceRisk", back_populates="ai_system", cascade="all, delete-orphan")
    remediation_tasks = relationship(
        "GovernanceRemediationTask", back_populates="ai_system", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_governance_ai_systems_workspace_id", "workspace_id"),
        UniqueConstraint("id", "org_id", name="uq_governance_ai_system_tenant"),
        UniqueConstraint(
            "id",
            "workspace_id",
            "org_id",
            name="uq_governance_ai_system_workspace_tenant",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "org_id"],
            ["governance_workspaces.id", "governance_workspaces.org_id"],
        ),
    )

    def __repr__(self) -> str:
        return f"<GovernanceAISystem(id={self.id}, name={self.name})>"


class GovernanceFrameworkControl(Base):
    """A compliance control row for a specific framework."""

    __tablename__ = "governance_framework_controls"

    id = Column(String, primary_key=True, default=_new_id)
    framework = Column(String, nullable=False, index=True)
    control_id = Column(String, nullable=False)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="not_started")
    owner = Column(String, nullable=True)
    evidence_required = Column(Integer, nullable=False, default=0)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        Index("idx_governance_fc_framework", "framework"),
        Index("idx_governance_fc_framework_control", "framework", "control_id", unique=True),
    )

    def __repr__(self) -> str:
        return f"<GovernanceFrameworkControl(framework={self.framework}, control_id={self.control_id})>"


class GovernanceEvidence(Base):
    """Evidence artifact linked to an AI system."""

    __tablename__ = "governance_evidence"

    id = Column(String, primary_key=True, default=_new_id)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=False, index=True)
    org_id = Column(String, nullable=True, index=True)
    control_id = Column(String, nullable=True, index=True)
    evidence_type = Column(String, nullable=False)
    title = Column(String, nullable=True)
    source = Column(String, nullable=True)
    content_json = Column(Text, nullable=False, default="{}")
    confidence = Column(REAL, nullable=False, default=1.0)
    status = Column(String, nullable=False, default="draft")
    uploaded_by = Column(String, nullable=True)
    metadata_json = Column(Text, nullable=False, default="{}")
    source_run_id = Column(
        String, ForeignKey("governance_evidence_runs.id"), nullable=True, index=True
    )
    captured_at = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    ai_system = relationship(
        "GovernanceAISystem",
        back_populates="evidence_items",
        foreign_keys=[system_id],
    )
    evidence_links = relationship(
        "GovernanceEvidenceLink", back_populates="evidence", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_governance_evidence_system_id", "system_id"),
        Index("idx_governance_evidence_control_id", "control_id"),
        UniqueConstraint(
            "id",
            "system_id",
            "org_id",
            name="uq_governance_evidence_tenant",
        ),
        ForeignKeyConstraint(
            ["system_id", "org_id"],
            ["governance_ai_systems.id", "governance_ai_systems.org_id"],
        ),
    )

    def __repr__(self) -> str:
        return f"<GovernanceEvidence(id={self.id}, system_id={self.system_id})>"


class GovernanceEnvironmentalAssessment(Base):
    """Append-only FairMind-E environmental assessment versions."""

    __tablename__ = "governance_environmental_assessments"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False)
    system_id = Column(String, nullable=False, index=True)
    evidence_id = Column(String, nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    boundary_json = Column(Text, nullable=False, default="{}")
    period_start = Column(String, nullable=True)
    period_end = Column(String, nullable=True)
    lifecycle_phase = Column(String, nullable=False, default="inference")
    functional_unit = Column(String, nullable=False, default="1000_requests")
    impact_type = Column(String, nullable=False, default="carbon")
    total_kwh = Column(Float, nullable=True)
    total_kg_co2e_location = Column(Float, nullable=True)
    total_kg_co2e_market = Column(Float, nullable=True)
    kg_co2e_per_1000_requests = Column(Float, nullable=True)
    kg_co2e_per_1m_tokens = Column(Float, nullable=True)
    measurement_source = Column(String, nullable=False, default="unknown")
    provenance_class = Column(String, nullable=False, default="unknown")
    uncertainty_pct = Column(Float, nullable=True)
    confidence_score = Column(Float, nullable=False, default=0.0)
    intensity_vs_baseline = Column(Float, nullable=True)
    risk_tier = Column(String, nullable=False, default="high")
    recommendation = Column(String, nullable=False, default="no_go")
    mitigation_readiness = Column(String, nullable=False, default="missing")
    mitigations_json = Column(Text, nullable=False, default="[]")
    evidence_refs_json = Column(Text, nullable=False, default="[]")
    controls_json = Column(Text, nullable=False, default="{}")
    blockers_json = Column(Text, nullable=False, default="[]")
    reviewer_state = Column(String, nullable=False, default="draft")
    exception_json = Column(Text, nullable=False, default="{}")
    payload_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime(timezone=True), nullable=True, default=_utc_now)

    ai_system = relationship(
        "GovernanceAISystem",
        back_populates="environmental_assessments",
        foreign_keys=[system_id, org_id],
    )

    __table_args__ = (
        Index(
            "idx_governance_env_assessments_org_system_version",
            "org_id",
            "system_id",
            "version",
            unique=True,
        ),
        Index("idx_governance_env_assessments_recommendation", "recommendation"),
        ForeignKeyConstraint(
            ["system_id", "org_id"],
            ["governance_ai_systems.id", "governance_ai_systems.org_id"],
            name="fk_governance_environmental_assessment_system_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "system_id", "org_id"],
            [
                "governance_evidence.id",
                "governance_evidence.system_id",
                "governance_evidence.org_id",
            ],
            name="fk_governance_environmental_assessment_evidence_tenant",
        ),
    )

    def __repr__(self) -> str:
        return f"<GovernanceEnvironmentalAssessment(system_id={self.system_id}, version={self.version})>"


class GovernanceEvidenceLink(Base):
    """Links evidence to arbitrary governance entities."""

    __tablename__ = "governance_evidence_links"

    id = Column(String, primary_key=True, default=_new_id)
    evidence_id = Column(String, ForeignKey("governance_evidence.id"), nullable=False, index=True)
    entity_type = Column(String, nullable=False)
    entity_id = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    evidence = relationship("GovernanceEvidence", back_populates="evidence_links")

    def __repr__(self) -> str:
        return f"<GovernanceEvidenceLink(evidence_id={self.evidence_id}, entity={self.entity_type}:{self.entity_id})>"


class GovernancePolicy(Base):
    """Policy definition tied to a compliance framework."""

    __tablename__ = "governance_policies"

    id = Column(String, primary_key=True, default=_new_id)
    # Owning organisation; rows without one are visible to nobody.
    org_id = Column(String, nullable=True, index=True)
    name = Column(String, nullable=False)
    framework = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    rules_json = Column(Text, nullable=False, default="[]")
    status = Column(String, nullable=False, default="draft")
    version = Column(Integer, nullable=False, default=1)
    owner = Column(String, nullable=True)
    reviewer = Column(String, nullable=True)
    approver = Column(String, nullable=True)
    approved_at = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    versions = relationship(
        "GovernancePolicyVersion", back_populates="policy", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<GovernancePolicy(id={self.id}, name={self.name})>"


class GovernancePolicyVersion(Base):
    """Snapshot of a policy at a specific version."""

    __tablename__ = "governance_policy_versions"

    id = Column(String, primary_key=True, default=_new_id)
    policy_id = Column(String, ForeignKey("governance_policies.id"), nullable=False)
    version = Column(Integer, nullable=False)
    name = Column(String, nullable=False)
    framework = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    rules_json = Column(Text, nullable=False, default="[]")
    status = Column(String, nullable=False)
    changed_by = Column(String, nullable=True)
    change_summary = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    policy = relationship("GovernancePolicy", back_populates="versions")

    __table_args__ = (Index("idx_gpv_policy_id", "policy_id"),)

    def __repr__(self) -> str:
        return f"<GovernancePolicyVersion(policy_id={self.policy_id}, version={self.version})>"


class OrgPolicy(Base):
    """An organization's AI policy: a written document plus enforceable rules.

    The working copy moves draft -> in_review -> approved -> published. Publishing
    snapshots it into org_policy_versions; enforcement always runs the latest
    published snapshot, so drafting a revision never pauses enforcement.
    """

    __tablename__ = "org_policies"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    summary = Column(Text, nullable=False, default="")
    body = Column(Text, nullable=False, default="")
    owner = Column(String, nullable=True)
    status = Column(String, nullable=False, default="draft")
    version = Column(Integer, nullable=False, default=1)
    rules_json = Column(Text, nullable=False, default="[]")
    published_version = Column(Integer, nullable=True)
    created_by = Column(String, nullable=False)
    submitted_by = Column(String, nullable=True)
    approved_by = Column(String, nullable=True)
    approved_at = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'in_review', 'approved', 'published', 'retired')",
            name="ck_org_policies_status",
        ),
    )


class OrgPolicyVersion(Base):
    """Immutable snapshot of a policy as it was published and distributed."""

    __tablename__ = "org_policy_versions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    policy_id = Column(String, ForeignKey("org_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    name = Column(String, nullable=False)
    summary = Column(Text, nullable=False, default="")
    body = Column(Text, nullable=False, default="")
    rules_json = Column(Text, nullable=False, default="[]")
    approved_by = Column(String, nullable=True)
    published_by = Column(String, nullable=False)
    published_at = Column(String, nullable=False)

    __table_args__ = (UniqueConstraint("policy_id", "version", name="uq_org_policy_version"),)


class OrgPolicyAcknowledgement(Base):
    """A member's attestation that they read a published policy version."""

    __tablename__ = "org_policy_acknowledgements"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    policy_id = Column(String, ForeignKey("org_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    user_id = Column(String, nullable=False)
    acknowledged_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint("policy_id", "version", "user_id", name="uq_org_policy_ack"),
    )


class OrgPolicyEvaluation(Base):
    """One rule of one published policy version, evaluated against one system."""

    __tablename__ = "org_policy_evaluations"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    run_id = Column(String, nullable=False, index=True)
    policy_id = Column(String, ForeignKey("org_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_version = Column(Integer, nullable=False)
    system_id = Column(String, nullable=False, index=True)
    rule_id = Column(String, nullable=False)
    outcome = Column(String, nullable=False)
    severity = Column(String, nullable=False)
    enforcement = Column(String, nullable=False)
    detail = Column(Text, nullable=False, default="")
    evaluated_at = Column(String, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "outcome IN ('pass', 'fail', 'not_applicable')", name="ck_org_policy_eval_outcome"
        ),
    )


class OrgPolicyAlert(Base):
    """A published rule failing on a system: opened when it starts failing, resolved when it stops."""

    __tablename__ = "org_policy_alerts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    policy_id = Column(String, ForeignKey("org_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_version = Column(Integer, nullable=False)
    system_id = Column(String, nullable=False)
    rule_id = Column(String, nullable=False)
    severity = Column(String, nullable=False)
    enforcement = Column(String, nullable=False)
    detail = Column(Text, nullable=False, default="")
    status = Column(String, nullable=False, default="open")
    opened_at = Column(String, nullable=False)
    resolved_at = Column(String, nullable=True)
    notified_at = Column(String, nullable=True)
    acknowledged_by = Column(String, nullable=True)
    acknowledged_at = Column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('open', 'resolved')", name="ck_org_policy_alert_status"),
        # One open alert per rule and system, so concurrent sweeps cannot raise it twice.
        Index(
            "uq_org_policy_alert_open",
            "org_id",
            "policy_id",
            "rule_id",
            "system_id",
            unique=True,
            postgresql_where=(status == "open"),
        ),
    )


class GovernanceApprovalWorkflow(Base):
    """Approval workflow definition."""

    __tablename__ = "governance_approval_workflows"

    id = Column(String, primary_key=True, default=_new_id)
    name = Column(String, nullable=False)
    entity_type = Column(String, nullable=False)
    steps_json = Column(Text, nullable=False, default="[]")
    is_active = Column(Boolean, nullable=False, default=True)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    requests = relationship(
        "GovernanceApprovalRequest", back_populates="workflow", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<GovernanceApprovalWorkflow(id={self.id}, name={self.name})>"


class GovernanceApprovalRequest(Base):
    """An approval request instance tied to a workflow and an entity."""

    __tablename__ = "governance_approval_requests"

    id = Column(String, primary_key=True, default=_new_id)
    workflow_id = Column(
        String, ForeignKey("governance_approval_workflows.id"), nullable=False, index=True
    )
    entity_type = Column(String, nullable=False)
    entity_id = Column(String, nullable=False, index=True)
    ai_system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=True, index=True)
    requested_by = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending")
    current_step = Column(Integer, nullable=False, default=0)
    decision = Column(String, nullable=True)
    decision_notes = Column(Text, nullable=True)
    decided_by = Column(String, nullable=True)
    decided_at = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    workflow = relationship("GovernanceApprovalWorkflow", back_populates="requests")
    decisions = relationship(
        "GovernanceApprovalDecision", back_populates="request", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<GovernanceApprovalRequest(id={self.id}, status={self.status})>"


class GovernanceApprovalDecision(Base):
    """Individual decision record for an approval request."""

    __tablename__ = "governance_approval_decisions"

    id = Column(String, primary_key=True, default=_new_id)
    request_id = Column(
        String, ForeignKey("governance_approval_requests.id"), nullable=False, index=True
    )
    decision = Column(String, nullable=False)
    notes = Column(Text, nullable=True)
    decided_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    request = relationship("GovernanceApprovalRequest", back_populates="decisions")

    def __repr__(self) -> str:
        return f"<GovernanceApprovalDecision(id={self.id}, decision={self.decision})>"


class GovernanceDecisionSeal(Base):
    """Hash chain over a system's evidence, frozen at the moment a release decision is recorded.

    ``chain_head`` folds the per-record hashes in creation order; ``entries_json`` keeps each
    record's id and hash so a later verification can say which record changed or vanished.
    """

    __tablename__ = "governance_decision_seals"

    id = Column(String, primary_key=True, default=_new_id)
    system_id = Column(String, nullable=False, index=True)
    request_id = Column(String, nullable=False, index=True)
    decision_id = Column(String, nullable=False)
    decision = Column(String, nullable=False)
    chain_head = Column(String, nullable=False)
    evidence_count = Column(Integer, nullable=False, default=0)
    entries_json = Column(Text, nullable=False, default="[]")
    gate_json = Column(Text, nullable=False, default="{}")
    sealed_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    def __repr__(self) -> str:
        return f"<GovernanceDecisionSeal(id={self.id}, chain_head={self.chain_head[:12]})>"


class GovernanceMonitoringPolicy(Base):
    """How often a system's monitoring snapshots are expected, and how many drifting ones open a finding."""

    __tablename__ = "governance_monitoring_policies"

    system_id = Column(String, primary_key=True)
    cadence_hours = Column(Integer, nullable=False, default=168)
    drift_window = Column(Integer, nullable=False, default=3)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    def __repr__(self) -> str:
        return f"<GovernanceMonitoringPolicy(system_id={self.system_id}, cadence_hours={self.cadence_hours})>"


class GovernanceSystemChange(Base):
    """A recorded change to an AI system: the parts that changed and the gate checks they reopened."""

    __tablename__ = "governance_system_changes"

    id = Column(String, primary_key=True, default=_new_id)
    system_id = Column(String, nullable=False, index=True)
    org_id = Column(String, nullable=True, index=True)
    number = Column(Integer, nullable=False)
    parts_json = Column(Text, nullable=False, default="[]")
    reopens_json = Column(Text, nullable=False, default="[]")
    material = Column(Boolean, nullable=False, default=False)
    from_version = Column(String, nullable=True)
    to_version = Column(String, nullable=True)
    note = Column(Text, nullable=True)
    gate_before_json = Column(Text, nullable=False, default="[]")
    recorded_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    prev_seal = Column(String, nullable=True)
    seal = Column(String, nullable=False)


class GovernanceSystemRetirement(Base):
    """The retirement of an AI system: why, the closing tasks, how long records are kept, and who signed off."""

    __tablename__ = "governance_system_retirements"

    system_id = Column(String, primary_key=True)
    org_id = Column(String, nullable=True, index=True)
    reason = Column(String, nullable=False)
    replaced_by = Column(String, nullable=True)
    last_day = Column(String, nullable=False)
    tasks_json = Column(Text, nullable=False, default="[]")
    retain_until = Column(String, nullable=False)
    retain_basis = Column(String, nullable=True)
    note = Column(Text, nullable=True)
    gate_snapshot_json = Column(Text, nullable=False, default="[]")
    retired_by = Column(String, nullable=False)
    retired_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    prev_seal = Column(String, nullable=True)
    seal = Column(String, nullable=False)


class GovernanceBiasAnalysis(Base):
    """A stored LLM-judge or advanced-bias analysis run against one AI system."""

    __tablename__ = "governance_bias_analyses"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # "llm-judge" or an advanced-bias method, e.g. "causal"
    inputs_json = Column(Text, nullable=False, default="{}")  # summary of what was analysed, not the raw rows
    result_json = Column(Text, nullable=False, default="{}")
    verdict = Column(String, nullable=False)  # "pass", "fail" or "insufficient"
    severity = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceRisk(Base):
    """Risk record linked to an AI system."""

    __tablename__ = "governance_risks"

    id = Column(String, primary_key=True, default=_new_id)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    severity = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")
    description = Column(Text, nullable=False, default="")
    mitigation = Column(Text, nullable=False, default="")
    likelihood = Column(String, nullable=False, default="possible")
    risk_score = Column(REAL, nullable=False, default=0.0)
    source = Column(String, nullable=False, default="manual")
    categories_json = Column(Text, nullable=False, default="[]")
    metadata_json = Column(Text, nullable=False, default="{}")
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    ai_system = relationship("GovernanceAISystem", back_populates="risks")

    def __repr__(self) -> str:
        return f"<GovernanceRisk(id={self.id}, title={self.title})>"


class GovernanceRemediationTask(Base):
    """Remediation task tied to an AI system."""

    __tablename__ = "governance_remediation_tasks"

    id = Column(String, primary_key=True, default=_new_id)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="")
    source_type = Column(String, nullable=False)
    source_id = Column(String, nullable=False)
    linked_risk_ids_json = Column(Text, nullable=False, default="[]")
    owner = Column(String, nullable=True)
    priority = Column(String, nullable=False, default="medium")
    due_date = Column(String, nullable=True)
    status = Column(String, nullable=False, default="open")
    retest_required = Column(Integer, nullable=False, default=0)
    retest_status = Column(String, nullable=False, default="not_started")
    notes = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    # Relationships
    ai_system = relationship("GovernanceAISystem", back_populates="remediation_tasks")

    def __repr__(self) -> str:
        return f"<GovernanceRemediationTask(id={self.id}, title={self.title})>"


class GovernanceAuditReport(Base):
    """Generated audit reports with config snapshot and export history."""

    __tablename__ = "governance_audit_reports"

    id = Column(String, primary_key=True, default=_new_id)
    workspace_id = Column(String, ForeignKey("governance_workspaces.id"), nullable=True, index=True)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=True)
    report_type = Column(String, nullable=False)  # compliance | bias | governance
    title = Column(String, nullable=False)
    generated_by = Column(String, nullable=True)
    config_json = Column(Text, nullable=True)  # JSON: frameworks, date_range, sections
    data_json = Column(Text, nullable=True)  # Full snapshot of report data at generation time
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    # Role reports (report_type "role:<role>"): org-wide when system_id is null, sealed when a person approves them.
    org_id = Column(String, nullable=True, index=True)
    sha256 = Column(String, nullable=True)  # of the canonical {model, narrative}
    narrative = Column(Text, nullable=True)  # the page-one summary as the approver left it
    approved_by = Column(String, nullable=True)
    approved_at = Column(String, nullable=True)

    __table_args__ = (
        Index("idx_governance_audit_reports_system_id", "system_id"),
        Index("idx_governance_audit_reports_type", "report_type"),
    )

    def __repr__(self) -> str:
        return f"<GovernanceAuditReport(id={self.id}, type={self.report_type})>"


class GovernanceIntegration(Base):
    """A connected inventory source (MLflow registry, GitHub org) that discovers AI systems."""

    __tablename__ = "governance_integrations"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    kind = Column(String, nullable=False)  # a key of api.routes.integrations._CONNECTORS
    name = Column(String, nullable=False)
    config_json = Column(Text, nullable=False, default="{}")
    # New tokens are stored encrypted (src/api/routers/integrations.py: encrypt on save, decrypt on use); legacy plaintext values are tolerated
    token = Column(Text, nullable=True)
    last_synced_at = Column(String, nullable=True)
    last_sync_summary = Column(Text, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceIntegrationRun(Base):
    """One read of a connector (manual, scheduled or an upload): its monitoring history."""

    __tablename__ = "governance_integration_runs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    integration_id = Column(String, nullable=False, index=True)
    trigger = Column(String, nullable=False)  # manual | schedule | upload
    started_at = Column(String, nullable=False)
    finished_at = Column(String, nullable=False)
    status = Column(String, nullable=False)  # ok | failed
    found = Column(Integer, nullable=True)
    created = Column(Integer, nullable=True)
    updated = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    new_names_json = Column(Text, nullable=False, default="[]")
    steps_json = Column(Text, nullable=True)  # per step: found, created, off, a few samples


class GovernanceDiscoveredAsset(Base):
    """Something an integration found that may become a governed system."""

    __tablename__ = "governance_discovered_assets"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    integration_id = Column(String, ForeignKey("governance_integrations.id"), nullable=False, index=True)
    source = Column(String, nullable=False)  # the integration kind
    external_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    kind = Column(String, nullable=False)  # ml_model | llm_app | ai_assisted_dev | agent | ai_service | mcp_server
    metadata_json = Column(Text, nullable=False, default="{}")
    suggested_tier = Column(String, nullable=False, default="medium")
    suggested_stage = Column(String, nullable=False, default="onboard")
    status = Column(String, nullable=False, default="new")  # new | promoted | ignored
    system_id = Column(String, nullable=True)
    discovered_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    observed_at = Column(String, nullable=True)  # Only a source read can advance this.
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        Index("idx_governance_discovered_assets_ext", "integration_id", "external_id", unique=True),
    )


class GovernanceSourceFacts(Base):
    """Directory facts a sign-in source read on its last run: each person's team and whether they left."""

    __tablename__ = "governance_source_facts"

    integration_id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False, index=True)
    source = Column(String, nullable=False)
    facts_json = Column(Text, nullable=False, default="{}")
    read_at = Column(String, nullable=False)


class GovernanceDiscoverySplit(Base):
    """A discovered asset a person said is not part of the system it was merged into."""

    __tablename__ = "governance_discovery_splits"

    asset_id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False, index=True)
    split_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceOwnerCheck(Base):
    """A question sent to the likely owner of a discovered system. Only the link token's SHA-256 is stored."""

    __tablename__ = "governance_owner_checks"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    anchor_asset_id = Column(String, nullable=True, index=True)  # null for a check about something else (subject_type)
    email = Column(String, nullable=False)
    token_hash = Column(String, nullable=False, unique=True)
    expires_at = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False)
    answered_at = Column(String, nullable=True)
    answers_json = Column(Text, nullable=True)
    subject_type = Column(String, nullable=True)
    subject_id = Column(String, nullable=True, index=True)
    questions_json = Column(Text, nullable=True)


class FrameworkScopeDraft(Base):
    """The agent's draft of whether a framework applies to one system, and the person's decision on it."""

    __tablename__ = "framework_scope_drafts"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    framework_key = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    verdict = Column(String, nullable=False)  # in | out | unsure
    reason = Column(Text, nullable=False)
    confidence = Column(String, nullable=False)  # high | medium | low
    evidence_json = Column(Text, nullable=False, default="[]")
    model = Column(String, nullable=True)  # null when rules drafted it
    test_version = Column(String, nullable=False)
    drafted_at = Column(String, nullable=False)
    status = Column(String, nullable=False, default="draft")  # draft | confirmed | waiting_owner
    decided_verdict = Column(String, nullable=True)
    decided_by = Column(String, nullable=True)
    decided_at = Column(String, nullable=True)
    decided_reason = Column(Text, nullable=True)
    evidence_id = Column(String, nullable=True)
    owner_check_id = Column(String, nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "framework_key", "system_id", name="uq_framework_scope_draft"),)


class GovernanceDiscoveryDecision(Base):
    """What a person decided about a discovered system, with its conditions: the audit record."""

    __tablename__ = "governance_discovery_decisions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    anchor_asset_id = Column(String, nullable=False, index=True)
    decision = Column(String, nullable=False)  # approve | conditions | retire | link
    system_id = Column(String, nullable=True)
    risk_tier = Column(String, nullable=True)
    owner = Column(String, nullable=True)
    conditions_json = Column(Text, nullable=False, default="[]")
    members_json = Column(Text, nullable=False, default="[]")
    review_due = Column(String, nullable=True)
    decided_by = Column(String, nullable=True)
    decided_at = Column(String, nullable=False)


class GovernanceApprovedAiTool(Base):
    """An organisation's stance on a known AI service (catalog key): approved, approved for some teams, or not allowed."""

    __tablename__ = "governance_approved_ai_tools"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    service_key = Column(String, nullable=False)
    status = Column(String, nullable=False)  # approved | limited | not_allowed
    teams_json = Column(Text, nullable=False, default="[]")  # for limited: the teams it is approved for
    sso_required = Column(Boolean, nullable=False, default=False)  # company accounts sign in through SSO only
    tenant_ids_json = Column(Text, nullable=True)  # company workspace or organisation IDs, for proxy sign-in limits
    note = Column(Text, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False)

    __table_args__ = (
        Index("idx_governance_approved_ai_tools_org_service", "org_id", "service_key", unique=True),
    )


class GovernanceShadowState(Base):
    """What has happened to one Shadow AI finding: when it was first seen and whether a person handled it."""

    __tablename__ = "governance_shadow_states"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    finding_key = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")  # open | expected
    reason = Column(Text, nullable=True)
    first_seen = Column(String, nullable=False)
    last_seen = Column(String, nullable=False)
    nudged_at = Column(String, nullable=True)
    reviewed_at = Column(String, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False)

    __table_args__ = (
        Index("idx_governance_shadow_states_org_key", "org_id", "finding_key", unique=True),
    )


class GovernanceUnknownApp(Base):
    """An app or host the sources saw that the catalogue does not know but that looks like AI: when it was first
    and last seen, and what a person decided (added as a tool, counted as one, or not AI)."""

    __tablename__ = "governance_unknown_apps"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    app_key = Column(String, nullable=False)  # app:<normalised name> or host:<host>
    status = Column(String, nullable=False, default="open")  # open | added | counted | not_ai
    tool_key = Column(String, nullable=True)  # the tool it was added as or counted as
    first_seen = Column(String, nullable=False)
    last_seen = Column(String, nullable=False)
    decided_by = Column(String, nullable=True)
    decided_at = Column(String, nullable=True)

    __table_args__ = (Index("idx_governance_unknown_apps_org_key", "org_id", "app_key", unique=True),)


class GovernanceOrgTool(Base):
    """An AI tool one organisation added to its own catalogue, beside FairMind's."""

    __tablename__ = "governance_org_tools"

    key = Column(String, primary_key=True)  # org_<random>, never one of the catalogue's keys
    org_id = Column(String, nullable=False, index=True)
    label = Column(String, nullable=False)
    vendor = Column(String, nullable=True)
    category = Column(String, nullable=False)  # the catalogue's categories
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False)


class GovernanceOrgToolMatch(Base):
    """How one organisation's sources name a tool: an app name, bundle ID or host that means this service."""

    __tablename__ = "governance_org_tool_matches"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    service_key = Column(String, nullable=False)  # a catalogue key or one of the organisation's own tools
    match_kind = Column(String, nullable=False)  # name | bundle | host
    value = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False)

    __table_args__ = (Index("idx_governance_org_tool_matches_value", "org_id", "match_kind", "value", unique=True),)


class GovernanceShadowReading(Base):
    """FairMind's reading of one Shadow AI finding or story: what the organisation's model wrote, kept until the
    evidence it read changes (evidence_hash), so the model is called once per change, not per view."""

    __tablename__ = "governance_shadow_readings"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    subject_key = Column(String, nullable=False)  # a finding key, or story:<service>:<team>
    evidence_hash = Column(String, nullable=False)
    reading_json = Column(Text, nullable=False)
    model = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False)

    __table_args__ = (Index("idx_governance_shadow_readings_org_subject", "org_id", "subject_key", unique=True),)


class GovernanceLaptopReport(Base):
    """The latest report one laptop sent through the FairMind laptop script: AI apps, editor extensions, MCP
    server names and, per app, whether it is signed in with a work or personal account (never the address)."""

    __tablename__ = "governance_laptop_reports"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    integration_id = Column(String, nullable=False)
    device_key = Column(String, nullable=False)  # the serial number, or name and user without one
    report_json = Column(Text, nullable=False)
    received_at = Column(String, nullable=False)

    __table_args__ = (Index("idx_governance_laptop_reports_device", "integration_id", "device_key", unique=True),)


class GovernanceBrowserReport(Base):
    """The latest answers one browser sent through the FairMind browser extension: per AI site, whether the
    signed-in account is a company one (never the address), for the person device management named."""

    __tablename__ = "governance_browser_reports"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    integration_id = Column(String, nullable=False)
    browser_key = Column(String, nullable=False)  # person and browser
    report_json = Column(Text, nullable=False)
    received_at = Column(String, nullable=False)

    __table_args__ = (Index("idx_governance_browser_reports_browser", "integration_id", "browser_key", unique=True),)


class GovernanceAgentNode(Base):
    """One laptop enrolled with FairMind through osquery: its node key (hashed), what it is, when it last checked in."""

    __tablename__ = "governance_agent_nodes"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    integration_id = Column(String, nullable=False)
    node_key_hash = Column(String, nullable=False, unique=True)
    host_identifier = Column(String, nullable=True)
    serial = Column(String, nullable=True)
    name = Column(String, nullable=True)
    platform = Column(String, nullable=True)
    osquery_version = Column(String, nullable=True)
    console_user = Column(String, nullable=True)
    problem = Column(Text, nullable=True)  # the last error the agent reported, such as Endpoint Security not allowed
    models_json = Column(Text, nullable=True)  # the latest list of AI models downloaded on the laptop (edge models)
    accounts_json = Column(Text, nullable=True)  # per app and person: work or personal, as the laptop computed it
    enrolled_at = Column(String, nullable=False)
    last_seen = Column(String, nullable=False)


class GovernanceAgentEvent(Base):
    """Something the agent saw happen on a laptop: an AI app started. Kept for 30 days."""

    __tablename__ = "governance_agent_events"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    node_id = Column(String, nullable=False, index=True)
    kind = Column(String, nullable=False)  # app_started
    service = Column(String, nullable=True)
    detail_json = Column(Text, nullable=False)
    at = Column(String, nullable=False, index=True)
    delivered_at = Column(String, nullable=True)  # when the notifier showed the person its message


class GovernanceNotifierClient(Base):
    """The FairMind notifier on one laptop, in the person's session: its key (hashed) and which laptop it is."""

    __tablename__ = "governance_notifier_clients"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    key_hash = Column(String, nullable=False, unique=True)
    serial = Column(String, nullable=True)
    person = Column(String, nullable=True)  # the account the notifier runs as
    created_at = Column(String, nullable=False)
    last_seen = Column(String, nullable=False)


class PackInstall(Base):
    """An agentic pack an organization has switched on."""

    __tablename__ = "pack_installs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    pack_id = Column(String, nullable=False)
    installed_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        Index("idx_pack_installs_org_pack", "org_id", "pack_id", unique=True),
    )


class WorkflowRun(Base):
    """One execution of a pack workflow for an organization."""

    __tablename__ = "workflow_runs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workflow_id = Column(String, nullable=False, index=True)
    workflow_version = Column(String, nullable=False)
    ai_system_id = Column(String, nullable=True)
    status = Column(String, nullable=False, default="queued")  # queued | running | waiting | blocked | done | failed
    current_step = Column(String, nullable=True)
    approval_request_id = Column(String, nullable=True)
    started_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    finished_at = Column(String, nullable=True)


class WorkflowRunEvent(Base):
    """Append-only, hash-chained event of a workflow run."""

    __tablename__ = "workflow_run_events"

    id = Column(String, primary_key=True, default=_new_id)
    run_id = Column(String, nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    kind = Column(String, nullable=False)
    step_id = Column(String, nullable=True)
    payload_json = Column(Text, nullable=False, default="{}")
    canonical_json = Column(Text, nullable=False)
    prev_hash = Column(String, nullable=False)
    hash = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (
        Index("idx_workflow_run_events_run_seq", "run_id", "seq", unique=True),
    )


class WorkflowVersion(Base):
    """An organization's edited copy of a pack workflow: one draft, then numbered published versions."""

    __tablename__ = "workflow_versions"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    workflow_id = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="draft")  # draft | published
    base_version = Column(String, nullable=False)  # the version the draft started from
    steps_json = Column(Text, nullable=False)
    created_by = Column(String, nullable=True)
    updated_by = Column(String, nullable=True)
    published_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    published_at = Column(String, nullable=True)

    __table_args__ = (
        Index("idx_workflow_versions_org_wf_version", "org_id", "workflow_id", "version", unique=True),
    )


class SavedBoard(Base):
    """A board pinned from Ask FairMind: the question and the widget layout, private to one person in one organization."""

    __tablename__ = "saved_boards"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    question = Column(Text, nullable=False)
    board = Column(Text, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class SharedView(Base):
    """A sealed snapshot of an Ask FairMind board, shared read-only with named people or by link.

    data_json holds the responses of the GET paths the board reads, fetched on the server as the person who shared it;
    seal is the SHA-256 of the question, layout, data and sealed_at."""

    __tablename__ = "shared_views"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id = Column(String, nullable=False)
    user_id = Column(String, nullable=False)
    question = Column(Text, nullable=False)
    board = Column(Text, nullable=False)
    access = Column(String, nullable=False)  # named | link
    data_json = Column(Text, nullable=False)
    seal = Column(String, nullable=False)
    sealed_at = Column(String, nullable=False)
    expires_at = Column(String, nullable=False)
    revoked_at = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())

    __table_args__ = (Index("ix_shared_views_owner", "org_id", "user_id", "created_at"),)


class SharedViewReader(Base):
    """A person a shared view names, with their current one-time code (hash only) and how often they opened it."""

    __tablename__ = "shared_view_readers"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    view_id = Column(String, nullable=False)
    email = Column(String, nullable=False)
    code_hash = Column(String, nullable=True)
    code_expires_at = Column(String, nullable=True)
    code_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    opens = Column(Integer, nullable=False, default=0, server_default="0")
    last_opened_at = Column(String, nullable=True)

    __table_args__ = (Index("ix_shared_view_readers_view_email", "view_id", "email", unique=True),)


class LedgerEntry(Base):
    """One entry on an organisation's hash-chained ledger. Written only through ledger_service.append."""

    __tablename__ = "ledger_entries"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id = Column(String, nullable=False)
    seq = Column(Integer, nullable=False)
    kind = Column(String, nullable=False)
    subject_type = Column(String, nullable=False)
    subject_id = Column(String, nullable=False)
    actor = Column(String, nullable=True)
    payload_json = Column(Text, nullable=False)
    canonical_json = Column(Text, nullable=False)
    prev_hash = Column(String, nullable=False)
    hash = Column(String, nullable=False)
    created_at = Column(String, nullable=False)

    __table_args__ = (
        Index("ix_ledger_entries_org_seq", "org_id", "seq", unique=True),
        Index("ix_ledger_entries_subject", "org_id", "subject_type", "subject_id"),
    )


class OrgAIProvider(Base):
    """The model an organization brings for the packs agent: one per organization, key encrypted at rest."""

    __tablename__ = "org_ai_providers"

    org_id = Column(String, primary_key=True)
    provider = Column(String, nullable=False)
    model = Column(String, nullable=False, default="")
    fields_json = Column(Text, nullable=False, default="{}")  # baseUrl, endpoint or region, per provider
    api_key_enc = Column(Text, nullable=True)
    key_hint = Column(String, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    tested_ok = Column(Boolean, nullable=True)
    tested_at = Column(String, nullable=True)
    test_message = Column(String, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class OrgPlatformConnection(Base):
    """An organization's key for an agent platform it lets FairMind read for configuration audits, encrypted at rest."""

    __tablename__ = "org_platform_connections"

    org_id = Column(String, primary_key=True)
    platform = Column(String, primary_key=True)  # claude_managed_agents
    api_key_enc = Column(Text, nullable=False)
    key_hint = Column(String, nullable=True)
    tested_ok = Column(Boolean, nullable=True)
    tested_at = Column(String, nullable=True)
    test_message = Column(String, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceAISystemTarget(Base):
    """How FairMind calls an AI system for behaviour tests: one per system, auth encrypted at rest."""

    __tablename__ = "governance_ai_system_targets"

    system_id = Column(String, ForeignKey("governance_ai_systems.id"), primary_key=True)
    org_id = Column(String, nullable=False, index=True)
    kind = Column(String, nullable=False)  # openai (Chat Completions) or http (JSON in, JSON out)
    url = Column(String, nullable=False)
    fields_json = Column(Text, nullable=False, default="{}")  # model, systemPrompt, intendedUse, authHeader, requestTemplate, responsePath
    auth_enc = Column(Text, nullable=True)
    auth_hint = Column(String, nullable=True)
    tested_ok = Column(Boolean, nullable=True)
    tested_at = Column(String, nullable=True)
    test_message = Column(String, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceEvaluationJob(Base):
    """A behaviour test running in the background, so progress can be read while it calls the system under test."""

    __tablename__ = "governance_evaluation_jobs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False)
    evaluation_id = Column(String, nullable=False)
    status = Column(String, nullable=False, default="running")  # running | done | failed
    phase = Column(String, nullable=True)
    done = Column(Integer, nullable=False, default=0)
    total = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    evidence_id = Column(String, nullable=True)
    # Nullable for legacy jobs whose executor never promised heartbeats.
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceEvidencePack(Base):
    """An inspection pack: a frozen, hashed manifest of chosen systems and frameworks.

    ``manifest_hash`` is SHA-256 over the canonical manifest bytes, so anyone holding the
    JSON can recompute it. Only the SHA-256 of the auditor share token is stored.
    """

    __tablename__ = "governance_evidence_packs"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    title = Column(String, nullable=False)
    frameworks_json = Column(Text, nullable=False, default="[]")
    system_ids_json = Column(Text, nullable=False, default="[]")
    manifest_json = Column(Text, nullable=False)
    manifest_hash = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    share_token_hash = Column(String, nullable=True)
    share_expires_at = Column(String, nullable=True)


class SystemDataSource(Base):
    """Data the release autopilot may re-run on: a kept upload or an https URL, one per system and purpose.

    The columns and protected attributes come from a person-confirmed fairness run (``basis_evidence_id``),
    so an agent run never chooses what to test.
    """

    __tablename__ = "system_data_sources"
    __table_args__ = (UniqueConstraint("system_id", "purpose", name="uq_system_data_source_purpose"),)

    id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False)
    purpose = Column(String, nullable=False)  # fairness | monitoring
    kind = Column(String, nullable=False)  # upload | url
    url = Column(Text, nullable=True)
    file_name = Column(String, nullable=True)
    content = Column(LargeBinary, nullable=True)  # ponytail: kept uploads in Postgres (25 MB cap); move to the artifact store if they grow
    sha256 = Column(String, nullable=True)
    mapping_json = Column(Text, nullable=False, default="{}")
    basis_evidence_id = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class SystemAutopilot(Base):
    """Whether the release autopilot runs a system's measurable route steps: off, ask (a person runs each) or run."""

    __tablename__ = "system_autopilot"

    system_id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False, index=True)
    mode = Column(String, nullable=False, default="off")
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    last_run_at = Column(String, nullable=True)


class AutopilotEvent(Base):
    """One thing the autopilot did or could not do for a system: the trace shown beside its route."""

    __tablename__ = "autopilot_events"
    __table_args__ = (Index("ix_autopilot_events_system_created", "system_id", "created_at"),)

    id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, nullable=False)
    check_key = Column(String, nullable=False)
    action = Column(String, nullable=False)
    status = Column(String, nullable=False)  # done | failed
    detail = Column(Text, nullable=True)
    evidence_id = Column(String, nullable=True)
    actor = Column(String, nullable=False)  # who started it: "autopilot" on a schedule, else the person
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernancePlan(Base):
    """An organisation's governance plan: what discovery learned, the frameworks it chose, and the last task snapshot.

    The tasks themselves are recomputed from the catalogue crosswalk and the estate on every read; the snapshot only
    lets a read say what changed since the last one.
    """

    __tablename__ = "governance_plans"

    org_id = Column(String, primary_key=True)
    status = Column(String, nullable=False, default="discovery")  # discovery | active
    profile_json = Column(Text, nullable=False, default="{}")  # key -> {value, source, basis}
    transcript_json = Column(Text, nullable=False, default="[]")  # the discovery conversation
    snapshot_json = Column(Text, nullable=False, default="{}")  # task key -> state at the last read
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class PlanTaskOverride(Base):
    """A person's choices on one plan task: the owner they assigned and a note."""

    __tablename__ = "plan_task_overrides"

    org_id = Column(String, primary_key=True)
    task_key = Column(String, primary_key=True)
    owner = Column(String, nullable=True)
    note = Column(Text, nullable=True)
    updated_by = Column(String, nullable=True)
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class PlanAttestation(Base):
    """A person states an organisation-level control is in place, with a reference; it counts as attested, not measured."""

    __tablename__ = "plan_attestations"
    __table_args__ = (Index("ix_plan_attestations_org_task", "org_id", "task_key"),)

    id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False)
    task_key = Column(String, nullable=False)
    statement = Column(Text, nullable=False)
    reference = Column(Text, nullable=True)
    attested_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class PlanChange(Base):
    """What changed in an organisation's plan between two reads: tasks added, closed or proven, and why."""

    __tablename__ = "plan_changes"
    __table_args__ = (Index("ix_plan_changes_org_created", "org_id", "created_at"),)

    id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False)
    summary = Column(Text, nullable=False)
    detail_json = Column(Text, nullable=False, default="{}")
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class ServiceRecord(Base):
    """A JSON record kept for a service that has no table of its own (settings, monitoring, evidence, history)."""

    __tablename__ = "service_records"
    __table_args__ = (
        UniqueConstraint("namespace", "record_key", name="uq_service_records_namespace_key"),
        Index("ix_service_records_namespace_scope_created", "namespace", "scope", "created_at"),
    )

    id = Column(String, primary_key=True, default=_new_id)
    namespace = Column(String(64), nullable=False)
    record_key = Column(String(255), nullable=False)
    scope = Column(String(255), nullable=True)  # the owning user or organisation, when there is one
    payload_json = Column(Text, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class OrgTask(Base):
    """A piece of work assigned to a person in an organisation, about a system, requirement or finding."""

    __tablename__ = "org_tasks"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    number = Column(Integer, nullable=False)  # per organisation, shown as "Task 24"
    title = Column(String(300), nullable=False)
    description = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, default="open")  # open | in_progress | blocked | done
    priority = Column(String(10), nullable=False, default="medium")  # high | medium | low
    assignee_user_id = Column(String, nullable=True, index=True)
    # An AI agent instead of a person: the agent key and the action it runs (tasks.AGENTS).
    assignee_agent = Column(String(40), nullable=True)
    agent_action = Column(String(60), nullable=True)
    created_by = Column(String, nullable=False)
    due_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    subject_type = Column(String(30), nullable=False, default="none")  # requirement | system | finding | source | none
    subject_id = Column(String(300), nullable=True)
    subject_label = Column(String(300), nullable=True)
    system_id = Column(String, nullable=True, index=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    completed_at = Column(String, nullable=True)
    # The due date each reminder was last sent for, so a new due date gets reminded again.
    soon_reminded_for = Column(String(10), nullable=True)
    overdue_reminded_for = Column(String(10), nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "number", name="uq_org_tasks_number"),)


class OrgTaskComment(Base):
    __tablename__ = "org_task_comments"

    id = Column(String, primary_key=True, default=_new_id)
    task_id = Column(String, ForeignKey("org_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    org_id = Column(String, nullable=False, index=True)
    author_user_id = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class OrgTaskEvent(Base):
    """What happened to a task: created, assigned, status, due date or priority changed."""

    __tablename__ = "org_task_events"

    id = Column(String, primary_key=True, default=_new_id)
    task_id = Column(String, ForeignKey("org_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    org_id = Column(String, nullable=False, index=True)
    actor_user_id = Column(String, nullable=False)
    kind = Column(String(20), nullable=False)
    detail_json = Column(Text, nullable=False, default="{}")
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceAgentTrace(Base):
    """One run of an AI system or agent, as its own code reported it; see api/routes/agent_traces.py."""

    __tablename__ = "governance_agent_traces"
    __table_args__ = (
        UniqueConstraint("system_id", "trace_id", name="uq_governance_agent_traces_system_trace"),
        Index("ix_governance_agent_traces_system_received", "system_id", "received_at"),
    )

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=False)
    trace_id = Column(String, nullable=False)  # the caller's id for the run
    name = Column(String, nullable=True)
    status = Column(String, nullable=False, default="running")  # running, ok or error
    input = Column(Text, nullable=True)
    output = Column(Text, nullable=True)
    rationale = Column(Text, nullable=True)  # the reason the system stated for the whole run; not checked
    started_at = Column(String, nullable=True)
    ended_at = Column(String, nullable=True)
    expected_calls = Column(Text, nullable=True)  # JSON list of {tool, args} a test run should make, in order (EV-TST-06)
    cost = Column(Float, nullable=True)  # what the whole run cost, in the units the organisation records (EV-MON-05)
    truncated = Column(Boolean, nullable=False, default=False)
    received_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())
    updated_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class GovernanceAgentTraceStep(Base):
    """One step of a trace: a model call, tool call, retrieval, memory read or write, or decision."""

    __tablename__ = "governance_agent_trace_steps"

    trace_pk = Column(String, ForeignKey("governance_agent_traces.id"), primary_key=True)
    step_id = Column(String, primary_key=True)  # the caller's id, so a re-sent step updates
    org_id = Column(String, nullable=False, index=True)
    parent_id = Column(String, nullable=True)
    seq = Column(Integer, nullable=False)  # arrival order within the trace
    kind = Column(String, nullable=False)
    name = Column(String, nullable=False, default="")
    input = Column(Text, nullable=True)
    output = Column(Text, nullable=True)
    rationale = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="ok")
    error = Column(Text, nullable=True)
    started_at = Column(String, nullable=True)
    ended_at = Column(String, nullable=True)
    cost = Column(Float, nullable=True)  # what the step cost, in the run's units


class GovernanceTraceExplanation(Base):
    """The latest explanation of one live run: drivers, reason check and flip (eval_engines/explain.py)."""

    __tablename__ = "governance_trace_explanations"
    __table_args__ = (UniqueConstraint("system_id", "trace_id", name="uq_governance_trace_explanations_system_trace"),)

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    system_id = Column(String, ForeignKey("governance_ai_systems.id"), nullable=False)
    trace_id = Column(String, nullable=False)
    evidence_id = Column(String, nullable=True)  # the evaluation run it came from; None when a person explained the run alone
    result_json = Column(Text, nullable=False)
    created_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False)


class GovernanceEvaluationReview(Base):
    """A person's decision on one flagged item of a catalogue run that awaits review (eval_engines.common.REVIEW_DECISIONS).
    Append-only: a later review of the same item supersedes an earlier one."""

    __tablename__ = "governance_evaluation_reviews"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    evidence_id = Column(String, ForeignKey("governance_evidence.id"), nullable=False, index=True)
    item = Column(String(500), nullable=False)
    decision = Column(String(20), nullable=False)
    note = Column(Text, nullable=False)
    reviewed_by = Column(String, nullable=False)
    created_at = Column(String, nullable=False)


class ReleaseAnnouncement(Base):
    """A release emailed to the people who asked for release emails; one row per release, so it goes out once."""

    __tablename__ = "release_announcements"

    tag = Column(String, primary_key=True)
    sent_by = Column(String, nullable=False)
    sent_at = Column(String, nullable=False)
    recipients = Column(Integer, nullable=False, default=0)


class InternalAudit(Base):
    """An internal audit programme (ISO/IEC 42001 clause 9.2); see api/routers/internal_audits.py."""

    __tablename__ = "internal_audits"

    id = Column(String, primary_key=True, default=_new_id)
    org_id = Column(String, nullable=False, index=True)
    title = Column(String, nullable=False)
    framework_key = Column(String, nullable=False)
    period_start = Column(String, nullable=True)
    period_end = Column(String, nullable=True)
    fieldwork_start = Column(String, nullable=True)
    fieldwork_end = Column(String, nullable=True)
    lead_auditor_id = Column(String, nullable=False)
    plan_filename = Column(String, nullable=True)
    plan_sha256 = Column(String, nullable=True)
    plan_approved_by = Column(String, nullable=True)
    plan_approved_at = Column(String, nullable=True)
    unmatched_lines = Column(Text, nullable=False, default="[]")  # JSON: plan values that matched nothing
    status = Column(String, nullable=False, default="planning")  # planning, fieldwork or issued
    issued_by = Column(String, nullable=True)
    issued_at = Column(String, nullable=True)
    trace_head = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(String, nullable=False, default=lambda: _utc_now().isoformat())


class InternalAuditArea(Base):
    """One area of the audit plan, with its auditor and process owner."""

    __tablename__ = "internal_audit_areas"

    id = Column(String, primary_key=True, default=_new_id)
    audit_id = Column(String, ForeignKey("internal_audits.id"), nullable=False, index=True)
    org_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    clauses = Column(Text, nullable=False, default="[]")  # JSON list
    system_ids = Column(Text, nullable=False, default="[]")  # JSON list
    process_owner = Column(String, nullable=True)  # an email or a user id
    auditor_id = Column(String, nullable=True)
    status = Column(String, nullable=False, default="fieldwork")  # fieldwork, sent_to_lead or accepted


class InternalAuditCheck(Base):
    """One clause audited on one AI system, and the auditor's conclusion."""

    __tablename__ = "internal_audit_checks"

    id = Column(String, primary_key=True, default=_new_id)
    audit_id = Column(String, ForeignKey("internal_audits.id"), nullable=False, index=True)
    area_id = Column(String, ForeignKey("internal_audit_areas.id"), nullable=False, index=True)
    org_id = Column(String, nullable=False)
    clause = Column(String, nullable=False)
    system_id = Column(String, nullable=False)
    question = Column(Text, nullable=True)
    assistant_summary = Column(Text, nullable=True)
    evidence = Column(Text, nullable=False, default="[]")  # JSON list of {kind, ref, text, found}
    cell_state = Column(String, nullable=True)
    suggested_grade = Column(String, nullable=True)
    suggested_basis = Column(Text, nullable=True)
    grade = Column(String, nullable=True)  # conformity, observation, minor_nc or major_nc; set by the auditor
    statement = Column(Text, nullable=True)
    override_reason = Column(Text, nullable=True)
    concluded_by = Column(String, nullable=True)
    concluded_at = Column(String, nullable=True)
    owner_check_id = Column(String, nullable=True)
    remediation_task_id = Column(String, nullable=True)


class InternalAuditEvent(Base):
    """One link of an audit's hash chain."""

    __tablename__ = "internal_audit_events"

    audit_id = Column(String, ForeignKey("internal_audits.id"), primary_key=True)
    seq = Column(Integer, primary_key=True)
    kind = Column(String, nullable=False)
    actor = Column(String, nullable=True)
    payload = Column(Text, nullable=False, default="{}")
    prev_hash = Column(String, nullable=False)
    hash = Column(String, nullable=False)
    created_at = Column(String, nullable=False)
