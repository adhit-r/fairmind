"""Exercise both setup_db's ORM-first install and the upgrade from pre-044 tables."""

import uuid

from sqlalchemy import inspect, text

from database.connection import db_manager
from database.models import ComplianceReport
from scripts import setup_db


MIGRATION = "044_compliance_automation.sql"
SYSTEM_MIGRATION = "045_compliance_report_system.sql"
ACKNOWLEDGEMENT_COLUMNS = {"acknowledged_at", "acknowledged_by", "acknowledgement_note"}


def test_setup_provisions_compliance_automation():
    assert setup_db.ALWAYS.index(MIGRATION) < setup_db.ALWAYS.index(SYSTEM_MIGRATION)
    schema = inspect(db_manager.engine)
    assert {"description", "updated_at"} <= {
        column["name"] for column in schema.get_columns("compliance_schedules") if column["nullable"]
    }
    assert ACKNOWLEDGEMENT_COLUMNS <= {
        column["name"] for column in schema.get_columns("compliance_violations") if column["nullable"]
    }
    reports = schema.get_columns("compliance_reports")
    assert set(ComplianceReport.__table__.columns.keys()) == {column["name"] for column in reports}
    assert {"system_id", "system_name"} <= {column["name"] for column in reports if column["nullable"]}
    assert "idx_compliance_reports_org_created" in {
        index["name"] for index in schema.get_indexes("compliance_reports")
    }


def test_compliance_automation_migration_creates_history_and_preserves_acknowledgements_on_replay():
    sql = (setup_db.MIGRATIONS / MIGRATION).read_text(encoding="utf-8")
    violation_id, actor_id = str(uuid.uuid4()), str(uuid.uuid4())
    # The test schema and both applications roll back on exit.
    with db_manager.engine.connect() as conn:
        conn.exec_driver_sql("CREATE SCHEMA compliance_upgrade")
        conn.exec_driver_sql("SET LOCAL search_path = compliance_upgrade")
        conn.exec_driver_sql("CREATE TABLE compliance_violations (id VARCHAR PRIMARY KEY)")
        conn.execute(text("INSERT INTO compliance_violations (id) VALUES (:id)"), {"id": violation_id})
        conn.exec_driver_sql(sql)
        assert conn.exec_driver_sql(
            "SELECT acknowledged_at, acknowledged_by, acknowledgement_note FROM compliance_violations"
        ).one() == (None, None, None)
        conn.execute(
            text("UPDATE compliance_violations SET acknowledged_at = NOW(), acknowledged_by = :actor, "
                 "acknowledgement_note = 'Reviewed'"),
            {"actor": actor_id},
        )
        conn.exec_driver_sql(sql)
        assert conn.exec_driver_sql(
            "SELECT id, acknowledged_at IS NOT NULL, acknowledged_by, acknowledgement_note FROM compliance_violations"
        ).one() == (violation_id, True, actor_id, "Reviewed")
        assert inspect(conn).has_table("compliance_reports", schema="compliance_upgrade")


def test_report_system_upgrade_leaves_legacy_rows_unattributed_and_preserves_snapshots_on_replay():
    history = (setup_db.MIGRATIONS / MIGRATION).read_text(encoding="utf-8")
    upgrade = (setup_db.MIGRATIONS / SYSTEM_MIGRATION).read_text(encoding="utf-8")
    with db_manager.engine.connect() as conn:
        conn.exec_driver_sql("CREATE SCHEMA report_upgrade")
        conn.exec_driver_sql("SET LOCAL search_path = report_upgrade")
        conn.exec_driver_sql(history)
        conn.exec_driver_sql(
            "INSERT INTO compliance_reports "
            "(id, org_id, framework, schedule_id, overall_score, status, report_type, file_path, file_size) "
            "VALUES ('old', 'org', 'EU_AI_ACT', 'daily', 0, 'Not assessed', 'pdf', 'old.pdf', 123)"
        )
        conn.exec_driver_sql(upgrade)
        conn.exec_driver_sql(
            "INSERT INTO compliance_reports "
            "(id, org_id, framework, schedule_id, overall_score, status, report_type, file_path, file_size, "
            "system_id, system_name) "
            "VALUES ('new', 'org', 'EU_AI_ACT', 'daily', 0, 'Not assessed', 'pdf', 'new.pdf', 456, "
            "'system-a', 'Loan review')"
        )
        conn.exec_driver_sql(upgrade)
        assert conn.exec_driver_sql(
            "SELECT file_path, system_id, system_name FROM compliance_reports ORDER BY id"
        ).all() == [("new.pdf", "system-a", "Loan review"), ("old.pdf", None, None)]
        columns = inspect(conn).get_columns("compliance_reports", schema="report_upgrade")
        assert {column["name"] for column in columns} == set(ComplianceReport.__table__.columns.keys())
