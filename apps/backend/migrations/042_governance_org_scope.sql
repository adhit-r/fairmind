-- Reconcile older installations without replaying the clean-install assurance
-- chain. Match 011 and 015 and leave existing column types and tenant data intact.
ALTER TABLE governance_workspaces ADD COLUMN IF NOT EXISTS org_id TEXT;
ALTER TABLE governance_ai_systems ADD COLUMN IF NOT EXISTS org_id TEXT;
ALTER TABLE governance_policies ADD COLUMN IF NOT EXISTS org_id TEXT;

CREATE INDEX IF NOT EXISTS idx_governance_workspaces_org_id ON governance_workspaces (org_id);
CREATE INDEX IF NOT EXISTS idx_governance_ai_systems_org_id ON governance_ai_systems (org_id);
CREATE INDEX IF NOT EXISTS idx_governance_policies_org_id ON governance_policies (org_id);
