"""Exercise schedule changes, restart recovery, scoped evidence and delivery on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from api.routes.compliance_automation import compliance_automation_service
from database.connection import db_manager
from database.governance_models import GovernanceAISystem
from database.models import ComplianceReport, ComplianceSchedule, OrganizationMember
from src.domain.compliance.services import compliance_automation_service as automation_module
from tests.test_org_isolation_audit import ORG_A, ORG_B, OWNER_B, A, A_ADMIN, B, automation, db  # noqa: F401


SCHEDULES = "/api/v1/compliance/schedules"
DAILY = {"framework": "EU_AI_ACT", "frequency": "daily", "recipients": []}


def test_schedule_options_match_the_report_clause_maps_and_keep_legacy_rows(automation, db, monkeypatch):
    listed = automation.get(SCHEDULES, headers=A).json()
    mapped = {"EU_AI_ACT", "ISO_IEC_42001", "NIST_AI_RMF", "IEEE_7000"}
    assert set(listed["mapped_frameworks"]) == mapped
    legacy, = listed["schedules"]
    assert legacy["framework"] == "GDPR"
    for framework in ("GDPR", "DPDP_ACT_2023", "NITI_AAYOG_PRINCIPLES", "MEITY_GUIDELINES"):
        response = automation.post(SCHEDULES, headers=A_ADMIN, json={**DAILY, "framework": framework})
        assert response.status_code == 422, response.text
    assert automation.get(SCHEDULES, headers=A).json()["schedules"] == [legacy]

    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []})
    with db[1]() as session:
        system = session.get(GovernanceAISystem, "system-a")
        previous = service._compliance_from_evidence(session, session.get(ComplianceSchedule, legacy["id"]), system)
        assert previous["status"] == "Not assessed" and previous["requirements"] == []
        for framework in mapped:
            response = automation.post(SCHEDULES, headers=A_ADMIN, json={**DAILY, "framework": framework})
            assert response.status_code == 201, response.text
            row = session.get(ComplianceSchedule, response.json()["id"])
            assert service._compliance_from_evidence(session, row, system)["requirements"]


def test_create_retry_preserves_edits_and_cannot_recreate_a_deleted_schedule(automation):
    headers = {**A_ADMIN, "Idempotency-Key": str(uuid4())}
    created = automation.post(SCHEDULES, headers=headers, json=DAILY)
    assert created.status_code == 201, created.text
    path = f"{SCHEDULES}/{created.json()['id']}"
    paused = automation.put(path, headers=A_ADMIN, json={"is_active": False}).raise_for_status().json()
    retry = automation.post(SCHEDULES, headers=headers, json=DAILY)
    assert retry.status_code == 201 and retry.json() == paused
    changed = automation.post(SCHEDULES, headers=headers, json={**DAILY, "recipients": ["other@example.org"]})
    assert changed.status_code == 409
    assert automation.get(path, headers=A).json() == paused
    assert automation.delete(path, headers=A_ADMIN).status_code == 204
    assert automation.post(SCHEDULES, headers=headers, json=DAILY).status_code == 409
    assert automation.get(path, headers=A).status_code == 404


def test_creation_identity_is_scoped_to_org_user_and_intent(automation, db):
    # The same person can schedule in both organisations. Two people can schedule in A.
    with db[1].begin() as session:
        session.add(OrganizationMember(org_id=UUID(ORG_A), user_id=UUID(OWNER_B), role="editor", status="active"))
    key = str(uuid4())

    def create(org, actor, intent):
        headers = {**actor, "Idempotency-Key": intent} if intent else actor
        result = automation.post(SCHEDULES, params={"org_id": org}, headers=headers, json=DAILY)
        assert result.status_code == 201, result.text
        return result.json()["id"]

    ids = {
        create(ORG_A, A, key), create(ORG_A, B, key), create(ORG_B, B, key),
        create(ORG_A, A, str(uuid4())), create(ORG_A, A, None), create(ORG_A, A, None),
    }
    assert len(ids) == 6


def test_invalid_creation_key_is_rejected_before_any_schedule_is_written(automation):
    for key in ("", "two words", "x" * 129):
        response = automation.post(SCHEDULES, headers={**A_ADMIN, "Idempotency-Key": key}, json=DAILY)
        assert response.status_code == 422
    assert automation.get(SCHEDULES, headers=A).json()["total"] == 1  # Only the original GDPR row.


def test_create_update_pause_and_run_persist_the_next_occurrence(automation):
    base = "/api/v1/compliance/schedules"
    response = automation.post(base, headers=A_ADMIN, json={
        "framework": "EU_AI_ACT", "frequency": "daily", "recipients": ["x@example.org"],
        "description": "Loan model", "filters": {"model_id": "system-a"},
    })
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["description"] == "Loan model" and created["next_run"]
    path = base + "/" + created["id"]
    weekly = automation.put(path, headers=A_ADMIN, json={"frequency": "weekly", "recipients": []})
    assert weekly.status_code == 200 and weekly.json()["recipients"] == []
    assert datetime.fromisoformat(weekly.json()["next_run"]).weekday() == 0
    assert automation.get(base, headers=A_ADMIN).status_code == 200
    paused = automation.put(path, headers=A_ADMIN, json={"is_active": False})
    assert paused.json()["next_run"] is None
    assert automation.post(path + "/run", headers=A_ADMIN).status_code == 409
    resumed = automation.put(path, headers=A_ADMIN, json={"is_active": True})
    assert datetime.fromisoformat(resumed.json()["next_run"]) > datetime.utcnow()
    assert automation.post(path + "/run", headers=A_ADMIN).status_code == 200
    queued = automation.get(path, headers=A_ADMIN).json()
    assert datetime.fromisoformat(queued["next_run"]) <= datetime.utcnow()


def test_unknown_filters_do_not_silently_expand_a_schedule(automation):
    response = automation.post("/api/v1/compliance/schedules", headers=A_ADMIN, json={
        "framework": "EU_AI_ACT", "frequency": "daily", "recipients": [],
        "filters": {"unknown": "system-a"},
    })
    assert response.status_code == 422


@pytest.fixture
def ready(db, tmp_path, monkeypatch):
    monkeypatch.setattr(db_manager, "SessionLocal", db[1])
    monkeypatch.setattr(compliance_automation_service.report_generator, "output_dir", tmp_path)
    with db[1].begin() as session:
        session.add(GovernanceAISystem(
            id="same-name", org_id=ORG_A, workspace_id="ws-a", name="System A", risk_tier="low"
        ))
        session.add(ComplianceSchedule(
            id="due", org_id=ORG_A, framework="EU_AI_ACT", frequency="daily",
            recipients=["reports@example.org"], filters={"model_id": "system-a"},
            next_run=datetime(2026, 1, 2),
        ))
    return db[1]


@pytest.mark.asyncio
async def test_concurrent_creation_and_duplicate_sweeps_produce_one_report_per_system_per_interval(
    automation, ready, monkeypatch,
):
    with ready.begin() as session:
        session.query(ComplianceSchedule).update({"is_active": False})  # Pause the fixture schedules.
    headers = {**A_ADMIN, "Idempotency-Key": str(uuid4())}
    start = Barrier(2, timeout=15)

    def submit(_):
        start.wait()
        response = automation.post(SCHEDULES, headers=headers, json=DAILY)
        assert response.status_code == 201, response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        created, retry = pool.map(submit, range(2))
    assert created == retry
    with ready() as session:
        schedule = session.query(ComplianceSchedule).filter_by(is_active=True).one()
        assert schedule.id == created["id"]
        first_due = schedule.next_run

    checked = []

    def read_gate(session, system_id, tier):
        checked.append(system_id)
        return {"checks": []}

    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", read_gate)
    for day in range(2):
        boundary = first_due + timedelta(days=day)
        await service.run_due(boundary)
        await service.run_due(boundary)
        assert sorted(checked) == ["same-name", "system-a"]
        checked.clear()
        with ready() as session:
            reports = session.query(ComplianceReport).filter_by(schedule_id=created["id"]).all()
            assert sorted((r.system_id, r.system_name) for r in reports) == sorted(
                [("system-a", "System A"), ("same-name", "System A")] * (day + 1)
            )
            assert session.get(ComplianceSchedule, created["id"]).next_run == boundary + timedelta(days=1)


@pytest.mark.asyncio
async def test_report_persisted_before_delivery_and_retried_only_once_across_restart(ready, monkeypatch):
    delivered = []

    async def send(**message):
        with ready() as session:
            report = session.get(ComplianceReport, message["report_id"])
            assert report is not None and report.org_id == ORG_A
            assert Path(report.file_path).read_bytes().startswith(b"%PDF")
            delivered.append(report.id)
        return len(delivered) > 1

    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", send)
    service = compliance_automation_service
    system_ids = []

    def read_gate(session, system_id, tier):
        system_ids.append(system_id)
        return {"verdict": "no_go", "checks": []}

    monkeypatch.setattr(service, "gate_reader", read_gate, raising=False)
    when = datetime.utcnow() + timedelta(days=1)
    when = when.replace(hour=12, minute=0)
    await service.generate_automated_report("due", due_at=when)
    with ready() as session:
        assert session.query(ComplianceReport).count() == 1
        report = session.query(ComplianceReport).one()
        assert report.status == "Not assessed" and report.overall_score == 0
        assert delivered == [report.id]
        schedule = session.get(ComplianceSchedule, "due")
        assert schedule.next_run > schedule.last_run
        assert system_ids == ["system-a"]
        assert service.get_automation_status(session, ORG_A)["pending_jobs"] == 1
        assert service.get_automation_status(session, "other")["pending_jobs"] == 0
    restarted = automation_module.ComplianceAutomationService()
    await restarted.run_due(when + timedelta(minutes=1))
    assert len(delivered) == 1
    now = when + timedelta(minutes=10)
    await restarted.run_due(now)
    await restarted.run_due(now)
    assert len(delivered) == 2 and delivered[1] == delivered[0]
    with ready() as session:
        assert session.query(ComplianceReport).count() == 1
        assert restarted.get_automation_status(session, ORG_A)["pending_jobs"] == 0


@pytest.mark.asyncio
async def test_due_sweep_skips_locked_work_and_catches_up_once(ready, monkeypatch):
    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []}, raising=False)
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", notify)
    now = datetime(2026, 1, 8, 12)
    with ready.begin() as other:
        other.query(ComplianceSchedule).filter_by(id="due").with_for_update().one()
        await service.run_due(now)
        assert other.query(ComplianceReport).count() == 0
    await service.run_due(now)
    await service.run_due(now)
    with ready() as session:
        assert session.query(ComplianceReport).count() == 1
        assert session.get(ComplianceSchedule, "due").next_run == datetime(2026, 1, 9)
    notify.assert_awaited_once()


@pytest.mark.asyncio
async def test_gate_error_on_second_system_retries_the_entire_schedule(ready, monkeypatch, tmp_path):
    from api.routes.fairness_runs import _gate_payload
    from src.application.services import environmental_service

    with ready.begin() as session:
        session.get(ComplianceSchedule, "due").filters = {}
    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", _gate_payload)
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", notify)
    now = datetime(2026, 1, 8, 12)
    lookup = environmental_service.env_gate_status
    checked = []

    def fail_second(session, system_id):
        checked.append(system_id)
        if len(checked) == 2:
            raise RuntimeError("Environmental lookup failed")
        return lookup(session, system_id)

    monkeypatch.setattr(environmental_service, "env_gate_status", fail_second)
    await service.run_due(now)
    assert len(checked) == 2
    with ready() as session:
        assert session.query(ComplianceReport).count() == 0
        # tried again after SCHEDULE_RETRY, not on every sweep
        assert session.get(ComplianceSchedule, "due").next_run == now + automation_module.SCHEDULE_RETRY
    assert not list(tmp_path.glob("*.pdf"))
    notify.assert_not_awaited()

    await service.run_due(now + timedelta(minutes=1))
    assert len(checked) == 2  # not due yet
    await service.run_due(now + automation_module.SCHEDULE_RETRY)
    with ready() as session:
        assert session.query(ComplianceReport).count() == 2
        assert session.get(ComplianceSchedule, "due").next_run > now
    assert notify.await_count == 2


@pytest.mark.asyncio
async def test_pdf_failure_keeps_schedule_due_and_never_announces_a_report(ready, monkeypatch):
    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []}, raising=False)
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", notify)
    monkeypatch.setattr(service.report_generator, "generate_compliance_certificate", AsyncMock(side_effect=OSError()))
    await service.generate_automated_report("due")
    with ready() as session:
        assert session.query(ComplianceReport).count() == 0
        assert session.get(ComplianceSchedule, "due").last_run is None
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_report_link_filters_history_and_downloads_only_the_owning_org_pdf(automation, ready, monkeypatch):
    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []})
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", AsyncMock(return_value=True))
    await service.generate_automated_report("due")
    await service.generate_automated_report("due")
    with ready() as session:
        report = session.query(ComplianceReport).first()
        base = "/api/v1/compliance/reports"
        response = automation.get(base, params={"report_id": report.id}, headers=A).json()
        assert response["total"] == 1 and response["reports"][0]["id"] == report.id
        path = f"{base}/{report.id}/download"
        assert automation.get(path, headers=B).status_code == 404
        download = automation.get(path, headers=A)
        assert download.status_code == 200 and download.headers["content-type"] == "application/pdf"
        assert download.content == Path(report.file_path).read_bytes()
        Path(report.file_path).unlink()
        assert automation.get(path, headers=A).status_code == 404


@pytest.mark.asyncio
async def test_retries_are_per_recipient_and_removed_recipients_are_not_contacted(ready, monkeypatch):
    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []})
    with ready.begin() as session:
        session.get(ComplianceSchedule, "due").recipients = ["a@example.org", "b@example.org", "c@example.org"]
    notify = AsyncMock(side_effect=[True, False, False, True])
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", notify)
    now = datetime(2026, 10, 1, 12)
    await service.run_due(now)
    with ready.begin() as session:
        session.get(ComplianceSchedule, "due").recipients = ["a@example.org", "b@example.org"]
    await service.run_due(now + timedelta(minutes=10))
    assert [call.kwargs["recipients"] for call in notify.await_args_list] == [
        ["a@example.org"], ["b@example.org"], ["c@example.org"], ["b@example.org"],
    ]


@pytest.mark.asyncio
async def test_filtered_schedule_only_includes_open_matching_bias_violations(ready, monkeypatch):
    from database.models import ComplianceViolation

    service = compliance_automation_service
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", notify)
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []})
    with ready.begin() as session:
        session.get(ComplianceSchedule, "due").filters = {"bias_severity": "critical"}
        for i, (system, resolved) in enumerate((("same-name", True), ("system-a", False))):
            session.add(ComplianceViolation(
                id=f"v-{i}", model_id=system, severity="critical", violation_type="bias",
                framework="EU_AI_ACT", org_id=ORG_A, resolved=resolved,
            ))
    await service.run_due(datetime(2026, 10, 1, 12))
    notify.assert_awaited_once()
    assert notify.await_args.kwargs["critical_count"] == notify.await_args.kwargs["violation_count"] == 1


@pytest.mark.asyncio
async def test_a_delivery_that_keeps_failing_backs_off_then_stops(ready, monkeypatch):
    from database.governance_models import ServiceRecord
    import json

    service = compliance_automation_service
    monkeypatch.setattr(service, "gate_reader", lambda *_: {"checks": []})
    notify = AsyncMock(return_value=False)
    monkeypatch.setattr(automation_module.compliance_notifier, "notify_report_ready", notify)
    now = datetime(2026, 10, 1, 12)
    await service.run_due(now)
    assert notify.await_count == 1
    with ready.begin() as session:  # no further reports, so only the one delivery is retried
        session.get(ComplianceSchedule, "due").next_run = datetime(2100, 1, 1)
    await service.run_due(now + timedelta(minutes=5))  # first wait is 5 minutes
    assert notify.await_count == 2
    await service.run_due(now + timedelta(minutes=14))  # second wait is 10 minutes: not yet
    assert notify.await_count == 2
    t = now + timedelta(minutes=15)
    while notify.await_count < automation_module.MAX_DELIVERY_ATTEMPTS:
        t += automation_module.DELIVERY_RETRY_MAX
        await service.run_due(t)
    await service.run_due(t + timedelta(days=30))
    assert notify.await_count == automation_module.MAX_DELIVERY_ATTEMPTS  # it gave up
    with ready() as session:
        job = session.query(ServiceRecord).filter_by(namespace=automation_module.DELIVERY_NAMESPACE).one()
        payload = json.loads(job.payload_json)
        assert payload["failed_at"] and payload["attempts"] == automation_module.MAX_DELIVERY_ATTEMPTS


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["completed", "edited", "unchanged"])
async def test_failed_sweep_postpones_only_the_unchanged_due_slot(ready, monkeypatch, change):
    from sqlalchemy import event

    service = compliance_automation_service
    now = datetime(2026, 1, 8, 12)
    next_boundary = datetime(2026, 1, 9)
    with ready.begin() as session:
        session.get(ComplianceSchedule, "due").next_run = None  # Legacy schedules are immediately due.

    def after_rollback(_session):
        # Commit between release of the row lock and the failed worker's retry update.
        with ready.begin() as other:
            schedule = other.get(ComplianceSchedule, "due")
            if change == "completed":
                schedule.last_run = now
                schedule.next_run = next_boundary
            elif change == "edited":
                schedule.recipients = []
                schedule.updated_at = now

    def fail_gate(session, system_id, tier):
        event.listen(session, "after_rollback", after_rollback, once=True)
        raise RuntimeError("Gate unavailable")

    monkeypatch.setattr(service, "gate_reader", fail_gate)
    await service.run_due(now)
    with ready() as session:
        schedule = session.get(ComplianceSchedule, "due")
        if change == "completed":
            assert schedule.last_run == now and schedule.next_run == next_boundary
        elif change == "edited":
            assert schedule.updated_at == now and schedule.next_run is None
        else:
            assert schedule.next_run == now + automation_module.SCHEDULE_RETRY
