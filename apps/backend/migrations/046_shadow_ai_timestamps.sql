-- Historical updates include reads and nudges, so the review date is unknown.
ALTER TABLE governance_shadow_states
    ADD COLUMN IF NOT EXISTS reviewed_at VARCHAR;

-- A decision on an asset also changes updated_at. A successful run at the
-- exact timestamp proves that even a reviewed asset was observed again.
ALTER TABLE governance_discovered_assets
    ADD COLUMN IF NOT EXISTS observed_at VARCHAR;
UPDATE governance_discovered_assets AS a
SET observed_at = CASE
    WHEN a.status = 'new' OR EXISTS (
        SELECT 1 FROM governance_integration_runs AS r
        WHERE r.org_id = a.org_id AND r.integration_id = a.integration_id
          AND r.status = 'ok' AND r.finished_at = a.updated_at
    ) THEN a.updated_at
    ELSE a.discovered_at
END
WHERE a.observed_at IS NULL;
