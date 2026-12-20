"""
Database models for AI BOM system
"""

from sqlalchemy import BigInteger, Column, String, Integer, Float, DateTime, Text, JSON, ForeignKey, Enum, Boolean, UUID, UniqueConstraint
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator
from sqlalchemy.sql import func
import enum
import uuid

from .connection import Base


class TextUUID(TypeDecorator):
    """A user id kept as text on Postgres, where users.id is varchar; binds str(value) and returns it as stored."""

    impl = String
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(String() if dialect.name == "postgresql" else UUID())

    def process_bind_param(self, value, dialect):
        if dialect.name != "postgresql":
            return value
        return None if value is None else str(value)


class UserId(TypeDecorator):
    """users.id and the columns that reference it.

    On Postgres the column is VARCHAR(255): migration 001 created users.id that
    way and every reference to it is varchar, so a database built from these
    models matches production and its foreign keys can be created. Values still
    come back as uuid.UUID, as they did when this column was declared UUID.
    """

    impl = UUID
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(String(255) if dialect.name == "postgresql" else UUID())

    def process_bind_param(self, value, dialect):
        if dialect.name == "postgresql" and value is not None:
            return str(value)
        return value

    def process_result_value(self, value, dialect):
        if dialect.name == "postgresql" and isinstance(value, str):
            try:
                return uuid.UUID(value)
            except ValueError:
                return value  # an id written outside the app; return it as stored
        return value

class RiskLevel(enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

class ComplianceStatus(enum.Enum):
    COMPLIANT = "compliant"
    NON_COMPLIANT = "non_compliant"
    PENDING = "pending"
    UNDER_REVIEW = "under_review"

class ComponentType(enum.Enum):
    MODEL = "model"
    DATASET = "dataset"
    FRAMEWORK = "framework"
    LIBRARY = "library"
    INFRASTRUCTURE = "infrastructure"
    TOOL = "tool"

class AIBOMDocument(Base):
    """AI BOM Document model"""
    __tablename__ = "ai_bom_documents"
    
    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False)
    version = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    project_name = Column(String, nullable=False)
    organization = Column(String, nullable=False)
    overall_risk_level = Column(Enum(RiskLevel), nullable=False)
    overall_compliance_status = Column(Enum(ComplianceStatus), nullable=False)
    total_components = Column(Integer, default=0)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())
    tags = Column(JSON, default=list)
    risk_assessment = Column(JSON, default=dict)
    compliance_report = Column(JSON, default=dict)
    recommendations = Column(JSON, default=list)
    
    # Layer data
    data_layer = Column(JSON, default=dict)
    model_development_layer = Column(JSON, default=dict)
    infrastructure_layer = Column(JSON, default=dict)
    deployment_layer = Column(JSON, default=dict)
    monitoring_layer = Column(JSON, default=dict)
    security_layer = Column(JSON, default=dict)
    compliance_layer = Column(JSON, default=dict)
    
    # Relationships
    components = relationship("AIBOMComponent", back_populates="document", cascade="all, delete-orphan")
    analyses = relationship("AIBOMAnalysis", back_populates="document", cascade="all, delete-orphan")

class AIBOMComponent(Base):
    """AI BOM Component model"""
    __tablename__ = "ai_bom_components"
    
    id = Column(String, primary_key=True, index=True)
    bom_id = Column(String, ForeignKey("ai_bom_documents.id"), nullable=False)
    name = Column(String, nullable=False)
    type = Column(Enum(ComponentType), nullable=False)
    version = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    vendor = Column(String)
    license = Column(String)
    risk_level = Column(Enum(RiskLevel), nullable=False)
    compliance_status = Column(Enum(ComplianceStatus), nullable=False)
    dependencies = Column(JSON, default=list)
    component_metadata = Column(JSON, default=dict)
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())
    
    # Relationships
    document = relationship("AIBOMDocument", back_populates="components")

class AIBOMAnalysis(Base):
    """AI BOM Analysis model"""
    __tablename__ = "ai_bom_analyses"
    
    id = Column(String, primary_key=True, index=True)
    bom_id = Column(String, ForeignKey("ai_bom_documents.id"), nullable=False)
    analysis_type = Column(String, nullable=False)
    risk_score = Column(Float, nullable=False)
    compliance_score = Column(Float, nullable=False)
    security_score = Column(Float, nullable=False)
    performance_score = Column(Float, nullable=False)
    cost_analysis = Column(JSON, default=dict)
    recommendations = Column(JSON, default=list)
    created_at = Column(DateTime, default=func.now())
    
    # Relationships
    document = relationship("AIBOMDocument", back_populates="analyses")

