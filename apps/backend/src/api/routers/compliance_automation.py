"""
Compliance Automation API Router

Endpoints for managing compliance schedules, violation tracking,
remediation planning, and report management.
"""

import hashlib
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import case, func, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from api.routes import violation_remediation as remediation
from database.connection import get_db
from database.governance_models import ServiceRecord

from config.auth import get_current_user
from api.routes.org_scope import org_member, org_mutator
from config.database import db_manager
from src.application.services.governance_assurance_service import OrgMembership
from src.common.compliance_schedule import FRAMEWORK_KEYS, next_occurrence
from src.application.services.api_boundary_dependencies import (
    AuditLog,
    ComplianceReport,
    ComplianceSchedule,
    ComplianceViolation,
    compliance_automation_service,
)
from src.api.schemas.compliance_automation import (
    ScheduleCreateRequest,
    ScheduleUpdateRequest,
    ScheduleResponse,
    ScheduleListResponse,
    ViolationResponse,
    RemediationAssignment,
    RemediationVerification,
    ViolationAcknowledgeRequest,
    ViolationListResponse,
    ViolationFilterRequest,
    ComplianceReportResponse,
    ComplianceReportListResponse,
    AutomationStatusResponse,
    ViolationStatusEnum,
)

logger = logging.getLogger("fairmind.compliance_automation")
# Schedules, violations and reports carry org_id. Each query filters on the caller's
# organisation, and an id from another organisation answers 404.
router = APIRouter(prefix="/compliance", tags=["compliance-automation"], dependencies=[Depends(org_member)])


# ============================================================================
# SCHEDULE MANAGEMENT ENDPOINTS
# ============================================================================

SCHEDULE_CREATE_NAMESPACE = "compliance.schedule.create"


def _claim_schedule_creation(
    session: Session, membership: OrgMembership, key: str, request: ScheduleCreateRequest, schedule_id: str,
) -> ComplianceSchedule | None:
    """Claim a single submission in the schedule transaction, or replay the committed row.

    The unique service record serialises concurrent retries. Keep only a digest
    of the original request so an edit or deletion cannot turn a retry into a
    second schedule, and recipient addresses are not copied to another table.
    """
    identity = json.dumps([membership.org_id, membership.user_id, key])
    record_key = hashlib.sha256(identity.encode()).hexdigest()
    fields = request.model_dump(mode="json")
    fields["filters"] = fields["filters"] or {}
    fingerprint = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    claimed = session.execute(
        insert(ServiceRecord).values(
            namespace=SCHEDULE_CREATE_NAMESPACE, record_key=record_key, scope=membership.org_id,
            payload_json=json.dumps({"schedule_id": schedule_id, "fingerprint": fingerprint}),
        ).on_conflict_do_nothing(index_elements=["namespace", "record_key"]).returning(ServiceRecord.id)
    ).scalar_one_or_none()
    if claimed is not None:
        return None

    record = session.query(ServiceRecord).filter_by(
        namespace=SCHEDULE_CREATE_NAMESPACE, record_key=record_key, scope=membership.org_id,
    ).one()
    original = json.loads(record.payload_json)
    if original["fingerprint"] != fingerprint:
        raise HTTPException(status_code=409, detail="This Idempotency-Key was used for a different schedule request")
    existing = session.query(ComplianceSchedule).filter_by(id=original["schedule_id"], org_id=membership.org_id).first()
    if not existing:
        raise HTTPException(status_code=409, detail="The original schedule has been deleted. Start a new schedule.")
    return existing


@router.post("/schedules", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
def create_compliance_schedule(
    request: ScheduleCreateRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$"),
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_mutator),
) -> ScheduleResponse:
    """Create an organisation-owned schedule, due at the next UTC calendar boundary."""
    if request.framework.value not in FRAMEWORK_KEYS:
        raise HTTPException(status_code=422, detail="No clause mapping is available. Select a mapped framework.")
    schedule_id = str(uuid.uuid4())
    with db_manager.get_sync_session() as session:
        if idempotency_key is not None:
            previous = _claim_schedule_creation(session, m, idempotency_key, request, schedule_id)
            if previous is not None:
                return _schedule_response(previous)
        now = datetime.utcnow()
        schedule = ComplianceSchedule(
            id=schedule_id, org_id=m.org_id, framework=request.framework.value,
            frequency=request.frequency.value, recipients=request.recipients,
            filters=request.filters or {}, description=request.description,
            is_active=request.is_active, created_at=now, updated_at=now,
            next_run=next_occurrence(request.frequency.value, now) if request.is_active else None,
        )
        session.add(schedule)
        response = _schedule_response(schedule)
        session.commit()
        return response


