-- Historical updates include reads and nudges, so the review date is unknown.
ALTER TABLE governance_shadow_states
    ADD COLUMN IF NOT EXISTS reviewed_at VARCHAR;

-- A decision on an asset also changes updated_at. Only unreviewed rows have a
-- reliable last update. Discovery itself is the safe lower bound for the rest.
ALTER TABLE governance_discovered_assets
    ADD COLUMN IF NOT EXISTS observed_at VARCHAR;
UPDATE governance_discovered_assets
SET observed_at = CASE WHEN status = 'new' THEN updated_at ELSE discovered_at END
WHERE observed_at IS NULL;
