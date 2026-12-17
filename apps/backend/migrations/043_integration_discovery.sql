-- setup_db creates missing tables from the governance models before running
-- this migration. Keep existing column types and data on older installations.
ALTER TABLE governance_integration_runs ADD COLUMN IF NOT EXISTS steps_json TEXT;
ALTER TABLE governance_approved_ai_tools ADD COLUMN IF NOT EXISTS tenant_ids_json TEXT;
ALTER TABLE governance_agent_nodes ADD COLUMN IF NOT EXISTS models_json TEXT;
ALTER TABLE governance_agent_nodes ADD COLUMN IF NOT EXISTS accounts_json TEXT;
ALTER TABLE governance_agent_events ADD COLUMN IF NOT EXISTS delivered_at TEXT;

-- As in 028, an owner check can refer to a subject without a discovered asset.
ALTER TABLE governance_owner_checks ADD COLUMN IF NOT EXISTS subject_type TEXT;
ALTER TABLE governance_owner_checks ADD COLUMN IF NOT EXISTS subject_id TEXT;
ALTER TABLE governance_owner_checks ADD COLUMN IF NOT EXISTS questions_json TEXT;
ALTER TABLE governance_owner_checks ADD COLUMN IF NOT EXISTS anchor_asset_id TEXT;
ALTER TABLE governance_owner_checks ALTER COLUMN anchor_asset_id DROP NOT NULL;
