"""Link a violation to one finding and one team task in the caller's transaction."""

import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import JSON, String, cast, select, tuple_
from sqlalchemy.orm import Session

from api.routes.ai_governance import RISK_ACCEPTANCE_PENDING, _risk_score
from api.routes.pack_catalogue import EVALUATIONS
from api.routes.tasks import TaskBody, insert_task
from database.governance_models import (
    GovernanceAISystem, GovernanceEvidence, GovernanceEvidenceRun, GovernanceRisk, OrgTask, ServiceRecord,
)
from database.models import AuditLog, ComplianceViolation, User
from src.api.schemas.compliance_automation import RemediationAssignment, RemediationVerification, ViolationRemediation
from src.application.services.eval_engines import REGISTRY
from src.application.services.fairness_run_service import proof_status
from src.application.services.governance_assurance_service import CATALOGUE_RUN_SCHEMA, OrgMembership
from src.application.services.system_lifecycle_service import CLOSED_RISK_STATUSES
from src.application.services.remediation_records import NAMESPACE, REMEDIATION_ASSIGNED, VIOLATION_VERIFIED


def _audit(db, m, violation, action, details):
    db.add(AuditLog(
        org_id=m.org_id, user_id=m.user_id, action=action, resource_type="compliance_violation",
        resource_id=violation.id, details=details,
    ))


def _system(db, org_id, system_id):
    # Evaluation runs take this same lock before recording an attempt or changing a finding.
    system = db.scalar(select(GovernanceAISystem).filter_by(id=system_id, org_id=org_id).with_for_update())
    if not system:
        raise HTTPException(404, "System not found")
    if system.lifecycle_stage == "retired":
        raise HTTPException(409, "This AI system is retired and its file is read only")
    return system


def _link(db, violation):
    return db.scalar(select(ServiceRecord).filter_by(
        namespace=NAMESPACE, scope=violation.org_id, record_key=violation.id,
    ))


def assign(db: Session, m: OrgMembership, violation: ComplianceViolation, request: RemediationAssignment):
    if violation.resolved or _link(db, violation):
        raise HTTPException(409, "This violation is already assigned or resolved. Reload it to see the current work.")
    system = _system(db, m.org_id, request.system_id)
    if violation.model_id and violation.model_id != system.id and db.scalar(
        select(GovernanceAISystem.id).filter_by(id=violation.model_id, org_id=m.org_id)
    ):
        raise HTTPException(409, "Use the system recorded on this violation")

    if request.finding_id:
        risk = db.scalar(select(GovernanceRisk).filter_by(
            id=request.finding_id, system_id=system.id,
        ).with_for_update())
        if not risk:
            raise HTTPException(404, "Finding not found on this system")
        if risk.status == RISK_ACCEPTANCE_PENDING:
            raise HTTPException(409, "Withdraw the pending acceptance before assigning remediation")
        if risk.status in CLOSED_RISK_STATUSES:
            raise HTTPException(409, "Choose an open finding")
    else:
        risk = GovernanceRisk(
            system_id=system.id, title=f"{violation.framework} · {violation.violation_type.replace('_', ' ')}",
            severity=violation.severity, risk_score=_risk_score(violation.severity, "possible"),
            description=violation.description or "", source="compliance_violation",
            metadata_json=json.dumps({"violationId": violation.id, "framework": violation.framework}),
        )
        db.add(risk)
        db.flush()

    evaluation = None
    if risk.source == "fairmind.eval_engines":
        check = json.loads(risk.metadata_json).get("evaluationId")
        if isinstance(check, str) and check in EVALUATIONS and check in REGISTRY:
            evaluation = check
    task_id, _, _ = insert_task(db, m, TaskBody(
        title=f"Remediate {risk.title}"[:300], description=f"Violation {violation.id}\n{violation.description or ''}"[:10000],
        priority="high" if violation.severity == "critical" else violation.severity,
        assignee_user_id=request.assignee_user_id, system_id=system.id, notify=False,
        subject_type="finding", subject_id=risk.id, subject_label=risk.title[:300],
    ), violation_id=violation.id)
    data = {"task_id": task_id, "system_id": system.id, "finding_id": risk.id, "evaluation_id": evaluation}
    db.add(ServiceRecord(
        namespace=NAMESPACE, scope=m.org_id, record_key=violation.id, payload_json=json.dumps(data),
    ))
    _audit(db, m, violation, REMEDIATION_ASSIGNED, {**data, "assignee_user_id": request.assignee_user_id})


def _for_findings(org_id, ids):
    # Query the same durable link in both directions, without copying mutable task state onto risks.
    return select(ServiceRecord.record_key).filter_by(namespace=NAMESPACE, scope=org_id).where(
        cast(ServiceRecord.payload_json, JSON)["finding_id"].as_string().in_(ids),
    )


def has_open_violation(db, org_id, risk_id):
    return db.scalar(select(ComplianceViolation.id).filter_by(org_id=org_id, resolved=False).where(
        ComplianceViolation.id.in_(_for_findings(org_id, [risk_id])),
    ).limit(1)) is not None


def attach_tasks(db, org_id, risks):
    if not risks:
        return
    by_id = {risk["id"]: risk for risk in risks}
    ids = list(db.scalars(_for_findings(org_id, list(by_id))))
    if not ids:
        return
    for violation_id, (_, work) in summaries(db, org_id, ids).items():
        by_id[work.finding_id].setdefault("violationTasks", []).append({
            "violationId": violation_id, "resolved": bool(work.verified_by), "taskId": work.task_id,
            "taskNumber": work.task_number, "taskStatus": work.task_status, "assigneeName": work.assignee_name,
        })


