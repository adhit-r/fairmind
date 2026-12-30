"""
AI Governance endpoints (Phase 1 MVP)

Provides practical governance primitives:
- Policy management
- Approval workflows and requests
- Evidence collection and linking
- Basic framework/controls discovery for UI contracts
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import bindparam, select, text
from sqlalchemy.orm import Session

from config.auth import TokenData, UserRole, get_current_active_user
from config.settings import settings

logger = logging.getLogger(__name__)
from database.connection import get_db
from database.models import OrganizationMember
from src.application.services.plan_assignment_service import ensure_plan_assignments
from src.application.services.risk_review import pending_review, proposal_id
from src.application.services.governance_assurance_service import (
    GovernanceAssuranceService,
    OrgMembership,
    member_user_matches,
)
from src.application.services.fairness_run_service import ATTESTATION_CONFIDENCE, counted_runs, gate_check, gate_checks, gate_snapshot
from src.application.services.system_kinds import SYSTEM_KINDS
from src.application.services.system_lifecycle_service import (
    ACTIVE_REMEDIATION_STATUSES,
    CLOSED_RISK_STATUSES,
    RECORD_ONLY_EVIDENCE_TYPES,
    lifecycle_stage,
)
from src.application.services import system_assurance_schedule as assurance_schedules
from src.application.services.system_assurance_report import REPORT_TYPE as SYSTEM_ASSURANCE_REPORT
from src.application.services.system_assurance_report import build_system_assurance_report, report_revision


def _caller_org(request: Request) -> str:
    org_id = getattr(request.state, "org_id", None)
    if not org_id:
        raise HTTPException(status_code=403, detail="Your account is not assigned to an organization")
    return org_id


def _resolve_caller_org(request: Request, db: Session) -> None:
    """Fill request.state.org_id when the token carried no org claim.

    An explicit ?org_id= wins when the caller is an active member of it;
    otherwise the caller's first active membership is used. Tokens with an
    org claim are already resolved by OrgIsolationMiddleware.
    """
    if getattr(request.state, "org_id", None):
        return
    user_id = getattr(getattr(request.state, "user", None), "user_id", None)
    try:
        user_uuid = uuid.UUID(str(user_id))
    except (TypeError, ValueError):
        return
    requested = request.query_params.get("org_id")
    if requested:
        if GovernanceAssuranceService(db).membership(requested, str(user_id)):
            request.state.org_id = requested
        return
    members = OrganizationMember.__table__.c
    org = db.execute(
        select(members.org_id)
        .where(member_user_matches(members.user_id, user_uuid), members.status == "active")
        .order_by(members.created_at)
        .limit(1)
    ).scalar_one_or_none()
    if org:
        request.state.org_id = str(org)


_SCOPED_IDS = {
    "system_id": "governance_ai_systems",
    "systemId": "governance_ai_systems",
    "workspace_id": "governance_workspaces",
    "workspaceId": "governance_workspaces",
}


async def _enforce_org_scope(request: Request, db: Session = Depends(get_db)) -> None:
    """Every system or workspace id a request names must belong to the caller's org.

    Checked once here for path, query and JSON body ids, so individual routes
    cannot forget it. A foreign id answers 404, never 403, to avoid confirming
    that it exists.

    Only reading the body is async. The queries run in the threadpool: on the
    event loop, a wait for a free pooled connection froze every request,
    including the ones holding connections, until the 30 s pool timeout.
    """
    body = None
    if request.method in ("POST", "PUT", "PATCH") and "json" in request.headers.get("content-type", ""):
        try:
            body = await request.json()
        except ValueError:
            body = None
    await run_in_threadpool(_check_org_scope, request, db, body)


def _check_org_scope(request, db: Session, body) -> None:
    _resolve_caller_org(request, db)
    org_id = _caller_org(request)
    requested_org = request.query_params.get("org_id")
    if requested_org is not None and requested_org != str(org_id):
        raise HTTPException(status_code=404, detail="Organization not found")
    sources = [request.path_params, request.query_params]
    if isinstance(body, dict):
        sources.append(body)
    for source in sources:
        for key, table in _SCOPED_IDS.items():
            value = source.get(key)
            if not value:
                continue
            row = db.execute(
                text(f"SELECT org_id FROM {table} WHERE id = :id"), {"id": str(value)}
            ).fetchone()
            # Unknown ids pass through here; routes that store or read records
            # under a system id resolve it with _require_system_access.
            # A registered id must belong to the caller's org.
            if row is not None and str(row[0] or "") != str(org_id):
                raise HTTPException(status_code=404, detail="Not found")


def _membership(request, current_user: TokenData, db: Session) -> OrgMembership:
    org_id = _caller_org(request)
    membership = GovernanceAssuranceService(db).membership(org_id, current_user.user_id)
    if not membership and settings.is_development and current_user.org_id and str(current_user.org_id) == org_id:
        # Same local-development allowance as _require_system_access.
        membership = OrgMembership(
            org_id, current_user.user_id, current_user.role.value, tuple(current_user.permissions)
        )
    if not membership:
        raise HTTPException(status_code=403, detail="You are not a member of this organization")
    return membership


async def org_member(
    request: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> OrgMembership:
    """The caller's active membership in their organisation, else 403."""
    # Some prefixes skip the auth middleware in local development, so the
    # identity is taken from the bearer token here rather than from request state.
    if getattr(request.state, "user", None) is None:
        request.state.user = current_user
    if not getattr(request.state, "org_id", None) and current_user.org_id:
        request.state.org_id = str(current_user.org_id)
    await _enforce_org_scope(request, db)
    return await run_in_threadpool(_membership, request, current_user, db)


async def org_mutator(membership: OrgMembership = Depends(org_member)) -> OrgMembership:
    """``org_member`` plus the organisation's mutation permission."""
    if not GovernanceAssuranceService.may_mutate(membership):
        raise HTTPException(status_code=403, detail="Organization mutation permission required")
    return membership


# Records addressed by their own ids are scoped by their route: through the
# system they belong to (approval requests, evidence items, remediation tasks,
# reports). Approval workflows and framework controls are a platform catalogue
# that only platform admins write.
router = APIRouter(tags=["ai-governance"], dependencies=[Depends(_enforce_org_scope)])

SYSTEM_APPROVAL_WORKFLOW_ID = "fairmind-system-release-v1"
SYSTEM_APPROVAL_WORKFLOW_STEPS = [
    {"order": 1, "role": "organization_mutator", "permission": "model:write"}
]

UNTRUSTED_EXTERNAL_EVIDENCE_LINKING_DISABLED_DETAIL = {
    "code": "untrusted_external_evidence_linking_disabled",
    "message": "Untrusted external evidence linking is disabled.",
    "nextAction": (
        "Remove the external URL or direct entity link, or use the Assurance V2 "
        "evidence-admission workflow."
    ),
}


def _require_untrusted_external_evidence_linking_enabled() -> None:
    if not settings.untrusted_external_evidence_linking_enabled:
        raise HTTPException(
            status_code=409,
            detail=UNTRUSTED_EXTERNAL_EVIDENCE_LINKING_DISABLED_DETAIL,
        )


