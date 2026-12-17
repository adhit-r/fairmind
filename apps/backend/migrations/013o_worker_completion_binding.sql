-- FairMind worker completion binding 013o.
-- PostgreSQL 14 is the release authority. This migration is forward-only.
--
-- 1. A worker job that ends failed, timed_out or cancelled carries a
--    server-owned result and no evidence link. The 013b run guard required a
--    link on every suite before a non-pending outcome, so an explicit failure
--    of the last open suite could never terminalize its run. The run guard is
--    replaced with that single exemption; every other rule is unchanged.
-- 2. A succeeded attempt is bound to the exact suite evidence link it
--    produced, and that link and its admission must name the attempt's own
--    worker identity, within the attempt's lease. A worker-attempted suite can
--    only gain evidence or succeed through its latest succeeded attempt.
-- It refuses to run when a succeeded attempt already exists, because such an
-- attempt has no recorded link and terminal attempts are immutable.

DO $fairmind_013o_schema_bootstrap$
DECLARE
    trusted_schema TEXT := NULLIF(
        pg_catalog.current_setting('fairmind.migration_schema', true), ''
    );
BEGIN
    IF trusted_schema IS NULL
       OR trusted_schema IN ('pg_catalog', 'information_schema')
       OR pg_catalog.starts_with(trusted_schema, 'pg_temp_')
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = trusted_schema
       ) THEN
        RAISE EXCEPTION
            'migration 013o requires an explicit trusted fairmind.migration_schema';
    END IF;
    PERFORM pg_catalog.set_config(
        'search_path',
        pg_catalog.quote_ident(trusted_schema) || ', pg_catalog, pg_temp',
        true
    );
END;
$fairmind_013o_schema_bootstrap$ LANGUAGE plpgsql;

LOCK TABLE governance_evaluation_suite_attempts IN ACCESS EXCLUSIVE MODE;

DO $fairmind_013o_require_no_succeeded_attempts$
BEGIN
    IF EXISTS (
        SELECT 1 FROM governance_evaluation_suite_attempts
        WHERE technical_status = 'succeeded'
    ) THEN
        RAISE EXCEPTION
            'migration 013o requires no succeeded governance_evaluation_suite_attempts';
    END IF;