def _latest_runs(db, org_id, pairs):
    """One latest catalogue attempt per system/check, even after a passing run closed the initial finding."""
    if not pairs:
        return {}
    run = GovernanceEvidenceRun
    # The run ledger contains the engine identity. Never infer it from a violation type or an uploaded filename.
    rows = db.execute(select(run.system_id, run.source_identifier, run.evidence_id, run.created_at)
                      .filter_by(org_id=org_id, source_type="fairmind_evaluation", schema_version=CATALOGUE_RUN_SCHEMA)
                      .where(tuple_(run.system_id, run.source_identifier).in_(pairs))
                      .distinct(run.system_id, run.source_identifier)
                      .order_by(run.system_id, run.source_identifier, run.created_at.desc(), run.id.desc()))
    return {(r.system_id, r.source_identifier): r for r in rows}


def summaries(db: Session, org_id: str, violation_ids: list[str], *, lock=False) -> dict:
    """Read current work in batches so reassignment and retesting are reflected on every list and detail read."""
    records = db.scalars(select(ServiceRecord).filter_by(namespace=NAMESPACE, scope=org_id)
                         .where(ServiceRecord.record_key.in_(violation_ids)))
    links = [(record, json.loads(record.payload_json)) for record in records]
    if not links:
        return {}
    work = select(OrgTask, GovernanceRisk, User.name, User.email).select_from(OrgTask).join(
        GovernanceAISystem, GovernanceAISystem.id == OrgTask.system_id,
    ).join(GovernanceRisk, (GovernanceRisk.id == OrgTask.subject_id) & (GovernanceRisk.system_id == OrgTask.system_id)
    ).outerjoin(User, cast(User.id, String) == OrgTask.assignee_user_id).where(
        OrgTask.org_id == org_id, GovernanceAISystem.org_id == org_id, OrgTask.subject_type == "finding",
        OrgTask.id.in_([data["task_id"] for _, data in links]),
    )
    if lock:
        work = work.with_for_update(of=(OrgTask, GovernanceRisk))
    tasks = {row[0].id: row for row in db.execute(work)}
    latest = _latest_runs(db, org_id, {
        (data["system_id"], data["evaluation_id"]) for _, data in links
        if data["evaluation_id"] and not data.get("verified_by")
    })
    result = {}
    for record, data in links:
        task_id = data["task_id"]
        if task_id not in tasks:
            raise HTTPException(409, "The assigned task or finding is unavailable")
        task, risk, name, email = tasks[task_id]
        if task.system_id != data["system_id"] or risk.id != data["finding_id"]:
            raise HTTPException(409, "The assigned task no longer matches the linked finding")
        run = latest.get((task.system_id, data["evaluation_id"]))
        evidence = data.get("retest_evidence_id")
        # Both timestamps are generated as UTC ISO strings in the system lock.
        if not data.get("verified_by") and run and run.created_at > record.created_at:
            evidence = run.evidence_id
        result[record.record_key] = (record.id, ViolationRemediation(
            system_id=task.system_id, finding_id=risk.id, finding_title=risk.title, finding_status=risk.status,
            task_id=task.id, task_number=task.number, task_status=task.status, assignee_user_id=task.assignee_user_id,
            assignee_name=name or email or task.assignee_agent, evaluation_id=data["evaluation_id"],
            retest_evidence_id=evidence, verification_note=data.get("verification_note"),
            verified_by=data.get("verified_by"), verified_by_name=data.get("verified_by_name"),
        ))
    return result


def verify(db: Session, m: OrgMembership, violation: ComplianceViolation, request: RemediationVerification):
    record = _link(db, violation)
    if violation.resolved or not record:
        raise HTTPException(409, "This violation is not awaiting verification")
    data = json.loads(record.payload_json)
    _system(db, m.org_id, data["system_id"])
    _, work = summaries(db, m.org_id, [violation.id], lock=True)[violation.id]
    if request.task_id != work.task_id or work.task_status != "done":
        raise HTTPException(409, "Complete the linked task before verifying this violation")
    if work.finding_status not in {"mitigated", "resolved"}:
        raise HTTPException(409, "Mitigate or resolve the linked finding before verification")
    if request.retest_evidence_id != work.retest_evidence_id:
        raise HTTPException(409, "The retest changed. Reload and review the latest result.")
    if work.evaluation_id:
        evidence = db.scalar(select(GovernanceEvidence).filter_by(
            id=work.retest_evidence_id, system_id=work.system_id, org_id=m.org_id,
            evidence_type="evaluation_run", source="fairmind.eval_engines",
        ))
        content = json.loads(evidence.content_json) if evidence else {}
        if not evidence or content.get("evaluationId") != work.evaluation_id or proof_status({
            "type": "evaluation_run", "content": content, "createdAt": evidence.created_at,
        }) != "passed":
            raise HTTPException(409, "Run and review a current, full passing retest on the original check")
    now = datetime.now(timezone.utc)
    violation.resolved = True
    violation.resolved_at = now.replace(tzinfo=None)
    # Freeze the reviewer label with the decision so subsequent profile edits cannot rewrite it.
    reviewer = db.scalar(select(User).where(cast(User.id, String) == str(m.user_id)))
    data.update(
        verified_by=str(m.user_id), verified_by_name=(reviewer.name or reviewer.email) if reviewer else None,
        verification_note=request.note, retest_evidence_id=work.retest_evidence_id,
    )
    record.payload_json = json.dumps(data)
    record.updated_at = now.isoformat()
    _audit(db, m, violation, VIOLATION_VERIFIED, data)
