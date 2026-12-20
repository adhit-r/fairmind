"""Generate scheduled evidence reviews and retry delivery from committed records."""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from core.container import inject
from database.connection import db_manager
from database.governance_models import GovernanceAISystem, ServiceRecord
from database.models import ComplianceReport, ComplianceSchedule, ComplianceViolation
from domain.reports.services.report_generator_service import ReportGeneratorService
from src.application.services.clause_map_service import clause_map
from src.common.compliance_schedule import FRAMEWORK_KEYS, next_occurrence, schedule_filters
from src.infrastructure.email.compliance_notifier import NotificationChannel, compliance_notifier

logger = logging.getLogger(__name__)
DELIVERY_NAMESPACE = "compliance.report.email"
GateReader = Callable[[Session, str, str], dict]
# A failed delivery backs off from 5 minutes, doubling up to 6 hours; after MAX_DELIVERY_ATTEMPTS it stops and stays
# recorded as failed. A schedule whose reports cannot be generated is tried again after SCHEDULE_RETRY.
DELIVERY_RETRY, DELIVERY_RETRY_MAX, MAX_DELIVERY_ATTEMPTS = timedelta(minutes=5), timedelta(hours=6), 12
SCHEDULE_RETRY = timedelta(hours=1)


class ComplianceAutomationService:
    def __init__(self):
        self.scheduler = None
        self.gate_reader: GateReader | None = None
        self.report_generator = inject(ReportGeneratorService)
        self._scheduler_started = False
        self._last_sweep = None

    async def start_scheduler(self, gate_reader: GateReader) -> None:
        """Use one periodic sweep per worker. PostgreSQL owns the schedule and work claims."""
        if self._scheduler_started:
            return
        self.gate_reader = gate_reader
        self.scheduler = AsyncIOScheduler(timezone=timezone.utc)
        self.scheduler.add_job(
            self._sweep, "interval", seconds=60, id="compliance", max_instances=1,
            next_run_time=datetime.now(timezone.utc), coalesce=True,
        )
        self.scheduler.start()
        self._scheduler_started = True

    async def stop_scheduler(self) -> None:
        if self._scheduler_started:
            self.scheduler.shutdown(wait=False)
            self._scheduler_started = False

    def _sweep(self) -> None:
        # APScheduler runs synchronous jobs on its executor, away from the API event loop.
        asyncio.run(self.run_due(datetime.utcnow()))

    @staticmethod
    def _due(now: datetime):
        return or_(ComplianceSchedule.next_run.is_(None), ComplianceSchedule.next_run <= now)

    async def run_due(self, now: datetime) -> None:
        """Catch up once after downtime, including notifications left by a previous worker."""
        with db_manager.get_session() as db:
            schedules = db.query(ComplianceSchedule.id).filter(
                ComplianceSchedule.org_id.isnot(None), ComplianceSchedule.is_active.is_(True),
                self._due(now),
            ).all()
            pending = db.query(ServiceRecord.record_key).filter_by(namespace=DELIVERY_NAMESPACE).all()
        self._last_sweep = now
        for (schedule_id,) in schedules:
            await self.generate_automated_report(schedule_id, due_at=now)
        for (job_id,) in pending:
            await self._deliver(job_id, now)

    def _compliance_from_evidence(
        self, db: Session, schedule: ComplianceSchedule, system: GovernanceAISystem,
    ) -> Dict[str, Any]:
        """Use the same evidence, freshness, tier and applicability rules as the system file."""
        result = {"framework": schedule.framework, "status": "Not assessed", "requirements": [], "score": 0.0}
        key = FRAMEWORK_KEYS.get(schedule.framework)
        if not key:
            result["reason"] = "No clause mapping is available for this framework."
            return result
        if self.gate_reader is None:
            raise RuntimeError("Missing release gate reader")
        gate = self.gate_reader(db, system.id, system.risk_tier)
        mapping = clause_map(gate, frameworks=[key])
        for framework in mapping["frameworks"]:
            for clause in framework["clauses"]:
                status = {
                    "fails": "Fail", "proven": "Pass", "estimated": "Estimated",
                    "attested": "Attested", "partial": "Partial", "stale": "Stale",
                    "excluded": "Excluded",
                }.get(clause["cell"], "Not assessed")
                ids = set()
                for check in clause["checks"]:
                    if check.get("evidenceId"):
                        ids.add(check["evidenceId"])
                    ids.update(check.get("failureEvidenceIds") or [])
                result["requirements"].append({
                    "name": f"{clause['control']} {clause['title']}",
                    "status": status, "evidence_ids": sorted(ids),
                })
        applicable = [r["status"] for r in result["requirements"] if r["status"] != "Excluded"]
        if applicable:
            result["score"] = round(100 * applicable.count("Pass") / len(applicable), 2)
            if "Fail" in applicable:
                result["status"] = "Failed checks"
            elif set(applicable) == {"Pass"}:
                result["status"] = "Evidence complete"
            elif set(applicable) - {"Not assessed", "Stale"}:
                result["status"] = "Partial evidence"
        return result

    @staticmethod
    def _systems(db: Session, schedule: ComplianceSchedule):
        filters = schedule_filters(schedule.filters) or {}
        systems = db.query(GovernanceAISystem).filter_by(org_id=schedule.org_id)
        if "model_id" in filters:
            systems = systems.filter_by(id=filters["model_id"])
        if "bias_severity" in filters:
            violating = db.query(ComplianceViolation.model_id).filter_by(
                org_id=schedule.org_id, framework=schedule.framework, resolved=False,
                violation_type="bias", severity=filters["bias_severity"],
            )
            systems = systems.filter(GovernanceAISystem.id.in_(violating))
        return systems.order_by(GovernanceAISystem.id).all()

    async def generate_automated_report(self, schedule_id: str, *, due_at: datetime | None = None) -> None:
        """Commit the reports, delivery intents and next occurrence in one locked transaction."""
        now = due_at or datetime.utcnow()
        files = []
        pending = []
        claimed_slot = None
        try:
            with db_manager.get_session() as db:
                query = db.query(ComplianceSchedule).filter_by(id=schedule_id, is_active=True)
                if due_at:
                    query = query.filter(self._due(due_at))
                schedule = query.with_for_update(skip_locked=True).first()
                if not schedule or not schedule.org_id:
                    return
                claimed_slot = {"next_run": schedule.next_run, "updated_at": schedule.updated_at}

                for system in self._systems(db, schedule):
                    data = self._compliance_from_evidence(db, schedule, system)
                    path = Path(await self.report_generator.generate_compliance_certificate(
                        model_data={"id": system.id, "name": system.name, "version": system.version},
                        compliance_data=data,
                    ))
                    files.append(path)
                    report = ComplianceReport(
                        id=str(uuid.uuid4()), org_id=schedule.org_id,
                        framework=schedule.framework, schedule_id=schedule.id,
                        system_id=system.id, system_name=system.name,
                        overall_score=data["score"], status=data["status"], report_type="pdf",
                        file_path=str(path), file_size=path.stat().st_size,
                    )
                    db.add(report)
                    if schedule.recipients:
                        violations = db.query(ComplianceViolation).filter_by(
                            org_id=schedule.org_id, framework=schedule.framework,
                            model_id=system.id, resolved=False,
                        )
                        message = {
                            "framework": schedule.framework, "report_id": report.id,
                            "overall_score": report.overall_score, "status": report.status,
                            "violation_count": violations.count(),
                            "critical_count": violations.filter_by(severity="critical").count(),
                        }
                        for address in dict.fromkeys(schedule.recipients):
                            job_id = str(uuid.uuid4())
                            db.add(ServiceRecord(
                                namespace=DELIVERY_NAMESPACE, record_key=job_id, scope=schedule.org_id,
                                payload_json=json.dumps({**message, "recipients": [address]}),
                            ))
                            pending.append(job_id)
                schedule.last_run = now
                schedule.next_run = next_occurrence(schedule.frequency, now)
        except Exception:
            logger.exception("Could not generate reports for compliance schedule %s", schedule_id)
            for path in files:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not remove incomplete compliance report %s", path)
            if due_at and claimed_slot is not None:
                # Rollback released the lock. Another worker may have finished or the schedule may have changed.
                try:
                    with db_manager.get_session() as db:
                        db.query(ComplianceSchedule).filter_by(
                            id=schedule_id, is_active=True, **claimed_slot,
                        ).update({"next_run": now + SCHEDULE_RETRY})
                except Exception:
                    logger.exception("Could not postpone compliance schedule %s", schedule_id)
            return
        for job_id in pending:
            await self._deliver(job_id, now)

    @staticmethod
    async def _deliver(job_id: str, now: datetime) -> None:
        """A failed or interrupted delivery stays queued. Only one worker sends at a time."""
        try:
            with db_manager.get_session() as db:
                job = db.query(ServiceRecord).filter_by(
                    namespace=DELIVERY_NAMESPACE, record_key=job_id,
                ).with_for_update(skip_locked=True).first()
                if not job:
                    return
                payload = json.loads(job.payload_json)
                if payload.get("failed_at"):  # gave up; kept as the record of a delivery that never went out
                    return
                retry_at = payload.pop("retry_at", None)
                attempts = payload.pop("attempts", 0)
                if retry_at and datetime.fromisoformat(retry_at) > now:
                    return
                # Respect cancellation and recipient changes, including while the provider was down.
                report_id = payload["report_id"]
                current = db.query(ComplianceSchedule).join(
                    ComplianceReport, ComplianceSchedule.id == ComplianceReport.schedule_id,
                ).filter(
                    ComplianceSchedule.org_id == job.scope,
                    ComplianceReport.org_id == job.scope, ComplianceReport.id == report_id,
                ).first()
                if not current or payload["recipients"][0] not in current.recipients:
                    db.delete(job)
                    return
                if not current.is_active:
                    return
                if await compliance_notifier.notify_report_ready(**payload):
                    db.delete(job)
                    return
                attempts += 1
                job.updated_at = now.isoformat()
                if attempts >= MAX_DELIVERY_ATTEMPTS:
                    job.payload_json = json.dumps({**payload, "attempts": attempts, "failed_at": now.isoformat()})
                    logger.error("Compliance report %s was not delivered after %d attempts; giving up", report_id, attempts)
                    return
                wait = min(DELIVERY_RETRY * 2 ** (attempts - 1), DELIVERY_RETRY_MAX)
                job.payload_json = json.dumps({**payload, "attempts": attempts, "retry_at": (now + wait).isoformat()})
                logger.warning("Compliance report %s delivery remains pending (attempt %d)", report_id, attempts)
        except Exception:
            logger.exception("Could not deliver compliance notification %s", job_id)

    async def list_schedules(self, db: Session, org_id: str) -> List[ComplianceSchedule]:
        return db.query(ComplianceSchedule).filter(ComplianceSchedule.org_id == org_id).all()

    async def list_violations(self, db: Session, org_id: str) -> List[ComplianceViolation]:
        return db.query(ComplianceViolation).filter(
            ComplianceViolation.org_id == org_id, ComplianceViolation.resolved == False
        ).all()

    async def notify_violations(
        self,
        db: Session,
        violations: List[ComplianceViolation],
        framework: str,
        recipients: List[str]
    ) -> bool:
        """
        Send violation notifications to recipients.

        Args:
            db: Database session
            violations: List of violations to notify about
            framework: Compliance framework name
            recipients: Email addresses to notify

        Returns:
            True if notifications sent successfully
        """
        if not violations or not recipients:
            return False

        try:
            # Format violations for email
            violation_data = [
                {
                    "id": v.id,
                    "violation_type": v.violation_type,
                    "severity": v.severity,
                    "description": v.description,
                }
                for v in violations
            ]

            # Send violation alert
            success = await compliance_notifier.notify_violations(
                recipients=recipients,
                violations=violation_data,
                framework=framework,
                channels=NotificationChannel.EMAIL,
            )

            logger.info(f"Violation notifications sent: {success}")
            return success

        except Exception as e:
            logger.error(f"Failed to send violation notifications: {e}", exc_info=True)
            return False

    def get_automation_status(self, db: Session, org_id: str) -> Dict[str, Any]:
        """Get current status of compliance automation for one organisation"""
        active_schedules, due = db.query(
            func.count(ComplianceSchedule.id), func.count(ComplianceSchedule.id).filter(self._due(datetime.utcnow())),
        ).filter(ComplianceSchedule.org_id == org_id, ComplianceSchedule.is_active.is_(True)).one()
        pending_delivery = db.query(ServiceRecord).filter_by(namespace=DELIVERY_NAMESPACE, scope=org_id).count()
        pending_violations, critical_violations = db.query(
            func.count(ComplianceViolation.id),
            func.count(ComplianceViolation.id).filter(ComplianceViolation.severity == "critical"),
        ).filter(ComplianceViolation.org_id == org_id, ComplianceViolation.resolved.is_(False)).one()
        return {
            "scheduler_running": self._scheduler_started,
            "active_schedules": active_schedules,
            "pending_jobs": due + pending_delivery,
            "total_violations": pending_violations,
            "critical_violations": critical_violations,
            "reports_generated_today": db.query(ComplianceReport).filter(
                ComplianceReport.org_id == org_id,
                ComplianceReport.created_at >= datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
            ).count(),
            "last_scheduler_check": self._last_sweep,
        }


# Global instance (scheduler lifecycle is managed by FastAPI lifespan hooks)
compliance_automation_service = ComplianceAutomationService()
