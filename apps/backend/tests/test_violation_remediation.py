"""Exercise violation handoffs with real organisation membership, tasks, findings and runs."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from database.models import ComplianceViolation
from tests.test_engine_runs_api import _run
from tests.test_packs_routes import _org, _system, no_rate_limit  # noqa: F401
from tests.test_tasks import org  # noqa: F401

LIST = "/api/v1/compliance/violations"
PATH = LIST + "/drift"
NOTE = "Reviewed the corrected sample and retained the check report."


@pytest.fixture
def case(org):
    clients, ids, system, engine = org
    owner = clients["owner"]
    tenant = owner.params["org_id"]
    with engine.begin() as db:
        db.execute(ComplianceViolation.__table__.insert().values(
            id="drift", org_id=tenant, framework="GDPR", violation_type="bias",
            model_id=system, severity="critical", description="Review the sample",
        ))
    return owner, clients["viewer"], {"system_id": system, "assignee_user_id": ids["viewer"]}, engine


def test_remediation_assignee_can_complete_work_but_only_editor_can_verify(case):
    owner, viewer, body, engine = case
    assert viewer.post(PATH + "/remediation", json=body).status_code == 403
    assigned = owner.post(PATH + "/remediation", json=body)
    assert assigned.status_code == 200, assigned.text
    violation = assigned.json()
    link = violation["remediation"]
    assert violation["status"] == "in_remediation" and violation["remediation_plan_id"]
    assert link["assignee_user_id"] == body["assignee_user_id"] and link["evaluation_id"] is None
    assert owner.get(LIST, params={"status": "in_remediation"}).json()["violations"] == [violation]
    assert owner.get(LIST, params={"status": "open"}).json()["total"] == 0
    assert viewer.patch(PATH + "/acknowledge", json={}).json()["status"] == "in_remediation"
    task = viewer.get("/api/v1/tasks", params={"mine": True}).json()["tasks"][0]
    assert task["id"] == link["task_id"] and task["priority"] == "high"
    assert task["subject"]["type"] == "finding" and task["subject"]["id"] == link["finding_id"]
    assert task["systemId"] == body["system_id"]
    events = viewer.get("/api/v1/tasks/" + task["id"]).json()["events"]
    assert any(event["kind"] == "violation_linked" and event["detail"]["violationId"] == "drift" for event in events)
    path = "/api/v1/ai-governance/dashboard/risk"
    shown = viewer.get(path, params={"system_id": body["system_id"]}).json()["risks"][0]["violationTasks"][0]
    assert shown["taskId"] == task["id"] and shown["violationId"] == "drift" and not shown["resolved"]
    assert shown["assigneeName"] and shown["taskStatus"] == "open"
    verify = {"task_id": task["id"], "note": NOTE}
    assert owner.post(PATH + "/verify", json=verify).status_code == 409
    assert viewer.patch("/api/v1/tasks/" + task["id"], json={"status": "done"}).status_code == 200
    assert owner.get(PATH).json()["remediation"]["task_status"] == "done"
    assert owner.post(PATH + "/verify", json=verify).status_code == 409
    risk = "/api/v1/ai-governance/risks/" + link["finding_id"]
    assert owner.patch(risk, json={"status": "accepted", "rationale": NOTE}).status_code == 409
    assert owner.patch(risk, json={"status": "mitigated", "rationale": NOTE}).status_code == 200
    assert viewer.post(PATH + "/verify", json=verify).status_code == 403
    assert owner.post(PATH + "/verify", json={**verify, "note": " " * 20}).status_code == 422
    assert owner.post(PATH + "/verify", json={**verify, "task_id": "obsolete"}).status_code == 409
    result = owner.post(PATH + "/verify", json=verify).json()
    assert result["resolved"] and result["resolved_at"] and result["status"] == "resolved"
    assert result["remediation"]["verification_note"] == NOTE and result["remediation"]["verified_by"]
    assert owner.post(PATH + "/verify", json=verify).status_code == 409
    assert owner.post(PATH + "/remediation", json=body).status_code == 409
    assert result["remediation"]["verified_by_name"].endswith("@packs.test")
    assert viewer.get(PATH).json() == result
    updated = viewer.get(path, params={"system_id": body["system_id"]}).json()["risks"][0]["violationTasks"][0]
    assert updated["resolved"] and updated["taskStatus"] == "done"
    assert owner.get(LIST, params={"status": "in_remediation"}).json()["total"] == 0
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT action FROM audit_logs WHERE resource_type='compliance_violation' AND resource_id='drift' ORDER BY id"
        )).scalars().all() == ["compliance.remediation_assigned", "compliance.violation_acknowledged", "compliance.violation_verified"]


def test_existing_finding_requires_the_current_passing_retest(case):
    owner, _, body, engine = case
    system = body["system_id"]
    assert _run(owner, system, 1.0).json()["status"] == "failed"
    with engine.connect() as db:
        finding = db.scalar(text("SELECT id FROM governance_risks WHERE source='fairmind.eval_engines'"))
    link = owner.post(PATH + "/remediation", json={**body, "finding_id": finding}).json()["remediation"]
    assert link["evaluation_id"] == "EV-DAT-01" and link["retest_evidence_id"] is None
    verify = {"task_id": link["task_id"], "note": NOTE}
    assert owner.patch("/api/v1/tasks/" + link["task_id"], json={"status": "done"}).status_code == 200
    failed = _run(owner, system, 1.0).json()["id"]
    assert owner.get(PATH).json()["remediation"]["retest_evidence_id"] == failed
    passed = _run(owner, system, 0.0).json()["id"]
    assert not owner.get(PATH).json()["resolved"]
    assert owner.post(PATH + "/verify", json={**verify, "retest_evidence_id": failed}).status_code == 409
    # A subsequent regression opens another finding. The old resolved finding is no longer enough.
    later = _run(owner, system, 1.0).json()["id"]
    for old in (passed, later, None):
        assert owner.post(PATH + "/verify", json={**verify, "retest_evidence_id": old}).status_code == 409
    good = _run(owner, system, 0.0).json()["id"]
    # A partial or loosened pass is only an observation, even if the earlier finding remained resolved.
    with engine.begin() as db:
        content = db.scalar(text("SELECT content_json FROM governance_evidence WHERE id=:id"), {"id": good})
    for field in ("partialRead", "thresholdLoosened"):
        with engine.begin() as db:
            db.execute(text("UPDATE governance_evidence SET content_json=:payload WHERE id=:id"),
                       {"id": good, "payload": json.dumps({**json.loads(content), field: True})})
        assert owner.post(PATH + "/verify", json={**verify, "retest_evidence_id": good}).status_code == 409
    with engine.begin() as db:
        db.execute(text("UPDATE governance_evidence SET content_json=:payload WHERE id=:id"), {"id": good, "payload": content})
    result = owner.post(PATH + "/verify", json={**verify, "retest_evidence_id": good})
    assert result.status_code == 200 and result.json()["resolved"]
    _run(owner, system, 1.0)
    assert owner.get(PATH).json()["remediation"]["retest_evidence_id"] == good


def test_scopes_membership_system_and_finding_and_rolls_back_failed_handoff(case):
    owner, _, body, engine = case
    foreign, outsider = _org(engine)
    other = _system(engine, owner.params["org_id"])
    foreign_system = _system(engine, foreign)
    url = PATH + "/remediation"
    assert outsider.post(url, json=body).status_code == 404
    assert outsider.get(PATH).status_code == 404
    assert owner.post(url, json={**body, "system_id": other}).status_code == 409
    assert owner.post(url, json={**body, "system_id": foreign_system}).status_code == 404
    assert owner.post(url, json={**body, "finding_id": "missing"}).status_code == 404
    _run(owner, other, 1.0)
    with engine.begin() as db:
        candidate = db.scalar(text("SELECT id FROM governance_risks WHERE system_id=:system"), {"system": other})
        db.execute(text("UPDATE org_members SET status='suspended' WHERE role='viewer'"))
    assert owner.post(url, json={**body, "finding_id": candidate}).status_code == 404
    with engine.begin() as db:
        db.execute(text("UPDATE compliance_violations SET model_id='unregistered-model'"))
    assert owner.post(url, json=body).status_code == 400
    with engine.begin() as db:
        assert db.scalar(text("SELECT COUNT(*) FROM governance_risks WHERE source='compliance_violation'")) == 0
        assert db.scalar(text("SELECT COUNT(*) FROM org_tasks")) == 0
        db.execute(text("UPDATE org_members SET status='active' WHERE role='viewer'"))
        db.execute(text("UPDATE governance_ai_systems SET lifecycle_stage='retired' WHERE id=:id"), {"id": other})
    assert owner.post(url, json={**body, "system_id": other}).status_code == 409
    assert owner.post(url, json=body).json()["model_id"] == "unregistered-model"


def test_pending_acceptance_and_resolved_findings_cannot_be_assigned(case):
    owner, _, body, engine = case
    _run(owner, body["system_id"], 1.0)
    with engine.connect() as db:
        candidate = db.scalar(text("SELECT id FROM governance_risks WHERE source='fairmind.eval_engines'"))
    risk = "/api/v1/ai-governance/risks/" + candidate
    assert owner.patch(risk, json={"status": "accepted", "rationale": NOTE}).status_code == 200
    proposed = {**body, "finding_id": candidate}
    assert owner.post(PATH + "/remediation", json=proposed).status_code == 409
    _run(owner, body["system_id"], 0.0)
    assert owner.post(PATH + "/remediation", json=proposed).status_code == 409


def test_concurrent_handoffs_create_one_assignment_and_one_finding(case):
    owner, _, body, engine = case
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: owner.post(PATH + "/remediation", json=body).status_code, range(2)))
    assert sorted(statuses) == [200, 409]
    with engine.connect() as db:
        for table in ("governance_risks", "org_tasks", "service_records"):
            assert db.scalar(text(f"SELECT COUNT(*) FROM {table}")) == 1
