import pytest

from sqlguard import SQLValidationError, validate_sql, wrap_with_limit

ALLOWED = {"hospitals", "hrrp", "state_summary"}


@pytest.mark.parametrize("sql", [
    "SELECT 1",
    "select * from hospitals",
    "SELECT * FROM hospitals;",
    "WITH a AS (SELECT * FROM hrrp) SELECT count(*) FROM a",
    "SELECT h.state, avg(r.err) FROM hospitals h JOIN hrrp r USING (facility_id) GROUP BY 1",
    "SELECT * FROM hospitals h, hrrp r WHERE h.facility_id = r.facility_id",
    "SELECT extract(year FROM current_date), 'DROP TABLE x' AS s FROM hospitals",
    "SELECT * FROM \"hospitals\"",
    "SELECT a IS DISTINCT FROM b FROM (SELECT 1 a, 2 b) t",
    "SELECT 1 -- DROP TABLE x",
])
def test_accepts(sql):
    assert validate_sql(sql, ALLOWED)


@pytest.mark.parametrize("sql", [
    "DROP TABLE hospitals",
    "UPDATE hospitals SET state='X'",
    "DELETE FROM hospitals",
    "INSERT INTO hospitals VALUES (1)",
    "CREATE TABLE t AS SELECT 1",
    "ATTACH 'x.db'",
    "COPY hospitals TO 'x.csv'",
    "PRAGMA database_list",
    "SELECT 1; DROP TABLE x",
    "SELECT 1; SELECT 2",
    "SELECT 1 /* x */; DROP TABLE hospitals",
    "SELECT 1 /* unterminated",
    "SELECT * FROM read_csv('data/raw/x.csv')",
    "SELECT * FROM READ_PARQUET('x')",
    "SELECT * FROM glob('*')",
    "SELECT * FROM 'data/raw/x.csv'",
    "SELECT * FROM hospitals, 'x.csv'",
    "SELECT * FROM secrets",
    "SELECT * FROM main.hospitals",
    "SELECT * FROM duckdb_tables()",
    "WITH x AS (SELECT 1) DELETE FROM hospitals",
    "SET threads=1",
    "INSTALL httpfs",
    "",
    "   ",
    "SELECT/**/1;DROP/**/TABLE x",
])
def test_rejects(sql):
    with pytest.raises(SQLValidationError):
        validate_sql(sql, ALLOWED)


def test_keyword_inside_string_or_comment_is_not_flagged():
    assert validate_sql("SELECT 'a; DELETE' AS s /* DROP */", ALLOWED)


def test_cte_name_is_allowed_unknown_is_not():
    assert validate_sql("WITH t AS (SELECT 1 AS x) SELECT * FROM t", ALLOWED)
    with pytest.raises(SQLValidationError):
        validate_sql("SELECT * FROM t", ALLOWED)


def test_wrap_limit_survives_trailing_comment():
    out = wrap_with_limit(validate_sql("SELECT 1 -- note", ALLOWED))
    assert out.rstrip().endswith("LIMIT 1000")
    assert "\n) AS guarded" in out