END;
$fairmind_013o_require_no_succeeded_attempts$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION guard_governance_evaluation_run_v2()
RETURNS trigger
LANGUAGE plpgsql
SET search_path FROM CURRENT
AS $function$
DECLARE
    governance_changed BOOLEAN;
    projection_changed BOOLEAN;
    incomplete_count INTEGER;
    expected_evidence_outcome TEXT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.contract_version = '2.0.0' THEN
            IF NEW.envelope_id IS NULL OR NEW.envelope_json IS NULL
               OR NEW.envelope_hash IS NULL OR NEW.envelope_nonce IS NULL
               OR NEW.linked_evidence_run_id IS NOT NULL
               OR NEW.linked_passport_revision_id IS NOT NULL
               OR NEW.linked_by IS NOT NULL OR NEW.linked_at IS NOT NULL THEN
                RAISE EXCEPTION
                    'v2 run-level evidence links must remain null';
            END IF;
            IF fairmind_extract_canonical_envelope_nonce(NEW.envelope_json)
               IS DISTINCT FROM NEW.envelope_nonce THEN
                RAISE EXCEPTION 'v2 run envelope nonce is invalid';
            END IF;
            IF NEW.technical_status <> 'awaiting_evidence'
               OR NEW.overall_verdict <> 'insufficient'
               OR NEW.evidence_outcome <> 'pending'
               OR NEW.verdict_version <> 0
               OR NEW.layer_verdicts_schema_version <> '1.0.0'
               OR NOT fairmind_is_layer_verdicts_v1(
                   NEW.layer_verdicts_json, true
               )
               OR NEW.started_at IS NOT NULL OR NEW.completed_at IS NOT NULL
               OR NEW.failure_code IS NOT NULL OR NEW.failure_message IS NOT NULL THEN
                RAISE EXCEPTION 'v2 run initial projections are invalid';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM governance_evaluation_plans AS plan
                WHERE plan.id = NEW.plan_id AND plan.org_id = NEW.org_id
                  AND plan.workspace_id = NEW.workspace_id
                  AND plan.system_id = NEW.system_id
                  AND plan.contract_version = '2.0.0'
                  AND plan.status = 'active'
            ) THEN
                RAISE EXCEPTION 'v2 runs require an exact active v2 plan';
            END IF;
        ELSIF NEW.layer_verdicts_schema_version IS NOT NULL THEN
            RAISE EXCEPTION 'legacy run layer schema version must remain null';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.contract_version = '2.0.0' THEN
            RAISE EXCEPTION 'v2 evaluation runs cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.contract_version <> '2.0.0' AND NEW.contract_version <> '2.0.0' THEN
        IF NEW.layer_verdicts_schema_version IS NOT NULL THEN
            RAISE EXCEPTION 'legacy run layer schema version must remain null';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.contract_version <> NEW.contract_version THEN
        RAISE EXCEPTION 'legacy runs must be cloned into contract v2';
    END IF;
    IF ROW(NEW.id, NEW.org_id, NEW.workspace_id, NEW.system_id, NEW.plan_id,
           NEW.contract_version, NEW.trigger, NEW.requested_by, NEW.created_at,
           NEW.lifecycle_phase, NEW.envelope_id, NEW.envelope_json,
           NEW.envelope_hash, NEW.envelope_nonce)
       IS DISTINCT FROM
       ROW(OLD.id, OLD.org_id, OLD.workspace_id, OLD.system_id, OLD.plan_id,
           OLD.contract_version, OLD.trigger, OLD.requested_by, OLD.created_at,
           OLD.lifecycle_phase, OLD.envelope_id, OLD.envelope_json,
           OLD.envelope_hash, OLD.envelope_nonce) THEN
        RAISE EXCEPTION 'v2 evaluation run bindings are immutable';
    END IF;
    IF NEW.linked_evidence_run_id IS NOT NULL
       OR NEW.linked_passport_revision_id IS NOT NULL
       OR NEW.linked_by IS NOT NULL OR NEW.linked_at IS NOT NULL THEN
        RAISE EXCEPTION 'v2 run-level evidence links must remain null';
    END IF;
    IF fairmind_extract_canonical_envelope_nonce(NEW.envelope_json)
       IS DISTINCT FROM NEW.envelope_nonce THEN
        RAISE EXCEPTION 'v2 run envelope nonce is invalid';
    END IF;

    -- The only NULL -> 1.0.0 schema transition is the factual 013b rewrite of
    -- an untouched Task 7 verdict-zero suite graph.
    IF OLD.layer_verdicts_schema_version IS NULL THEN
        IF OLD.verdict_version <> 0 OR NEW.verdict_version <> 0
           OR NOT fairmind_is_initial_layer_verdicts(OLD.layer_verdicts_json)
           OR NEW.layer_verdicts_schema_version <> '1.0.0'
           OR NEW.layer_verdicts_json IS DISTINCT FROM
              fairmind_initial_layer_verdicts_v1_for_run(NEW.id)
           OR ROW(NEW.overall_verdict, NEW.evidence_outcome,
                  NEW.technical_status, NEW.started_at, NEW.completed_at,
                  NEW.failure_code, NEW.failure_message, NEW.updated_at)
              IS DISTINCT FROM
              ROW(OLD.overall_verdict, OLD.evidence_outcome,
                  OLD.technical_status, OLD.started_at, OLD.completed_at,
                  OLD.failure_code, OLD.failure_message, OLD.updated_at) THEN
            RAISE EXCEPTION 'invalid migration of v2 layered verdict projection';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.layer_verdicts_schema_version <> '1.0.0'
       OR OLD.layer_verdicts_schema_version <> NEW.layer_verdicts_schema_version THEN
        RAISE EXCEPTION 'v2 layered verdict schema version is immutable';
    END IF;

    governance_changed := ROW(
        NEW.overall_verdict, NEW.layer_verdicts_json, NEW.verdict_version
    ) IS DISTINCT FROM ROW(
        OLD.overall_verdict, OLD.layer_verdicts_json, OLD.verdict_version
    );
    projection_changed := governance_changed
        OR NEW.evidence_outcome IS DISTINCT FROM OLD.evidence_outcome;

    IF governance_changed THEN
        IF NEW.verdict_version = 0 THEN
            IF OLD.verdict_version <> 0
               OR OLD.overall_verdict NOT IN ('insufficient', 'review')
               OR NEW.overall_verdict <> 'review'
               OR NEW.layer_verdicts_json IS DISTINCT FROM OLD.layer_verdicts_json THEN
                RAISE EXCEPTION
                    'linking may produce only review at verdict version zero';
            END IF;
        ELSIF NEW.verdict_version <> OLD.verdict_version + 1
           OR NOT EXISTS (
               SELECT 1 FROM governance_evaluation_decisions AS decision
               WHERE decision.run_id = NEW.id
                 AND decision.run_contract_version = NEW.contract_version
                 AND decision.envelope_id = NEW.envelope_id
                 AND decision.envelope_hash = NEW.envelope_hash
                 AND decision.workspace_id = NEW.workspace_id
                 AND decision.system_id = NEW.system_id
                 AND decision.org_id = NEW.org_id
                 AND decision.verdict_version = NEW.verdict_version
                 AND decision.overall_verdict = NEW.overall_verdict
                 AND decision.layer_verdicts_schema_version =
                     NEW.layer_verdicts_schema_version
                 AND decision.layer_verdicts_json = NEW.layer_verdicts_json
           ) THEN
            RAISE EXCEPTION
                'decision history must authorize governance projection';
        END IF;
    END IF;

    SELECT CASE
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'pending'
        ) > 0 THEN 'pending'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'failed'
        ) > 0 THEN 'failed'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'error'
        ) > 0 THEN 'error'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'unavailable'
        ) > 0 THEN 'unavailable'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'insufficient_data'
        ) > 0 THEN 'insufficient_data'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'unknown'
        ) > 0 THEN 'unknown'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'passed_with_limitations'
        ) > 0 THEN 'passed_with_limitations'
        WHEN pg_catalog.count(*) FILTER (
            WHERE execution.evidence_result_status = 'informational'
        ) > 0 THEN 'informational'
        ELSE 'passed'
    END INTO expected_evidence_outcome
    FROM governance_evaluation_run_suite_executions AS execution
    WHERE execution.run_id = NEW.id
      AND execution.workspace_id = NEW.workspace_id
      AND execution.system_id = NEW.system_id
      AND execution.org_id = NEW.org_id;
    IF NEW.evidence_outcome <> expected_evidence_outcome THEN
        RAISE EXCEPTION
            'evidence outcome must exactly aggregate suite results';
    END IF;

    IF NEW.evidence_outcome <> 'pending' THEN
        SELECT pg_catalog.count(*) INTO incomplete_count
        FROM governance_evaluation_run_suite_executions AS execution
        LEFT JOIN governance_evaluation_suite_evidence_links AS link
          ON link.suite_execution_id = execution.id
         AND link.run_id = execution.run_id
         AND link.workspace_id = execution.workspace_id
         AND link.system_id = execution.system_id
         AND link.org_id = execution.org_id
        WHERE execution.run_id = NEW.id
          AND execution.workspace_id = NEW.workspace_id
          AND execution.system_id = NEW.system_id
          AND execution.org_id = NEW.org_id
          AND (
              link.id IS NULL
              OR execution.admission_status IN (
                  'pending', 'rejected', 'trust_error'
              )
          )
          -- 013o: a worker job that failed, timed out or was cancelled
          -- carries a server-owned result and never receives a link.
          AND NOT (
              execution.attempt_count > 0
              AND execution.technical_status IN ('failed', 'timed_out', 'cancelled')
              AND link.id IS NULL
          );
        IF incomplete_count <> 0 THEN
            RAISE EXCEPTION
                'non-pending evidence outcome requires every suite link';
        END IF;
    END IF;

    IF OLD.technical_status IN ('succeeded', 'failed', 'timed_out', 'cancelled')
       AND ROW(NEW.technical_status, NEW.started_at, NEW.completed_at,
               NEW.failure_code, NEW.failure_message)
           IS DISTINCT FROM
           ROW(OLD.technical_status, OLD.started_at, OLD.completed_at,
               OLD.failure_code, OLD.failure_message) THEN
        RAISE EXCEPTION 'terminal evaluation run evaluator state is immutable';
    END IF;
    IF NOT fairmind_run_state_transition_allowed(
        OLD.technical_status, NEW.technical_status
    ) THEN
        RAISE EXCEPTION 'illegal evaluation run state transition';
    END IF;
    IF NEW.technical_status <> OLD.technical_status OR projection_changed THEN
        IF NEW.updated_at <= OLD.updated_at THEN
            RAISE EXCEPTION 'evaluation run update timestamp order is invalid';
        END IF;
    ELSIF NEW.updated_at IS DISTINCT FROM OLD.updated_at THEN
        RAISE EXCEPTION 'evaluation run timestamp cannot change without state';
    END IF;
    IF NEW.technical_status NOT IN ('failed', 'timed_out', 'cancelled')
       AND (NEW.failure_code IS NOT NULL OR NEW.failure_message IS NOT NULL) THEN
        RAISE EXCEPTION 'non-failure evaluation run cannot carry failure projections';
    END IF;
    RETURN NEW;