def _schedule_response(row: ComplianceSchedule) -> ScheduleResponse:
    return ScheduleResponse(
        id=row.id, framework=row.framework, frequency=row.frequency, recipients=row.recipients,
        filters=row.filters or {}, description=row.description, is_active=row.is_active,
        last_run=row.last_run, next_run=row.next_run, created_at=row.created_at,
        updated_at=row.updated_at or row.created_at,
    )


def _schedule(session, org_id: str, schedule_id: str, *, lock: bool = False) -> ComplianceSchedule:
    query = session.query(ComplianceSchedule).filter_by(id=schedule_id, org_id=org_id)
    row = (query.with_for_update() if lock else query).first()
    if not row:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return row


@router.get("/schedules", response_model=ScheduleListResponse)
def list_compliance_schedules(
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
    framework: Optional[str] = None,
    is_active: Optional[bool] = None,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> ScheduleListResponse:
    with db_manager.get_sync_session() as session:
        query = session.query(ComplianceSchedule).filter_by(org_id=m.org_id)
        if framework:
            query = query.filter_by(framework=framework)
        if is_active is not None:
            query = query.filter_by(is_active=is_active)
        rows = query.order_by(ComplianceSchedule.created_at.desc(), ComplianceSchedule.id).offset(offset).limit(limit).all()
        return ScheduleListResponse(
            schedules=[_schedule_response(row) for row in rows],
            mapped_frameworks=list(FRAMEWORK_KEYS),
            total=query.count(), offset=offset, limit=limit,
        )


@router.get("/schedules/{schedule_id}", response_model=ScheduleResponse)
def get_compliance_schedule(
    schedule_id: str,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> ScheduleResponse:
    with db_manager.get_sync_session() as session:
        return _schedule_response(_schedule(session, m.org_id, schedule_id))


@router.put("/schedules/{schedule_id}", response_model=ScheduleResponse)
def update_compliance_schedule(
    schedule_id: str,
    request: ScheduleUpdateRequest,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_mutator),
) -> ScheduleResponse:
    with db_manager.get_sync_session() as session:
        schedule = _schedule(session, m.org_id, schedule_id, lock=True)
        previous = (schedule.frequency, schedule.is_active)
        if request.frequency:
            schedule.frequency = request.frequency.value
        for field in ("recipients", "filters", "description", "is_active"):
            value = getattr(request, field)
            if value is not None:
                setattr(schedule, field, value)
        schedule.updated_at = datetime.utcnow()
        if not schedule.is_active:
            schedule.next_run = None
        elif previous != (schedule.frequency, schedule.is_active):
            schedule.next_run = next_occurrence(schedule.frequency, schedule.updated_at)
        response = _schedule_response(schedule)
        session.commit()
        return response


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_compliance_schedule(
    schedule_id: str,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_mutator),
):
    with db_manager.get_sync_session() as session:
        session.delete(_schedule(session, m.org_id, schedule_id, lock=True))
        session.commit()


@router.post("/schedules/{schedule_id}/run", response_model=dict)
def run_compliance_schedule_now(
    schedule_id: str,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_mutator),
) -> dict:
    """Queue a durable run for the scheduler's next sweep."""
    with db_manager.get_sync_session() as session:
        schedule = _schedule(session, m.org_id, schedule_id, lock=True)
        if not schedule.is_active:
            raise HTTPException(status_code=409, detail="Resume this schedule before running it")
        now = datetime.utcnow()
        schedule.next_run = now
        session.commit()
        return {"message": "Schedule execution queued", "schedule_id": schedule_id, "triggered_at": now.isoformat()}



# ============================================================================
# VIOLATION TRACKING ENDPOINTS
# ============================================================================

