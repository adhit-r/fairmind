"""Exercise schedule changes, restart recovery, scoped evidence and delivery on PostgreSQL."""

from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from api.routes.compliance_automation import compliance_automation_service
from database.connection import db_manager
from database.governance_models import GovernanceAISystem
from database.models import ComplianceReport, ComplianceSchedule
from src.domain.compliance.services import compliance_automation_service as automation_module
from tests.test_org_isolation_audit import ORG_A, A, A_ADMIN, B, automation, db  # noqa: F401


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