END;
$function$;

ALTER TABLE governance_evaluation_suite_evidence_links
    ADD CONSTRAINT uq_governance_evaluation_suite_evidence_link_attempt_013o
    UNIQUE (
        id, run_id, suite_execution_id, evidence_run_id, passport_revision_id,
        workspace_id, system_id, org_id
    );
ALTER TABLE governance_evaluation_suite_attempts
    ADD COLUMN suite_evidence_link_id TEXT;
ALTER TABLE governance_evaluation_suite_attempts
    ADD CONSTRAINT fk_governance_evaluation_suite_attempt_link_013o FOREIGN KEY (
        suite_evidence_link_id, run_id, suite_execution_id, evidence_run_id,
        passport_revision_id, workspace_id, system_id, org_id
    ) REFERENCES governance_evaluation_suite_evidence_links (
        id, run_id, suite_execution_id, evidence_run_id, passport_revision_id,
        workspace_id, system_id, org_id
    );
ALTER TABLE governance_evaluation_suite_attempts
    ADD CONSTRAINT ck_governance_evaluation_suite_attempt_link_013o
    CHECK ((technical_status = 'succeeded') = (suite_evidence_link_id IS NOT NULL));

CREATE FUNCTION guard_governance_evaluation_suite_attempt_completion_013o()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path FROM CURRENT
AS $function$
BEGIN
    IF NEW.technical_status = 'succeeded'
       AND OLD.technical_status IS DISTINCT FROM 'succeeded'
       AND NOT EXISTS (
           SELECT 1
           FROM governance_evaluation_suite_evidence_links AS link
           JOIN governance_evidence_admissions AS admission
             ON admission.id = link.admission_id
            AND admission.org_id = link.org_id
           JOIN governance_evaluation_worker_identities AS worker
             ON worker.id = NEW.worker_identity_id
            AND worker.org_id = NEW.org_id
           WHERE link.id = NEW.suite_evidence_link_id
             AND link.org_id = NEW.org_id
             AND worker.status = 'active'
             AND link.linked_by = worker.principal_subject
             AND admission.submitted_by = worker.principal_subject
             AND admission.captured_at::TIMESTAMPTZ >= NEW.started_at::TIMESTAMPTZ
             AND NEW.completed_at::TIMESTAMPTZ < NEW.lease_expires_at::TIMESTAMPTZ
       ) THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = 'worker completion must bind its attempt, worker and evidence link';
    END IF;
    RETURN NEW;
