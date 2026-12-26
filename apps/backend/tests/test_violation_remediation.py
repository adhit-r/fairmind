"""Exercise violation handoffs with real organisation membership, tasks, findings and runs."""

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from config.migration_integrity import bind_postgresql_engine_search_path
from database.models import ComplianceViolation
from src.application.services import evidence_pack_service
from src.application.services.evidence_pack_service import verify_manifest
from tests.test_engine_runs_api import _run
from tests.test_packs_routes import _org, _system, no_rate_limit  # noqa: F401
from tests.test_tasks import org  # noqa: F401

LIST = "/api/v1/compliance/violations"
PATH = LIST + "/drift"
NOTE = "Reviewed the corrected sample and retained the check report."
PACKS = "/api/v1/ai-governance/packs"


@pytest.fixture
def case(org):
    clients, ids, system, engine = org
    owner = clients["owner"]
    tenant = owner.params["org_id"]
    with engine.begin() as db:
        # Sharing checks report deliveries, which are migration-only in this model-based fixture.
        db.exec_driver_sql((Path(__file__).parents[1] / "migrations/041_report_deliveries.sql").read_text())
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


def test_closing_a_general_task_cannot_settle_a_linked_compliance_finding(case):
    owner, viewer, body, _ = case
    link = owner.post(PATH + "/remediation", json=body).json()["remediation"]
    viewer.patch("/api/v1/tasks/" + link["task_id"], json={"status": "done"}).raise_for_status()
    tasks = "/api/v1/ai-governance/remediation"
    extra = owner.post(tasks, json={
        "system_id": body["system_id"], "title": "Collect records", "description": "Review the sample",
        "source_type": "risk", "source_id": link["finding_id"],
    }).json()
    owner.patch(tasks + "/" + extra["id"], json={"status": "resolved"}).raise_for_status()
    assert owner.get(PATH).json()["remediation"]["finding_status"] == "open"
    assert owner.post(PATH + "/verify", json={"task_id": link["task_id"], "note": NOTE}).status_code == 409


def test_concurrent_handoffs_create_one_assignment_and_one_finding(case):
    owner, _, body, engine = case
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: owner.post(PATH + "/remediation", json=body).status_code, range(2)))
    assert sorted(statuses) == [200, 409]
    with engine.connect() as db:
        for table in ("governance_risks", "org_tasks", "service_records"):
            assert db.scalar(text(f"SELECT COUNT(*) FROM {table}")) == 1


def _export(client, system):
    return client.post(PACKS, json={"title": "Remediation review", "frameworks": ["ISO42001"], "system_ids": [system]})


def _pack(client, system):
    created = _export(client, system)
    assert created.status_code == 200, created.text
    url = f"{PACKS}/{created.json()['id']}"
    snapshot = client.get(url + "/download").json()
    assert verify_manifest(snapshot["manifest"], snapshot["manifestHash"])["intact"]
    [item] = snapshot["manifest"]["systems"]
    assert item["system"]["id"] == system
    return url, snapshot, item["remediation"]


def _assert_verified_pack(owner, violation):
    work = violation["remediation"]
    url, snapshot, rows = _pack(owner, work["system_id"])
    [task] = [row for row in rows if row.get("source") == "compliance_violation"]
    expected = {
        "id": work["task_id"], "task_id": work["task_id"], "task_number": work["task_number"], "status": "done",
        "violation_id": violation["id"], "violation_status": "resolved", "finding_id": work["finding_id"],
        "finding_status": work["finding_status"], "evaluation_id": work["evaluation_id"],
        "verified_by": work["verified_by"], "verification_note": NOTE, "retest_evidence_id": work["retest_evidence_id"],
    }
    assert {key: task[key] for key in expected} == expected
    verified_at = datetime.fromisoformat(task["verified_at"])
    assert task["retest_status"] == ("passed" if work["evaluation_id"] else "not_applicable")
    assert verified_at.utcoffset() == timedelta(0)
    assert verified_at == datetime.fromisoformat(violation["resolved_at"]).replace(tzinfo=timezone.utc)
    assert violation["description"] not in json.dumps(task) and "@packs.test" not in json.dumps(task)

    download = owner.get(url + "/download", params={"format": "csv"})
    records = csv.DictReader(io.StringIO(download.content.decode("utf-8-sig")))
    [record] = [row for row in records if row["section"] == "remediation" and row["source"] == "compliance_violation"]
    assert record["system_id"] == work["system_id"]
    for key in (*expected, "verified_at"):
        assert record[key] == ("" if task[key] is None else str(task[key]))

    response = owner.post(url + "/share")
    assert response.status_code == 200, response.text
    share = response.json()
    public = TestClient(owner.app).get(f"/api/v1/public/packs/{share['packId']}", params={"t": share["token"]}).json()
    assert public["manifestHash"] == snapshot["manifestHash"] and public["manifest"] == snapshot["manifest"]
    return rows


