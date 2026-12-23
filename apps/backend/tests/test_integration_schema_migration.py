"""Integration and record-store tables must be ready before the first request."""

from sqlalchemy import inspect

from database.connection import db_manager
from scripts import setup_db

MIGRATION = "043_integration_discovery.sql"
COLUMNS = {
    "governance_integration_runs": ("steps_json",),
    "governance_approved_ai_tools": ("tenant_ids_json",),
    "governance_agent_nodes": ("models_json", "accounts_json"),
    "governance_agent_events": ("delivered_at",),
    "governance_owner_checks": ("anchor_asset_id", "subject_type", "subject_id", "questions_json"),
}


def test_setup_registers_integration_and_record_tables():
    assert MIGRATION in setup_db.ALWAYS
    tables = setup_db.orm_tables()
    assert {"service_records", "governance_integrations", *COLUMNS} <= tables.keys()


def _assert_nullable_columns(inspector, schema=None):
    for table, columns in COLUMNS.items():
        actual = {c["name"]: c for c in inspector.get_columns(table, schema=schema)}
        for column in columns:
            assert actual[column]["nullable"], f"{table}.{column}"


def test_setup_provisions_integration_and_record_tables():
    # conftest builds the app database through setup_db before importing the app.
    inspector = inspect(db_manager.engine)
    assert {"service_records", "governance_integrations"} <= set(inspector.get_table_names())
    _assert_nullable_columns(inspector)


def test_integration_upgrade_preserves_existing_data_and_is_replayable():
    migration = (setup_db.MIGRATIONS / MIGRATION).read_text(encoding="utf-8")
    # Roll back the legacy schema, including both migration runs, on exit.
    with db_manager.engine.connect() as conn:
        conn.exec_driver_sql("CREATE SCHEMA legacy_integrations")
        conn.exec_driver_sql("SET LOCAL search_path = legacy_integrations")
        for table in COLUMNS:
            conn.exec_driver_sql(f"CREATE TABLE {table} (id TEXT PRIMARY KEY)")
        conn.exec_driver_sql("ALTER TABLE governance_owner_checks ADD COLUMN anchor_asset_id TEXT NOT NULL")
        conn.exec_driver_sql("INSERT INTO governance_owner_checks VALUES ('legacy', 'asset')")
        conn.exec_driver_sql(migration)
        _assert_nullable_columns(inspect(conn), schema="legacy_integrations")

        # Simulate a partially upgraded schema with a locally chosen column type.
        conn.exec_driver_sql("ALTER TABLE governance_agent_nodes ALTER COLUMN models_json TYPE VARCHAR(64)")
        conn.exec_driver_sql("ALTER TABLE governance_agent_nodes DROP COLUMN accounts_json")
        conn.exec_driver_sql("INSERT INTO governance_agent_nodes (id, models_json) VALUES ('node', '[]')")
        conn.exec_driver_sql("INSERT INTO governance_owner_checks (id, subject_type) VALUES ('new', 'system')")
        conn.exec_driver_sql(migration)

        inspector = inspect(conn)
        _assert_nullable_columns(inspector, schema="legacy_integrations")
        nodes = inspector.get_columns("governance_agent_nodes", schema="legacy_integrations")
        assert next(c for c in nodes if c["name"] == "models_json")["type"].length == 64
        assert conn.exec_driver_sql(
            "SELECT models_json, accounts_json FROM governance_agent_nodes"
        ).one() == ("[]", None)
        assert conn.exec_driver_sql(
            "SELECT anchor_asset_id, subject_type FROM governance_owner_checks ORDER BY id"
        ).all() == [("asset", None), (None, "system")]


def test_shadow_timestamps_preserve_verified_reads_and_exclude_review_edits():
    name = "046_shadow_ai_timestamps.sql"
    assert name in setup_db.ALWAYS
    migration = (setup_db.MIGRATIONS / name).read_text(encoding="utf-8")
    with db_manager.engine.connect() as conn:
        conn.exec_driver_sql("CREATE SCHEMA legacy_shadow")
        conn.exec_driver_sql("SET LOCAL search_path = legacy_shadow")
        conn.exec_driver_sql("CREATE TABLE governance_shadow_states (id text, updated_at text)")
        conn.exec_driver_sql("INSERT INTO governance_shadow_states VALUES ('review', 'T3')")
        conn.exec_driver_sql("""
            CREATE TABLE governance_discovered_assets
                (org_id text, integration_id text, status text, discovered_at text, updated_at text);
            CREATE TABLE governance_integration_runs
                (org_id text, integration_id text, status text, finished_at text);
            INSERT INTO governance_discovered_assets VALUES
                ('a', 'one', 'ignored', 'T1', 'T2'),
                ('a', 'two', 'promoted', 'T1', 'T2'),
                ('a', 'three', 'new', 'T1', 'T3');
            INSERT INTO governance_integration_runs VALUES
                ('a', 'one', 'ok', 'T2'), ('a', 'two', 'failed', 'T2'), ('b', 'two', 'ok', 'T2');
        """)
        conn.exec_driver_sql(migration)
        assert conn.exec_driver_sql("SELECT reviewed_at FROM governance_shadow_states").scalar_one() is None
        conn.exec_driver_sql("UPDATE governance_shadow_states SET reviewed_at = 'T4'")
        conn.exec_driver_sql("UPDATE governance_discovered_assets SET updated_at = 'T4'")
        conn.exec_driver_sql(migration)
        assert conn.exec_driver_sql("SELECT reviewed_at FROM governance_shadow_states").scalar_one() == "T4"
        assert dict(conn.exec_driver_sql("SELECT integration_id, observed_at FROM governance_discovered_assets").all()) == {
            "one": "T2", "two": "T1", "three": "T3",
        }
