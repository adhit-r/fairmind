"""Exercise file registration and dataset profiling against an isolated DuckDB."""

import asyncio

import duckdb
import pytest

from core.container import inject
from database.duckdb_manager import DuckDBManager
from src.domain.dataset.services.dataset_service import DatasetService


@pytest.fixture
def manager(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    manager = inject(DuckDBManager)
    with duckdb.connect() as connection:
        monkeypatch.setattr(manager, "conn", connection)
        yield manager


def test_register_file_replaces_a_view_with_a_literal_name(manager, tmp_path):
    name = 'sales "net"; revised'
    for amount in (5, 8):
        path = tmp_path / f"total {amount}.csv"
        path.write_text(f"amount\n{amount}\n")
        manager.register_file(name, str(path))
        assert manager.get_connection().view(name).fetchall() == [(amount,)]


@pytest.mark.parametrize("suffix", [".csv", ".parquet"])
def test_profile_uses_literal_path_and_headers(manager, tmp_path, suffix):
    path = tmp_path / ("customer's totals" + suffix)
    source = manager.get_connection().sql(
        'SELECT NULLIF(i % 3, 0) AS "rate.net", 1::BIGINT AS "in ""units""", i % 3 AS "*" '
        "FROM range(6) AS series(i)"
    )
    if suffix == ".csv":
        source.write_csv(str(path), header=True)
    else:
        source.write_parquet(str(path))

    schema = asyncio.run(DatasetService()._analyze_file(path, suffix))

    assert schema.row_count == 6
    assert schema.column_count == 3
    assert schema.columns == [
        {"name": "rate.net", "type": "BIGINT", "null_count": 2, "unique_count": 2},
        {"name": 'in "units"', "type": "BIGINT", "null_count": 0, "unique_count": 1},
        {"name": "*", "type": "BIGINT", "null_count": 0, "unique_count": 3},
    ]
    assert schema.sample_data == [
        {"rate.net": i % 3 or None, 'in "units"': 1, "*": i % 3} for i in range(5)
    ]
