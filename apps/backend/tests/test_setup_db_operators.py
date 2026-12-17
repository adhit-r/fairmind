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