def test_pack_keeps_manual_verification_separate_from_legacy_tasks_and_freezes_earlier_work(case):
    owner, viewer, body, _ = case
    system = body["system_id"]
    legacy = owner.post("/api/v1/ai-governance/remediation", json={
        "system_id": system, "title": "Earlier review", "description": "Separate review",
        "source_type": "manual", "source_id": "prior",
    }).json()
    link = owner.post(PATH + "/remediation", json=body).json()["remediation"]
    url, before, rows = _pack(owner, system)
    assert len(rows) == 2
    [original] = [row for row in rows if row["id"] == legacy["id"]]
    assert original["title"] == "Earlier review" and "violation_id" not in original
    [pending] = [row for row in rows if row["id"] == link["task_id"]]
    assert pending["status"] == pending["finding_status"] == "open" and pending["violation_status"] == "in_remediation"
    for key in ("evaluation_id", "retest_evidence_id", "verified_by", "verified_at", "verification_note"):
        assert pending[key] is None

    assert viewer.patch("/api/v1/tasks/" + link["task_id"], json={"status": "done"}).status_code == 200
    risk = "/api/v1/ai-governance/risks/" + link["finding_id"]
    assert owner.patch(risk, json={"status": "mitigated", "rationale": NOTE}).status_code == 200
    verified = owner.post(PATH + "/verify", json={"task_id": link["task_id"], "note": NOTE}).json()
    assert verified["remediation"]["finding_status"] == "mitigated" and verified["remediation"]["retest_evidence_id"] is None
    current = _assert_verified_pack(owner, verified)
    assert original in current and len(current) == 2
    # Reopening or reassigning the task must not erase the recorded review.
    assert owner.patch("/api/v1/tasks/" + link["task_id"], json={
        "status": "open", "assignee_agent": "autopilot", "agent_action": "fairness_run",
    }).status_code == 200
    [reassigned] = [r for r in _pack(owner, system)[2] if r["id"] == link["task_id"]]
    assert reassigned["owner"] == "agent:autopilot" and reassigned["violation_status"] == "resolved"
    assert reassigned["verification_note"] == NOTE
    assert viewer.get(url + "/download").json() == before


@pytest.mark.parametrize("schema_binding", [False, True], ids=["default", "assurance"])
def test_pack_keeps_one_snapshot_when_verification_commits_after_reading_findings(case, monkeypatch, schema_binding):
    owner, viewer, body, engine = case
    if schema_binding:
        bind_postgresql_engine_search_path(engine, "public")
    system = body["system_id"]
    link = owner.post(PATH + "/remediation", json=body).json()["remediation"]
    assert viewer.patch("/api/v1/tasks/" + link["task_id"], json={"status": "done"}).status_code == 200
    read_risks = evidence_pack_service._risks

    def verify_after_read(db, system_id, entries):
        risks = read_risks(db, system_id, entries)
        # Separate requests commit the decision between the risk and remediation queries.
        risk = "/api/v1/ai-governance/risks/" + link["finding_id"]
        assert owner.patch(risk, json={"status": "mitigated", "rationale": NOTE}).status_code == 200
        assert owner.post(PATH + "/verify", json={"task_id": link["task_id"], "note": NOTE}).json()["resolved"]
        return risks

    with monkeypatch.context() as patch:
        patch.setattr(evidence_pack_service, "_risks", verify_after_read)
        _, _, [pending] = _pack(owner, system)
    assert pending["finding_status"] == "open" and pending["violation_status"] == "in_remediation"
    assert pending["verification_note"] is None
    _, _, [reviewed] = _pack(owner, system)
    assert reviewed["finding_status"] == "mitigated" and reviewed["violation_status"] == "resolved"
    assert reviewed["verification_note"] == NOTE


