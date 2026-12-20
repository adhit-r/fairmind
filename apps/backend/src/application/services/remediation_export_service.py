"""Freeze violation remediation alongside legacy remediation tasks in standalone packs."""

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.governance_models import GovernanceEvidence, GovernanceEvidenceRun, OrgTask, OrgTaskEvent, ServiceRecord
from database.models import AuditLog, ComplianceViolation
from src.application.services.fairness_run_service import proof_status
from src.application.services.governance_assurance_service import CATALOGUE_RUN_SCHEMA
from src.application.services.remediation_records import NAMESPACE, REMEDIATION_ASSIGNED, VIOLATION_LINKED, VIOLATION_VERIFIED


class RemediationExportError(ValueError):
    """The linked work cannot be represented faithfully in a new pack."""

    def __init__(self):
        super().__init__("A violation's remediation record is incomplete or inconsistent. Check its Plan task, finding and review before exporting.")


def _object(raw):
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise RemediationExportError() from exc
    if not isinstance(value, dict):
        raise RemediationExportError()
    return value


def _check_retest(link, record, run, entry, verified_at):
    # Check the pinned run as of the decision. Later attempts and ageing cannot rewrite it.
    if not entry or not run:
        raise RemediationExportError()
    content = _object(entry["content"])
    if not (
        run.system_id == link["system_id"] and run.source_identifier == link["evaluation_id"]
        and run.result == "passed" and record.created_at < run.created_at <= record.updated_at
        # Catalogue collection writes the evidence and run with one UTC timestamp.
        and entry["createdAt"] == run.created_at
        and run.content_hash == hashlib.sha256(entry["content"].encode()).hexdigest()
        and entry["type"] == "evaluation_run" and entry["source"] == "fairmind.eval_engines"
        and content.get("evaluationId") == link["evaluation_id"]
        and proof_status({**entry, "content": content}, now=verified_at) == "passed"
    ):
        raise RemediationExportError()


def _row(record, link, violation, task, risk, audit, run, entry):
    assignment = audit.get((record.record_key, REMEDIATION_ASSIGNED))
    review = audit.get((record.record_key, VIOLATION_VERIFIED))
    if not (
        violation and task and risk and task.subject_type == "finding"
        and task.system_id == link["system_id"] and task.subject_id == risk["id"]
        and isinstance(assignment, dict)
        and all(k in link and link[k] == assignment.get(k) for k in ("task_id", "system_id", "finding_id", "evaluation_id"))
    ):
        raise RemediationExportError()

    reviewer, note, evidence_id = (link.get(k) for k in ("verified_by", "verification_note", "retest_evidence_id"))
    verified_at = None
    if violation.resolved:
        if not (reviewer and note and violation.resolved_at and review == link and bool(evidence_id) == bool(link["evaluation_id"])):
            raise RemediationExportError()
        verified_at = violation.resolved_at.replace(tzinfo=timezone.utc)
        if verified_at.isoformat() != record.updated_at:
            raise RemediationExportError()
        if evidence_id:
            _check_retest(link, record, run, entry, verified_at)
    elif any((reviewer, note, evidence_id, review, violation.resolved_at)):
        raise RemediationExportError()

    # This is also the public JSON. Only project the fields intended for auditors,
    # never task descriptions, comments, reviewer labels or raw audit details.
    owner = task.assignee_user_id or (f"agent:{task.assignee_agent}" if task.assignee_agent else None)
    return {
        "source": "compliance_violation", "id": task.id, "task_id": task.id, "task_number": task.number,
        "title": task.title, "owner": owner, "priority": task.priority, "status": task.status,
        "due_date": task.due_date, "created_at": task.created_at, "updated_at": task.updated_at,
        "linked_risk_ids_json": json.dumps([risk["id"]]), "finding_id": risk["id"], "finding_status": risk["status"],
        "violation_id": violation.id, "violation_status": "resolved" if violation.resolved else "in_remediation",
        "evaluation_id": link["evaluation_id"], "retest_evidence_id": evidence_id,
        "retest_status": ("passed" if evidence_id else "pending") if link["evaluation_id"] else "not_applicable",
        "verified_by": reviewer, "verified_at": verified_at.isoformat() if verified_at else None, "verification_note": note,
    }


