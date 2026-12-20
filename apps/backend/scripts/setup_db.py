#!/usr/bin/env python3
"""Create, upgrade and verify the FairMind PostgreSQL database.

    uv run python scripts/setup_db.py            # create schema + load reference data
    uv run python scripts/setup_db.py verify     # check schema + reference data only

Reads DATABASE_URL (apps/backend/.env). Safe to re-run. Loads reference data
only (AIUC-1, OECD AI Principles and ISO 42001). User and organization provisioning is separate. Packs and workflows are code (src/api/routers/pack_catalogue.py)
and need no rows.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "src" / "infrastructure" / "db")]

import psycopg2  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from config import migration_integrity  # noqa: E402
from config.migration_integrity import (  # noqa: E402
    FROZEN_EVALUATION_REVIEW_MIGRATION,
    FROZEN_POSTGRESQL_ASSURANCE_CATALOGS,
    FROZEN_POSTGRESQL_EVALUATION_REVIEW_CATALOGS,
    MigrationIntegrityError,
    postgresql_runtime_search_path,
    select_frozen_postgresql_catalog,
    verify_bundled_migration_checksums,
    verify_postgresql_assurance_catalog,
    verify_postgresql_migration_ledger,
)

MIGRATIONS = BACKEND / "migrations"
AIUC_WORKBOOK = BACKEND / "reference_data" / "frameworks" / "aiuc-1-april-2026.xlsx"
OECD_PRINCIPLES = BACKEND / "reference_data" / "frameworks" / "oecd-ai-principles-may-2024.json"

# Clean-install order for PostgreSQL. Superseded files (007_org_rbac_schema.sql,
# 003_*.py) are deliberately absent.
CHAIN = (
    "001_initial_schema.sql",
    "002_india_compliance_schema.sql",
    "005_india_compliance_metrics.sql",
    "006_india_compliance_alerts.sql",
    "007_org_rbac_schema_CORRECTED.sql",
    "008_governance_canonical.sql",
    "009_policy_versions.sql",
    "010_environmental_governance.sql",
    "011_governance_assurance.sql",
    "012_agentic_packs.sql",
    "012_evaluation_runs.sql",
)
# 013 onwards go through the operator wrappers, which apply the same direct
# payloads and record them in fairmind_operator_migration_ledger; Assurance V2
# refuses to start without those ledger rows. They use psql meta-commands
# (\ir, \if), so they run through psql.
OPERATORS = (
    "012_to_013_evaluation_v2.sql",
    "013_to_013a_evaluation_binding_integrity.sql",
    "013a_to_013b_evaluation_assurance_trust_integrity_v2.sql",
    "013b_to_013c_evidence_verification_receipt.sql",
    "013c_to_013d_evaluator_catalog.sql",
    "013d_to_013e_environmental_tenant_scope.sql",
    "013e_to_013f_trust_authority_integrity.sql",
    "013f_to_013g_operational_evidence_freshness.sql",
    "013g_to_013h_idempotency_retention_integrity.sql",
    "013h_to_013i_imported_evidence_delivery_integrity.sql",
    "013i_to_013j_owner_decision_override_integrity.sql",
    "013j_to_013k_verified_evidence_link_integrity.sql",
    "013k_to_013l_delegated_separation_override_grant_integrity.sql",
    "013l_to_013m_worker_execution_foundation.sql",
    "013m_to_013n_evaluation_artifact_input_store.sql",
    "013n_to_013o_worker_completion_binding.sql",
)
# PostgreSQL 18's frozen assurance catalog is measured with this between 010 and 011.
PG18_RECONCILIATION = "upgrade_paths/010_to_011_drift_reconciliation.sql"
# Idempotent, run on every setup after the ORM tables exist (015 alters runtime tables).
# 014_neon_cleanup.sql drops tables and 025_catalogue_run_backfill.sql writes data; both are operator steps, so they are not here.
ALWAYS = (
    "014_workflow_versions.sql",
    "015_org_scope_legacy_tables.sql",
    "016_registration_requests.sql",
    "017_org_ai_providers.sql",
    "028_framework_scope.sql",
    "029_internal_audits.sql",
    "033_saved_boards.sql",
    "036_shared_views.sql",
    "037_ledger.sql",
    "038_system_assurance_report_definitions.sql",
    "039_system_assurance_schedules.sql",
    "040_system_assurance_review_assignments.sql",
    "041_report_deliveries.sql",
    "042_governance_org_scope.sql",
    "043_integration_discovery.sql",
    "044_compliance_automation.sql",
    "045_compliance_report_system.sql",
    "046_shadow_ai_timestamps.sql",
)


def database_url() -> str:
    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgresql://", "postgres://")):
        sys.exit("DATABASE_URL must be a PostgreSQL URL (set it in apps/backend/.env)")
    # Neon's pooler shares server sessions between clients, so session settings the
    # running backend made (search_path=pg_catalog first) leak into this script and
    # unqualified DDL lands in pg_catalog. Migrations take the direct endpoint.
    return re.sub(r"(@[^/:?]+)-pooler\.", r"\1.", url, count=1)


def orm_tables() -> dict:
    import database.governance_models as governance_models
    import database.models as user_models
    import database.risk_taxonomy_models  # noqa: F401  (registers the taxonomy tables on Base)
    from database.connection import Base

    tables = {}
    for metadata in (Base.metadata, user_models.Base.metadata, governance_models.Base.metadata):
        tables.update(metadata.tables)
    return tables


def apply_chain(url: str, schema: str) -> None:
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('governance_workspaces')")
            if cur.fetchone()[0] is not None:
                pending = pending_operators(cur)
                print("migrations: existing database, skipping clean-install chain; "
                      f"{len(pending)} operator upgrade(s) pending")
                conn.close()
                apply_operators(url, schema, pending)
                return
            cur.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')
            # 013-series guards require the schema owner to own its tables; on
            # PostgreSQL 15+ a new database's public schema is pg_database_owner's.
            cur.execute(f'ALTER SCHEMA "{schema}" OWNER TO CURRENT_USER')
            # The frozen assurance catalog allows the owner only (013j rejects
            # PUBLIC CREATE, which PostgreSQL 14 grants on public). The app
            # connects as the owner, so it loses nothing.
            cur.execute(f'REVOKE ALL ON SCHEMA "{schema}" FROM PUBLIC')
            cur.execute("SELECT current_setting('server_version_num')::int >= 180000")
            chain = list(CHAIN)
            if cur.fetchone()[0]:
                chain.insert(chain.index("011_governance_assurance.sql"), PG18_RECONCILIATION)
            for name in chain:
                cur.execute("SELECT pg_catalog.set_config('fairmind.migration_schema', %s, false)", (schema,))
                cur.execute((MIGRATIONS / name).read_text(encoding="utf-8"))
                conn.commit()
                print(f"migrations: applied {name}")
    finally:
        conn.close()
    apply_operators(url, schema)


def _ledger_prefix(name: str) -> str:
    """013n_to_013o_worker_completion_binding.sql -> 013n-to-013o- (its ledger key's prefix)."""
    source, _, rest = name.partition("_to_")
    return f"{source}-to-{rest.split('_', 1)[0]}-"


def pending_operators(cur) -> list[str]:
    """Operator wrappers an existing database lacks; only a missing tail is applied.

    A database without the ledger predates the operator chain and is upgraded by
    hand (migrations/upgrade_paths/README.md), as is one with a gap in the chain.
    """
    cur.execute("SELECT to_regclass('fairmind_operator_migration_ledger')")
    if cur.fetchone()[0] is None:
        return []
    cur.execute("SELECT migration_key FROM fairmind_operator_migration_ledger")
    keys = [str(row[0]) for row in cur.fetchall()]
    missing = [name for name in OPERATORS
               if not any(key.startswith(_ledger_prefix(name)) for key in keys)]
    if missing and (len(missing) == len(OPERATORS) or missing != list(OPERATORS[-len(missing):])):
        sys.exit("migrations: the operator ledger has a gap before "
                 f"{missing[0]}; upgrade by hand (migrations/upgrade_paths/README.md)")
    return missing


def apply_operators(url: str, schema: str, names=None) -> None:
    names = OPERATORS if names is None else names  # tests narrow the module's OPERATORS
    if not names:
        return
    psql = shutil.which("psql")
    if not psql:
        sys.exit("psql is required to apply operator migrations (install the PostgreSQL client)")
    env = {**os.environ, "PGOPTIONS": f"-c search_path={schema},pg_catalog,pg_temp "
                                      f"-c fairmind.migration_schema={schema}"}
    for name in names:
        result = subprocess.run(
            [psql, "-X", "-w", "-q", url, "-v", "ON_ERROR_STOP=1", "-f", str(MIGRATIONS / "upgrade_paths" / name)],
            env=env, text=True, capture_output=True,
        )
        if result.returncode:
            sys.exit(f"migrations: {name} failed\n{result.stderr}")
        print(f"migrations: applied upgrade_paths/{name}")


def apply_always(url: str) -> None:
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            for name in ALWAYS:
                cur.execute((MIGRATIONS / name).read_text(encoding="utf-8"))
                conn.commit()
                print(f"migrations: applied {name}")
    finally:
        conn.close()
    engine = create_engine(url)
    try:
        apply_evaluation_review_migration(engine)
    finally:
        engine.dispose()


def _verify_evaluation_review_catalog(connection, schema: str) -> None:
    connection.execute(
        text("SELECT pg_catalog.set_config('search_path', :path, true)"),
        {"path": postgresql_runtime_search_path(schema)},
    )
    verify_postgresql_assurance_catalog(
        connection, trusted_schema=schema, frozen_by_major=FROZEN_POSTGRESQL_EVALUATION_REVIEW_CATALOGS,
    )


def apply_evaluation_review_migration(engine) -> None:
    migration = FROZEN_EVALUATION_REVIEW_MIGRATION
    verify_bundled_migration_checksums(expected=(migration,))
    with engine.begin() as connection:
        schema = connection.execute(text("SELECT pg_catalog.current_schema()")).scalar_one()
        ledger = f"{connection.dialect.identifier_preparer.quote_schema(schema)}.fairmind_operator_migration_ledger"
        connection.exec_driver_sql(f"LOCK TABLE {ledger} IN SHARE ROW EXCLUSIVE MODE")
        existing = connection.execute(
            text(f"SELECT migration_checksum FROM {ledger} WHERE migration_key = :key"),
            {"key": migration.ledger_key},
        ).scalar_one_or_none()
        if existing is not None and existing != migration.checksum:
            raise MigrationIntegrityError(f"{migration.ledger_key} checksum drift")
        if existing is None:
            with connection.connection.cursor() as cursor:
                cursor.execute(migration.source_path.read_text(encoding="utf-8"))
        _verify_evaluation_review_catalog(connection, schema)
        if existing is None:
            connection.execute(
                text(f"INSERT INTO {ledger} (migration_key, migration_checksum) VALUES (:key, :checksum)"),
                {"key": migration.ledger_key, "checksum": migration.checksum},
            )
    print(f"migrations: verified {migration.source_path.name}")


def add_orm_tables_and_columns(engine) -> None:
    """Create ORM-only tables and add ORM columns an older database lacks."""
    sys.path.insert(0, str(BACKEND / "scripts"))
    from migrate_neon_runtime_tables import SQL_STATEMENTS

    tables = orm_tables()
    with engine.begin() as conn:
        for stmt in SQL_STATEMENTS:
            conn.execute(text(stmt))
    for table in tables.values():
        table.create(bind=engine, checkfirst=True)
    insp = inspect(engine)
    with engine.begin() as conn:
        for name, table in tables.items():
            have = {c["name"] for c in insp.get_columns(name)}
            for column in table.columns:
                if column.name not in have:
                    # Nullable on purpose: existing rows have no value to backfill.
                    ddl = column.type.compile(dialect=engine.dialect)
                    conn.execute(text(f'ALTER TABLE "{name}" ADD COLUMN IF NOT EXISTS "{column.name}" {ddl}'))
                    print(f"schema: added {name}.{column.name}")


def load_reference_data(engine) -> None:
    from src.application.services.framework_catalog_service import FrameworkCatalogService

    with Session(engine) as db:
        service = FrameworkCatalogService(db)
        results = (
            service.import_workbook_bytes(
                AIUC_WORKBOOK.read_bytes(), source_filename=AIUC_WORKBOOK.name, actor_id="setup_db"
            ),
            service.import_principles_json(OECD_PRINCIPLES, actor_id="setup_db"),
            service.import_catalogue_framework("iso-42001", actor_id="setup_db"),
        )
    for result in results:
        print(f"reference: {result.framework_key} {'imported' if result.created else 'already present'} "
              f"({result.control_count} controls)")
    from src.application.services.plan_assignment_service import backfill_all

    with Session(engine) as db:
        print(f"reference: {backfill_all(db)} plan framework assignments added")


def preflight(conn, schema: str) -> None:
    """Check the target and packaged SQL before any migration commits."""
    from config.settings import settings

    major = migration_integrity.postgresql_server_major(conn)
    select_frozen_postgresql_catalog(major, FROZEN_POSTGRESQL_EVALUATION_REVIEW_CATALOGS)
    postgresql_runtime_search_path(schema)  # validate the schema identifier
    verify_bundled_migration_checksums(expected=(FROZEN_EVALUATION_REVIEW_MIGRATION,))
    verify_bundled_migration_checksums()
    if settings.assurance_v2_enabled:
        select_frozen_postgresql_catalog(major, FROZEN_POSTGRESQL_ASSURANCE_CATALOGS)
        if settings.assurance_migration_schema != schema:
            raise MigrationIntegrityError("ASSURANCE_MIGRATION_SCHEMA must match current_schema()")


def verify(engine) -> int:
    from config.settings import settings

    problems = []
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    for name, table in sorted(orm_tables().items()):
        if name not in existing:
            problems.append(f"missing table {name}")
            continue
        have = {c["name"] for c in insp.get_columns(name)}
        problems += [f"missing column {name}.{c}" for c in table.columns.keys() if c not in have]
    counts = {}
    with engine.connect() as conn:
        for key in ("aiuc-1", "oecd-ai", "iso-42001"):
            counts[key] = conn.execute(text(
                "SELECT count(*) FROM governance_control_definitions d "
                "JOIN governance_framework_versions v ON v.id = d.framework_version_id "
                "WHERE v.framework_key = :key AND v.status = 'active'"
            ), {"key": key}).scalar() if "governance_control_definitions" in existing else 0
    problems += [f"{key} controls not loaded" for key, n in counts.items() if not n]
    with engine.connect() as conn:
        try:
            schema = conn.execute(text("SELECT current_schema()")).scalar_one()
            verify_postgresql_migration_ledger(conn, trusted_schema=schema)
            review_migration = (FROZEN_EVALUATION_REVIEW_MIGRATION,)
            verify_bundled_migration_checksums(expected=review_migration)
            verify_postgresql_migration_ledger(conn, trusted_schema=schema, expected=review_migration)
            _verify_evaluation_review_catalog(conn, schema)
            if settings.assurance_v2_enabled:
                verify_postgresql_assurance_catalog(
                    conn, trusted_schema=schema, frozen_by_major=FROZEN_POSTGRESQL_ASSURANCE_CATALOGS,
                )
        except MigrationIntegrityError as error:
            problems.append(f"migration ledger: {error}")
    for p in problems:
        print(f"FAIL {p}")
    print(f"verify: {len(existing)} tables, controls={counts}, problems={len(problems)}")
    return 1 if problems else 0


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv(BACKEND / ".env")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="setup", choices=("setup", "verify"))
    args = parser.parse_args()
    url = database_url()
    engine = create_engine(url)
    with engine.connect() as conn:
        schema = conn.execute(text("SELECT current_schema()")).scalar()
        if schema in (None, "pg_catalog", "pg_temp"):
            sys.exit(f"setup_db: current schema is {schema!r}, check search_path for this role")
        try:
            preflight(conn, schema)
        except MigrationIntegrityError as error:
            sys.exit(f"setup_db: {error}")
    if args.command == "setup":
        apply_chain(url, schema)
        add_orm_tables_and_columns(engine)
        apply_always(url)
        load_reference_data(engine)
    sys.exit(verify(engine))


if __name__ == "__main__":
    main()
