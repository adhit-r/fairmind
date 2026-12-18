-- Aggregate only. Run with a read-only transaction and a short statement timeout.
-- A null age means the corresponding queue is empty or the event hasn't occurred.
WITH ready AS (
    SELECT available_at::timestamptz AS available
    FROM governance_evaluation_run_suite_executions
    WHERE technical_status = 'queued' AND attempt_count < max_attempts
        AND available_at::timestamptz <= now()
), attempts AS (
    SELECT lease_expires_at::timestamptz AS expires
    FROM governance_evaluation_suite_attempts
    WHERE technical_status IN ('leased', 'running')
), due AS (
    SELECT next_run AT TIME ZONE 'UTC' AS scheduled
    FROM compliance_schedules
    WHERE is_active AND org_id IS NOT NULL
      AND (next_run IS NULL OR next_run <= now() AT TIME ZONE 'UTC')
), deliveries AS (
    SELECT created_at::timestamptz AS created
    FROM service_records WHERE namespace = 'compliance.report.email'
)
SELECT json_build_object(
    'observed_at', now(),
    'ready_suites', (SELECT count(*) FROM ready),
    'oldest_ready_seconds', (SELECT floor(extract(epoch FROM now() - min(available))) FROM ready),
    'active_attempts', (SELECT count(*) FROM attempts WHERE expires > now()),
    'expired_attempts', (SELECT count(*) FROM attempts WHERE expires <= now()),
    'last_claim', (SELECT max(leased_at::timestamptz) FROM governance_evaluation_suite_attempts),
    'active_jobs', (SELECT count(*) FROM governance_evaluation_jobs WHERE status = 'running'),
    'overdue_reports', (SELECT count(*) FROM due),
    'oldest_report_lag_seconds', (SELECT floor(extract(epoch FROM now() - min(scheduled))) FROM due),
    'pending_deliveries', (SELECT count(*) FROM deliveries),
    'oldest_delivery_seconds', (SELECT floor(extract(epoch FROM now() - min(created))) FROM deliveries),
    'last_sweep_success', (
        SELECT json_object_agg(CASE lock_key
            WHEN 7310001 THEN 'autopilot' WHEN 7310002 THEN 'policy_alert'
            WHEN 7310003 THEN 'discovery' WHEN 7310004 THEN 'task_reminder'
        END, last_success_at) FROM periodic_sweeps WHERE lock_key BETWEEN 7310001 AND 7310004
    ),
    'database_connections', (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()),
    'server_max_connections', current_setting('max_connections')::integer
);