def append_violation_remediation(db: Session, org_id: str, systems: list[dict]) -> None:
    """Join in batches, using the system's frozen evidence and risk register for both exports."""
    selected = {item["system"]["id"]: item for item in systems}
    # Start independently from both ends so a missing link or deleted task cannot silently drop work.
    events = db.execute(select(OrgTask, OrgTaskEvent.detail_json).join(OrgTaskEvent, OrgTaskEvent.task_id == OrgTask.id).where(
        OrgTask.org_id == org_id, OrgTask.system_id.in_(selected), OrgTaskEvent.org_id == org_id,
        OrgTaskEvent.kind == VIOLATION_LINKED,
    ))
    tasks = {task.id: (task, _object(detail).get("violationId")) for task, detail in events}
    audit = {(row.resource_id, row.action): row.details for row in db.execute(
        select(AuditLog.resource_id, AuditLog.action, AuditLog.details).where(
            AuditLog.org_id == org_id, AuditLog.resource_type == "compliance_violation",
            AuditLog.action.in_([REMEDIATION_ASSIGNED, VIOLATION_VERIFIED]), AuditLog.details["system_id"].as_string().in_(selected),
        )
    )}
    assigned = {key for key, action in audit if action == REMEDIATION_ASSIGNED}
    if len(assigned) != len(tasks) or any(key not in assigned for key, _ in audit):
        raise RemediationExportError()
    if not assigned:
        return

    # Scope by the original assignment before reading any free-text notes.
    records = db.execute(select(ServiceRecord, ComplianceViolation).outerjoin(
        ComplianceViolation, (ComplianceViolation.org_id == org_id) & (ComplianceViolation.id == ServiceRecord.record_key),
    ).where(
        ServiceRecord.namespace == NAMESPACE, ServiceRecord.scope == org_id, ServiceRecord.record_key.in_(assigned),
    ).order_by(ServiceRecord.created_at, ServiceRecord.record_key))
    links = []
    for record, violation in records:
        link = _object(record.payload_json)
        if not all(isinstance(link.get(k), str) and link[k] for k in ("system_id", "task_id", "finding_id")):
            raise RemediationExportError()
        if link["system_id"] not in selected or not isinstance(link.get("retest_evidence_id"), (str, type(None))):
            raise RemediationExportError()
        links.append((record, link, violation))
    if len(links) != len(assigned):
        raise RemediationExportError()

    run = GovernanceEvidenceRun
    runs = {r.evidence_id: r for r in db.scalars(select(run).join(
        GovernanceEvidence, (GovernanceEvidence.id == run.evidence_id) & (GovernanceEvidence.system_id == run.system_id),
    ).where(
        GovernanceEvidence.org_id == org_id, run.org_id == org_id, run.system_id.in_(selected),
        run.source_type == "fairmind_evaluation", run.schema_version == CATALOGUE_RUN_SCHEMA,
        run.evidence_id.in_([link["retest_evidence_id"] for _, link, _ in links if link.get("retest_evidence_id")]),
    ))}
    risks = {(sid, risk["id"]): risk for sid, item in selected.items() for risk in item["risks"]}
    entries = {(sid, entry["id"]): entry for sid, item in selected.items() for entry in item["evidence"]}
    for record, link, violation in links:
        sid, evidence_id = link["system_id"], link.get("retest_evidence_id")
        task, violation_id = tasks.get(link["task_id"], (None, None))
        if violation_id != record.record_key:
            raise RemediationExportError()
        selected[sid]["remediation"].append(_row(
            record, link, violation, task, risks.get((sid, link.get("finding_id"))), audit,
            runs.get(evidence_id), entries.get((sid, evidence_id)),
        ))