class ComplianceSchedule(Base):
    """Compliance Report Schedule model"""
    __tablename__ = "compliance_schedules"

    id = Column(String, primary_key=True)
    framework = Column(String, nullable=False) # e.g., "EU_AI_ACT", "GDPR"
    frequency = Column(String, nullable=False) # "daily", "weekly", "monthly"
    recipients = Column(JSON, nullable=False)  # List of email strings
    filters = Column(JSON, default=dict)       # Filtering criteria for the report
    description = Column(Text, nullable=True)
    updated_at = Column(DateTime, nullable=True)
    last_run = Column(DateTime, nullable=True)
    next_run = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=func.now())
    org_id = Column(String, nullable=True, index=True)  # owning organisation; NULL rows are invisible to every tenant

class ComplianceViolation(Base):
    """Compliance Violation model"""
    __tablename__ = "compliance_violations"

    id = Column(String, primary_key=True)
    model_id = Column(String, nullable=True, index=True)
    framework = Column(String, nullable=False)
    violation_type = Column(String, nullable=False)
    severity = Column(String, nullable=False) # "low", "medium", "high", "critical"
    description = Column(Text, nullable=True)
    detected_at = Column(DateTime, default=func.now())
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_by = Column(String, nullable=True)
    acknowledgement_note = Column(Text, nullable=True)
    resolved = Column(Boolean, default=False)
    resolved_at = Column(DateTime, nullable=True)
    org_id = Column(String, nullable=True, index=True)  # owning organisation; NULL rows are invisible to every tenant


class ComplianceReport(Base):
    """One certificate generated by a compliance schedule."""
    __tablename__ = "compliance_reports"

    id = Column(String, primary_key=True)
    org_id = Column(String, nullable=False)
    framework = Column(String, nullable=False)
    schedule_id = Column(String, nullable=True)
    # Keep the identity shown on the PDF even if the system is renamed or removed.
    system_id = Column(String, nullable=True)
    system_name = Column(String, nullable=True)
    overall_score = Column(Float, nullable=False)
    status = Column(String, nullable=False)
    report_type = Column(String, nullable=False)
    file_path = Column(Text, nullable=False)
    file_size = Column(BigInteger, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class User(Base):
    """User model for persistent user storage with Authentik integration"""
    __tablename__ = "users"

    id = Column(UserId, primary_key=True, default=uuid.uuid4, index=True)
    authentik_id = Column(String, unique=True, index=True, nullable=True)  # Authentik user UUID
    email = Column(String, unique=True, index=True, nullable=False)
    username = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=True)

    # Roles and permissions from Authentik
    roles = Column(JSON, default=list)  # ["admin", "analyst", "viewer"]
    groups = Column(JSON, default=list)  # Authentik groups
    permissions = Column(JSON, default=list)  # Computed permissions

    # Password sign-in (config.auth reads these; the register route writes them).
    # Present in the Postgres schema already; declared here so databases built
    # from this model carry the same columns.
    role = Column(String(50), nullable=True)
    password_hash = Column(String(255), nullable=True)

    # Account status
    is_active = Column(Boolean, default=True)
    is_verified_email = Column(Boolean, default=False)
    # Bumped to end every session of this user; refresh tokens carry the value they were issued at.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    # Set from the unsubscribe link in a task reminder email; assignment notices still go out.
    task_reminders_off = Column(Boolean, nullable=True)
    # What's new: the latest release tag this person opened, and whether they asked for release emails (off unless set).
    seen_release = Column(String(64), nullable=True)
    release_emails = Column(Boolean, nullable=True)

    # Organization relationships
    # organizations.owner_id points back at users, so these two keys are added after both tables exist (use_alter).
    primary_org_id = Column(UUID, ForeignKey('organizations.id', use_alter=True), nullable=True, index=True)
    org_id = Column(UUID, ForeignKey('organizations.id', use_alter=True), nullable=True, index=True)

    # Audit trail
    created_at = Column(DateTime, default=func.now(), index=True)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())
    last_login = Column(DateTime, nullable=True)
    last_ip = Column(String, nullable=True)

    # Synchronization with Authentik
    last_sync = Column(DateTime, default=func.now())
    authentik_data = Column(JSON, default=dict)  # Store full Authentik user object

    # Relationships
    audit_logs = relationship("AuditLog", back_populates="user", cascade="all, delete-orphan")
    primary_organization = relationship("Organization", foreign_keys=[primary_org_id], back_populates="primary_users")
    # org_members carries two foreign keys to users (user_id and invited_by), so
    # the join has to be spelled out; without it configuring the mappers raises
    # AmbiguousForeignKeysError as soon as any mapped class is instantiated.
    organizations = relationship(
        "Organization",
        secondary="org_members",
        primaryjoin="User.id == OrganizationMember.user_id",
        secondaryjoin="Organization.id == OrganizationMember.org_id",
        back_populates="users",
        # Only OrganizationMember writes org_members, including role and inviter.
        viewonly=True,
    )