END;
$function$;

CREATE TRIGGER governance_evaluation_suite_attempts_guard_completion_013o
    BEFORE UPDATE ON governance_evaluation_suite_attempts
    FOR EACH ROW EXECUTE FUNCTION
        guard_governance_evaluation_suite_attempt_completion_013o();
ALTER TABLE governance_evaluation_suite_attempts
    ENABLE ALWAYS TRIGGER governance_evaluation_suite_attempts_guard_completion_013o;

CREATE FUNCTION guard_governance_evaluation_worker_suite_evidence_013o()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path FROM CURRENT
AS $function$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM governance_evaluation_run_suite_executions AS execution
        JOIN governance_evaluation_suite_attempts AS attempt
          ON attempt.suite_execution_id = execution.id
         AND attempt.org_id = execution.org_id
         AND attempt.attempt_number = execution.attempt_count
        JOIN governance_evaluation_suite_evidence_links AS link
          ON link.id = attempt.suite_evidence_link_id
         AND link.suite_execution_id = execution.id
        WHERE execution.id = NEW.id
          AND execution.org_id = NEW.org_id
          AND execution.technical_status = 'succeeded'
          AND attempt.technical_status = 'succeeded'
          AND attempt.evidence_run_id = execution.evidence_run_id
          AND attempt.passport_revision_id = execution.passport_revision_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = 'worker-attempted suite evidence requires its succeeded attempt';
    END IF;
    RETURN NULL;
