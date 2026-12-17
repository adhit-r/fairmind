-- PostgreSQL operator upgrade from the evaluation input artifact store 013n to
-- the worker completion binding 013o.

BEGIN;

DO $fairmind_operator_schema$
DECLARE
    trusted_schema TEXT := NULLIF(
        pg_catalog.current_setting('fairmind.migration_schema', true), ''
    );
BEGIN
    IF trusted_schema IS NULL OR trusted_schema IN ('pg_catalog', 'information_schema')
       OR pg_catalog.starts_with(trusted_schema, 'pg_temp_')
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = trusted_schema
       ) THEN
        RAISE EXCEPTION
            'operator upgrade requires an explicit trusted fairmind.migration_schema';
    END IF;
    PERFORM pg_catalog.set_config(
        'search_path',
        pg_catalog.quote_ident(trusted_schema) || ', pg_catalog, pg_temp',
        true
    );
END;
$fairmind_operator_schema$ LANGUAGE plpgsql;

SELECT pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtext('fairmind:013n-to-013o-worker-completion-binding')
);

CREATE TABLE IF NOT EXISTS fairmind_operator_migration_ledger (
    migration_key TEXT PRIMARY KEY,
    migration_checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

DO $fairmind_operator_prerequisite$
DECLARE
    recorded_013n TEXT;
    recorded_013o TEXT;
    expected_013n CONSTANT TEXT :=
        '159dc53245b277f9d7e649b353dfc60af0ddf2ff188cfd232eb4e3747e62dd6c';
    expected_013o CONSTANT TEXT :=
        'f2918c27e6242c3827dc70c0eca49be462f2aafec25d3449c312d88f47996e49';
BEGIN
    SELECT migration_checksum INTO recorded_013n
    FROM fairmind_operator_migration_ledger
    WHERE migration_key = '013m-to-013n-evaluation-artifact-input-store-v1';
    IF recorded_013n IS DISTINCT FROM expected_013n THEN
        RAISE EXCEPTION 'prerequisite checksum drift for migration 013n';
    END IF;
    SELECT migration_checksum INTO recorded_013o
    FROM fairmind_operator_migration_ledger
    WHERE migration_key = '013n-to-013o-worker-completion-binding-v1';
    IF recorded_013o IS NOT NULL AND recorded_013o <> expected_013o THEN
        RAISE EXCEPTION 'checksum drift for migration 013o';
    END IF;
END;
$fairmind_operator_prerequisite$ LANGUAGE plpgsql;

SELECT EXISTS (
    SELECT 1
    FROM fairmind_operator_migration_ledger
    WHERE migration_key = '013n-to-013o-worker-completion-binding-v1'
) AS fairmind_013o_already_applied \gset

\if :fairmind_013o_already_applied
\else
\ir ../013o_worker_completion_binding.sql
\endif

DO $fairmind_operator_postcondition$
DECLARE
    trusted_schema TEXT := pg_catalog.current_setting('fairmind.migration_schema');
    required_constraints CONSTANT TEXT[] := ARRAY[
        'fk_governance_evaluation_suite_attempt_link_013o',
        'ck_governance_evaluation_suite_attempt_link_013o',
        'uq_governance_evaluation_suite_evidence_link_attempt_013o'
    ];
    required_triggers CONSTANT TEXT[] := ARRAY[
        'governance_evaluation_suite_attempts_guard_completion_013o',
        'governance_evaluation_suite_executions_worker_evidence_013o'
    ];
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_attribute AS attribute_entry
        JOIN pg_catalog.pg_class AS relation_entry
          ON relation_entry.oid = attribute_entry.attrelid
        JOIN pg_catalog.pg_namespace AS namespace_entry
          ON namespace_entry.oid = relation_entry.relnamespace
        WHERE namespace_entry.nspname = trusted_schema
          AND relation_entry.relname = 'governance_evaluation_suite_attempts'
          AND attribute_entry.attname = 'suite_evidence_link_id'
          AND NOT attribute_entry.attisdropped
    )
    OR (
        SELECT pg_catalog.count(*)
        FROM pg_catalog.pg_constraint AS constraint_entry
        JOIN pg_catalog.pg_namespace AS namespace_entry
          ON namespace_entry.oid = constraint_entry.connamespace
        WHERE namespace_entry.nspname = trusted_schema
          AND constraint_entry.conname = ANY(required_constraints)
          AND constraint_entry.convalidated
    ) <> pg_catalog.array_length(required_constraints, 1)
    OR (
        SELECT pg_catalog.count(*)
        FROM pg_catalog.pg_trigger AS trigger_entry
        JOIN pg_catalog.pg_class AS relation_entry
          ON relation_entry.oid = trigger_entry.tgrelid
        JOIN pg_catalog.pg_namespace AS namespace_entry
          ON namespace_entry.oid = relation_entry.relnamespace
        WHERE namespace_entry.nspname = trusted_schema
          AND trigger_entry.tgname = ANY(required_triggers)
          AND trigger_entry.tgenabled = 'A'
    ) <> pg_catalog.array_length(required_triggers, 1)
    OR NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_proc AS procedure_entry
        JOIN pg_catalog.pg_namespace AS namespace_entry
          ON namespace_entry.oid = procedure_entry.pronamespace
        WHERE namespace_entry.nspname = trusted_schema
          AND procedure_entry.proname = 'guard_governance_evaluation_run_v2'
          AND pg_catalog.strpos(procedure_entry.prosrc, '013o:') > 0
    ) THEN
        RAISE EXCEPTION '013o worker completion binding postcondition failed';
    END IF;
END;
$fairmind_operator_postcondition$ LANGUAGE plpgsql;

INSERT INTO fairmind_operator_migration_ledger(migration_key, migration_checksum)
VALUES (
    '013n-to-013o-worker-completion-binding-v1',
    'f2918c27e6242c3827dc70c0eca49be462f2aafec25d3449c312d88f47996e49'
)
ON CONFLICT (migration_key) DO NOTHING;

COMMIT;
