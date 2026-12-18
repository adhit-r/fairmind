"""setup_db applies only the missing tail of the operator chain on an existing database."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import setup_db  # noqa: E402


class _Cursor:
    def __init__(self, keys: list[str] | None) -> None:
        self.keys = keys
        self.last = ""

    def execute(self, statement: str, *_args) -> None:
        self.last = statement

    def fetchone(self):
        return ("ledger" if self.keys is not None else None,)

    def fetchall(self):
        return [(key,) for key in self.keys or []]


def _key(name: str) -> str:
    return setup_db._ledger_prefix(name) + "v1"


def test_ledger_prefix_matches_each_wrapper_key() -> None:
    assert setup_db._ledger_prefix("012_to_013_evaluation_v2.sql") == "012-to-013-"
    assert setup_db._ledger_prefix(
        "013a_to_013b_evaluation_assurance_trust_integrity_v2.sql"
    ) == "013a-to-013b-"
    assert setup_db._ledger_prefix(
        "013n_to_013o_worker_completion_binding.sql"
    ) == "013n-to-013o-"


def test_only_the_missing_tail_is_pending() -> None:
    operators = list(setup_db.OPERATORS)
    assert setup_db.pending_operators(_Cursor([_key(n) for n in operators])) == []
    applied = [_key(n) for n in operators[:-1]]
    assert setup_db.pending_operators(_Cursor(applied)) == operators[-1:]


def test_no_ledger_means_a_manual_upgrade() -> None:
    assert setup_db.pending_operators(_Cursor(None)) == []


@pytest.mark.parametrize("keys", [[], "gap"])
def test_an_empty_ledger_or_a_gap_stops(keys) -> None:
    operators = list(setup_db.OPERATORS)
    if keys == "gap":
        keys = [_key(n) for n in operators[:3] + operators[4:]]
    with pytest.raises(SystemExit, match="upgrade by hand"):
        setup_db.pending_operators(_Cursor(keys))


@pytest.mark.parametrize(
    ("major", "enabled", "schema", "reason"),
    [(16, False, None, "server major 16"), (17, True, "public", "server major 17"),
     (18, True, None, "ASSURANCE_MIGRATION_SCHEMA"), (18, True, "other", "ASSURANCE_MIGRATION_SCHEMA")],
)
def test_setup_rejects_unsupported_target_before_writes(monkeypatch, major, enabled, schema, reason):
    from config import migration_integrity
    from config.settings import settings

    monkeypatch.setattr(sys, "argv", ["setup_db.py"])
    monkeypatch.setattr(migration_integrity, "postgresql_server_major", lambda conn: major)
    monkeypatch.setattr(settings, "assurance_v2_enabled", enabled)
    monkeypatch.setattr(settings, "assurance_migration_schema", schema)
    monkeypatch.setattr(setup_db, "apply_chain", lambda *_: pytest.fail("migration already started"))
    with pytest.raises(SystemExit, match=reason):
        setup_db.main()


@pytest.mark.parametrize("upgrade", [False, True], ids=["fresh", "previous-operator"])
def test_assurance_setup_upgrade_and_rerun(monkeypatch, upgrade):
    import uuid
    from config.migration_integrity import FROZEN_POSTGRESQL_ASSURANCE_CATALOGS
    from config.settings import settings
    from tests import pg

    url = pg._create(f"{pg._PREFIX}_{uuid.uuid4().hex[:12]}")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(settings, "assurance_v2_enabled", True)
    monkeypatch.setattr(settings, "assurance_migration_schema", "public")
    if upgrade:
        with monkeypatch.context() as previous:
            previous.setattr(setup_db, "OPERATORS", setup_db.OPERATORS[:-1])
            setup_db.apply_chain(url, "public")
        with setup_db.psycopg2.connect(url) as conn, conn.cursor() as cur:
            assert setup_db.pending_operators(cur) == [setup_db.OPERATORS[-1]]

    checked = []
    verify = setup_db.verify_postgresql_assurance_catalog

    def record(*args, **kwargs):
        checked.append(kwargs["frozen_by_major"])
        return verify(*args, **kwargs)

    monkeypatch.setattr(setup_db, "verify_postgresql_assurance_catalog", record)
    for command in ("setup", "setup", "verify"):
        checked.clear()
        monkeypatch.setattr(sys, "argv", ["setup_db.py", command])
        with pytest.raises(SystemExit) as status:
            setup_db.main()
        assert status.value.code == 0
        assert FROZEN_POSTGRESQL_ASSURANCE_CATALOGS in checked

    status = Path(__file__).resolve().parents[3] / "deploy/lightsail/operations.sql"
    with setup_db.psycopg2.connect(url) as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(status.read_text())
        metrics = cur.fetchone()[0]
        assert metrics["ready_suites"] == metrics["expired_attempts"] == 0
        assert metrics["oldest_ready_seconds"] is None
        assert metrics["pending_deliveries"] == metrics["overdue_reports"] == 0
        assert metrics["active_jobs"] == 0
