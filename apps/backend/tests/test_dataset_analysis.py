"""Uploaded files can be profiled without changing DuckDB's catalog."""

import duckdb
import pytest

from core.container import inject
from database.duckdb_manager import DuckDBManager
from domain.dataset.services.dataset_service import DatasetService


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", ["data.csv", "owner's data.parquet"])
async def test_file_analysis_needs_no_views(tmp_path, monkeypatch, filename):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / filename
    with duckdb.connect() as conn:
        conn.execute(
            """COPY (SELECT * FROM (VALUES (1, 'x'), (2, 'x'), (3, NULL)) AS data(id, "a""b")) TO ?""",
            [str(path)],
        )
        monkeypatch.setattr(inject(DuckDBManager), "conn", conn)
        schema = await DatasetService()._analyze_file(path, path.suffix)

        assert conn.execute("SHOW TABLES").fetchall() == []
        assert schema.row_count == 3 and schema.column_count == 2
        assert schema.columns[1] == {"name": 'a"b', "type": "VARCHAR", "null_count": 1, "unique_count": 1}
        assert schema.sample_data[0] == {"id": 1, 'a"b': "x"}
