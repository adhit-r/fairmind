-- Who an approved System Assurance Report version was sent to, and how each send went.
-- A delivery never changes the approved report row it refers to.
CREATE TABLE IF NOT EXISTS report_deliveries (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    report_id TEXT NOT NULL REFERENCES governance_audit_reports (id),
    recipient TEXT NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('email', 'auditor_pack')),
    status TEXT NOT NULL CHECK (status IN ('waiting', 'delivered', 'failed', 'shared')),
    reason TEXT,
    pack_id TEXT,
    attempted_at TEXT,
    delivered_at TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_report_deliveries_report
    ON report_deliveries (org_id, report_id, created_at, id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_report_deliveries_email_recipient
    ON report_deliveries (org_id, report_id, lower(recipient)) WHERE channel = 'email';
