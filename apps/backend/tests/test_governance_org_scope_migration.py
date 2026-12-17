"""Governance schema changes belong to setup_db, before the first request."""

from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy import event, inspect

from api.main import app
from database.connection import Base, db_manager
from database.record_store import RecordStore
from scripts import setup_db
from tests.auth_helpers import auth_headers

TABLES = ("governance_workspaces", "governance_ai_systems", "governance_policies")
MIGRATION = "042_governance_org_scope.sql"


def test_setup_provisions_governance_indexes_and_taxonomy_tables():
    schema = inspect(db_manager.engine)
    assert {"risk_taxonomies", "risk_categories", "risk_factors", "risk_assessment_templates"} <= set(
        schema.get_table_names()
    )
    for table in TABLES:
        indexes = {i["name"]: i["column_names"] for i in schema.get_indexes(table)}
        assert indexes[f"idx_{table}_org_id"] == ["org_id"]


def test_org_scope_upgrade_is_additive_and_replayable():
    assert MIGRATION in setup_db.ALWAYS
    migration = (setup_db.MIGRATIONS / MIGRATION).read_text(encoding="utf-8")
    # Isolate the pre-011 tables and roll back the entire schema on exit.
    with db_manager.engine.connect() as conn:
        conn.exec_driver_sql("CREATE SCHEMA legacy_governance")
        conn.exec_driver_sql("SET LOCAL search_path = legacy_governance")
        for table in TABLES:
            conn.exec_driver_sql(f"CREATE TABLE {table} (id TEXT PRIMARY KEY)")
            conn.exec_driver_sql(f"INSERT INTO {table} VALUES ('legacy')")

        conn.exec_driver_sql(migration)
        for table in TABLES:
            assert conn.exec_driver_sql(f"SELECT org_id FROM {table}").scalar_one() is None
            conn.exec_driver_sql(f"UPDATE {table} SET org_id = 'existing-org'")

        # Replay with both complete and partially upgraded tables.
        conn.exec_driver_sql("DROP INDEX idx_governance_workspaces_org_id")
        conn.exec_driver_sql(migration)
        for table in TABLES:
            assert conn.exec_driver_sql(f"SELECT org_id FROM {table}").scalar_one() == "existing-org"
            indexes = inspect(conn).get_indexes(table, schema="legacy_governance")
            assert [(i["name"], i["column_names"]) for i in indexes] == [
                (f"idx_{table}_org_id", ["org_id"])
            ]


def test_governance_requests_use_migrated_schema_without_ddl(monkeypatch):
    # conftest creates the app database with setup_db. Skip development lifespan
    # hooks so only migrations have provisioned the schema before these requests.
    client = TestClient(app, headers=auth_headers())
    create_tables = Mock()
    monkeypatch.setattr(db_manager, "create_tables", create_tables)
    monkeypatch.setattr(Base.metadata, "create_all", create_tables)
    statements = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lstrip().upper())

    event.listen(db_manager.engine, "before_cursor_execute", capture_sql)
    try:
        prefix = "/api/v1/ai-governance"
        assert client.get(f"{prefix}/status").status_code == 200
        created = client.post(f"{prefix}/workspaces", json={"name": "Governance", "owner": "owner"})
        assert created.status_code == 200, created.text
        workspace = created.json()
        assert client.get(f"{prefix}/workspaces").json() == [workspace]
        systems = client.get(f"{prefix}/systems", params={"workspace_id": workspace["id"]})
        assert systems.status_code == 200 and systems.json() == []

        integrations = client.get("/api/v1/integrations")
        assert integrations.status_code == 200, integrations.text
        records = RecordStore("schema_test")
        records.put(workspace["id"], {"name": "before"})
        records.put(workspace["id"], {"name": "after"})
        assert records.get(workspace["id"]) == {"name": "after"}
        assert records.delete(workspace["id"])
    finally:
        event.remove(db_manager.engine, "before_cursor_execute", capture_sql)

    assert any(sql.startswith("INSERT INTO GOVERNANCE_WORKSPACES") for sql in statements)
    assert not [sql for sql in statements if sql.startswith(("ALTER ", "CREATE ", "DROP "))]
    create_tables.assert_not_called()