@pytest.fixture
def passing_retest(case):
    owner, viewer, body, engine = case
    system = body["system_id"]
    assert _run(owner, system, 1.0).json()["status"] == "failed"
    [finding] = owner.get("/api/v1/ai-governance/dashboard/risk", params={"system_id": system}).json()["risks"]
    link = owner.post(PATH + "/remediation", json={**body, "finding_id": finding["id"]}).json()["remediation"]
    assert link["evaluation_id"] == "EV-DAT-01"
    assert viewer.patch("/api/v1/tasks/" + link["task_id"], json={"status": "done"}).status_code == 200
    passing = _run(owner, system, 0.0).json()
    assert passing["status"] == "passed"
    assert owner.get(PATH).json()["remediation"]["retest_evidence_id"] == passing["id"]
    return owner, system, {"task_id": link["task_id"], "note": NOTE, "retest_evidence_id": passing["id"]}, engine


def test_pack_keeps_the_verified_retest_when_later_runs_change_the_latest_result(passing_retest):
    owner, system, verify, _ = passing_retest
    url, before, [pending] = _pack(owner, system)
    assert pending["status"] == "done" and pending["finding_status"] == "resolved"
    assert pending["retest_status"] == "pending"
    assert pending["violation_status"] == "in_remediation" and pending["retest_evidence_id"] is None

    verified = owner.post(PATH + "/verify", json=verify).json()
    assert verified["remediation"]["retest_evidence_id"] == verify["retest_evidence_id"]
    assert _run(owner, system, 1.0).json()["status"] == "failed"
    later = _run(owner, system, 0.0).json()
    assert later["status"] == "passed" and later["id"] != verify["retest_evidence_id"]
    _assert_verified_pack(owner, verified)
    assert owner.get(url + "/download").json() == before


def test_pack_includes_the_linked_plan_task_for_the_selected_system_only(case):
    owner, _, body, engine = case
    link = owner.post(PATH + "/remediation", json=body).json()["remediation"]
    other = _system(engine, owner.params["org_id"])
    foreign, outsider = _org(engine)
    foreign_system = _system(engine, foreign)
    assert _pack(owner, other)[2] == []
    assert _pack(outsider, foreign_system)[2] == []
    url, _, rows = _pack(owner, body["system_id"])
    assert outsider.get(url + "/download").status_code == 404
    [task] = rows
    assert task["task_id"] == link["task_id"] and task["violation_id"] == "drift"


def test_pack_keeps_each_violation_on_a_shared_finding_and_partitions_selected_systems(case):
    owner, _, body, engine = case
    org_id = owner.params["org_id"]
    other = _system(engine, org_id)
    with engine.begin() as db:
        for key in ("second", "third"):
            db.execute(ComplianceViolation.__table__.insert().values(
                id=key, org_id=org_id, framework="GDPR", violation_type="bias",
                model_id="unregistered-model", severity="high",
            ))
    first = owner.post(PATH + "/remediation", json=body).json()["remediation"]
    second = owner.post(LIST + "/second/remediation", json={**body, "finding_id": first["finding_id"]}).json()["remediation"]
    third = owner.post(LIST + "/third/remediation", json={**body, "system_id": other}).json()["remediation"]
    created = owner.post(PACKS, json={"title": "Both systems", "frameworks": ["ISO42001"], "system_ids": [other, body["system_id"]]})
    pack = owner.get(f"{PACKS}/{created.json()['id']}/download").json()
    systems = {s["system"]["id"]: s["remediation"] for s in pack["manifest"]["systems"]}
    assert [(r["violation_id"], r["task_id"]) for r in systems[other]] == [("third", third["task_id"])]
    assert [(r["violation_id"], r["task_id"], r["finding_id"]) for r in systems[body["system_id"]]] == [
        ("drift", first["task_id"], first["finding_id"]), ("second", second["task_id"], first["finding_id"]),
    ]


