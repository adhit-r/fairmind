-- A schedule can cover several systems. Older reports have no reliable mapping.
ALTER TABLE compliance_reports
    ADD COLUMN IF NOT EXISTS system_id VARCHAR,
    ADD COLUMN IF NOT EXISTS system_name VARCHAR;
