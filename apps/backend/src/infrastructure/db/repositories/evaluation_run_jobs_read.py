"""Read-only projection of a run's worker jobs: attempts, budgets and cancellations.

Free-text cancellation reasons and lease token digests never leave this module.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from src.infrastructure.db.database.governance_models import (
    GovernanceEvaluationCancellation,
    GovernanceEvaluationRun,
    GovernanceEvaluationRunSuiteExecution,
    GovernanceEvaluationSuiteAttempt,
    GovernanceEvaluationWorkerIdentity,
)


def read_run_jobs(
    db: Session, *, org_id: str, system_id: str, run_id: str
) -> dict[str, Any] | None:
    run = (
        db.query(GovernanceEvaluationRun.id)
        .filter_by(id=run_id, org_id=org_id, system_id=system_id)
        .one_or_none()
    )
    if run is None:
        return None
    suites = (
        db.query(GovernanceEvaluationRunSuiteExecution)
        .filter_by(run_id=run_id, org_id=org_id, system_id=system_id)
        .order_by(GovernanceEvaluationRunSuiteExecution.ordinal)
        .all()
    )
    attempts = (
        db.query(GovernanceEvaluationSuiteAttempt, GovernanceEvaluationWorkerIdentity.worker_type)
        .outerjoin(
            GovernanceEvaluationWorkerIdentity,
            (GovernanceEvaluationWorkerIdentity.id
             == GovernanceEvaluationSuiteAttempt.worker_identity_id)
            & (GovernanceEvaluationWorkerIdentity.org_id == org_id),
        )
        .filter(
            GovernanceEvaluationSuiteAttempt.run_id == run_id,
            GovernanceEvaluationSuiteAttempt.org_id == org_id,
            GovernanceEvaluationSuiteAttempt.system_id == system_id,
        )
        .order_by(GovernanceEvaluationSuiteAttempt.attempt_number)
        .all()
    )
    cancellations = (
        db.query(GovernanceEvaluationCancellation)
        .filter_by(run_id=run_id, org_id=org_id, system_id=system_id)
        .order_by(GovernanceEvaluationCancellation.requested_at)
        .all()
    )
    by_suite: dict[str, list[dict[str, Any]]] = {}
    for attempt, worker_type in attempts:
        by_suite.setdefault(attempt.suite_execution_id, []).append(
            {
                "attemptNumber": attempt.attempt_number,
                "technicalStatus": attempt.technical_status,
                "workerType": worker_type,
                "leasedAt": attempt.leased_at,
                "lastHeartbeatAt": attempt.last_heartbeat_at,
                "leaseExpiresAt": attempt.lease_expires_at,
                "startedAt": attempt.started_at,
                "completedAt": attempt.completed_at,
                "failureCode": attempt.failure_code,
            }
        )
    return {
        "runId": run_id,
        "serverTime": datetime.now(timezone.utc).isoformat(),
        "suites": [
            {
                "suiteExecutionId": suite.id,
                "attemptCount": suite.attempt_count,
                "maxAttempts": suite.max_attempts,
                "attempts": by_suite.get(suite.id, []),
            }
            for suite in suites
        ],
        "cancellations": [
            {
                "scopeKind": cancellation.scope_kind,
                "suiteExecutionId": cancellation.suite_execution_id,
                "requestedBy": cancellation.requested_by,
                "requestedAt": cancellation.requested_at,
            }
            for cancellation in cancellations
        ],
    }