class ApiKey(Base):
    """A key minted at POST /api/v1/auth/api-keys, as migrations/001_initial_schema.sql
    created the table. Only a SHA-256 of the key is kept; config.auth accepts a key
    while its row exists and its user is active."""
    __tablename__ = "api_keys"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id = Column(String(255), primary_key=True)
    user_id = Column(UserId, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    key_hash = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used = Column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """Audit Log model for tracking user actions and compliance.

    The live table's shape (migrations/001_initial_schema.sql plus 019's org_id),
    so a table created from this model takes AuditLoggingMiddleware's inserts.
    """
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(UserId, ForeignKey("users.id"), nullable=True, index=True)
    org_id = Column(String, nullable=True, index=True)  # organisation the request acted in
    action = Column(String, nullable=False, index=True)  # "login", "export_report", "create_model", etc.
    resource_type = Column(String, nullable=True, index=True)  # "report", "model", "compliance_check"
    resource_id = Column(String, nullable=True, index=True)

    # Additional context
    details = Column(JSON, default=dict)
    # Match 001_initial_schema. Psycopg binds even a missing address as a typed parameter.
    ip_address = Column(String().with_variant(INET(), "postgresql"), nullable=True)
    user_agent = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    # Relationships
    user = relationship("User", back_populates="audit_logs")


class ComplianceRemediationPlan(Base):
    """Compliance Remediation Plan model for tracking remediation workflows"""
    __tablename__ = "compliance_remediation_plans"

    id = Column(String, primary_key=True)
    framework = Column(String, nullable=False, index=True)  # Compliance framework
    gap_id = Column(String, nullable=False, index=True)  # ID of the compliance gap
    gap_description = Column(String, nullable=False)  # Description of the gap
    model_id = Column(String, nullable=True, index=True)  # Optional model reference

    # Remediation details
    severity = Column(String, nullable=False)  # "critical", "high", "medium", "low"
    remediation_steps = Column(JSON, nullable=False)  # List of remediation steps
    estimated_effort_hours = Column(Float, nullable=True)  # Estimated effort in hours

    # Legal and compliance references
    legal_citations = Column(JSON, default=list)  # List of law/regulation citations
    success_criteria = Column(JSON, default=list)  # Criteria for successful remediation

    # Plan metadata
    generated_by = Column(String, default="ai")  # "ai" or "manual"
    generated_at = Column(DateTime, default=func.now(), index=True)

    # Tracking
    status = Column(String, default="pending")  # "pending", "in_progress", "completed"
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    # Implementation evidence
    evidence_links = Column(JSON, default=list)  # Links to evidence of remediation
    notes = Column(String, nullable=True)  # Additional notes

    # Timestamps
    created_at = Column(DateTime, default=func.now(), index=True)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())




# Organization RBAC Models

