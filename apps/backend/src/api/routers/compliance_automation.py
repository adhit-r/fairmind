"""
Compliance Automation API Router

Endpoints for managing compliance schedules, violation tracking,
remediation planning, and report management.
"""

import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import case, func, or_

from config.auth import get_current_user
from api.routes.org_scope import org_member, org_mutator
from config.database import db_manager
from src.application.services.governance_assurance_service import OrgMembership
from src.application.services.compliance_schedule_service import next_occurrence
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

@router.post("/schedules", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
def create_compliance_schedule(
    request: ScheduleCreateRequest,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_mutator),
) -> ScheduleResponse:
    """Create an organisation-owned schedule, due at the next UTC calendar boundary."""
    now = datetime.utcnow()
    with db_manager.get_sync_session() as session:
        schedule = ComplianceSchedule(
            id=str(uuid.uuid4()), org_id=m.org_id, framework=request.framework.value,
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
        rows = query.order_by(ComplianceSchedule.id).offset(offset).limit(limit).all()
        return ScheduleListResponse(
            schedules=[_schedule_response(row) for row in rows],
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

def _violation_response(violation: ComplianceViolation) -> ViolationResponse:
    state = ViolationStatusEnum.OPEN
    if violation.resolved:
        state = ViolationStatusEnum.RESOLVED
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
        remediation_plan_id=None,
    )


@router.get("/violations", response_model=ViolationListResponse)
def list_violations(
    request: ViolationFilterRequest = Depends(),
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> ViolationListResponse:
    """
    List compliance violations with filtering options.

    Filter by framework, severity, status, or model ID.
    """
    try:
        session = db_manager.get_sync_session()
        try:
            query = session.query(ComplianceViolation).filter(ComplianceViolation.org_id == m.org_id)

            # Apply filters
            if request.framework:
                query = query.filter(ComplianceViolation.framework == request.framework.value)
            if request.severity:
                query = query.filter(ComplianceViolation.severity == request.severity.value)
            if request.status:
                state = case(
                    (ComplianceViolation.resolved.is_(True), ViolationStatusEnum.RESOLVED.value),
                    (ComplianceViolation.acknowledged_at.is_not(None), ViolationStatusEnum.ACKNOWLEDGED.value),
                    else_=ViolationStatusEnum.OPEN.value,
                )
                query = query.filter(state == request.status.value)
            if request.model_id:
                query = query.filter(ComplianceViolation.model_id == request.model_id)

            # Get total count
            total = query.count()

            # Apply pagination and sorting
            violations = query.order_by(ComplianceViolation.detected_at.desc()).offset(
                request.offset
            ).limit(request.limit).all()

            return ViolationListResponse(
                violations=[_violation_response(v) for v in violations],
                total=total,
                offset=request.offset,
                limit=request.limit,
            )

        finally:
            session.close()

    except Exception as e:
        logger.error(f"Error listing violations: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list violations"
        )


@router.get("/violations/{violation_id}", response_model=ViolationResponse)
def get_violation(
    violation_id: str,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> ViolationResponse:
    """Get details of a specific compliance violation."""
    try:
        session = db_manager.get_sync_session()
        try:
            violation = session.query(ComplianceViolation).filter(
                ComplianceViolation.id == violation_id,
                ComplianceViolation.org_id == m.org_id,
            ).first()

            if not violation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Violation {violation_id} not found"
                )

            return _violation_response(violation)

        finally:
            session.close()

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting violation: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get violation"
        )


@router.patch("/violations/{violation_id}/acknowledge", response_model=ViolationResponse)
def acknowledge_violation(
    violation_id: str,
    request: ViolationAcknowledgeRequest,
    current_user=Depends(get_current_user),
    m: OrgMembership = Depends(org_member),
) -> ViolationResponse:
    """Record the first acknowledgement and its audit entry atomically."""
    with db_manager.get_sync_session() as session, session.begin():
        # Concurrent acknowledgements wait for the first transaction to finish.
        violation = session.query(ComplianceViolation).filter(
            ComplianceViolation.id == violation_id,
            ComplianceViolation.org_id == m.org_id,
        ).with_for_update().one_or_none()
        if violation is None:
            raise HTTPException(status_code=404, detail=f"Violation {violation_id} not found")

        if violation.acknowledged_at is None:
            violation.acknowledged_at = func.now()
            violation.acknowledged_by = m.user_id
            violation.acknowledgement_note = request.notes
            session.add(
                AuditLog(
                    org_id=m.org_id,
                    user_id=m.user_id,
                    action="compliance.violation_acknowledged",
                    resource_type="compliance_violation",
                    resource_id=violation.id,
                    details={"framework": violation.framework, "severity": violation.severity},
                )
            )
            session.flush()

        return _violation_response(violation)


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