def _violation_response(violation: ComplianceViolation, links: dict) -> ViolationResponse:
    plan_id, work = links.get(violation.id, (None, None))
    state = ViolationStatusEnum.OPEN
    if violation.resolved:
        state = ViolationStatusEnum.RESOLVED
    elif work:
        state = ViolationStatusEnum.IN_REMEDIATION
    elif violation.acknowledged_at is not None:
        state = ViolationStatusEnum.ACKNOWLEDGED
    return ViolationResponse(
        id=violation.id,
        model_id=violation.model_id,
        framework=violation.framework,
        violation_type=violation.violation_type,
        severity=violation.severity,
        status=state,
        description=violation.description,
        detected_at=violation.detected_at,
        resolved=violation.resolved,
        resolved_at=violation.resolved_at,
        acknowledged_at=violation.acknowledged_at,
        acknowledged_by=violation.acknowledged_by,
        acknowledgement_note=violation.acknowledgement_note,
        remediation_plan_id=plan_id,
        remediation=work,
    )


@router.get("/violations", response_model=ViolationListResponse)
def list_violations(
    request: ViolationFilterRequest = Depends(),
    m: OrgMembership = Depends(org_member),
    db: Session = Depends(get_db),
) -> ViolationListResponse:
    query = db.query(ComplianceViolation).filter_by(org_id=m.org_id)
    if request.framework:
        query = query.filter_by(framework=request.framework.value)
    if request.severity:
        query = query.filter_by(severity=request.severity.value)
    if request.status:
        assigned = db.query(ServiceRecord).filter_by(namespace=remediation.NAMESPACE, scope=m.org_id).filter(
            ServiceRecord.record_key == ComplianceViolation.id,
        ).exists()
        state = case(
            (ComplianceViolation.resolved.is_(True), ViolationStatusEnum.RESOLVED.value),
            (assigned, ViolationStatusEnum.IN_REMEDIATION.value),
            (ComplianceViolation.acknowledged_at.is_not(None), ViolationStatusEnum.ACKNOWLEDGED.value),
            else_=ViolationStatusEnum.OPEN.value,
        )
        query = query.filter(state == request.status.value)
    if request.model_id:
        query = query.filter_by(model_id=request.model_id)
    rows = query.order_by(ComplianceViolation.detected_at.desc(), ComplianceViolation.id).offset(
        request.offset
    ).limit(request.limit).all()
    links = remediation.summaries(db, m.org_id, [row.id for row in rows])
    return ViolationListResponse(
        violations=[_violation_response(row, links) for row in rows],
        total=query.count(), offset=request.offset, limit=request.limit,
    )


def _violation(db: Session, org_id: str, violation_id: str, *, lock=False) -> ComplianceViolation:
    query = db.query(ComplianceViolation).filter_by(id=violation_id, org_id=org_id)
    violation = (query.with_for_update() if lock else query).one_or_none()
    if not violation:
        raise HTTPException(404, "Violation not found")
    return violation


def _save_violation(db: Session, violation: ComplianceViolation) -> ViolationResponse:
    db.flush()
    response = _violation_response(violation, remediation.summaries(db, violation.org_id, [violation.id]))
    db.commit()
    return response


@router.get("/violations/{violation_id}", response_model=ViolationResponse)
def get_violation(
    violation_id: str, m: OrgMembership = Depends(org_member), db: Session = Depends(get_db),
) -> ViolationResponse:
    violation = _violation(db, m.org_id, violation_id)
    return _violation_response(violation, remediation.summaries(db, m.org_id, [violation_id]))


@router.patch("/violations/{violation_id}/acknowledge", response_model=ViolationResponse)
def acknowledge_violation(
    violation_id: str, request: ViolationAcknowledgeRequest,
    m: OrgMembership = Depends(org_member), db: Session = Depends(get_db),
) -> ViolationResponse:
    """Record the first acknowledgement and its audit entry atomically."""
    violation = _violation(db, m.org_id, violation_id, lock=True)
    if violation.acknowledged_at is None:
        violation.acknowledged_at = func.now()
        violation.acknowledged_by = m.user_id
        violation.acknowledgement_note = request.notes
        db.add(AuditLog(
            org_id=m.org_id, user_id=m.user_id, action="compliance.violation_acknowledged",
            resource_type="compliance_violation", resource_id=violation.id,
            details={"framework": violation.framework, "severity": violation.severity},
        ))
    return _save_violation(db, violation)