class Organization(Base):
    """Organization model representing a company/entity with users and resources.

    Organizations are the top-level container for multi-tenancy. Each organization
    has an owner, members with different roles, and can define custom roles.
    """
    __tablename__ = "organizations"

    id = Column(UUID, primary_key=True, default=uuid.uuid4, index=True)
    name = Column(String(255), nullable=False)
    slug = Column(String(255), nullable=False, unique=True, index=True)
    domain = Column(String(255), nullable=True)
    owner_id = Column(UserId, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    is_active = Column(Boolean, default=True, index=True)
    org_metadata = Column("metadata", JSON, default=dict)  # "metadata" is reserved on declarative models

    created_at = Column(DateTime, default=func.now(), index=True)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    # Relationships
    members = relationship("OrganizationMember", back_populates="organization", cascade="all, delete-orphan")
    invitations = relationship("OrganizationInvitation", back_populates="organization", cascade="all, delete-orphan")
    roles = relationship("OrganizationRole", back_populates="organization", cascade="all, delete-orphan")
    audit_logs = relationship("OrganizationAuditLog", back_populates="organization", cascade="all, delete-orphan")
    primary_users = relationship("User", foreign_keys="User.primary_org_id", back_populates="primary_organization")
    users = relationship(
        "User",
        secondary="org_members",
        primaryjoin="Organization.id == OrganizationMember.org_id",
        secondaryjoin="User.id == OrganizationMember.user_id",
        back_populates="organizations",
        viewonly=True,
    )


class OrganizationMember(Base):
    """Organization member model mapping users to organizations with roles.

    Tracks membership status, roles, and join dates for audit purposes.
    """
    __tablename__ = "org_members"

    id = Column(UUID, primary_key=True, default=uuid.uuid4, index=True)
    org_id = Column(UUID, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(TextUUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(50), nullable=False, default="member", index=True)
    status = Column(String(50), nullable=False, default="active", index=True)
    invited_by = Column(TextUUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    joined_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=func.now())

    # Ensure one user per org (composite unique constraint handled at DB level)

    # Relationships
    organization = relationship("Organization", back_populates="members")
    user = relationship("User", foreign_keys=[user_id])
    inviter = relationship("User", foreign_keys=[invited_by])


class OrganizationDomain(Base):
    """An email domain an organisation owns: sign-ups from it are routed to the org's admins, not a new org."""

    __tablename__ = "org_domains"

    id = Column(UUID, primary_key=True, default=uuid.uuid4)
    org_id = Column(UUID, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    domain = Column(String(253), nullable=False, unique=True)  # lower case, no leading @
    verified_via = Column(String(30), nullable=False)  # owner_email | platform_admin
    added_by = Column(TextUUID, nullable=True)
    created_at = Column(DateTime, default=func.now())


class OrganizationInvitation(Base):
    """Organization invitation model for pending member invitations.

    Tracks invitations sent to email addresses with expiration and status.
    """
    __tablename__ = "org_invitations"

    id = Column(UUID, primary_key=True, default=uuid.uuid4, index=True)
    org_id = Column(UUID, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String(255), nullable=False, index=True)
    role = Column(String(50), nullable=False, default="member")
    token = Column(String(255), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    status = Column(String(50), nullable=False, default="pending", index=True)
    invited_by = Column(TextUUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    accepted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=func.now())

    # Relationships
    organization = relationship("Organization", back_populates="invitations")
    inviter = relationship("User", foreign_keys=[invited_by])


class OrganizationRole(Base):
    """Custom role model for organization-level permissions.

    Organizations can define custom roles with specific permissions.
    System roles (admin, member, viewer) are marked as such.
    """
    __tablename__ = "org_roles"

    id = Column(UUID, primary_key=True, default=uuid.uuid4, index=True)
    org_id = Column(UUID, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False, index=True)
    description = Column(Text, nullable=True)
    permissions = Column(JSON, nullable=False, default=list)
    is_system_role = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    # Relationships
    organization = relationship("Organization", back_populates="roles")


class OrganizationAuditLog(Base):
    """Organization audit log model for tracking org-level changes.

    Logs all changes to organization membership, roles, and settings
    for compliance and security auditing.
    """
    __tablename__ = "org_audit_logs"

    id = Column(UUID, primary_key=True, default=uuid.uuid4, index=True)
    org_id = Column(UUID, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(UserId, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action = Column(String(100), nullable=False, index=True)
    resource_type = Column(String(50), nullable=True)
    resource_id = Column(UUID, nullable=True)
    changes = Column(JSON, default=dict)
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="success")
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=func.now(), index=True)

    # Relationships
    organization = relationship("Organization", back_populates="audit_logs")
    user = relationship("User")



class RefreshToken(Base):
    """One row per issued browser refresh token, for rotation and reuse detection.

    Each refresh marks its token used and issues a new one; a token presented
    again after use means someone else holds it, so every session of that user
    ends (config.auth.AuthManager.refresh_session).
    """
    __tablename__ = "refresh_tokens"

    jti = Column(String(64), primary_key=True)
    user_id = Column(String, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
