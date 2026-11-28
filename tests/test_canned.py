from pathlib import Path

import pytest

from canned import CANNED
from db import DB_PATH, connect, run_guarded

pytestmark = pytest.mark.skipif(not Path(DB_PATH).exists(), reason="run scripts/ingest.py first")


@pytest.fixture(scope="module")
def con():
    return connect()


def test_eight_canned():
    assert len(CANNED) == 8


@pytest.mark.parametrize("question,sql", CANNED, ids=[q[:40] for q, _ in CANNED])
def test_canned_passes_guard_and_runs(con, question, sql):
    cleaned, df = run_guarded(con, sql)
    assert list(df.columns)
    assert len(df) > 0, f"canned query returned no rows: {question}"


def test_connection_is_read_only_and_closed_to_files(con):
    import duckdb
    with pytest.raises(duckdb.Error):
        con.execute("CREATE TABLE t AS SELECT 1")
    with pytest.raises(duckdb.Error):
        con.execute("SELECT * FROM read_csv('data/raw/SVI_2022_US_county.csv')")


def test_schema_text_lists_tables_and_comments(con):
    from nl2sql import clean_sql, schema_text
    s = schema_text(con)
    for t in ("hospitals", "hrrp", "unplanned_visits", "county_svi", "state_summary"):
        assert f"TABLE {t}" in s
    assert "Excess Readmission Ratio" in s
    assert clean_sql("```sql\nSELECT 1\n```") == "SELECT 1"
    assert clean_sql("SQL: SELECT 2") == "SELECT 2"