END;
$function$;

CREATE CONSTRAINT TRIGGER governance_evaluation_suite_executions_worker_evidence_013o
    AFTER UPDATE ON governance_evaluation_run_suite_executions
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW
    WHEN (
        NEW.attempt_count > 0
        AND (
            (OLD.evidence_run_id IS NULL AND NEW.evidence_run_id IS NOT NULL)
            OR (NEW.technical_status = 'succeeded'
                AND OLD.technical_status IS DISTINCT FROM 'succeeded')
        )
    )
    EXECUTE FUNCTION guard_governance_evaluation_worker_suite_evidence_013o();
ALTER TABLE governance_evaluation_run_suite_executions
    ENABLE ALWAYS TRIGGER governance_evaluation_suite_executions_worker_evidence_013o;

DO $fairmind_013o_harden_function_search_paths$
DECLARE
    trusted_schema TEXT := pg_catalog.current_setting('fairmind.migration_schema');
    routine_signature TEXT;
BEGIN
    EXECUTE pg_catalog.format(
        'ALTER FUNCTION %I.%s SET search_path TO pg_catalog, %I, pg_temp',
        trusted_schema,
        'guard_governance_evaluation_run_v2()',
        trusted_schema
    );
    FOREACH routine_signature IN ARRAY ARRAY[
        'guard_governance_evaluation_suite_attempt_completion_013o()',
        'guard_governance_evaluation_worker_suite_evidence_013o()'
    ] LOOP
        EXECUTE pg_catalog.format(
            'ALTER FUNCTION %I.%s SET search_path TO pg_catalog, %I, pg_temp',
            trusted_schema,
            routine_signature,
            trusted_schema
        );
        EXECUTE pg_catalog.format(
            'REVOKE ALL ON FUNCTION %I.%s FROM PUBLIC',
            trusted_schema,
            routine_signature
        );
    END LOOP;
END;
$fairmind_013o_harden_function_search_paths$ LANGUAGE plpgsql;