def _assert_export_refused(owner, system):
    result = _export(owner, system)
    assert result.status_code == 409, result.text
    assert owner.get(PACKS).json() == []


@pytest.mark.parametrize("table", ["org_tasks", "governance_risks", "compliance_violations", "service_records"])
def test_pack_rejects_dangling_violation_links(case, table):
    owner, _, body, engine = case
    assigned = owner.post(PATH + "/remediation", json=body).json()
    link = assigned["remediation"]
    target = {
        "org_tasks": link["task_id"], "governance_risks": link["finding_id"],
        "compliance_violations": assigned["id"], "service_records": assigned["remediation_plan_id"],
    }
    with engine.begin() as db:
        assert db.execute(text(f"DELETE FROM {table} WHERE id = :id"), {"id": target[table]}).rowcount == 1
        if table == "service_records":
            event = db.scalar(text("SELECT detail_json FROM org_task_events WHERE task_id=:id AND kind='violation_linked'"),
                              {"id": link["task_id"]})
            assert json.loads(event)["violationId"] == assigned["id"]
    _assert_export_refused(owner, body["system_id"])


@pytest.mark.parametrize("field", ["verification_note", "retest_evidence_id"])
def test_pack_rejects_a_verification_that_disagrees_with_its_audit_log(passing_retest, field):
    owner, system, verify, engine = passing_retest
    replacement = "Different review notes."
    if field == "retest_evidence_id":
        # Both passes belong to the same check and predate verification. Only the second was reviewed.
        second = _run(owner, system, 0.0).json()
        assert second["status"] == "passed"
        replacement = verify["retest_evidence_id"]
        verify = {**verify, "retest_evidence_id": second["id"]}
    verified = owner.post(PATH + "/verify", json=verify).json()
    with engine.begin() as db:
        params = {"id": verified["remediation_plan_id"]}
        details = json.loads(db.scalar(text("SELECT payload_json FROM service_records WHERE id=:id"), params))
        audit = db.scalar(text("SELECT details FROM audit_logs WHERE resource_id='drift' AND action='compliance.violation_verified'"))
        assert details[field] == audit[field] != replacement
        details[field] = replacement
        db.execute(text("UPDATE service_records SET payload_json=:data WHERE id=:id"), {**params, "data": json.dumps(details)})
    _assert_export_refused(owner, system)


def test_pack_rejects_changed_retest_content_even_when_the_id_and_passing_status_match(passing_retest):
    owner, system, verify, engine = passing_retest
    assert owner.post(PATH + "/verify", json=verify).json()["resolved"]
    with engine.begin() as db:
        params = {"id": verify["retest_evidence_id"]}
        content = json.loads(db.scalar(text("SELECT content_json FROM governance_evidence WHERE id=:id"), params))
        assert content["status"] == "passed"
        content["summary"] = "Revised after verification."
        db.execute(text("UPDATE governance_evidence SET content_json=:data WHERE id=:id"), {**params, "data": json.dumps(content)})
    _assert_export_refused(owner, system)


@pytest.mark.parametrize("days", [-1, 1], ids=["before-assignment", "after-verification"])
def test_pack_rejects_retest_evidence_dated_differently_from_its_run(passing_retest, days):
    owner, system, verify, engine = passing_retest
    assert owner.post(PATH + "/verify", json=verify).json()["resolved"]
    with engine.begin() as db:
        params = {"id": verify["retest_evidence_id"]}
        run_at = db.scalar(text("SELECT created_at FROM governance_evidence_runs WHERE evidence_id=:id"), params)
        assert db.scalar(text("SELECT created_at FROM governance_evidence WHERE id=:id"), params) == run_at
        changed = datetime.fromisoformat(run_at) + timedelta(days=days)
        db.execute(text("UPDATE governance_evidence SET created_at=:at WHERE id=:id"), {**params, "at": changed.isoformat()})
    _assert_export_refused(owner, system)