def _has_nonblank_external_url(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _requests_external_url_artifact(
    *,
    artifact_kind: Any,
    file_url: Any,
    content: Dict[str, Any],
) -> bool:
    return _has_nonblank_external_url(file_url) or (
        artifact_kind == "url"
        and _has_nonblank_external_url(content.get("url"))
    )


def _resolve_risk_library_files() -> List[tuple[str, Path]]:
    """
    Resolve risk library paths robustly across local/dev and container layouts.
    """
    current = Path(__file__).resolve()
    for parent in current.parents:
        risks_dir = parent / "risks"
        mit_path = risks_dir / "MITAIRISKDB.json"
        ibm_path = risks_dir / "IBMAIRISKDB.json"
        if mit_path.exists() and ibm_path.exists():
            return [("mit", mit_path), ("ibm", ibm_path)]

    # Fallback to expected app-root layout in deployments.
    return [
        ("mit", Path("/app/risks/MITAIRISKDB.json")),
        ("ibm", Path("/app/risks/IBMAIRISKDB.json")),
    ]


RISK_LIBRARY_FILES = _resolve_risk_library_files()

RISK_SEVERITY_MAP = {
    "minor": "low",
    "moderate": "medium",
    "major": "high",
    "critical": "critical",
}

RISK_LIKELIHOOD_WEIGHT = {
    "rare": 0.1,
    "unlikely": 0.2,
    "possible": 0.4,
    "likely": 0.7,
    "almost certain": 0.9,
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_severity(value: Optional[str]) -> str:
    if not value:
        return "medium"
    normalized = value.strip().lower()
    return RISK_SEVERITY_MAP.get(normalized, normalized if normalized in {"low", "medium", "high", "critical"} else "medium")


def _normalize_likelihood(value: Optional[str]) -> str:
    if not value:
        return "possible"
    normalized = value.strip().lower()
    return normalized if normalized in RISK_LIKELIHOOD_WEIGHT else "possible"


def _severity_rank(severity: str) -> int:
    return {
        "low": 1,
        "medium": 2,
        "high": 3,
        "critical": 4,
    }.get(severity, 2)


def _risk_score(severity: str, likelihood: str) -> float:
    return round((_severity_rank(severity) / 4.0) * RISK_LIKELIHOOD_WEIGHT.get(likelihood, 0.4), 2)


def _load_risk_library() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for source, file_path in RISK_LIBRARY_FILES:
        if not file_path.exists():
            continue
        with file_path.open("r", encoding="utf-8") as handle:
            raw_items = json.load(handle)
        for entry in raw_items:
            severity = _normalize_severity(entry.get("Risk Severity"))
            likelihood = _normalize_likelihood(entry.get("Likelihood"))
            categories = [
                value.strip()
                for value in (entry.get("Risk Category") or "").split(";")
                if value.strip()
            ]
            items.append(
                {
                    "library_id": f"{source}-{entry.get('Id')}",
                    "source": source,
                    "title": entry.get("Summary") or "Untitled risk",
                    "description": entry.get("Description") or "",
                    "severity": severity,
                    "likelihood": likelihood,
                    "risk_categories": categories,
                    "risk_score": _risk_score(severity, likelihood),
                }
            )
    return items


def _generate_automated_risks(system_id: str, risk_type: Optional[str] = None) -> List[Dict[str, Any]]:
    selected: List[Dict[str, Any]] = []
    type_filter = (risk_type or "").strip().lower()
    for item in _load_risk_library():
        haystack = " ".join(
            [
                item["title"],
                item["description"],
                " ".join(item["risk_categories"]),
                item["source"],
            ]
        ).lower()
        if type_filter and type_filter not in haystack:
            continue
        selected.append(
            {
                "id": str(uuid.uuid4()),
                "systemId": system_id,
                "title": item["title"],
                "severity": item["severity"],
                "status": "open",
                "description": item["description"],
                "mitigation": (
                    f"Review {item['source'].upper()} library guidance, assign an owner, "
                    "collect evidence, and define monitoring plus release-gate checks."
                ),
                "likelihood": item["likelihood"],
                "risk_score": item["risk_score"],
                "source": item["source"],
                "categories": item["risk_categories"],
                "is_automated": True,
                "timestamp": _utc_now_iso(),
            }
        )
        if len(selected) >= 8:
            break
    return sorted(selected, key=lambda item: (_severity_rank(item["severity"]), item["risk_score"]), reverse=True)


def _authenticated_actor(current_user: TokenData) -> str:
    return current_user.email.strip() if current_user.email else current_user.user_id


def _require_platform_workflow_admin(current_user: TokenData) -> None:
    """Global workflow definitions are trusted platform configuration."""
    if (
        current_user.role != UserRole.ADMIN
        and "*" not in current_user.permissions
        and "governance:workflow:manage" not in current_user.permissions
    ):
        raise HTTPException(status_code=403, detail="Platform workflow permission required")


def _ensure_system_approval_workflow(db: Session, now: str) -> str:
    """Restore the immutable catalog workflow before assigning it to a system."""
    steps_json = json.dumps(SYSTEM_APPROVAL_WORKFLOW_STEPS)
    result = db.execute(
        text(
            "UPDATE governance_approval_workflows "
            "SET name = :name, entity_type = 'ai_system', steps_json = :steps_json, "
            "is_active = TRUE, updated_at = :updated_at WHERE id = :id"
        ),
        {
            "id": SYSTEM_APPROVAL_WORKFLOW_ID,
            "name": "AI System Release Approval",
            "steps_json": steps_json,
            "updated_at": now,
        },
    )
    if result.rowcount == 0:
        db.execute(
            text(
                "INSERT INTO governance_approval_workflows "
                "(id, name, entity_type, steps_json, is_active, created_by, created_at, updated_at) "
                "VALUES (:id, :name, 'ai_system', :steps_json, TRUE, :created_by, :created_at, :updated_at)"
            ),
            {
                "id": SYSTEM_APPROVAL_WORKFLOW_ID,
                "name": "AI System Release Approval",
                "steps_json": steps_json,
                "created_by": "fairmind-catalog",
                "created_at": now,
                "updated_at": now,
            },
        )
    return SYSTEM_APPROVAL_WORKFLOW_ID


def _require_system_access(
    db: Session,
    system_id: str,
    current_user: TokenData,
    *,
    mutate: bool = False,
    expected_org: Optional[str] = None,
    lock: bool = False,
) -> OrgMembership:
    """Resolve a system's tenant and fail closed for missing or legacy unscoped rows."""
    # Finding changes take the same system lock, in the same order, as retests and violation assignment.
    query = "SELECT org_id, lifecycle_stage FROM governance_ai_systems WHERE id = :id"
    row = db.execute(
        text(query + " FOR UPDATE" if lock else query),
        {"id": system_id},
    ).fetchone()
    if not row or not row[0] or (expected_org is not None and str(row[0]) != expected_org):
        raise HTTPException(status_code=404, detail="AI system not found")
    service = GovernanceAssuranceService(db)
    membership = service.membership(str(row[0]), current_user.user_id)
    if not membership and settings.is_development and current_user.org_id and str(current_user.org_id) == str(row[0]):
        # Local development only: accounts signed in without an org_members row
        # (the e2e admin, see config.auth) carry the org in their token. Trust
        # that claim here and in _membership, never outside development.
        membership = OrgMembership(str(row[0]), current_user.user_id, current_user.role.value, tuple(current_user.permissions))
    if not membership:
        raise HTTPException(status_code=404, detail="AI system not found")
    if mutate and not service.may_mutate(membership):
        raise HTTPException(status_code=403, detail="Organization mutation permission required")
    if mutate and row[1] == "retired":
        raise HTTPException(status_code=409, detail="This AI system is retired; its file is read only")
    return membership


def _require_approval_request_access(
    db: Session,
    request_id: str,
    current_user: TokenData,
    *,
    mutate: bool = False,
) -> str:
    row = db.execute(
        text(
            "SELECT entity_type, entity_id, ai_system_id "
            "FROM governance_approval_requests WHERE id = :id"
        ),
        {"id": request_id},
    ).fetchone()
    if not row or row[0] != "ai_system":
        raise HTTPException(status_code=404, detail="Approval request not found")
    entity_system_id = str(row[1]) if row[1] else ""
    linked_system_id = str(row[2]) if row[2] else ""
    if linked_system_id and entity_system_id and linked_system_id != entity_system_id:
        raise HTTPException(status_code=404, detail="Approval request not found")
    system_id = linked_system_id or entity_system_id
    if not system_id:
        raise HTTPException(status_code=404, detail="Approval request not found")
    _require_system_access(db, system_id, current_user, mutate=mutate)
    return system_id


def _require_report_access(
    db: Session,
    report_id: str,
    current_user: TokenData,
) -> Any:
    row = db.execute(
        text(
            "SELECT id, system_id, report_type, title, generated_by, config_json, data_json, created_at, org_id, sha256, narrative, approved_by, approved_at "
            "FROM governance_audit_reports WHERE id = :id"
        ),
        {"id": report_id},
    ).fetchone()
    if row and not row.system_id and row.org_id:  # an org-wide role report: any member of that organisation may read it
        member = GovernanceAssuranceService(db).membership(str(row.org_id), current_user.user_id)
        # local development only, as in _require_system_access: the org claim of an account without a members row
        member = member or (settings.is_development and current_user.org_id and str(current_user.org_id) == str(row.org_id))
        if not member:
            raise HTTPException(status_code=404, detail="Report not found")
        return row
    if not row or not row.system_id:
        raise HTTPException(status_code=404, detail="Report not found")
    membership = _require_system_access(db, str(row.system_id), current_user)
    if row.report_type == SYSTEM_ASSURANCE_REPORT and (
        row.org_id != membership.org_id or not row.approved_at and not GovernanceAssuranceService.may_mutate(membership)
    ):
        raise HTTPException(status_code=404, detail="Report not found")
    return row


class ApprovalWorkflowCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    entity_type: str = Field(min_length=1)
    steps: List[Dict[str, Any]] = Field(default_factory=list)


class ApprovalRequestCreateRequest(BaseModel):
    entity_type: str = Field(min_length=1)
    entity_id: str = Field(min_length=1)
    requested_by: Optional[str] = None


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    notes: str = ""
    decided_by: Optional[str] = None


class SystemApprovalRequestCreateRequest(BaseModel):
    requested_by: Optional[str] = None


# The release gate trusts these metadata keys; only the server routes that measure something stamp them.
GATE_PROVENANCE_KEYS = ("provenance_class", "provenance")


class EvidenceCollectRequest(BaseModel):
    system_id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    content: Dict[str, Any] = Field(default_factory=dict)
    # No default: a confidence nobody chose would be stored and shown as if someone had.
    confidence: float = Field(ge=0.0, le=1.0)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EvidenceLinkRequest(BaseModel):
    evidence_id: str = Field(min_length=1)
    entity_type: str = Field(min_length=1)
    entity_id: str = Field(min_length=1)


class RiskAssessmentRequest(BaseModel):
    systemId: str = Field(min_length=1)
    riskType: str = Field(min_length=1)
    severity: str = Field(pattern="^(low|medium|high|critical)$")
    description: str = Field(min_length=1)


class WorkspaceCreateRequest(BaseModel):
    id: Optional[uuid.UUID] = None  # client-chosen, so a replayed create returns the row it made
    name: str = Field(min_length=1)
    owner: Optional[str] = None


class AISystemCreateRequest(BaseModel):
    id: Optional[uuid.UUID] = None  # client-chosen, so a replayed create returns the row it made
    workspace_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    owner: Optional[str] = None
    risk_tier: str = Field(pattern="^(low|medium|high|critical)$")
    lifecycle_stage: str = Field(pattern="^(onboard|assess|govern|remediate|operate)$")
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def _known_kind(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        if "asset_kind" in v and v["asset_kind"] not in SYSTEM_KINDS:
            raise ValueError(f"asset_kind must be one of {', '.join(SYSTEM_KINDS)}")
        return v


class FindingRevision(BaseModel):
    id: str = Field(min_length=1)
    updatedAt: str = Field(min_length=1, max_length=100)


class RemediationCreateRequest(BaseModel):
    expectedFinding: Optional[FindingRevision] = None
    system_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    source_type: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    linked_risk_ids: List[str] = Field(default_factory=list)
    owner: Optional[str] = None
    priority: str = Field(default="medium", pattern="^(low|medium|high|critical)$")
    due_date: Optional[str] = None
    retest_required: bool = True
    notes: str = ""


class RiskAcceptanceDecision(BaseModel):
    proposalId: str = Field(min_length=1, max_length=100)
    expectedUpdatedAt: Optional[str] = Field(default=None, min_length=1, max_length=100)


class RiskTreatmentRequest(BaseModel):
    proposalId: Optional[str] = Field(default=None, min_length=1, max_length=100)
    expectedUpdatedAt: Optional[str] = Field(default=None, min_length=1, max_length=100)
    status: Literal["accepted", "mitigated"]
    rationale: str = Field(min_length=1, max_length=2000)
    owner: Optional[str] = Field(default=None, max_length=200)


class RemediationUpdateRequest(BaseModel):
    expectedFinding: Optional[FindingRevision] = None
    expectedUpdatedAt: Optional[str] = Field(default=None, min_length=1, max_length=100)
    status: Optional[str] = Field(
        default=None,
        pattern="^(open|in_progress|blocked|ready_for_retest|resolved|closed)$",
    )
    notes: Optional[str] = None


def _load_json_value(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _serialize_risk_row(row: Any) -> Dict[str, Any]:
    return {
        "id": row[0],
        "systemId": row[1],
        "title": row[2],
        "severity": row[3],
        "status": row[4],
        "description": row[5],
        "mitigation": row[6],
        "likelihood": row[7],
        "riskScore": float(row[8]),
        "source": row[9],
        "categories": json.loads(row[10]),
        "metadata": _load_json_value(row[11], {}),
        "timestamp": row[12],
        "updatedAt": row[13],
    }


def _evidence_metadata_summary(
    metadata: Dict[str, Any],
    content: Any,
    link_count: int,
    confidence: float,
) -> Dict[str, Any]:
    tags = metadata.get("tags") if isinstance(metadata.get("tags"), list) else []
    source = metadata.get("source") or metadata.get("origin") or metadata.get("collected_from") or "unknown"
    artifact_type = (
        metadata.get("artifact_type")
        or metadata.get("artifactType")
        or metadata.get("kind")
        or metadata.get("evidence_type")
        or "unknown"
    )
    if confidence >= 0.9:
        confidence_band = "high"
    elif confidence >= 0.7:
        confidence_band = "medium"
    else:
        confidence_band = "low"
    return {
        "source": source,
        "artifactType": artifact_type,
        "tags": tags[:5],
        "linkedEntityCount": link_count,
        "hasContent": bool(content),
        "confidenceBand": confidence_band,
    }


def _serialize_evidence_row(row: Any, linked_entities: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    content = _load_json_value(row[3], {})
    metadata = _load_json_value(row[5], {})
    confidence = float(row[4])
    linked_entities = linked_entities or []
    return {
        "id": row[0],
        "systemId": row[1],
        "type": row[2],
        "content": content,
        "confidence": confidence,
        "metadata": metadata,
        "timestamp": row[6],
        "source": row[7],
        "linkedEntityCount": len(linked_entities),
        "linkedEntities": linked_entities,
        "metadataSummary": _evidence_metadata_summary(metadata, content, len(linked_entities), confidence),
        "workflowState": "linked" if linked_entities else "collected",
    }


def _serialize_remediation_task_row(row: Any) -> Dict[str, Any]:
    return {
        "id": row[0],
        "systemId": row[1],
        "title": row[2],
        "description": row[3],
        "sourceType": row[4],
        "sourceId": row[5],
        "linkedRiskIds": _load_json_value(row[6], []),
        "owner": row[7] or None,
        "priority": row[8],
        "dueDate": row[9] or None,
        "status": row[10],
        "retestRequired": bool(row[11]),
        "retestStatus": row[12],
        "notes": row[13] or "",
        "createdAt": row[14],
        "updatedAt": row[15],
    }


def _summarize_remediation_tasks(tasks: List[Dict[str, Any]], system_id: str) -> Dict[str, Any]:
    status_counts = {
        "open": 0,
        "in_progress": 0,
        "blocked": 0,
        "ready_for_retest": 0,
        "resolved": 0,
        "closed": 0,
    }
    priority_counts = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    retest_required = 0
    linked_risk_refs = 0

    for task in tasks:
        status = task.get("status") or "open"
        if status in status_counts:
            status_counts[status] += 1
        priority = task.get("priority") or "medium"
        if priority in priority_counts:
            priority_counts[priority] += 1
        if task.get("retestRequired"):
            retest_required += 1
        linked_risk_refs += len(task.get("linkedRiskIds") or [])

    active = sum(status_counts[key] for key in ACTIVE_REMEDIATION_STATUSES)
    completed = status_counts["resolved"] + status_counts["closed"]

    return {
        "systemId": system_id,
        "totalTasks": len(tasks),
        "activeTasks": active,
        "completedTasks": completed,
        "retestRequiredTasks": retest_required,
        "linkedRiskRefs": linked_risk_refs,
        "byStatus": status_counts,
        "byPriority": priority_counts,
    }


def _serialize_approval_request_row(row: Any) -> Dict[str, Any]:
    return {
        "id": row[0],
        "workflow_id": row[1],
        "entity_type": row[2],
        "entity_id": row[3],
        "requested_by": row[4],
        "status": row[5],
        "current_step": row[6],
        "decision_notes": row[7] or "",
        "createdAt": row[8],
        "updatedAt": row[9],
    }


def _serialize_workspace_row(row: Any) -> Dict[str, Any]:
    return {
        "id": row[0],
        "name": row[1],
        "owner": row[2],
        "createdAt": row[3],
        "updatedAt": row[4],
    }


def _serialize_ai_system_row(row: Any) -> Dict[str, Any]:
    metadata = _load_json_value(row[6], {})
    return {
        "id": row[0],
        "workspaceId": row[1],
        "name": row[2],
        "owner": row[3],
        "riskTier": row[4],
        "lifecycleStage": row[5],
        "metadata": metadata,
        # The confirmed tier and frameworks (routers/applicability.py); None until a person confirms them.
        "applicability": metadata.get("applicability"),
        "createdAt": row[7],
        "updatedAt": row[8],
    }


def _fetch_latest_system_approval(db: Session, system_id: str) -> Optional[Dict[str, Any]]:
    """The current decision. Historical approvals remain available by request id and seal."""
    return _latest_approvals(db, [system_id]).get(system_id)


def _latest_approvals(db: Session, ids: list[str], reopened=None) -> dict[str, dict]:
    from src.application.services.system_lifecycle_service import current_approval_rows

    return {sid: _serialize_approval_request_row(row) for sid, row in current_approval_rows(db, ids, reopened).items()}


def _lock_release_system(db: Session, system_id: str) -> None:
    # Retirement may have committed while the caller waited for the release lock.
    stage = db.scalar(text("SELECT lifecycle_stage FROM governance_ai_systems WHERE id = :id FOR UPDATE"), {"id": system_id})
    if stage == "retired":
        raise HTTPException(status_code=409, detail="This AI system is retired; its file is read only")


def _fetch_remediation_tasks(db: Session, system_id: str) -> List[Dict[str, Any]]:
    return _tasks_by_system(db, [system_id])[system_id]


def _tasks_by_system(db: Session, ids: list[str]) -> dict:
    rows = db.execute(
        text(
            "SELECT id, system_id, title, description, source_type, source_id, linked_risk_ids_json, "
            "owner, priority, due_date, status, retest_required, retest_status, notes, created_at, updated_at "
            "FROM governance_remediation_tasks WHERE system_id = ANY(:ids) "
            "ORDER BY created_at DESC"
        ),
        {"ids": ids},
    ).fetchall()
    grouped = {sid: [] for sid in ids}
    for row in rows:
        grouped[row[1]].append(_serialize_remediation_task_row(row))
    return grouped


def _risk_dashboard(rows: List[Any], system_id: Optional[str]) -> Dict[str, Any]:
    """Recorded findings, counted; taxonomy suggestions listed apart and never counted.

    A suggestion is a MIT or IBM library entry that might apply, not a finding
    about the system, so it is offered for one system only and dropped once a
    recorded risk carries its title.
    """
    risks = sorted(
        (_serialize_risk_row(row) for row in rows),
        key=lambda item: (_severity_rank(item["severity"]), item.get("riskScore", 0.0)),
        reverse=True,
    )
    recorded_titles = {risk["title"].strip().lower() for risk in risks}
    suggested = (
        [s for s in _generate_automated_risks(system_id) if s["title"].strip().lower() not in recorded_titles]
        if system_id
        else []
    )
    severity_counts = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    for risk in risks:
        severity_counts[risk["severity"]] = severity_counts.get(risk["severity"], 0) + 1

    return {
        "risks": risks,
        "suggested": suggested,
        "summary": {
            "total": len(risks),
            "open": len([risk for risk in risks if risk["status"] not in CLOSED_RISK_STATUSES]),
            # Raised by FairMind itself (drift, environmental impact), not typed in by a person.
            "automated": len([risk for risk in risks if risk.get("source") != "manual_assessment"]),
            "bySeverity": severity_counts,
            "suggested": len(suggested),
        },
    }


def _fetch_risk_dashboard_payload(db: Session, system_id: str) -> Dict[str, Any]:
    rows = db.execute(
        text(
            "SELECT id, system_id, title, severity, status, description, mitigation, likelihood, risk_score, source, categories_json, metadata_json, created_at, updated_at "
            "FROM governance_risks WHERE system_id = :system_id ORDER BY risk_score DESC, created_at DESC"
        ),
        {"system_id": system_id},
    ).fetchall()
    return _risk_dashboard(rows, system_id)


def _fetch_stored_risk_summary(db: Session, system_id: str) -> Dict[str, Any]:
    return _risks_by_system(db, [system_id])[system_id]


def _risks_by_system(db: Session, ids: list[str]) -> dict:
    # Reuse the full register query. The portfolio findings list only shows the top 50.
    rows = db.execute(
        text(
            "SELECT system_id, severity, status, id, title, updated_at, "
            "CASE WHEN status = 'acceptance_pending' THEN metadata_json END AS proposal "
            "FROM governance_risks WHERE system_id = ANY(:ids)"
        ),
        {"ids": ids},
    )
    grouped = {sid: [] for sid in ids}
    waiting = {sid: [] for sid in ids}
    for sid, severity, status, risk_id, title, updated_at, metadata in rows:
        grouped[sid].append((severity, status))
        if metadata and (review := pending_review(metadata)):
            waiting[sid].append({"id": risk_id, "title": title, "updatedAt": updated_at, **review})
    return {sid: {**_risk_summary(group), "pendingReviews": waiting[sid]} for sid, group in grouped.items()}


def _risk_summary(rows) -> Dict[str, Any]:
    severity_counts = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    open_count = 0
    open_high_or_critical = 0
    for row in rows:
        severity = row[0] if row[0] in severity_counts else "medium"
        if row[1] not in CLOSED_RISK_STATUSES:
            severity_counts[severity] += 1
            open_count += 1
            if severity in ("high", "critical"):
                open_high_or_critical += 1
    return {
        "total": len(rows),
        "open": open_count,
        "openHighOrCritical": open_high_or_critical,
        "automated": 0,
        "openBySeverity": severity_counts,
    }


def _clamp(number: int, lower: int, upper: int) -> int:
    return max(lower, min(number, upper))


def _derive_lifecycle_status(
    system: Dict[str, Any],
    risk_summary: Dict[str, Any],
    evidence_summary: Dict[str, Any],
    remediation_summary: Dict[str, Any],
    gate: Dict[str, Any],
) -> Dict[str, Any]:
    approval = gate["approvalStatus"]
    stage = lifecycle_stage(
        system.get("lifecycleStage"), approval,
        needs_remediation=(
            risk_summary.get("openHighOrCritical", 0) > 0
            or remediation_summary.get("activeTasks", 0) > 0
            or remediation_summary.get("byStatus", {}).get("blocked", 0) > 0
        ),
        has_risk_or_evidence=risk_summary.get("total", 0) > 0 or evidence_summary.get("totalEvidence", 0) > 0,
    )

    stage_base = {
        "onboard": 18,
        "assess": 38,
        "govern": 58,
        "remediate": 52,
        "operate": 88,
    }
    # Readiness credits lifecycle progress only once evidence backs it: a system
    # with no evidence reads 0, whatever stage it was registered at.
    if int(evidence_summary.get("totalEvidence", 0)) == 0:
        readiness = 0
    else:
        readiness = stage_base.get(stage, 18)
        readiness += min(int(evidence_summary.get("linkedEvidence", 0)) * 6, 18)
        readiness += 14 if evidence_summary.get("decisionReadiness") == "review_ready" else 0
        readiness += 10 if approval == "approved" else 0
        readiness -= int(risk_summary.get("openBySeverity", {}).get("critical", 0)) * 18
        readiness -= int(risk_summary.get("openBySeverity", {}).get("high", 0)) * 10
        readiness -= int(remediation_summary.get("activeTasks", 0)) * 8
        readiness -= max(0, len(evidence_summary.get("missingSignals", [])) - 1) * 5
        # Floor of 5 once evidence exists, so 0% only ever means "no evidence yet".
        readiness = _clamp(round(readiness), 5, 100)

    failed_controls = (
        int(risk_summary.get("open", 0))
        + int(remediation_summary.get("activeTasks", 0))
        + (0 if evidence_summary.get("decisionReadiness") == "review_ready" else 1)
    )
    critical_blockers = (
        int(risk_summary.get("openBySeverity", {}).get("critical", 0))
        + (1 if approval == "rejected" else 0)
        + (1 if evidence_summary.get("decisionReadiness") == "needs_evidence" else 0)
    )
    recommendation = {"go": "Go", "conditional_go": "Conditional Go", "no_go": "No-Go"}[gate["verdict"]]

    return {
        "stage": stage,
        "readiness": readiness,
        "failedControls": failed_controls,
        "criticalBlockers": critical_blockers,
        "missingEvidence": len(evidence_summary.get("missingSignals", [])),
        "openRisks": int(risk_summary.get("open", 0)),
        "activeRemediation": int(remediation_summary.get("activeTasks", 0)),
        "approvalStatus": None if approval == "not_requested" else approval,
        "releaseRecommendation": recommendation,
    }


def _build_ai_system_payload(db: Session, row: Any) -> Dict[str, Any]:
    return _system_payloads(db, [row])[0]


def _system_payloads(db: Session, rows) -> list[dict]:
    from api.routes.fairness_runs import _gate_inputs, _gate_payload

    if not rows:
        return []
    ids = [row.id for row in rows]
    inputs = _gate_inputs(db, ids)
    risks = _risks_by_system(db, ids)
    tasks = _tasks_by_system(db, ids)
    result = []
    for row in rows:
        system = _serialize_ai_system_row(row)
        data = inputs[row.id]
        gate = _gate_payload(db, row.id, system["riskTier"], summary=True, inputs=data)
        evidence = _summarize_evidence(data.records, row.id, reopened=data.reopened)
        lifecycle = _derive_lifecycle_status(
            system, risks[row.id], evidence, _summarize_remediation_tasks(tasks[row.id], row.id), gate,
        )
        system.update(lifecycleStage=lifecycle["stage"], readiness=lifecycle["readiness"], lifecycleSummary=lifecycle)
        if lifecycle["stage"] != "retired" and risks[row.id]["pendingReviews"]:
            system["pendingRiskReviews"] = risks[row.id]["pendingReviews"]
        result.append(system)
    return result


_SYSTEM_COLS = "id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at"


def persist_lifecycle_stages(db: Session, where: str = "TRUE", params: Optional[Dict[str, Any]] = None) -> int:
    """Store the derived stage of each matching system where it moved. Reads never write it; a decision and the
    periodic sweep do, so policy facts, search, packs and reports that read the column keep up. The caller commits."""
    rows = db.execute(text(f"SELECT {_SYSTEM_COLS} FROM governance_ai_systems WHERE {where}"), params or {}).fetchall()
    moved = [(row[0], p["lifecycleStage"]) for row, p in zip(rows, _system_payloads(db, rows)) if p["lifecycleStage"] != row[5]]
    for system_id, stage in moved:
        db.execute(text("UPDATE governance_ai_systems SET lifecycle_stage = :stage, updated_at = :now "
                        "WHERE id = :id AND lifecycle_stage IS DISTINCT FROM 'retired'"),
                   {"id": system_id, "stage": stage, "now": _utc_now_iso()})
    return len(moved)


async def sweep_lifecycle_stages(session_factory: Any) -> int:
    """Run by the app's lifecycle loop: catch up the stored stage of every system whose inputs changed."""
    def run() -> int:
        with session_factory() as db:
            moved = persist_lifecycle_stages(db)
            db.commit()
            return moved
    return await asyncio.to_thread(run)


def _fetch_approval_decisions(db: Session, request_id: str) -> List[Dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, request_id, decision, notes, decided_by, created_at "
            "FROM governance_approval_decisions WHERE request_id = :request_id "
            "ORDER BY created_at ASC"
        ),
        {"request_id": request_id},
    ).fetchall()
    return [
        {
            "id": row[0],
            "request_id": row[1],
            "decision": row[2],
            "notes": row[3] or "",
            "decided_by": row[4],
            "createdAt": row[5],
        }
        for row in rows
    ]


def _fetch_evidence_records(db: Session, system_id: str) -> List[Dict[str, Any]]:
    return _evidence_by_system(db, [system_id])[system_id]


def _evidence_by_system(db: Session, ids: list[str]) -> dict:
    rows = db.execute(
        text(
            "SELECT id, system_id, evidence_type, content_json, confidence, metadata_json, created_at, source "
            "FROM governance_evidence WHERE system_id = ANY(:ids) ORDER BY created_at DESC, id DESC"
        ),
        {"ids": ids},
    ).fetchall()
    grouped = {sid: [] for sid in ids}
    if not rows:
        return grouped

    link_rows = db.execute(
        text(
            "SELECT ge.id, gel.entity_type, gel.entity_id "
            "FROM governance_evidence_links gel "
            "JOIN governance_evidence ge ON ge.id = gel.evidence_id "
            "WHERE ge.system_id = ANY(:ids) "
            "ORDER BY gel.created_at DESC"
        ),
        {"ids": ids},
    ).fetchall()
    links_by_evidence_id: Dict[str, List[Dict[str, Any]]] = {}
    for link_row in link_rows:
        links_by_evidence_id.setdefault(link_row[0], []).append(
            {"entityType": link_row[1], "entityId": link_row[2]}
        )

    for row in rows:
        grouped[row[1]].append(_serialize_evidence_row(row, links_by_evidence_id.get(row[0], [])))
    return grouped


def _reject_record_only_type(evidence_type: str) -> None:
    """Only the applicability routes write these types; every generic evidence write refuses them."""
    if evidence_type in RECORD_ONLY_EVIDENCE_TYPES:
        raise HTTPException(status_code=422, detail="Record the tier and rules on the system file, not as uploaded evidence")
    # only the evaluation engines write runs (evaluation_runs._store_run); an uploaded one would read as measured
    if str(evidence_type or "").lower() == "evaluation_run":
        raise HTTPException(status_code=422, detail="Evaluation runs are recorded by running the evaluation, not as uploaded evidence")


def _missing_gate_evidence(records: List[Dict[str, Any]]) -> List[str]:
    """The release gate's checks with no evidence it counts, so the file and the gate agree: by evidence type, or a
    measured evaluation run through its evaluation's control. Environmental is left out: it is read from the
    assessment, and an organisation may drop it from its gate."""
    covered = {gate_check(r) for r in counted_runs(records)}
    return [f"{key.replace('_', ' ')} evidence" for key, _, _ in gate_checks(include_environmental=False) if key not in covered]


def _summarize_evidence(records: List[Dict[str, Any]], system_id: str, db: Optional[Session] = None, *, reopened=None) -> Dict[str, Any]:
    """With ``db``, missing signals skip evidence a material change superseded, as the gate does."""
    records = [r for r in records if r.get("type") not in RECORD_ONLY_EVIDENCE_TYPES]
    if not records:
        return {
            "systemId": system_id,
            "totalEvidence": 0,
            "linkedEvidence": 0,
            "averageConfidence": 0.0,
            "highConfidenceEvidence": 0,
            "evidenceTypes": [],
            "metadataSources": [],
            "workflowState": "empty",
            "decisionReadiness": "needs_evidence",
            "missingSignals": _missing_gate_evidence([]),
            "recommendedNextStep": "Collect the first evidence artifact to begin governance review.",
        }

    evidence_types: Dict[str, int] = {}
    metadata_sources: Dict[str, int] = {}
    linked_evidence = 0
    high_confidence_evidence = 0
    confidence_sum = 0.0

    for record in records:
        confidence = float(record.get("confidence", 0.0))
        confidence_sum += confidence
        if confidence >= 0.9:
            high_confidence_evidence += 1
        if record.get("linkedEntityCount", 0) > 0:
            linked_evidence += 1

        evidence_type = record.get("type") or "unknown"
        evidence_types[evidence_type] = evidence_types.get(evidence_type, 0) + 1

        source = record.get("metadataSummary", {}).get("source") or "unknown"
        metadata_sources[source] = metadata_sources.get(source, 0) + 1

    total = len(records)
    avg_confidence = round(confidence_sum / total, 3) if total else 0.0
    workflow_state = "review_ready" if linked_evidence > 0 else "collecting"
    decision_readiness = "review_ready" if linked_evidence > 0 and total >= 1 else "needs_linking"
    counted = records
    if db is not None or reopened is not None:
        from src.application.services.system_lifecycle_service import drop_superseded, reopened_since

        if reopened is None:
            reopened = reopened_since(db, system_id)

        counted = drop_superseded(records, {k: at for k, (at, _) in reopened.items()})
    missing_signals = _missing_gate_evidence(counted)
    if linked_evidence == 0:
        missing_signals.append("link evidence to a risk, policy, or approval request")

    return {
        "systemId": system_id,
        "totalEvidence": total,
        "linkedEvidence": linked_evidence,
        "averageConfidence": avg_confidence,
        "highConfidenceEvidence": high_confidence_evidence,
        "evidenceTypes": [
            {"type": evidence_type, "count": count}
            for evidence_type, count in sorted(evidence_types.items(), key=lambda item: (-item[1], item[0]))
        ],
        "metadataSources": [
            {"source": source, "count": count}
            for source, count in sorted(metadata_sources.items(), key=lambda item: (-item[1], item[0]))
        ],
        "workflowState": workflow_state,
        "decisionReadiness": decision_readiness,
        "missingSignals": missing_signals,
        "recommendedNextStep": (
            "Link evidence to a governance entity before approval review."
            if linked_evidence == 0
            else "Use the evidence bundle for governance review and approval."
        ),
    }


@router.get("/status")
def governance_status():
    return {
        "status": "operational",
        "timestamp": _utc_now_iso(),
        "capabilities": ["policies", "approval-workflows", "evidence-linking"],
    }


def _already_created(db: Session, table: str, row_id: str, org_id: str) -> bool:
    """True when a create with this client id already ran for the caller's org; 409 if another org holds the id.

    ponytail: two concurrent replays can both see False; the primary key then rejects the second insert.
    """
    if table not in _SCOPED_IDS.values():
        raise ValueError("Unsupported creation table")
    row = db.execute(text(f"SELECT org_id FROM {table} WHERE id = :id"), {"id": row_id}).fetchone()
    if row is None:
        return False
    if row[0] != org_id:
        raise HTTPException(status_code=409, detail="This id is already in use")
    return True


@router.post("/workspaces", dependencies=[Depends(org_mutator)])
def create_workspace(request: WorkspaceCreateRequest, http: Request, db: Session = Depends(get_db)):
    org_id = _caller_org(http)
    workspace_id = str(request.id or uuid.uuid4())
    if request.id and _already_created(db, "governance_workspaces", workspace_id, org_id):
        row = db.execute(
            text("SELECT id, name, owner, created_at, updated_at FROM governance_workspaces WHERE id = :id"),
            {"id": workspace_id},
        ).fetchone()
        return _serialize_workspace_row(row)
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_workspaces (id, org_id, name, owner, created_at, updated_at) "
            "VALUES (:id, :org_id, :name, :owner, :created_at, :updated_at)"
        ),
        {
            "id": workspace_id,
            "org_id": org_id,
            "name": request.name,
            "owner": request.owner,
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()
    return {
        "id": workspace_id,
        "name": request.name,
        "owner": request.owner,
        "createdAt": now,
        "updatedAt": now,
    }


@router.get("/workspaces")
def list_workspaces(http: Request, db: Session = Depends(get_db)):
    rows = db.execute(
        text(
            "SELECT id, name, owner, created_at, updated_at "
            "FROM governance_workspaces WHERE org_id = :org_id ORDER BY created_at DESC"
        ),
        {"org_id": _caller_org(http)},
    ).fetchall()
    return [_serialize_workspace_row(row) for row in rows]


@router.post("/systems", dependencies=[Depends(org_mutator)])
def create_ai_system(request: AISystemCreateRequest, http: Request, db: Session = Depends(get_db)):
    org_id = _caller_org(http)
    system_id = str(request.id or uuid.uuid4())
    if not (request.id and _already_created(db, "governance_ai_systems", system_id, org_id)):
        _insert_ai_system(db, request, system_id, org_id)
        ensure_plan_assignments(db, org_id, [system_id])
    row = db.execute(
        text(
            "SELECT id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at "
            "FROM governance_ai_systems WHERE id = :id"
        ),
        {"id": system_id},
    ).fetchone()
    return _build_ai_system_payload(db, row)


def _insert_ai_system(db: Session, request: AISystemCreateRequest, system_id: str, org_id: str) -> None:
    workspace = db.execute(
        text("SELECT id FROM governance_workspaces WHERE id = :id"),
        {"id": request.workspace_id},
    ).fetchone()
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace not found")

    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_ai_systems (id, org_id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at) "
            "VALUES (:id, :org_id, :workspace_id, :name, :owner, :risk_tier, :lifecycle_stage, :metadata_json, :created_at, :updated_at)"
        ),
        {
            "id": system_id,
            "org_id": org_id,
            "workspace_id": request.workspace_id,
            "name": request.name,
            "owner": request.owner,
            "risk_tier": request.risk_tier,
            "lifecycle_stage": request.lifecycle_stage,
            # applicability is written only by PUT /systems/{id}/applicability, never taken from the client.
            "metadata_json": json.dumps({k: v for k, v in request.metadata.items() if k != "applicability"}),
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()


@router.get("/systems")
def list_ai_systems(
    http: Request,
    workspace_id: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    org_id = _caller_org(http)
    if workspace_id:
        rows = db.execute(
            text(
                "SELECT id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at "
                "FROM governance_ai_systems WHERE workspace_id = :workspace_id AND org_id = :org_id ORDER BY created_at DESC"
            ),
            {"workspace_id": workspace_id, "org_id": org_id},
        ).fetchall()
    else:
        rows = db.execute(
            text(
                "SELECT id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at "
                "FROM governance_ai_systems WHERE org_id = :org_id ORDER BY created_at DESC"
            ),
            {"org_id": org_id},
        ).fetchall()
    return _system_payloads(db, rows)


@router.get("/systems/{system_id}")
def get_ai_system(system_id: str, db: Session = Depends(get_db)):
    row = db.execute(
        text(
            "SELECT id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at "
            "FROM governance_ai_systems WHERE id = :id"
        ),
        {"id": system_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="AI system not found")
    return _build_ai_system_payload(db, row)


@router.get("/systems/{system_id}/connection")
def system_connection(
    system_id: str, http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Confirm the effective CLI destination without fetching or creating evidence."""
    _require_system_access(db, system_id, current_user)
    org_id = _caller_org(http)
    row = db.execute(text(
        "SELECT s.name, s.lifecycle_stage, "
        "(SELECT MAX(e.created_at) FROM governance_evidence e WHERE e.system_id = s.id) AS latest "
        "FROM governance_ai_systems s WHERE s.org_id = :org AND s.id = :sid"
    ), {"org": org_id, "sid": system_id}).first()
    if row is None:
        raise HTTPException(status_code=404, detail="AI system not found")
    return {
        "orgId": org_id, "systemId": system_id, "systemName": row.name,
        "lifecycleStage": row.lifecycle_stage, "latestEvidenceAt": row.latest,
    }


@router.get("/lifecycle/{system_id}/summary")
def get_ai_system_lifecycle_summary(system_id: str, db: Session = Depends(get_db)):
    row = db.execute(
        text(
            "SELECT id, workspace_id, name, owner, risk_tier, lifecycle_stage, metadata_json, created_at, updated_at "
            "FROM governance_ai_systems WHERE id = :id"
        ),
        {"id": system_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="AI system not found")
    payload = _build_ai_system_payload(db, row)
    return {
        "systemId": payload["id"],
        **payload["lifecycleSummary"],
    }


@router.get("/dashboard/risk")
def get_risk_dashboard(
    system_id: Optional[str] = Query(default=None),
    current_user: TokenData = Depends(get_current_active_user),
    membership: OrgMembership = Depends(org_member),
    db: Session = Depends(get_db),
):
    if system_id:
        from api.routes.violation_remediation import attach_tasks

        _require_system_access(db, system_id, current_user)
        dashboard = _fetch_risk_dashboard_payload(db, system_id)
        attach_tasks(db, membership.org_id, dashboard["risks"])
        return dashboard
    else:
        rows = db.execute(
            text(
                "SELECT id, system_id, title, severity, status, description, mitigation, likelihood, risk_score, source, categories_json, metadata_json, created_at, updated_at "
                "FROM governance_risks WHERE system_id IN (SELECT id FROM governance_ai_systems WHERE org_id = :org_id) "
                "ORDER BY risk_score DESC, created_at DESC LIMIT 50"
            ),
            {"org_id": membership.org_id},
        ).fetchall()
        return _risk_dashboard(rows, None)


@router.post("/risks/assess")
def assess_risks(
    request: RiskAssessmentRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_system_access(db, request.systemId, current_user, mutate=True)
    risk_id = str(uuid.uuid4())
    now = _utc_now_iso()
    severity = _normalize_severity(request.severity)
    likelihood = "possible"
    risk_score = _risk_score(severity, likelihood)
    title = f"{request.riskType.title()} risk"
    mitigation = (
        "Create remediation tasks, attach evaluation evidence, assign owners, "
        "and require a re-test before release approval."
    )

    db.execute(
        text(
            "INSERT INTO governance_risks "
            "(id, system_id, title, severity, status, description, mitigation, likelihood, risk_score, source, categories_json, metadata_json, created_at, updated_at) "
            "VALUES (:id, :system_id, :title, :severity, :status, :description, :mitigation, :likelihood, :risk_score, :source, :categories_json, :metadata_json, :created_at, :updated_at)"
        ),
        {
            "id": risk_id,
            "system_id": request.systemId,
            "title": title,
            "severity": severity,
            "status": "open",
            "description": request.description,
            "mitigation": mitigation,
            "likelihood": likelihood,
            "risk_score": risk_score,
            "source": "manual_assessment",
            "categories_json": json.dumps([request.riskType]),
            "metadata_json": json.dumps({"riskType": request.riskType, "isAutomated": False}),
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()

    automated_matches = _generate_automated_risks(request.systemId, request.riskType)
    top_matches = automated_matches[:3]

    return {
        "id": risk_id,
        "systemId": request.systemId,
        "title": title,
        "severity": severity,
        "status": "open",
        "description": request.description,
        "mitigation": mitigation,
        "likelihood": likelihood,
        "riskScore": risk_score,
        "source": "manual_assessment",
        "categories": [request.riskType],
        "timestamp": now,
        "automation": {
            "recommendedRisks": top_matches,
            "nextActions": [
                "Link the risk to evidence from bias, compliance, and monitoring runs.",
                "Create remediation work for failed controls and owners.",
                "Require re-test and approval workflow completion before release.",
            ],
        },
    }


@router.get("/compliance/frameworks")
def get_frameworks():
    """Frameworks from the pack catalogue, each with its active requirement keys as controls."""
    from api.routes.pack_catalogue import FRAMEWORK_KEYS, FRAMEWORKS

    return [
        {
            "id": fw.key,
            "name": fw.name,
            "description": fw.version or "",
            "priority": fw.priority,
            "controls": sorted(FRAMEWORK_KEYS[fw.key]),
        }
        for fw in FRAMEWORKS.values()
    ]


# ---------------------------------------------------------------------------
# System-scoped evidence and approval endpoints
# ---------------------------------------------------------------------------


@router.get("/systems/{system_id}/evidence")
def list_system_evidence(
    system_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """List all evidence items linked to an AI system."""
    _require_evidence_system_access(db, system_id, current_user)
    rows = db.execute(
        text(
            "SELECT id, system_id, control_id, evidence_type, title, source, content_json, "
            "confidence, status, uploaded_by, metadata_json, captured_at, created_at "
            "FROM governance_evidence WHERE system_id = :system_id ORDER BY created_at DESC"
        ),
        {"system_id": system_id},
    ).fetchall()
    return [
        {
            "id": row[0],
            "systemId": row[1],
            "controlId": row[2],
            "evidenceType": row[3],
            "title": row[4],
            "source": row[5],
            "content": _load_json_value(row[6], {}),
            "confidence": row[7],
            "status": row[8],
            "uploadedBy": row[9],
            "metadata": _load_json_value(row[10], {}),
            "capturedAt": row[11],
            "createdAt": row[12],
        }
        for row in rows
    ]


class SystemEvidenceCreateRequest(BaseModel):
    control_id: Optional[str] = None
    evidence_type: str = Field(min_length=1)
    title: Optional[str] = None
    source: Optional[str] = None
    content: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    status: str = Field(default="draft")
    uploaded_by: Optional[str] = None
    captured_at: Optional[str] = None


@router.post("/systems/{system_id}/evidence")
def create_system_evidence(
    system_id: str,
    request: SystemEvidenceCreateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Create an evidence item directly linked to an AI system."""
    membership = _require_evidence_system_access(
        db, system_id, current_user, mutate=True
    )
    _reject_record_only_type(request.evidence_type)
    if request.control_id:
        _require_untrusted_external_evidence_linking_enabled()
        _validate_control_link_scope(
            db, membership, system_id, "control", request.control_id
        )

    evidence_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_evidence "
            "(id, system_id, org_id, control_id, evidence_type, title, source, content_json, "
            "confidence, status, uploaded_by, metadata_json, captured_at, created_at) "
            "VALUES (:id, :system_id, :org_id, :control_id, :evidence_type, :title, :source, "
            ":content_json, :confidence, :status, :uploaded_by, :metadata_json, :captured_at, :created_at)"
        ),
        {
            "id": evidence_id,
            "system_id": system_id,
            "org_id": membership.org_id,
            "control_id": request.control_id,
            "evidence_type": request.evidence_type,
            "title": request.title,
            "source": request.source,
            "content_json": json.dumps(request.content),
            "confidence": request.confidence,
            "status": request.status,
            "uploaded_by": current_user.email or current_user.user_id,
            "metadata_json": "{}",
            "captured_at": request.captured_at or now,
            "created_at": now,
        },
    )
    db.commit()
    return {
        "id": evidence_id,
        "systemId": system_id,
        "controlId": request.control_id,
        "evidenceType": request.evidence_type,
        "title": request.title,
        "source": request.source,
        "confidence": request.confidence,
        "status": request.status,
        "uploadedBy": current_user.email or current_user.user_id,
        "capturedAt": request.captured_at or now,
        "createdAt": now,
    }


@router.get("/systems/{system_id}/approvals")
def list_system_approvals(
    system_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """List all approval requests linked to an AI system."""
    _require_system_access(db, system_id, current_user)
    rows = db.execute(
        text(
            "SELECT id, workflow_id, entity_type, entity_id, ai_system_id, requested_by, "
            "status, current_step, decision, decision_notes, decided_by, decided_at, created_at, updated_at "
            "FROM governance_approval_requests "
            "WHERE entity_type = 'ai_system' "
            "AND (entity_id = :system_id OR ai_system_id = :system_id) "
            "ORDER BY created_at DESC"
        ),
        {"system_id": system_id},
    ).fetchall()
    for row in rows:
        _require_approval_request_access(db, str(row[0]), current_user)
    return [
        {
            "id": row[0],
            "workflowId": row[1],
            "entityType": row[2],
            "entityId": row[3],
            "aiSystemId": row[4],
            "requestedBy": row[5],
            "status": row[6],
            "currentStep": row[7],
            "decision": row[8],
            "decisionNotes": row[9],
            "decidedBy": row[10],
            "decidedAt": row[11],
            "createdAt": row[12],
            "updatedAt": row[13],
        }
        for row in rows
    ]


@router.post("/systems/{system_id}/approvals")
def create_system_approval(
    system_id: str,
    request: SystemApprovalRequestCreateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Create an approval request for an AI system, using the default system workflow."""
    _require_system_access(db, system_id, current_user, mutate=True)
    _lock_release_system(db, system_id)
    actor = _authenticated_actor(current_user)

    now = _utc_now_iso()
    workflow_id = _ensure_system_approval_workflow(db, now)
    request_id = str(uuid.uuid4())
    db.execute(
        text(
            "INSERT INTO governance_approval_requests "
            "(id, workflow_id, entity_type, entity_id, ai_system_id, requested_by, "
            "status, current_step, created_at, updated_at) "
            "VALUES (:id, :workflow_id, :entity_type, :entity_id, :ai_system_id, "
            ":requested_by, :status, :current_step, :created_at, :updated_at)"
        ),
        {
            "id": request_id,
            "workflow_id": workflow_id,
            "entity_type": "ai_system",
            "entity_id": system_id,
            "ai_system_id": system_id,
            "requested_by": actor,
            "status": "pending",
            "current_step": 0,
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()
    return {
        "id": request_id,
        "workflowId": workflow_id,
        "entityType": "ai_system",
        "entityId": system_id,
        "aiSystemId": system_id,
        "requestedBy": actor,
        "status": "pending",
        "currentStep": 0,
        "createdAt": now,
        "updatedAt": now,
    }


@router.post("/approval-workflows")
def create_approval_workflow(
    request: ApprovalWorkflowCreateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_platform_workflow_admin(current_user)
    workflow_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_approval_workflows "
            "(id, name, entity_type, steps_json, is_active, created_by, created_at, updated_at) "
            "VALUES (:id, :name, :entity_type, :steps_json, :is_active, :created_by, :created_at, :updated_at)"
        ),
        {
            "id": workflow_id,
            "name": request.name,
            "entity_type": request.entity_type,
            "steps_json": json.dumps(request.steps),
            "is_active": True,
            "created_by": _authenticated_actor(current_user),
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()
    return {
        "id": workflow_id,
        "name": request.name,
        "entity_type": request.entity_type,
        "steps": request.steps,
        "is_active": True,
        "createdAt": now,
    }


@router.get("/approval-workflows")
def list_approval_workflows(
    entity_type: Optional[str] = Query(default=None),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if entity_type:
        rows = db.execute(
            text(
                "SELECT id, name, entity_type, steps_json, is_active, created_at "
                "FROM governance_approval_workflows WHERE entity_type = :entity_type ORDER BY created_at DESC"
            ),
            {"entity_type": entity_type},
        ).fetchall()
    else:
        rows = db.execute(
            text(
                "SELECT id, name, entity_type, steps_json, is_active, created_at "
                "FROM governance_approval_workflows ORDER BY created_at DESC"
            )
        ).fetchall()

    return [
        {
            "id": row[0],
            "name": row[1],
            "entity_type": row[2],
            "steps": json.loads(row[3]),
            "is_active": bool(row[4]),
            "createdAt": row[5],
        }
        for row in rows
    ]


@router.post("/approval-workflows/{workflow_id}/requests")
def create_approval_request(
    workflow_id: str,
    request: ApprovalRequestCreateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if request.entity_type != "ai_system":
        raise HTTPException(status_code=404, detail="Approval target not found")
    _require_system_access(db, request.entity_id, current_user, mutate=True)
    workflow = db.execute(
        text("SELECT id FROM governance_approval_workflows WHERE id = :id AND is_active = TRUE"),
        {"id": workflow_id},
    ).fetchone()
    if not workflow:
        raise HTTPException(status_code=404, detail="Active workflow not found")

    _lock_release_system(db, request.entity_id)
    current = _fetch_latest_system_approval(db, request.entity_id)
    if current and current["status"] == "pending":
        raise HTTPException(status_code=409, detail="This system already has a pending request.")

    request_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_approval_requests "
            "(id, workflow_id, entity_type, entity_id, ai_system_id, requested_by, status, current_step, decision_notes, created_at, updated_at) "
            "VALUES (:id, :workflow_id, :entity_type, :entity_id, :ai_system_id, :requested_by, :status, :current_step, :decision_notes, :created_at, :updated_at)"
        ),
        {
            "id": request_id,
            "workflow_id": workflow_id,
            "entity_type": request.entity_type,
            "entity_id": request.entity_id,
            "ai_system_id": request.entity_id,
            "requested_by": _authenticated_actor(current_user),
            "status": "pending",
            "current_step": 1,
            "decision_notes": "",
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()
    return {
        "id": request_id,
        "workflow_id": workflow_id,
        "entity_type": request.entity_type,
        "entity_id": request.entity_id,
        "status": "pending",
        "current_step": 1,
        "createdAt": now,
    }


def _gate_decision_block(gate: dict, notes: Optional[str]):
    """Return None when approval may proceed, else (status_code, detail)."""
    verdict = gate.get("verdict")
    if verdict == "no_go":
        open_checks = [c.get("label") for c in gate.get("checks", []) if c.get("state") == "open"]
        reasons = gate.get("reasons") or []
        return 409, {
            "message": "The release gate says no go: " + ("; ".join(reasons) if reasons else "required evidence is missing") + ".",
            "gate": {
                "verdict": verdict,
                "confidence": gate.get("confidence"),
                "reasons": reasons,
                "openChecks": open_checks,
            },
        }
    # Older dashboard clients sent this canned text without asking the reviewer.
    if verdict == "conditional_go" and (notes or "").strip() in {"", "Approved after assurance review."}:
        return 422, {
            "message": "The release gate is conditional go. State the conditions you accept in the notes to approve.",
            "gate": {"verdict": verdict, "confidence": gate.get("confidence"), "reasons": gate.get("reasons") or []},
        }
    return None


def _release_blockers(db: Session, system_id: str) -> Optional[Dict[str, Any]]:
    """None when nothing blocks approval, else the 409 detail: open high or critical findings, active critical tasks."""
    findings = _fetch_stored_risk_summary(db, system_id)["openHighOrCritical"]
    tasks = sum(
        1 for task in _fetch_remediation_tasks(db, system_id)
        if task.get("priority") == "critical" and (task.get("status") or "open") in ACTIVE_REMEDIATION_STATUSES
    )
    from src.application.services import prohibited_screen_store as screen_store

    screen = screen_store.blocking_state(screen_store.read(db, system_id))
    if not findings and not tasks and not screen:
        return None
    parts = [
        "an unresolved EU AI Act Art 5 screen" if screen else "",
        f"{findings} open high or critical finding{'' if findings == 1 else 's'}" if findings else "",
        f"{tasks} active critical remediation task{'' if tasks == 1 else 's'}" if tasks else "",
    ]
    return {
        "message": "Approval is blocked by " + " and ".join(p for p in parts if p) + ". Resolve them first; the release can still be rejected.",
        "blockers": {"openHighOrCriticalFindings": findings, "activeCriticalTasks": tasks, **({"prohibitedPracticeScreen": screen} if screen else {})},
    }


@router.post("/approval-requests/{request_id}/decision")
def make_approval_decision(
    request_id: str,
    request: ApprovalDecisionRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    approval_system_id = _require_approval_request_access(
        db,
        request_id,
        current_user,
        mutate=True,
    )
    new_status = "approved" if request.decision == "approved" else "rejected"
    _lock_release_system(db, approval_system_id)
    existing = _fetch_latest_system_approval(db, approval_system_id)
    if not existing or existing["id"] != request_id:
        raise HTTPException(status_code=409, detail="This request is no longer current. Reload the system before deciding.")
    now = _utc_now_iso()
    from api.routes.fairness_runs import _gate_payload  # function-level: that router imports this one

    system = db.execute(text("SELECT risk_tier FROM governance_ai_systems WHERE id = :id"), {"id": approval_system_id}).fetchone()
    # The evidence alone: an earlier rejection must not stop the reviewer approving this request.
    gate = _gate_payload(db, approval_system_id, system[0] if system else "medium", with_decision=False)
    if new_status == "approved":
        blocked = _gate_decision_block(gate, request.notes)
        if blocked:
            raise HTTPException(status_code=blocked[0], detail=blocked[1])
        from src.application.services.environmental_service import env_gate_status

        membership = _require_system_access(
            db,
            approval_system_id,
            current_user,
            mutate=True,
        )
        environmental_gate = env_gate_status(
            db,
            approval_system_id,
            org_id=membership.org_id,
        )
        if environmental_gate.get("blocked"):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": environmental_gate.get("reason"),
                    "environmentalGate": environmental_gate,
                },
            )
        blockers = _release_blockers(db, approval_system_id)
        if blockers:
            raise HTTPException(status_code=409, detail=blockers)
    actor = _authenticated_actor(current_user)
    result = db.execute(
        text(
            "UPDATE governance_approval_requests "
            "SET status = :status, decision = :status, decision_notes = :notes, "
            "decided_by = :decided_by, decided_at = :updated_at, updated_at = :updated_at "
            "WHERE id = :id AND status = 'pending'"
        ),
        {
            "status": new_status,
            "notes": request.notes,
            "decided_by": actor,
            "updated_at": now,
            "id": request_id,
        },
    )
    if result.rowcount == 0:
        current = db.execute(
            text("SELECT status FROM governance_approval_requests WHERE id = :id"),
            {"id": request_id},
        ).fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Approval request not found")
        raise HTTPException(
            status_code=409,
            detail=f"Request is already '{current[0]}'; only pending requests can be decided",
        )

    decision_id = str(uuid.uuid4())
    db.execute(
        text(
            "INSERT INTO governance_approval_decisions (id, request_id, decision, notes, decided_by, created_at) "
            "VALUES (:id, :request_id, :decision, :notes, :decided_by, :created_at)"
        ),
        {
            "id": decision_id,
            "request_id": request_id,
            "decision": new_status,
            "notes": request.notes,
            "decided_by": actor,
            "created_at": now,
        },
    )
    from src.application.services.decision_seal_service import seal_decision

    seal = seal_decision(
        db,
        system_id=approval_system_id,
        request_id=request_id,
        decision_id=decision_id,
        decision=new_status,
        sealed_by=actor,
        gate=gate,
        actor_id=current_user.user_id,
    )
    persist_lifecycle_stages(db, "id = :id", {"id": approval_system_id})  # an approval moves the system to operate now

    db.commit()
    return {
        "id": request_id,
        "status": new_status,
        "notes": request.notes,
        "updatedAt": now,
        "seal": seal,
    }


@router.get("/approval-requests/{request_id}")
def get_approval_request(
    request_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_approval_request_access(db, request_id, current_user)
    row = db.execute(
        text(
            "SELECT id, workflow_id, entity_type, entity_id, requested_by, status, current_step, decision_notes, created_at, updated_at "
            "FROM governance_approval_requests WHERE id = :id"
        ),
        {"id": request_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Approval request not found")

    return _serialize_approval_request_row(row)


@router.get("/approval-requests")
def list_approval_requests(
    entity_type: str = Query(min_length=1),
    entity_id: Optional[str] = Query(default=None),
    status: Optional[Literal["pending", "approved", "rejected"]] = None,
    limit: Optional[int] = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    member: OrgMembership = Depends(org_member),
    db: Session = Depends(get_db),
):
    """Authorize once for the selected org. Legacy clients still receive all rows by default."""
    if entity_type != "ai_system":
        raise HTTPException(status_code=404, detail="Approval requests not found")
    params = {"org": member.org_id, "limit": limit, "offset": offset}
    filters = [
        "s.org_id = :org", "r.entity_type = 'ai_system'",
        "(r.ai_system_id IS NULL OR r.ai_system_id = '' OR r.ai_system_id = r.entity_id)",
    ]
    if entity_id:
        if not db.scalar(text("SELECT 1 FROM governance_ai_systems WHERE org_id=:org AND id=:id"),
                         {"org": member.org_id, "id": entity_id}):
            raise HTTPException(status_code=404, detail="AI system not found")
        params["id"] = entity_id
        filters.append("r.entity_id = :id")
    if status:
        params["status"] = status
        filters.append("r.status = :status")
    rows = db.execute(text(
        "SELECT r.id, r.workflow_id, r.entity_type, r.entity_id, r.requested_by, r.status, r.current_step, "
        "r.decision_notes, r.created_at, r.updated_at FROM governance_approval_requests r "
        "JOIN governance_ai_systems s ON s.id = r.entity_id WHERE " + " AND ".join(filters)
        + " ORDER BY r.created_at DESC, r.id DESC LIMIT :limit OFFSET :offset"
    ), params)
    return [_serialize_approval_request_row(row) for row in rows]


@router.get("/approval-requests/{request_id}/decisions")
def list_approval_decisions(
    request_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_approval_request_access(db, request_id, current_user)
    return _fetch_approval_decisions(db, request_id)


@router.get("/approval/system/{system_id}")
def get_system_approval_status(
    system_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_system_access(db, system_id, current_user)
    request = _fetch_latest_system_approval(db, system_id)
    if request:
        _require_approval_request_access(db, request["id"], current_user)
    stage = db.scalar(text("SELECT lifecycle_stage FROM governance_ai_systems WHERE id = :id"), {"id": system_id})
    return {
        "systemId": system_id,
        **({"retired": True} if stage == "retired" else {}),
        "request": request,
        "decisions": _fetch_approval_decisions(db, request["id"]) if request else [],
    }


def _tell_reviewers_a_decision_waits(
    db: Session, system_id: str, request_id: str, current_user: TokenData,
) -> None:
    """Email the organisation's owners and admins (not the requester) a link to the exact release request."""
    from src.application.services.reviewer_notify import decision_email, reviewer_emails, send_in_background

    row = db.execute(
        text("SELECT name, org_id, risk_tier FROM governance_ai_systems WHERE id = :id"), {"id": system_id}
    ).fetchone()
    if not row:
        return
    name, org_id, tier = row
    send_in_background(
        reviewer_emails(db, org_id, current_user.user_id),
        f"Release decision waiting: {name}",
        decision_email(
            f"{name} is waiting for a release decision",
            [f"{_authenticated_actor(current_user)} asked for a release decision on {name} ({tier} risk).",
             "Open it to see what is proven, what is only claimed, and decide."],
            f"/systems/{quote(system_id, safe='')}?{urlencode({'decide': request_id})}",
        ),
    )


@router.post("/approval/system/{system_id}/request")
def create_system_approval_request(
    system_id: str,
    request: SystemApprovalRequestCreateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_system_access(db, system_id, current_user, mutate=True)
    _lock_release_system(db, system_id)
    actor = _authenticated_actor(current_user)
    existing = _fetch_latest_system_approval(db, system_id)
    if existing and existing["status"] == "pending":
        _require_approval_request_access(db, existing["id"], current_user, mutate=True)
        return {
            "systemId": system_id,
            "request": existing,
            "decisions": _fetch_approval_decisions(db, existing["id"]),
        }

    now = _utc_now_iso()
    workflow_id = _ensure_system_approval_workflow(db, now)

    request_id = str(uuid.uuid4())
    db.execute(
        text(
            "INSERT INTO governance_approval_requests "
            "(id, workflow_id, entity_type, entity_id, ai_system_id, requested_by, status, current_step, decision_notes, created_at, updated_at) "
            "VALUES (:id, :workflow_id, :entity_type, :entity_id, :ai_system_id, :requested_by, :status, :current_step, :decision_notes, :created_at, :updated_at)"
        ),
        {
            "id": request_id,
            "workflow_id": workflow_id,
            "entity_type": "ai_system",
            "entity_id": system_id,
            "ai_system_id": system_id,
            "requested_by": actor,
            "status": "pending",
            "current_step": 1,
            "decision_notes": "",
            "created_at": now,
            "updated_at": now,
        },
    )
    db.commit()
    _tell_reviewers_a_decision_waits(db, system_id, request_id, current_user)

    created_request = {
        "id": request_id,
        "workflow_id": workflow_id,
        "entity_type": "ai_system",
        "entity_id": system_id,
        "requested_by": actor,
        "status": "pending",
        "current_step": 1,
        "decision_notes": "",
        "createdAt": now,
        "updatedAt": now,
    }
    return {
        "systemId": system_id,
        "request": created_request,
        "decisions": [],
    }


# ---------------------------------------------------------------------------
# Evidence Hub V2 — item-level CRUD and link management
# ---------------------------------------------------------------------------

def _require_evidence_system_access(
    db: Session,
    system_id: str,
    current_user: TokenData,
    *,
    mutate: bool = False,
) -> OrgMembership:
    return _require_system_access(db, system_id, current_user, mutate=mutate)


def _require_evidence_item_access(
    db: Session,
    evidence_id: str,
    current_user: TokenData,
    *,
    mutate: bool = False,
) -> tuple[str, OrgMembership]:
    row = db.execute(
        text("SELECT system_id FROM governance_evidence WHERE id = :id"),
        {"id": evidence_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Evidence not found")
    system_id = str(row[0])
    return system_id, _require_evidence_system_access(
        db, system_id, current_user, mutate=mutate
    )


def _validate_control_link_scope(
    db: Session,
    membership: OrgMembership,
    system_id: str,
    entity_type: str,
    entity_id: str,
) -> None:
    if entity_type != "control":
        return
    assessment = db.execute(
        text(
            "SELECT id FROM governance_control_assessments "
            "WHERE id = :id AND org_id = :org_id AND system_id = :system_id"
        ),
        {
            "id": entity_id,
            "org_id": membership.org_id,
            "system_id": system_id,
        },
    ).fetchone()
    if not assessment:
        raise HTTPException(status_code=404, detail="Control assessment not found")


def _serialize_evidence_item_v2(row: Any, link_rows: List[Any]) -> Dict[str, Any]:
    """Serialize a full evidence row (V2 schema with title, status, tags, folder)."""
    content = _load_json_value(row[3], {})
    metadata = _load_json_value(row[5], {})
    confidence = float(row[4])
    links = [
        {"id": lr[0], "entityType": lr[1], "entityId": lr[2], "createdAt": lr[3]}
        for lr in link_rows
    ]
    tags = metadata.get("tags") if isinstance(metadata.get("tags"), list) else []
    folder = metadata.get("folder") or ""
    artifact_kind = metadata.get("artifact_kind") or "narrative"
    file_url = metadata.get("file_url") or ""
    file_name = metadata.get("file_name") or ""
    file_size = metadata.get("file_size") or 0
    created_at = row[6] or ""
    # Stale = older than 90 days
    stale = False
    try:
        created_dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        age_days = (datetime.now(timezone.utc) - created_dt).days
        stale = age_days > 90
    except Exception:
        pass
    return {
        "id": row[0],
        "systemId": row[1],
        "type": row[2],
        "title": row[7] or "",
        # The check this kind of evidence relates to, even if a newer record now decides it.
        "gateCheck": gate_check({"type": row[2], "content": content}),
        "source": row[8] or "",
        "status": row[9] or "draft",
        "uploadedBy": row[10] or "",
        "capturedAt": row[11] or created_at,
        "content": content,
        "confidence": confidence,
        "metadata": metadata,
        "tags": tags,
        "folder": folder,
        "artifactKind": artifact_kind,
        "fileUrl": file_url,
        "fileName": file_name,
        "fileSize": file_size,
        "timestamp": created_at,
        "stale": stale,
        "linkedEntityCount": len(links),
        "linkedEntities": links,
        "metadataSummary": _evidence_metadata_summary(metadata, content, len(links), confidence),
        "workflowState": "linked" if links else "collected",
    }


def _fetch_evidence_item_v2(db: Session, evidence_id: str) -> Optional[Dict[str, Any]]:
    row = db.execute(
        text(
            "SELECT id, system_id, evidence_type, content_json, confidence, metadata_json, "
            "created_at, title, source, status, uploaded_by, captured_at "
            "FROM governance_evidence WHERE id = :id"
        ),
        {"id": evidence_id},
    ).fetchone()
    if not row:
        return None
    link_rows = db.execute(
        text(
            "SELECT id, entity_type, entity_id, created_at "
            "FROM governance_evidence_links WHERE evidence_id = :eid ORDER BY created_at DESC"
        ),
        {"eid": evidence_id},
    ).fetchall()
    return _serialize_evidence_item_v2(row, link_rows)


def _fetch_evidence_records_v2(db: Session, system_id: str) -> List[Dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, system_id, evidence_type, content_json, confidence, metadata_json, "
            "created_at, title, source, status, uploaded_by, captured_at "
            "FROM governance_evidence WHERE system_id = :system_id ORDER BY created_at DESC"
        ),
        {"system_id": system_id},
    ).fetchall()
    if not rows:
        return []
    evidence_ids = [r[0] for r in rows]
    # Bulk fetch links
    placeholders = ",".join(f":eid{i}" for i in range(len(evidence_ids)))
    link_rows = db.execute(
        text(
            f"SELECT evidence_id, id, entity_type, entity_id, created_at "
            f"FROM governance_evidence_links WHERE evidence_id IN ({placeholders}) "
            f"ORDER BY created_at DESC"
        ),
        {f"eid{i}": eid for i, eid in enumerate(evidence_ids)},
    ).fetchall()
    links_by_evidence_id: Dict[str, List[Any]] = {}
    for lr in link_rows:
        links_by_evidence_id.setdefault(lr[0], []).append((lr[1], lr[2], lr[3], lr[4]))
    return [
        _serialize_evidence_item_v2(row, links_by_evidence_id.get(row[0], []))
        for row in rows
    ]


class EvidenceUpdateRequest(BaseModel):
    title: Optional[str] = None
    status: Optional[str] = None
    tags: Optional[List[str]] = None
    folder: Optional[str] = None
    artifact_kind: Optional[str] = None
    file_url: Optional[str] = None
    file_name: Optional[str] = None
    file_size: Optional[int] = None


class EvidenceLinkItemRequest(BaseModel):
    entity_type: str = Field(min_length=1)
    entity_id: str = Field(min_length=1)


class EvidenceCollectV2Request(BaseModel):
    system_id: str = Field(min_length=1)
    type: str = Field(min_length=1)
    title: Optional[str] = None
    content: Dict[str, Any] = Field(default_factory=dict)
    # No default: a confidence nobody chose would be stored and shown as if someone had.
    confidence: float = Field(ge=0.0, le=1.0)
    tags: List[str] = Field(default_factory=list)
    folder: str = ""
    artifact_kind: str = "narrative"
    file_url: str = ""
    file_name: str = ""
    file_size: int = 0
    uploaded_by: Optional[str] = None


@router.get("/evidence-v2/{system_id}")
def list_evidence_v2(
    system_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """List evidence for a system with V2 schema (tags, folder, stale, full links)."""
    _require_evidence_system_access(db, system_id, current_user)
    return _fetch_evidence_records_v2(db, system_id)


@router.get("/evidence-item/{evidence_id}")
def get_evidence_item(
    evidence_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    system_id: Optional[str] = None,
):
    """Fetch a single evidence item by ID."""
    record_system_id, _ = _require_evidence_item_access(db, evidence_id, current_user)
    if system_id is not None and record_system_id != system_id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    item = _fetch_evidence_item_v2(db, evidence_id)
    if not item:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return item


@router.patch("/evidence-item/{evidence_id}")
def update_evidence_item(
    evidence_id: str,
    request: EvidenceUpdateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Update evidence title, status, tags, folder, or artifact metadata."""
    _require_evidence_item_access(db, evidence_id, current_user, mutate=True)
    row = db.execute(
        text(
            "SELECT id, metadata_json, content_json "
            "FROM governance_evidence WHERE id = :id"
        ),
        {"id": evidence_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Evidence not found")

    metadata = _load_json_value(row[1], {})
    content = _load_json_value(row[2], {})
    # Fields the PATCH omits keep their stored values, so gate on the result.
    if _requests_external_url_artifact(
        artifact_kind=(
            request.artifact_kind
            if request.artifact_kind is not None
            else metadata.get("artifact_kind")
        ),
        file_url=(
            request.file_url if request.file_url is not None else metadata.get("file_url")
        ),
        content=content,
    ):
        _require_untrusted_external_evidence_linking_enabled()
    if request.tags is not None:
        metadata["tags"] = request.tags
    if request.folder is not None:
        metadata["folder"] = request.folder
    if request.artifact_kind is not None:
        metadata["artifact_kind"] = request.artifact_kind
    if request.file_url is not None:
        metadata["file_url"] = request.file_url
    if request.file_name is not None:
        metadata["file_name"] = request.file_name
    if request.file_size is not None:
        metadata["file_size"] = request.file_size

    updates: Dict[str, Any] = {"id": evidence_id, "metadata_json": json.dumps(metadata)}
    set_clauses = ["metadata_json = :metadata_json"]
    if request.title is not None:
        updates["title"] = request.title
        set_clauses.append("title = :title")
    if request.status is not None:
        updates["status"] = request.status
        set_clauses.append("status = :status")

    db.execute(
        text(f"UPDATE governance_evidence SET {', '.join(set_clauses)} WHERE id = :id"),
        updates,
    )
    db.commit()
    return _fetch_evidence_item_v2(db, evidence_id)


@router.post("/evidence-item/{evidence_id}/links")
def add_evidence_item_link(
    evidence_id: str,
    request: EvidenceLinkItemRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Add a cross-entity link to an evidence item."""
    system_id, membership = _require_evidence_item_access(
        db, evidence_id, current_user, mutate=True
    )
    _require_untrusted_external_evidence_linking_enabled()
    _validate_control_link_scope(
        db, membership, system_id, request.entity_type, request.entity_id
    )
    link_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_evidence_links (id, evidence_id, entity_type, entity_id, created_at) "
            "VALUES (:id, :evidence_id, :entity_type, :entity_id, :created_at)"
        ),
        {
            "id": link_id,
            "evidence_id": evidence_id,
            "entity_type": request.entity_type,
            "entity_id": request.entity_id,
            "created_at": now,
        },
    )
    db.commit()
    return {"id": link_id, "evidenceId": evidence_id, "entityType": request.entity_type, "entityId": request.entity_id, "createdAt": now}


@router.delete("/evidence-item/{evidence_id}/links/{link_id}")
def remove_evidence_item_link(
    evidence_id: str,
    link_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Remove a cross-entity link from an evidence item."""
    _require_evidence_item_access(db, evidence_id, current_user, mutate=True)
    result = db.execute(
        text("DELETE FROM governance_evidence_links WHERE id = :link_id AND evidence_id = :evidence_id"),
        {"link_id": link_id, "evidence_id": evidence_id},
    )
    db.commit()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Link not found")
    return {"deleted": True, "id": link_id}


@router.post("/evidence/collect-v2")
def collect_evidence_v2(
    request: EvidenceCollectV2Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Collect evidence with V2 schema support (tags, folder, artifact_kind, file_url)."""
    membership = _require_evidence_system_access(
        db, request.system_id, current_user, mutate=True
    )
    _reject_record_only_type(request.type)
    if _requests_external_url_artifact(
        artifact_kind=request.artifact_kind,
        file_url=request.file_url,
        content=request.content,
    ):
        _require_untrusted_external_evidence_linking_enabled()
    evidence_id = str(uuid.uuid4())
    now = _utc_now_iso()
    metadata: Dict[str, Any] = {
        "tags": request.tags,
        "folder": request.folder,
        "artifact_kind": request.artifact_kind,
        "file_url": request.file_url,
        "file_name": request.file_name,
        "file_size": request.file_size,
    }
    db.execute(
        text(
            "INSERT INTO governance_evidence "
            "(id, system_id, org_id, evidence_type, title, content_json, confidence, status, uploaded_by, metadata_json, captured_at, created_at) "
            "VALUES (:id, :system_id, :org_id, :evidence_type, :title, :content_json, :confidence, :status, :uploaded_by, :metadata_json, :captured_at, :created_at)"
        ),
        {
            "id": evidence_id,
            "system_id": request.system_id,
            "org_id": membership.org_id,
            "evidence_type": request.type,
            "title": request.title or "",
            "content_json": json.dumps(request.content),
            "confidence": request.confidence,
            "status": "draft",
            "uploaded_by": current_user.email or current_user.user_id,
            "metadata_json": json.dumps(metadata),
            "captured_at": now,
            "created_at": now,
        },
    )
    db.commit()
    item = _fetch_evidence_item_v2(db, evidence_id)
    return item


@router.post("/evidence/collect")
def collect_evidence(
    request: EvidenceCollectRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    membership = _require_evidence_system_access(
        db, request.system_id, current_user, mutate=True
    )
    _reject_record_only_type(request.type)
    if _requests_external_url_artifact(
        artifact_kind=request.metadata.get("artifact_kind"),
        file_url=request.metadata.get("file_url"),
        content=request.content,
    ):
        _require_untrusted_external_evidence_linking_enabled()
    # A client cannot declare its own record measured; the gate reads what is left as manual.
    metadata = {k: v for k, v in request.metadata.items() if k not in GATE_PROVENANCE_KEYS}
    evidence_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_evidence "
            "(id, system_id, org_id, evidence_type, content_json, confidence, status, uploaded_by, "
            "metadata_json, captured_at, created_at) "
            "VALUES (:id, :system_id, :org_id, :evidence_type, :content_json, :confidence, :status, "
            ":uploaded_by, :metadata_json, :captured_at, :created_at)"
        ),
        {
            "id": evidence_id,
            "system_id": request.system_id,
            "org_id": membership.org_id,
            "evidence_type": request.type,
            "content_json": json.dumps(request.content),
            "confidence": request.confidence,
            "status": "draft",
            "uploaded_by": current_user.email or current_user.user_id,
            "metadata_json": json.dumps(metadata),
            "captured_at": now,
            "created_at": now,
        },
    )
    db.commit()
    return {
        "id": evidence_id,
        "systemId": request.system_id,
        "type": request.type,
        "content": request.content,
        "confidence": request.confidence,
        "metadata": metadata,
        "timestamp": now,
        "linkedEntityCount": 0,
        "linkedEntities": [],
        "metadataSummary": _evidence_metadata_summary(metadata, request.content, 0, request.confidence),
        "workflowState": "collected",
    }


@router.post("/evidence/upload")
def upload_evidence(
    request: EvidenceCollectRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    # Alias to keep frontend contract compatibility.
    return collect_evidence(request, current_user, db)


@router.post("/evidence/collections")
def link_evidence_to_entity(
    request: EvidenceLinkRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    system_id, membership = _require_evidence_item_access(
        db, request.evidence_id, current_user, mutate=True
    )
    _require_untrusted_external_evidence_linking_enabled()
    _validate_control_link_scope(
        db, membership, system_id, request.entity_type, request.entity_id
    )

    link_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_evidence_links (id, evidence_id, entity_type, entity_id, created_at) "
            "VALUES (:id, :evidence_id, :entity_type, :entity_id, :created_at)"
        ),
        {
            "id": link_id,
            "evidence_id": request.evidence_id,
            "entity_type": request.entity_type,
            "entity_id": request.entity_id,
            "created_at": now,
        },
    )
    db.commit()

    return {
        "id": link_id,
        "evidence_id": request.evidence_id,
        "entity_type": request.entity_type,
        "entity_id": request.entity_id,
        "createdAt": now,
    }


@router.get("/evidence/{system_id}/summary")
def get_evidence_summary(
    system_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_evidence_system_access(db, system_id, current_user)
    records = _fetch_evidence_records(db, system_id)
    return _summarize_evidence(records, system_id, db)


@router.get("/evidence/{system_id}")
def list_evidence(
    system_id: str,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_evidence_system_access(db, system_id, current_user)
    return _fetch_evidence_records(db, system_id)


@router.get("/remediation")
def list_remediation_tasks(
    system_id: str = Query(min_length=1),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_system_access(db, system_id, current_user)
    rows = db.execute(
        text(
            "SELECT id, system_id, title, description, source_type, source_id, linked_risk_ids_json, "
            "owner, priority, due_date, status, retest_required, retest_status, notes, created_at, updated_at "
            "FROM governance_remediation_tasks WHERE system_id = :system_id "
            "ORDER BY created_at DESC"
        ),
        {"system_id": system_id},
    ).fetchall()
    tasks = [_serialize_remediation_task_row(row) for row in rows]
    return {
        "tasks": tasks,
        "summary": _summarize_remediation_tasks(tasks, system_id),
    }


def insert_remediation_task(db: Session, request: "RemediationCreateRequest") -> tuple:
    """Add an open remediation task in the caller's transaction (the caller commits); returns (id, created_at)."""
    task_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_remediation_tasks "
            "(id, system_id, title, description, source_type, source_id, linked_risk_ids_json, owner, priority, due_date, status, retest_required, retest_status, notes, created_at, updated_at) "
            "VALUES (:id, :system_id, :title, :description, :source_type, :source_id, :linked_risk_ids_json, :owner, :priority, :due_date, :status, :retest_required, :retest_status, :notes, :created_at, :updated_at)"
        ),
        {
            "id": task_id,
            "system_id": request.system_id,
            "title": request.title,
            "description": request.description,
            "source_type": request.source_type,
            "source_id": request.source_id,
            "linked_risk_ids_json": json.dumps(request.linked_risk_ids),
            "owner": request.owner,
            "priority": request.priority,
            "due_date": request.due_date,
            "status": "open",
            "retest_required": 1 if request.retest_required else 0,
            "retest_status": "not_started",
            "notes": request.notes,
            "created_at": now,
            "updated_at": now,
        },
    )
    return task_id, now


@router.post("/remediation")
def create_remediation_task(
    request: RemediationCreateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    membership = _require_system_access(db, request.system_id, current_user, mutate=True, lock=True)
    risk_ids = _task_risk_ids({
        "linkedRiskIds": request.linked_risk_ids, "sourceType": request.source_type, "sourceId": request.source_id,
    })
    _check_task_finding(db, request.system_id, risk_ids, request.expectedFinding)
    # Legacy task imports may name external references. Registered findings must be on this system.
    if risk_ids and db.scalar(
        text("SELECT 1 FROM governance_risks WHERE id = ANY(:ids) AND system_id != :system LIMIT 1"),
        {"ids": list(risk_ids), "system": request.system_id},
    ):
        raise HTTPException(404, "Finding not found on this system")
    task_id, now = insert_remediation_task(db, request)
    _sync_task_findings(db, membership.org_id, request.system_id, risk_ids)
    db.commit()
    return {
        "id": task_id,
        "systemId": request.system_id,
        "title": request.title,
        "description": request.description,
        "sourceType": request.source_type,
        "sourceId": request.source_id,
        "linkedRiskIds": request.linked_risk_ids,
        "owner": request.owner,
        "priority": request.priority,
        "dueDate": request.due_date,
        "status": "open",
        "retestRequired": request.retest_required,
        "retestStatus": "not_started",
        "notes": request.notes,
        "createdAt": now,
        "updatedAt": now,
    }


def _task_risk_ids(task: Dict[str, Any]) -> set:
    ids = set(task.get("linkedRiskIds") or [])
    if task.get("sourceType") == "risk" and task.get("sourceId"):
        ids.add(task["sourceId"])
    return ids


def _check_task_finding(db: Session, system_id: str, linked: set, expected: Optional[FindingRevision]) -> None:
    """Under the system lock, check the finding shown with the task. Retests can change just the finding."""
    if expected is None:
        return  # Older integrations can create and edit tasks independently of Findings.
    if expected.id not in linked or not db.scalar(
        text("SELECT 1 FROM governance_risks WHERE id = :id AND system_id = :system AND updated_at = :version"),
        {"id": expected.id, "system": system_id, "version": expected.updatedAt},
    ):
        raise HTTPException(409, "The linked finding changed. Reload the tasks and review the latest evidence.")


def _task_resolution(db: Session, org_id: str, risk_id: str, tasks: List[dict], now: str) -> Optional[dict]:
    from api.routes.violation_remediation import has_open_violation

    linked = [t for t in tasks if risk_id in _task_risk_ids(t)]
    if not linked or any(t["status"] not in ("closed", "resolved") for t in linked):
        return None
    # A compliance violation has its own team task and verification. A general task cannot replace it.
    if has_open_violation(db, org_id, risk_id):
        return None
    return {"method": "tasks", "taskIds": sorted(t["id"] for t in linked), "at": now}


def _sync_task_findings(db: Session, org_id: str, system_id: str, risk_ids: set, *, completed: bool = False) -> None:
    """Under the system lock, only task-based closures can be reversed by new work."""
    if not risk_ids:
        return
    rows = db.execute(
        text("SELECT id, system_id, status, metadata_json, updated_at FROM governance_risks "
             "WHERE system_id = :system AND id = ANY(:ids)"),
        {"ids": list(risk_ids), "system": system_id},
    ).all()
    tasks = _fetch_remediation_tasks(db, system_id)
    now = _utc_now_iso()
    for row in rows:
        metadata = _load_json_value(row.metadata_json, {})
        status = row.status
        active = any(t["status"] in ACTIVE_REMEDIATION_STATUSES and row.id in _task_risk_ids(t) for t in tasks)
        if status == "resolved":
            resolution = metadata.get("resolution")
            if not isinstance(resolution, dict) or resolution.get("method") != "tasks":
                continue
            if not active:
                continue
            metadata.pop("resolution")
            status = "open"
        elif status == "open":
            if completed and (resolution := _task_resolution(db, org_id, row.id, tasks, now)):
                metadata["resolution"] = resolution
                status = "resolved"
        elif status == RISK_ACCEPTANCE_PENDING:
            # Only this proposal can defer a last-task completion. A failed retest discards it.
            pending = metadata.get("pendingAcceptance")
            if isinstance(pending, dict):
                if active:
                    pending.pop("tasksCompleted", None)
                elif completed:
                    pending["tasksCompleted"] = True
        else:
            continue
        # A pending decision must still be explicitly settled. Refresh its version for reviewers.
        _write_finding(db, row, status, metadata, now)


@router.patch("/remediation/{task_id}")
def update_remediation_task(
    task_id: str,
    request: RemediationUpdateRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    org_id: Optional[str] = None,
):
    row = db.execute(
        text(
            "SELECT id, system_id, title, description, source_type, source_id, linked_risk_ids_json, "
            "owner, priority, due_date, status, retest_required, retest_status, notes, created_at, updated_at "
            "FROM governance_remediation_tasks WHERE id = :id"
        ),
        {"id": task_id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Remediation task not found")
    membership = _require_system_access(db, row.system_id, current_user, mutate=True, expected_org=org_id, lock=True)
    if request.expectedUpdatedAt is not None and row.updated_at != request.expectedUpdatedAt:
        raise HTTPException(409, "This task changed. Reload it before updating it.")

    linked = _task_risk_ids(_serialize_remediation_task_row(row))
    _check_task_finding(db, row.system_id, linked, request.expectedFinding)
    updates: Dict[str, Any] = {"id": task_id, "updated_at": _utc_now_iso(), "previous": row.updated_at}
    set_parts: List[str] = []
    if request.status is not None:
        set_parts.append("status = :status")
        updates["status"] = request.status
    if request.notes is not None:
        set_parts.append("notes = :notes")
        updates["notes"] = request.notes
    if not set_parts:
        return _serialize_remediation_task_row(row)

    set_parts.append("updated_at = :updated_at")
    if not db.execute(
        text(f"UPDATE governance_remediation_tasks SET {', '.join(set_parts)} WHERE id = :id AND updated_at = :previous"),
        updates,
    ).rowcount:
        db.rollback()
        raise HTTPException(409, "This task changed. Reload it before updating it.")
    if request.status is not None and request.status != row.status:
        _sync_task_findings(
            db, membership.org_id, row.system_id, linked,
            completed=row.status in ACTIVE_REMEDIATION_STATUSES and request.status in ("closed", "resolved"),
        )

    updated_row = db.execute(
        text(
            "SELECT id, system_id, title, description, source_type, source_id, linked_risk_ids_json, "
            "owner, priority, due_date, status, retest_required, retest_status, notes, created_at, updated_at "
            "FROM governance_remediation_tasks WHERE id = :id"
        ),
        {"id": task_id},
    ).fetchone()
    if not updated_row:
        raise HTTPException(status_code=404, detail="Remediation task not found")
    db.commit()
    return _serialize_remediation_task_row(updated_row)


RISK_ACCEPTANCE_PENDING = "acceptance_pending"


def _reviewed_finding(db: Session, risk_id: str, current_user: TokenData, org_id: Optional[str],
                      expected_at: Optional[str]) -> tuple:
    row = db.execute(
        text("SELECT id, system_id, title, severity, likelihood, status, metadata_json, updated_at "
             "FROM governance_risks WHERE id = :id"),
        {"id": risk_id},
    ).first()
    if not row:
        raise HTTPException(404, "Risk not found")
    membership = _require_system_access(db, row.system_id, current_user, mutate=True, expected_org=org_id, lock=True)
    if expected_at is not None and row.updated_at != expected_at:
        raise HTTPException(409, "This finding changed. Reload it before recording a decision.")
    return row, membership


def _write_finding(db: Session, row: Any, status: str, metadata: dict, now: str) -> None:
    """Guard the exact revision read, including a retest or task change that kept the same status."""
    if not db.execute(
        text(
            "UPDATE governance_risks SET status = :status, metadata_json = :metadata, updated_at = :now "
            "WHERE id = :id AND system_id = :system AND status = :was AND metadata_json = :previous_metadata "
            "AND updated_at = :previous_at"
        ),
        {"id": row.id, "system": row.system_id, "was": row.status, "previous_metadata": row.metadata_json,
         "previous_at": row.updated_at, "status": status, "metadata": json.dumps(metadata), "now": now},
    ).rowcount:
        db.rollback()
        raise HTTPException(409, "This finding changed. Reload it before recording a decision.")


def _record_risk_decision(db: Session, row: Any, org_id: str, record: Dict[str, Any]) -> None:
    """Link the decision to the exact evidence a later decision seal hashes, in the same transaction."""
    now = record["decidedAt"]
    evidence_id = str(uuid.uuid4())
    metadata = _load_json_value(row.metadata_json, {})
    metadata.pop("pendingAcceptance", None)
    metadata["resolution"] = {
        "method": "acceptance" if record["decision"] == "accepted" else "mitigation",
        "at": now, "evidenceId": evidence_id,
        **{key: record[key] for key in ("rationale", "owner", "decidedBy", "proposalId", "proposedBy") if key in record},
    }
    _write_finding(db, row, record["decision"], metadata, now)
    db.execute(
        text(
            "INSERT INTO governance_evidence "
            "(id, system_id, org_id, evidence_type, title, source, content_json, confidence, status, uploaded_by, metadata_json, captured_at, created_at) "
            "VALUES (:id, :system_id, :org_id, 'risk_acceptance', :title, 'fairmind.risks', :content, :confidence, 'collected', :by, :metadata, :now, :now)"
        ),
        {
            "id": evidence_id, "system_id": row.system_id, "org_id": org_id,
            "title": f"Risk {record['decision']}: {record['title']}", "content": json.dumps(record), "confidence": ATTESTATION_CONFIDENCE,
            "by": record["decidedBy"], "metadata": json.dumps({"provenance_class": "manual", "computed_at": now}), "now": now,
        },
    )


def _require_acceptance_allowed(db: Session, org_id: str, risk_id: str) -> None:
    # An accepted risk cannot be mitigated, which would strand the open violation.
    from api.routes.violation_remediation import has_open_violation

    if has_open_violation(db, org_id, risk_id):
        raise HTTPException(409, "Mitigate this finding to verify its linked compliance violation")


@router.patch("/risks/{risk_id}")
def treat_risk(
    risk_id: str,
    request: RiskTreatmentRequest,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    org_id: Optional[str] = None,
):
    """Record mitigation immediately, or propose acceptance for a different person to approve."""
    row, membership = _reviewed_finding(db, risk_id, current_user, org_id, request.expectedUpdatedAt)
    if row.status in CLOSED_RISK_STATUSES:
        raise HTTPException(status_code=409, detail="This risk is already closed")
    rationale = request.rationale.strip()
    if not rationale:
        raise HTTPException(status_code=422, detail="Say why the risk is accepted or mitigated")
    actor, now = _authenticated_actor(current_user), _utc_now_iso()
    owner = (request.owner or "").strip() or None
    metadata = _load_json_value(row.metadata_json, {})
    if request.proposalId and row.status != RISK_ACCEPTANCE_PENDING:
        raise HTTPException(409, "This proposal changed. Reload the finding and review it again.")
    if request.status == "accepted":
        if row.status == RISK_ACCEPTANCE_PENDING:
            raise HTTPException(status_code=409, detail="An acceptance of this risk is already waiting for approval")
        _require_acceptance_allowed(db, membership.org_id, risk_id)
        pending = {
            "rationale": rationale, "owner": owner, "proposedBy": actor, "proposedById": str(current_user.user_id),
            "proposalId": str(uuid.uuid4()), "proposedAt": now, "previousStatus": row.status,
        }
        metadata["pendingAcceptance"] = pending
        _write_finding(db, row, RISK_ACCEPTANCE_PENDING, metadata, now)
        db.commit()
        return {"riskId": risk_id, "title": row.title, "status": RISK_ACCEPTANCE_PENDING, **{k: v for k, v in pending.items() if k != "previousStatus"}}
    record = {
        "riskId": risk_id, "title": row.title, "decision": request.status, "rationale": rationale,
        "owner": owner, "residualSeverity": row.severity, "residualLikelihood": row.likelihood,
        "decidedBy": actor, "decidedAt": now,
    }
    if row.status == RISK_ACCEPTANCE_PENDING:
        _check_proposal(metadata.get("pendingAcceptance"), request.proposalId)
        record["proposalId"] = request.proposalId
    _record_risk_decision(db, row, membership.org_id, record)
    db.commit()
    return record


def _check_proposal(pending: Any, expected: Optional[str]) -> None:
    if not expected or proposal_id(pending) != expected:
        raise HTTPException(status_code=409, detail="This proposal changed. Reload the finding and review it again.")


def _pending_acceptance(db: Session, risk_id: str, current_user: TokenData, decision: Optional[RiskAcceptanceDecision],
                        org_id: Optional[str]) -> tuple:
    row, membership = _reviewed_finding(db, risk_id, current_user, org_id, decision.expectedUpdatedAt if decision else None)
    pending = _load_json_value(row.metadata_json, {}).get("pendingAcceptance")
    if row.status != RISK_ACCEPTANCE_PENDING or not isinstance(pending, dict):
        raise HTTPException(status_code=409, detail="No acceptance of this risk is waiting for approval")
    _check_proposal(pending, decision.proposalId if decision else None)
    return row, membership, pending


def _reviewer_identity(user_id: str) -> str:
    """Memberships use both dashed and compact UUIDs. Preserve opaque IDs such as the local E2E admin."""
    try:
        return str(uuid.UUID(user_id))
    except ValueError:
        return user_id


@router.post("/risks/{risk_id}/acceptance/approve")
def approve_risk_acceptance(
    risk_id: str,
    decision: Optional[RiskAcceptanceDecision] = None,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    org_id: Optional[str] = None,
):
    """A second person approves a pending acceptance, recording both names."""
    row, membership, pending = _pending_acceptance(db, risk_id, current_user, decision, org_id)
    proposer = pending.get("proposedById")
    if not isinstance(proposer, str) or not proposer or proposer != proposer.strip():
        raise HTTPException(409, "The proposer cannot be identified. Withdraw the request and propose it again.")
    if _reviewer_identity(proposer) == _reviewer_identity(current_user.user_id):
        raise HTTPException(status_code=403, detail="A different person must approve an acceptance you proposed")
    _require_acceptance_allowed(db, membership.org_id, risk_id)
    actor, now = _authenticated_actor(current_user), _utc_now_iso()
    record = {
        "riskId": risk_id, "title": row.title, "decision": "accepted", "rationale": pending.get("rationale"),
        "owner": pending.get("owner"), "residualSeverity": row.severity, "residualLikelihood": row.likelihood,
        "decidedBy": actor, "decidedAt": now, "proposalId": proposal_id(pending),
        "proposedBy": pending.get("proposedBy"), "proposedAt": pending.get("proposedAt"), "approvedBy": actor, "approvedAt": now,
    }
    _record_risk_decision(db, row, membership.org_id, record)
    db.commit()
    return record


@router.post("/risks/{risk_id}/acceptance/withdraw")
def withdraw_risk_acceptance(
    risk_id: str,
    decision: Optional[RiskAcceptanceDecision] = None,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    org_id: Optional[str] = None,
):
    """Withdraw the proposal and account for any work finished during review."""
    row, membership, pending = _pending_acceptance(db, risk_id, current_user, decision, org_id)
    previous = pending.get("previousStatus")
    status = previous if previous and previous not in CLOSED_RISK_STATUSES and previous != RISK_ACCEPTANCE_PENDING else "open"
    metadata = _load_json_value(row.metadata_json, {})
    metadata.pop("pendingAcceptance")
    now = _utc_now_iso()
    if pending.get("tasksCompleted") is True:
        tasks = _fetch_remediation_tasks(db, row.system_id)
        if resolution := _task_resolution(db, membership.org_id, row.id, tasks, now):
            status = "resolved"
            metadata["resolution"] = resolution
    _write_finding(db, row, status, metadata, now)
    db.commit()
    return {"riskId": risk_id, "status": status}


# ---------------------------------------------------------------------------
# Audit Report Generation & History
# ---------------------------------------------------------------------------

def _serialize_audit_report_row(row: Any) -> Dict[str, Any]:
    config = {}
    data = {}
    try:
        config = json.loads(row.config_json or "{}")
    except Exception:
        pass
    try:
        data = json.loads(row.data_json or "{}")
    except Exception:
        pass
    report = {
        "id": row.id,
        "systemId": row.system_id,
        "reportType": row.report_type,
        "title": row.title,
        "generatedBy": row.generated_by,
        "config": config,
        "data": data,
        "createdAt": row.created_at,
    }
    if row.report_type == SYSTEM_ASSURANCE_REPORT:
        report.update(
            revision=row.sha256, status="approved" if row.approved_at else "preview",
            sha256=row.sha256 if row.approved_at else None, narrative=row.narrative,
            approvedBy=row.approved_by, approvedAt=row.approved_at,
        )
    return report


class AuditReportGenerateRequest(BaseModel):
    system_id: str
    report_type: str  # compliance | bias | governance
    title: Optional[str] = None
    frameworks: Optional[List[str]] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    sections: Optional[List[str]] = None
    generated_by: Optional[str] = None


@router.post("/reports/generate")
def generate_audit_report(
    request: AuditReportGenerateRequest,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Generate and persist a governance audit report snapshot."""
    if request.report_type == SYSTEM_ASSURANCE_REPORT:
        raise HTTPException(status_code=422, detail="Use a System Assurance Report preview to prepare this report type")

    system_id = request.system_id
    _require_system_access(db, system_id, current_user, mutate=True)

    # --- collect data snapshot ---
    # Risks
    risk_rows = db.execute(
        text(
            "SELECT id, title, severity, status, description, mitigation, likelihood, risk_score "
            "FROM governance_risks WHERE system_id = :sid"
        ),
        {"sid": system_id},
    ).fetchall()
    risks_data = [
        {
            "id": r.id,
            "title": r.title,
            "severity": r.severity,
            "status": r.status,
            "description": r.description or "",
            "mitigation": r.mitigation or "",
            "likelihood": r.likelihood or "",
            "riskScore": r.risk_score or 0,
        }
        for r in risk_rows
    ]

    # Evidence
    evidence_rows = db.execute(
        text(
            "SELECT id, evidence_type, title, status, confidence, captured_at "
            "FROM governance_evidence WHERE system_id = :sid"
        ),
        {"sid": system_id},
    ).fetchall()
    evidence_data = [
        {
            "id": e.id,
            "type": e.evidence_type,
            "title": e.title or "",
            "status": e.status or "",
            "confidence": e.confidence or 0,
            "capturedAt": e.captured_at or "",
        }
        for e in evidence_rows
    ]

    # Remediation
    remediation_rows = db.execute(
        text(
            "SELECT id, title, status, priority, owner, due_date, created_at, updated_at "
            "FROM governance_remediation_tasks WHERE system_id = :sid"
        ),
        {"sid": system_id},
    ).fetchall()
    remediation_data = [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "priority": t.priority or "",
            "owner": t.owner or "",
            "dueDate": t.due_date or "",
        }
        for t in remediation_rows
    ]

    # Approvals
    approval_rows = db.execute(
        text(
            "SELECT id, status, requested_by, decision_notes, created_at "
            "FROM governance_approval_requests "
            "WHERE entity_type = :entity_type AND entity_id = :sid ORDER BY created_at DESC"
        ),
        {"entity_type": "ai_system", "sid": system_id},
    ).fetchall()
    approvals_data = [
        {
            "id": a.id,
            "status": a.status,
            "requestedBy": a.requested_by or "",
            "decisionNotes": a.decision_notes or "",
            "createdAt": a.created_at,
        }
        for a in approval_rows
    ]

    # System info
    sys_row = db.execute(
        text(
            "SELECT id, name, owner, risk_tier, lifecycle_stage, created_at, updated_at "
            "FROM governance_ai_systems WHERE id = :sid"
        ),
        {"sid": system_id},
    ).fetchone()
    system_data = {}
    if sys_row:
        system_data = {
            "id": sys_row.id,
            "name": sys_row.name,
            "owner": sys_row.owner or "",
            "riskTier": sys_row.risk_tier,
            "lifecycleStage": sys_row.lifecycle_stage,
            "readiness": None,
        }

    from api.routes.fairness_runs import _gate_payload  # function-level: that router imports this one
    from src.application.services.clause_map_service import _catalogue, clause_map, framework_keys
    from src.application.services.plan_assignment_service import catalogue_key_for_label, plan_frameworks

    gate = _gate_payload(db, system_id, sys_row.risk_tier if sys_row else "medium")
    # The request names catalogue keys or assurance version labels ("AIUC-1 April, 2026"); with neither resolvable,
    # use the frameworks the organisation follows in its plan, so the clause map never filters to nothing.
    catalogue = _catalogue()["frameworks"]
    named = [k if k in catalogue else catalogue_key_for_label(db, k) for k in framework_keys(request.frameworks) or []]
    report_frameworks = [k for k in named if k in catalogue] or [
        k for k in plan_frameworks(db, _caller_org(http)) if k in catalogue
    ] or None
    data_snapshot = {
        "system": system_data,
        "risks": risks_data,
        "evidence": evidence_data,
        "remediation": remediation_data,
        "approvals": approvals_data,
        "gate": gate_snapshot(gate),
        "clauseMap": clause_map(gate, frameworks=report_frameworks),
        "generatedAt": _utc_now_iso(),
    }

    config_snapshot = {
        "frameworks": request.frameworks or [],
        "dateFrom": request.date_from or "",
        "dateTo": request.date_to or "",
        "sections": request.sections or [],
    }

    type_labels = {
        "compliance": "Compliance Audit Report",
        "bias": "Bias Assessment Report",
        "governance": "Governance Summary Report",
    }
    title = request.title or type_labels.get(request.report_type, "Audit Report")

    report_id = str(uuid.uuid4())
    now = _utc_now_iso()
    db.execute(
        text(
            "INSERT INTO governance_audit_reports (id, system_id, report_type, title, generated_by, config_json, data_json, created_at) "
            "VALUES (:id, :system_id, :report_type, :title, :generated_by, :config_json, :data_json, :created_at)"
        ),
        {
            "id": report_id,
            "system_id": system_id,
            "report_type": request.report_type,
            "title": title,
            "generated_by": _authenticated_actor(current_user),
            "config_json": json.dumps(config_snapshot),
            "data_json": json.dumps(data_snapshot),
            "created_at": now,
        },
    )
    db.commit()

    row = db.execute(
        text("SELECT id, system_id, report_type, title, generated_by, config_json, data_json, created_at FROM governance_audit_reports WHERE id = :id"),
        {"id": report_id},
    ).fetchone()
    return _serialize_audit_report_row(row)


class SystemAssuranceDefinitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=160)
    system_id: str = Field(min_length=1)
    assignment_id: str = Field(min_length=1)

    @field_validator("title")
    @classmethod
    def _nonempty_title(cls, value: str) -> str:
        title = value.strip()
        if not title or any(character in title for character in "\0\r\n"):
            raise ValueError("Enter a report name on one line")
        return title


def _definition_payload(row: Any) -> dict:
    return {
        "id": row.id, "title": row.title, "systemId": row.system_id, "assignmentId": row.assignment_id,
        "createdBy": row.created_by, "createdAt": row.created_at, "periodPreset": row.period_preset,
    }


def _find_system_assurance_definition(db: Session, org_id: str, definition_id: str) -> Any:
    return db.execute(text(
        "SELECT id, title, system_id, assignment_id, created_by, created_at, period_preset "
        "FROM governance_system_assurance_definitions WHERE id = :id AND org_id = :org"
    ), {"id": definition_id, "org": org_id}).one_or_none()


@router.get("/reports/system-assurance/definitions")
def list_system_assurance_definitions(
    system_id: str | None = Query(default=None, min_length=1),
    membership: OrgMembership = Depends(org_member),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if system_id is not None:
        _require_system_access(db, system_id, current_user)
    rows = db.execute(text(
        "SELECT id, title, system_id, assignment_id, created_by, created_at, period_preset "
        "FROM governance_system_assurance_definitions "
        "WHERE org_id = :org AND (CAST(:sid AS text) IS NULL OR system_id = :sid) "
        "ORDER BY created_at DESC, id DESC"
    ), {"org": membership.org_id, "sid": system_id})
    return [_definition_payload(row) for row in rows]


@router.post("/reports/system-assurance/definitions", status_code=201)
def create_system_assurance_definition(
    body: SystemAssuranceDefinitionRequest,
    http: Request,
    response: Response,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _require_system_access(db, body.system_id, current_user, mutate=True)
    scope = {"title": body.title, "assignment": body.assignment_id, "sid": body.system_id, "org": _caller_org(http)}
    row = db.execute(text(
        "INSERT INTO governance_system_assurance_definitions (id, org_id, system_id, assignment_id, title, created_by, created_at) "
        "SELECT :id, org_id, system_id, id, :title, :actor, :now FROM governance_framework_assignments "
        "WHERE id = :assignment AND system_id = :sid AND org_id = :org "
        "ON CONFLICT (org_id, system_id, assignment_id, title) DO NOTHING "
        "RETURNING id, title, system_id, assignment_id, created_by, created_at, period_preset"
    ), {**scope, "id": str(uuid.uuid4()), "actor": _authenticated_actor(current_user), "now": _utc_now_iso()}).one_or_none()
    if row is None:
        row = db.execute(text(
            "SELECT id, title, system_id, assignment_id, created_by, created_at, period_preset "
            "FROM governance_system_assurance_definitions "
            "WHERE org_id = :org AND system_id = :sid AND assignment_id = :assignment AND title = :title"
        ), scope).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Framework assignment not found for this system")
        response.status_code = 200
    db.commit()
    return _definition_payload(row)


@router.get("/reports/system-assurance/definitions/{definition_id}")
def get_system_assurance_definition(
    definition_id: str,
    membership: OrgMembership = Depends(org_member),
    db: Session = Depends(get_db),
):
    row = _find_system_assurance_definition(db, membership.org_id, definition_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Report definition not found")
    return _definition_payload(row)


def _bind_report_definition(result: tuple[str, dict, dict], definition: Any) -> tuple[str, dict, dict]:
    if definition is None:
        return result
    _, config, data = result
    return definition.title, {**config, "definitionId": definition.id}, data


class SystemAssuranceScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cadence: Literal["weekly", "monthly"]
    time_zone: str = Field(min_length=1, max_length=255)
    local_time: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


class SystemAssurancePauseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paused: bool = Field(strict=True)


class SystemAssuranceReviewerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_id: uuid.UUID | None


class SystemAssuranceReturnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: str = Field(max_length=4000)

    @field_validator("reason")
    @classmethod
    def _nonempty_reason(cls, value: str) -> str:
        reason = value.strip()
        if not reason or "\0" in reason:
            raise ValueError("Enter a reason for returning this revision")
        return reason


@contextmanager
def _assurance_schedule_errors():
    try:
        yield
    except assurance_schedules.ScheduleNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except assurance_schedules.ScheduleConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except assurance_schedules.ScheduleInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except assurance_schedules.ScheduleDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


def _schedule_payload(schedule: dict) -> dict:
    return {
        "definitionId": schedule["definitionId"], "systemId": schedule["systemId"], "title": schedule["title"],
        "cadence": schedule["cadence"], "timeZone": schedule["timeZone"], "localTime": schedule["localTime"],
        "paused": not schedule["active"], "next": schedule["upcoming"],
        "latestRun": schedule["latestRun"], "attentionRun": schedule["attentionRun"],
        "defaultReviewer": schedule["defaultReviewer"],
    }


def _check_schedule_system(db: Session, org_id: str, system_id: str, user: TokenData, *, mutate: bool = False):
    membership = _require_system_access(db, system_id, user, mutate=mutate)
    if membership.org_id != org_id:
        raise HTTPException(status_code=404, detail="AI system not found")


def _check_schedule_definition(db: Session, org_id: str, definition_id: str, user: TokenData, *, mutate: bool = False):
    definition = _find_system_assurance_definition(db, org_id, definition_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="Report definition not found")
    _check_schedule_system(db, org_id, definition.system_id, user, mutate=mutate)


def _scheduled_run(db: Session, org_id: str, run_id: str) -> dict:
    with _assurance_schedule_errors():
        run = assurance_schedules.get_occurrence(db, org_id=org_id, occurrence_id=run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Scheduled run not found")
    return run


@router.get("/reports/system-assurance/schedules")
def list_system_assurance_schedules(
    membership: OrgMembership = Depends(org_member),
    db: Session = Depends(get_db),
):
    with _assurance_schedule_errors():
        schedules = assurance_schedules.list_schedules(db, org_id=membership.org_id)
    return [_schedule_payload(schedule) for schedule in schedules]


@router.get("/reports/system-assurance/reviewers")
def list_system_assurance_reviewers(
    membership: OrgMembership = Depends(org_member), db: Session = Depends(get_db),
):
    return assurance_schedules.list_reviewers(db, org_id=membership.org_id)


@router.get("/reports/system-assurance/review-assignments")
def list_system_assurance_review_assignments(
    membership: OrgMembership = Depends(org_member), current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    return assurance_schedules.list_review_assignments(db, org_id=membership.org_id, user_id=current_user.user_id)


@router.post("/reports/system-assurance/schedules/preview", dependencies=[Depends(org_member)])
def preview_system_assurance_schedule(body: SystemAssuranceScheduleRequest):
    with _assurance_schedule_errors():
        return {"next": assurance_schedules.preview_schedule(**body.model_dump())}


@router.put("/reports/system-assurance/schedules/{definition_id}")
def save_system_assurance_schedule(
    definition_id: str, body: SystemAssuranceScheduleRequest,
    membership: OrgMembership = Depends(org_mutator),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _check_schedule_definition(db, membership.org_id, definition_id, current_user, mutate=True)
    with _assurance_schedule_errors():
        schedule = assurance_schedules.save_schedule(
            db, org_id=membership.org_id, definition_id=definition_id, **body.model_dump(),
            active=None, actor=_authenticated_actor(current_user),
        )
    return _schedule_payload(schedule)


@router.patch("/reports/system-assurance/schedules/{definition_id}")
def pause_system_assurance_schedule(
    definition_id: str, body: SystemAssurancePauseRequest,
    membership: OrgMembership = Depends(org_mutator),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    # Pausing stops future work and remains available after the underlying system is retired.
    _check_schedule_definition(db, membership.org_id, definition_id, current_user, mutate=not body.paused)
    with _assurance_schedule_errors():
        schedule = assurance_schedules.set_schedule_active(
            db, org_id=membership.org_id, definition_id=definition_id, active=not body.paused,
            actor=_authenticated_actor(current_user),
        )
    return _schedule_payload(schedule)


@router.patch("/reports/system-assurance/schedules/{definition_id}/reviewer")
def set_system_assurance_schedule_reviewer(
    definition_id: str, body: SystemAssuranceReviewerRequest,
    membership: OrgMembership = Depends(org_mutator), current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _check_schedule_definition(db, membership.org_id, definition_id, current_user, mutate=True)
    with _assurance_schedule_errors():
        schedule = assurance_schedules.set_default_reviewer(
            db, org_id=membership.org_id, definition_id=definition_id,
            reviewer_id=str(body.reviewer_id) if body.reviewer_id else None,
        )
    return _schedule_payload(schedule)


@router.get("/reports/system-assurance/schedules/{definition_id}/runs")
def list_system_assurance_scheduled_runs(
    definition_id: str,
    membership: OrgMembership = Depends(org_member),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _check_schedule_definition(db, membership.org_id, definition_id, current_user)
    with _assurance_schedule_errors():
        return assurance_schedules.list_occurrences(db, org_id=membership.org_id, definition_id=definition_id)


@router.patch("/reports/system-assurance/scheduled-runs/{run_id}/reviewer")
def set_system_assurance_run_reviewer(
    run_id: str, body: SystemAssuranceReviewerRequest,
    membership: OrgMembership = Depends(org_mutator), current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    run = _scheduled_run(db, membership.org_id, run_id)
    _check_schedule_system(db, membership.org_id, run["systemId"], current_user, mutate=True)
    with _assurance_schedule_errors():
        return assurance_schedules.set_occurrence_reviewer(
            db, org_id=membership.org_id, occurrence_id=run_id, reviewer_id=str(body.reviewer_id) if body.reviewer_id else None,
        )


@router.post("/reports/system-assurance/scheduled-runs/{run_id}/return")
def return_system_assurance_run(
    run_id: str, body: SystemAssuranceReturnRequest,
    membership: OrgMembership = Depends(org_mutator), current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    run = _scheduled_run(db, membership.org_id, run_id)
    _check_schedule_system(db, membership.org_id, run["systemId"], current_user, mutate=True)
    with _assurance_schedule_errors():
        return assurance_schedules.return_occurrence(
            db, org_id=membership.org_id, occurrence_id=run_id, user_id=current_user.user_id,
            actor=_authenticated_actor(current_user), revision=body.revision, reason=body.reason,
        )


@router.post("/reports/system-assurance/scheduled-runs/{run_id}/retry")
def retry_system_assurance_scheduled_run(
    run_id: str,
    membership: OrgMembership = Depends(org_mutator),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    run = _scheduled_run(db, membership.org_id, run_id)
    _check_schedule_system(db, membership.org_id, run["systemId"], current_user, mutate=True)
    with _assurance_schedule_errors():
        return assurance_schedules.retry_occurrence(
            db, org_id=membership.org_id, definition_id=run["definitionId"], occurrence_id=run_id,
            actor=_authenticated_actor(current_user),
        )


@router.get("/reports/system-assurance/scheduled-runs/{run_id}/review")
def get_system_assurance_scheduled_review(
    run_id: str,
    membership: OrgMembership = Depends(org_member),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    run = _scheduled_run(db, membership.org_id, run_id)
    _check_schedule_system(db, membership.org_id, run["systemId"], current_user)
    writer = GovernanceAssuranceService.may_mutate(membership)
    if run["status"] != "approved" and not writer:
        raise HTTPException(status_code=403, detail="Organization mutation permission required to review an unapproved run")
    stage = db.execute(text("SELECT lifecycle_stage FROM governance_ai_systems WHERE id = :id AND org_id = :org"),
                       {"id": run["systemId"], "org": membership.org_id}).scalar_one_or_none()
    can_refresh = writer and stage not in {None, "retired"} and run["status"] in {"failed", "ready"}
    if run["status"] in {"pending", "failed"}:
        return {"run": run, "report": None, "canReview": False, "canRefresh": can_refresh}
    if not run["reportId"]:
        raise HTTPException(status_code=409, detail="The prepared report is unavailable for this scheduled run")
    row = _require_report_access(db, run["reportId"], current_user)
    report = _serialize_audit_report_row(row)
    config = report["config"]
    if (row.report_type != SYSTEM_ASSURANCE_REPORT or row.org_id != membership.org_id or row.system_id != run["systemId"]
        or config.get("definitionId") != run["definitionId"] or config.get("assignmentId") != run["assignmentId"]
        or config.get("dateFrom") != run["dateFrom"] or config.get("dateTo") != run["dateTo"]):
        raise HTTPException(status_code=404, detail="Prepared report not found for this scheduled run")
    if row.approved_at:
        run = {**run, "status": "approved", "reviewState": "approved"}
    can_review = (can_refresh and not row.approved_at and run["reviewState"] == "awaiting_review"
                  and assurance_schedules.may_review(db, org_id=membership.org_id, user_id=current_user.user_id,
                                                     reviewer_id=run["reviewer"]["id"] if run["reviewer"] else None))
    return {"run": run, "report": report, "canReview": can_review, "canRefresh": can_refresh and not row.approved_at}


class SystemAssurancePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    system_id: str = Field(min_length=1)
    assignment_id: str = Field(min_length=1)
    date_from: date
    date_to: date
    narrative: str | None = Field(default=None, max_length=4000)
    definition_id: str | None = Field(default=None, min_length=1)


class SystemAssuranceApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.post("/reports/system-assurance/preview")
def preview_system_assurance_report(
    body: SystemAssurancePreviewRequest,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Persist the precise content a reviewer can approve."""
    _require_system_access(db, body.system_id, current_user, mutate=True)
    if body.date_from > body.date_to:
        raise HTTPException(status_code=422, detail="The end date must be on or after the start date")
    org, now = _caller_org(http), _utc_now_iso()
    definition = None
    if body.definition_id:
        definition = _find_system_assurance_definition(db, org, body.definition_id)
        if definition is None or (definition.system_id, definition.assignment_id) != (body.system_id, body.assignment_id):
            raise HTTPException(status_code=404, detail="Report definition not found for this scope")
    result = build_system_assurance_report(
        db, org_id=org, system_id=body.system_id, assignment_id=body.assignment_id,
        date_from=body.date_from, date_to=body.date_to, generated_at=now,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Framework assignment not found for this system")
    title, config, data = _bind_report_definition(result, definition)
    narrative = (body.narrative or "").strip() or None
    report_id = str(uuid.uuid4())
    db.execute(text(
        "INSERT INTO governance_audit_reports "
        "(id, system_id, org_id, report_type, title, generated_by, config_json, data_json, created_at, sha256, narrative, definition_id) "
        "VALUES (:id, :sid, :org, :type, :title, :actor, :config, :data, :now, :revision, :narrative, :definition_id)"
    ), {
        "id": report_id, "sid": body.system_id, "org": org, "type": SYSTEM_ASSURANCE_REPORT, "title": title,
        "actor": _authenticated_actor(current_user), "config": json.dumps(config), "data": json.dumps(data),
        "now": now, "revision": report_revision(title, config, data, narrative), "narrative": narrative,
        "definition_id": body.definition_id,
    })
    db.commit()
    return _serialize_audit_report_row(_require_report_access(db, report_id, current_user))


@router.post("/reports/system-assurance/{report_id}/approve")
def approve_system_assurance_report(
    report_id: str,
    body: SystemAssuranceApprovalRequest,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Approve the reviewed revision once and keep its stored content intact."""
    row = _require_report_access(db, report_id, current_user)
    if row.report_type != SYSTEM_ASSURANCE_REPORT or row.org_id != _caller_org(http):
        raise HTTPException(status_code=404, detail="Report not found")
    _require_system_access(db, row.system_id, current_user, mutate=True)
    with _assurance_schedule_errors():
        scheduled = assurance_schedules.check_scheduled_approval(
            db, org_id=row.org_id, report_id=report_id, user_id=current_user.user_id, revision=body.revision,
        )
    if scheduled:
        row = _require_report_access(db, report_id, current_user)
    if row.sha256 != body.revision:
        raise HTTPException(status_code=409, detail="The report revision does not match the preview")
    if row.approved_at:
        return _serialize_audit_report_row(row)

    preview = _serialize_audit_report_row(row)
    config = preview["config"]
    definition = None
    if definition_id := config.get("definitionId"):
        definition = _find_system_assurance_definition(db, row.org_id, definition_id)
        if definition is None or (definition.system_id, definition.assignment_id) != (row.system_id, config["assignmentId"]):
            raise HTTPException(status_code=409, detail="The report definition changed. Prepare and review a fresh preview.")
    current = build_system_assurance_report(
        db, org_id=row.org_id, system_id=row.system_id, assignment_id=config["assignmentId"],
        date_from=date.fromisoformat(config["dateFrom"]), date_to=date.fromisoformat(config["dateTo"]),
        generated_at=row.created_at,
    )
    if (report_revision(row.title, config, preview["data"], row.narrative) != body.revision
        or current is None or report_revision(*_bind_report_definition(current, definition), row.narrative) != body.revision):
        raise HTTPException(status_code=409, detail="The report sources changed. Prepare and review a fresh preview.")

    # Concurrent approvals can only add one actor and time to this revision.
    approval = db.execute(text(
        "UPDATE governance_audit_reports SET approved_by = :actor, approved_at = :now "
        "WHERE id = :id AND org_id = :org AND approved_at IS NULL AND sha256 = :revision"
    ), {"id": report_id, "org": row.org_id, "revision": body.revision,
        "actor": _authenticated_actor(current_user), "now": _utc_now_iso()})
    if approval.rowcount == 0:
        latest = _require_report_access(db, report_id, current_user)
        if latest.sha256 != body.revision or not latest.approved_at:
            raise HTTPException(status_code=409, detail="The preview was superseded. Review the current revision.")
    db.commit()
    return _serialize_audit_report_row(_require_report_access(db, report_id, current_user))


class RoleReportSnapshotRequest(BaseModel):
    role: Literal["executive", "compliance", "engineering", "auditor", "risk"]
    system_id: Optional[str] = None
    framework: Optional[str] = None
    narrative: Optional[str] = Field(default=None, max_length=4000)
    expected_gate_revision: Optional[str] = Field(default=None, min_length=64, max_length=64)

    def check_gate_revision(self, model: dict) -> None:
        if self.expected_gate_revision is not None and self.expected_gate_revision != model.get("gateRevision"):
            raise HTTPException(status_code=409, detail="Release checks or decisions changed. Reload the report and review the current rows.")


ROLE_REPORT_TITLES = {
    "executive": "Executive summary", "compliance": "Framework readiness", "engineering": "Technical report",
    "auditor": "Auditor report", "risk": "Risk register",
}


def _role_report_model(db: Session, http: Request, current_user: TokenData, role: str, system_id: Optional[str], framework: Optional[str]) -> Dict[str, Any]:
    from api.routes.fairness_runs import _gate_payload  # function-level: that router imports this one
    from api.routes.packs import _verify_chain
    from src.application.services.report_model_service import Sources, build_overview

    if system_id:
        _require_system_access(db, system_id, current_user)
    sources = Sources(gate_payload=partial(_gate_payload, for_report=True), verify_run_chain=_verify_chain)
    return build_overview(db, _caller_org(http), role, sources, system_id or None, framework or None)


@router.get("/reports/overview", dependencies=[Depends(org_member)])
def get_report_overview(
    http: Request,
    role: Literal["executive", "compliance", "engineering", "auditor", "risk"] = Query("executive"),
    system_id: Optional[str] = Query(None),
    framework: Optional[str] = Query(None),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """The report model for one reader: every section computed from the record now. Readable by any member."""
    return _role_report_model(db, http, current_user, role, system_id, framework)


@router.post("/reports/briefing", dependencies=[Depends(org_member)])
async def reword_report_briefing(
    body: RoleReportSnapshotRequest,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """The briefing reworded by the organisation's own model, citing only the model's facts; the template otherwise."""
    from api.routes import llm
    from api.routes.packs import _ai_row, _stored_connection
    from src.application.services.report_briefing_service import briefing_with_model

    model = await run_in_threadpool(_role_report_model, db, http, current_user, body.role, body.system_id, body.framework)
    body.check_gate_revision(model)
    row = await run_in_threadpool(_ai_row, db, _caller_org(http))
    if not row or not row["enabled"]:
        return model["briefing"]
    conn = _stored_connection(row)
    db.rollback()  # hold no transaction open while the model works
    return await briefing_with_model(llm.complete, conn, model)


@router.post("/reports/snapshots", dependencies=[Depends(org_mutator)])
def seal_role_report(
    body: RoleReportSnapshotRequest,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """A person approves the page-one summary and seals the report: the model and the summary are stored together with
    the SHA-256 of their canonical form, so every download of this report comes from the same bytes."""
    from src.application.services.evidence_pack_service import manifest_digest

    model = _role_report_model(db, http, current_user, body.role, body.system_id, body.framework)
    body.check_gate_revision(model)
    narrative = (body.narrative or "").strip() or None
    actor, now = _authenticated_actor(current_user), _utc_now_iso()
    digest = manifest_digest({"version": 2, "model": model, "narrative": narrative})
    report_id = str(uuid.uuid4())
    title = ROLE_REPORT_TITLES[body.role] + (f" · {model['scope']['systemName']}" if model["scope"]["systemName"] else "")
    config = {"role": body.role, "systemId": body.system_id, "framework": model["framework"]["key"], "frameworks": [model["framework"]["key"]] if model["framework"]["key"] else []}
    db.execute(
        text(
            "INSERT INTO governance_audit_reports (id, system_id, org_id, report_type, title, generated_by, config_json, data_json, created_at, sha256, narrative, approved_by, approved_at) "
            "VALUES (:id, :system_id, :org_id, :report_type, :title, :by, :config, :data, :now, :sha, :narrative, :by, :now)"
        ),
        {
            "id": report_id, "system_id": body.system_id or None, "org_id": _caller_org(http), "report_type": f"role:{body.role}", "title": title,
            "by": actor, "config": json.dumps(config), "data": json.dumps(model), "now": now, "sha": digest, "narrative": narrative,
        },
    )
    db.commit()
    return {"id": report_id, "title": title, "role": body.role, "sha256": digest, "approvedBy": actor, "approvedAt": now, "systemId": body.system_id}


@router.get("/reports/snapshots", dependencies=[Depends(org_member)])
def list_role_reports(http: Request, db: Session = Depends(get_db)):
    """Sealed role reports of the caller's organisation, newest first."""
    rows = db.execute(
        text("SELECT id, title, report_type, system_id, sha256, approved_by, approved_at, created_at FROM governance_audit_reports "
             "WHERE org_id = :org AND report_type LIKE 'role:%' ORDER BY created_at DESC LIMIT 50"),
        {"org": _caller_org(http)},
    ).fetchall()
    return [
        {"id": r[0], "title": r[1], "role": r[2].split(":", 1)[1], "systemId": r[3], "sha256": r[4], "approvedBy": r[5], "approvedAt": r[6], "createdAt": r[7]}
        for r in rows
    ]


@router.get("/reports")
def list_audit_reports(
    system_id: str = Query(min_length=1),
    report_type: Optional[str] = Query(None),
    definition_id: str | None = Query(default=None, min_length=1),
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """List previously generated audit reports."""
    membership = _require_system_access(db, system_id, current_user)

    conditions = ["system_id = :system_id", "(report_type <> :assurance_type OR (approved_at IS NOT NULL AND org_id = :org))"]
    params: Dict[str, Any] = {"system_id": system_id, "assurance_type": SYSTEM_ASSURANCE_REPORT, "org": membership.org_id}
    if report_type:
        conditions.append("report_type = :report_type")
        params["report_type"] = report_type
    if definition_id:
        definition = _find_system_assurance_definition(db, membership.org_id, definition_id)
        if definition is None or definition.system_id != system_id:
            raise HTTPException(status_code=404, detail="Report definition not found for this system")
        conditions.append("definition_id = :definition_id")
        params["definition_id"] = definition_id

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = db.execute(
        text(
            f"SELECT id, system_id, report_type, title, generated_by, config_json, data_json, created_at, "
            f"sha256, narrative, approved_by, approved_at FROM governance_audit_reports {where} "
            f"ORDER BY COALESCE(approved_at, created_at) DESC, id DESC LIMIT 50"
        ),
        params,
    ).fetchall()
    return [_serialize_audit_report_row(r) for r in rows]


@router.get("/reports/{report_id}")
def get_audit_report(
    report_id: str,
    http: Request,
    current_user: TokenData = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Get a specific audit report with full data snapshot."""

    row = _require_report_access(db, report_id, current_user)
    if row.report_type == SYSTEM_ASSURANCE_REPORT and (row.org_id != _caller_org(http) or not row.approved_at):
        raise HTTPException(status_code=404, detail="Report not found")
    return _serialize_audit_report_row(row)
