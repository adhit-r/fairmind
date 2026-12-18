"""Scheduled reports must reflect the system gate and the requested framework."""

import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from reportlab import rl_config

from database.governance_models import GovernanceAISystem
from database.models import ComplianceSchedule
from src.application.services.compliance_schedule_service import next_occurrence
from src.domain.compliance.services.compliance_automation_service import ComplianceAutomationService
from src.infrastructure.email.compliance_notifier import ComplianceNotifier, settings


def _review(framework, checks):
    service = ComplianceAutomationService()
    service.gate_reader = Mock(return_value={"checks": checks})
    system = GovernanceAISystem(id="sys", name="Example", risk_tier="high")
    schedule = ComplianceSchedule(framework=framework, org_id="org")
    db = Mock()
    review = service._compliance_from_evidence(db, schedule, system)
    if framework != "GDPR":
        service.gate_reader.assert_called_once_with(db, "sys", "high")
    return review


def test_framework_specific_evidence_and_attestations():
    checks = [
        {"key": "fairness", "state": "proven", "evidenceClass": "measured", "evidenceId": "fair"},
        {"key": "human_oversight", "state": "attested", "evidenceClass": "manual", "evidenceId": "manual"},
    ]
    eu = _review("EU_AI_ACT", checks)
    iso = _review("ISO_IEC_42001", checks)
    assert eu["requirements"] and iso["requirements"] and eu["requirements"] != iso["requirements"]
    statuses = {row["status"] for row in eu["requirements"]}
    assert {"Attested", "Not assessed"} <= statuses
    assert eu["status"] == "Partial evidence" and eu["score"] < 100
    assert any("fair" in row["evidence_ids"] for row in eu["requirements"])
    unmapped = _review("GDPR", checks)
    assert unmapped["status"] == "Not assessed" and not unmapped["requirements"]
    assert unmapped["reason"]


@pytest.mark.parametrize("flag,expected", [("fails", "Fail"), ("stale", "Stale")])
def test_failed_and_stale_checks_never_count_as_pass(flag, expected):
    review = _review("EU_AI_ACT", [
        {"key": "fairness", "state": "open", "evidenceClass": "measured", flag: True, "evidenceId": "f1"},
    ])
    assert review["score"] == 0
    assert expected in {row["status"] for row in review["requirements"]}
    assert review["status"] == ("Failed checks" if flag == "fails" else "Not assessed")


@pytest.mark.asyncio
async def test_review_pdf_distinguishes_attested_from_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(rl_config, "pageCompression", 0)
    service = ComplianceAutomationService()
    monkeypatch.setattr(service.report_generator, "output_dir", tmp_path)
    path = await service.report_generator.generate_compliance_certificate(
        model_data={"name": "Example & <model>", "id": "system-1"},
        compliance_data=_review("EU_AI_ACT", [
            {"key": "human_oversight", "state": "attested", "evidenceClass": "manual", "evidenceId": "m1"},
        ]),
    )
    pdf = Path(path).read_bytes()
    assert pdf.startswith(b"%PDF") and b"system-1" in pdf
    assert b"Attested" in pdf and b"m1" in pdf
    assert b"Verified" not in pdf and b"Certificate of Compliance" not in pdf


@pytest.mark.asyncio
async def test_scheduler_starts_once_and_restarts(monkeypatch):
    service = ComplianceAutomationService()
    monkeypatch.setattr(service, "_sweep", Mock())
    for _ in range(2):
        await service.start_scheduler(Mock())
        await service.start_scheduler(Mock())
        assert len(service.scheduler.get_jobs()) == 1
        await service.stop_scheduler()
        await asyncio.sleep(0)
        assert not service.scheduler.running


def test_utc_schedule_boundaries():
    assert next_occurrence("weekly", datetime(2026, 1, 5)) == datetime(2026, 1, 12)
    assert next_occurrence("monthly", datetime(2026, 12, 31, 21)) == datetime(2027, 1, 1)
    assert next_occurrence("daily", datetime(2028, 2, 28)) == datetime(2028, 2, 29)


@pytest.mark.asyncio
async def test_notify_requires_success_and_links_to_the_report(monkeypatch):
    notifier = ComplianceNotifier()
    monkeypatch.setattr(settings, "frontend_url", "https://app.example.org/")
    send = AsyncMock(return_value=False)
    monkeypatch.setattr(notifier.email_service, "send_email", send)
    assert not await notifier.notify_report_ready(
        ["test@example.org"], "GDPR", 0.0, "Not assessed", "report-a",
    )
    message = send.await_args.args[0]
    assert "https://app.example.org/compliance-automation?report=report-a" in message.html_content
    assert "/download" not in message.html_content
    assert "report-a" in message.plain_text


@pytest.mark.asyncio
async def test_production_console_is_not_delivery(monkeypatch):
    notifier = ComplianceNotifier()
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "email_backend", "console")
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(notifier.email_service, "send_email", send)
    assert not await notifier.notify_report_ready(
        ["test@example.org"], "GDPR", 0.0, "Not assessed", "report-a",
    )
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_resend_delivery_requires_provider_acceptance(monkeypatch):
    from src.infrastructure.email.resend_service import email_service

    notifier = ComplianceNotifier()
    monkeypatch.setattr(settings, "email_backend", "resend")
    monkeypatch.setattr(notifier.email_service, "send_email", AsyncMock(return_value=False))
    monkeypatch.setattr(email_service, "api_key", None)
    send = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(email_service, "_send", send)
    args = (["test@example.org"], "GDPR", 0.0, "Not assessed", "report-a")
    assert not await notifier.notify_report_ready(*args)
    send.assert_not_awaited()
    monkeypatch.setattr(email_service, "api_key", "test")
    assert not await notifier.notify_report_ready(*args)
    assert await notifier.notify_report_ready(*args)
    assert send.await_count == 2
