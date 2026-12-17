-- setup_db creates the ORM tables first. Older violations start unacknowledged.
ALTER TABLE IF EXISTS compliance_violations
    ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS acknowledged_by VARCHAR,
    ADD COLUMN IF NOT EXISTS acknowledgement_note TEXT;

-- Keep the certificate history even if its schedule is later removed.
CREATE TABLE IF NOT EXISTS compliance_reports (
    id VARCHAR PRIMARY KEY,
    org_id VARCHAR NOT NULL,
    framework VARCHAR NOT NULL,
    schedule_id VARCHAR,
    overall_score DOUBLE PRECISION NOT NULL,
    status VARCHAR NOT NULL,
    report_type VARCHAR NOT NULL,
    file_path TEXT NOT NULL,
    file_size BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_compliance_reports_org_created
    ON compliance_reports (org_id, created_at DESC, id DESC);