@router.post("/violations/{violation_id}/remediation", response_model=ViolationResponse)
def assign_remediation(
    violation_id: str, request: RemediationAssignment,
    m: OrgMembership = Depends(org_mutator), db: Session = Depends(get_db),
) -> ViolationResponse:
    violation = _violation(db, m.org_id, violation_id, lock=True)
    remediation.assign(db, m, violation, request)
    return _save_violation(db, violation)


@router.post("/violations/{violation_id}/verify", response_model=ViolationResponse)
def verify_remediation(
    violation_id: str, request: RemediationVerification,
    m: OrgMembership = Depends(org_mutator), db: Session = Depends(get_db),
) -> ViolationResponse:
    violation = _violation(db, m.org_id, violation_id, lock=True)
    remediation.verify(db, m, violation, request)
    return _save_violation(db, violation)


@router.get("/status", response_model=AutomationStatusResponse)
def get_automation_status(
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> AutomationStatusResponse:
    """Get the status of the compliance automation system."""
    try:
        session = db_manager.get_sync_session()
        try:
            # Use service method to get comprehensive status
            status_data = compliance_automation_service.get_automation_status(session, m.org_id)

            return AutomationStatusResponse(**status_data)

        finally:
            session.close()

    except Exception as e:
        logger.error(f"Error getting automation status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get status"
        )


# ============================================================================
# REPORTS ENDPOINTS
# ============================================================================

@router.get("/reports", response_model=ComplianceReportListResponse)
def get_compliance_reports(
    skip: Optional[int] = Query(None, ge=0),
    limit: int = Query(20, ge=1, le=100),
    framework: Optional[str] = None,
    offset: int = Query(0, ge=0),
    report_id: Optional[str] = None,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> ComplianceReportListResponse:
    """List the organisation's evidence reviews, newest first. The web client calls skip 'offset'."""
    start = skip if skip is not None else offset
    with db_manager.get_sync_session() as session:
        query = session.query(ComplianceReport).filter(ComplianceReport.org_id == m.org_id)
        if report_id:
            query = query.filter_by(id=report_id)
        if framework:
            query = query.filter(ComplianceReport.framework == framework)
        total = query.count()
        rows = query.order_by(
            ComplianceReport.created_at.desc(), ComplianceReport.id.desc()
        ).offset(start).limit(limit).all()
        return ComplianceReportListResponse(
            reports=[
                ComplianceReportResponse(
                    id=row.id,
                    framework=row.framework,
                    schedule_id=row.schedule_id,
                    system_id=row.system_id,
                    system_name=row.system_name,
                    overall_score=row.overall_score,
                    status=row.status,
                    report_type=row.report_type,
                    file_path=row.file_path,
                    file_size=row.file_size,
                    generated_at=row.created_at,
                    expires_at=row.expires_at,
                )
                for row in rows
            ],
            total=total,
            offset=start,
            limit=limit,
        )


@router.get("/reports/{report_id}/download", response_class=FileResponse)
def download_compliance_report(report_id: str, m: OrgMembership = Depends(org_member)) -> FileResponse:
    """Serve the organisation's stored PDF only from the report generator's output directory."""
    with db_manager.get_sync_session() as session:
        report = session.query(ComplianceReport).filter_by(
            id=report_id, org_id=m.org_id, report_type="pdf",
        ).filter(or_(ComplianceReport.expires_at.is_(None), ComplianceReport.expires_at > func.now())).first()
        if not report:
            raise HTTPException(status_code=404, detail="Report unavailable")
        root = compliance_automation_service.report_generator.output_dir.resolve()
        path = Path(report.file_path).resolve()
        if path.parent != root or path.suffix != ".pdf" or not path.is_file():
            raise HTTPException(status_code=404, detail="Report unavailable")
        return FileResponse(
            path, media_type="application/pdf", filename=f"compliance-{report.id}.pdf",
            headers={"Cache-Control": "private, no-store"},
        )
