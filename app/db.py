"""DuckDB access: read-only connection, cached app queries, guarded execution."""
import threading
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

from sqlguard import ROW_LIMIT, validate_sql, wrap_with_limit

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "readmission.duckdb"
QUERY_TIMEOUT_S = 10


def connect(path: Path = DB_PATH) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(path), read_only=True)
    # Defense in depth: no file or network access from SQL, and settings cannot be changed back.
    # DuckDB shares one database instance per file within a process, so a second connect() sees the
    # configuration already locked; only set it the first time, then confirm it holds.
    if not con.execute("SELECT current_setting('lock_configuration')").fetchone()[0]:
        con.execute("SET enable_external_access=false")
        con.execute("SET lock_configuration=true")
    assert con.execute("SELECT current_setting('enable_external_access')").fetchone()[0] is False
    return con


@st.cache_resource
def get_con() -> duckdb.DuckDBPyConnection:
    return connect()


def allowed_tables(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}


def run_guarded(con, sql: str, timeout_s: int = QUERY_TIMEOUT_S) -> tuple[str, pd.DataFrame]:
    """Validate, wrap with a row limit and run with a timeout. Returns (cleaned_sql, dataframe).

    Raises SQLValidationError if rejected, TimeoutError if the query runs too long.
    """
    cleaned = validate_sql(sql, allowed_tables(con))
    cur = con.cursor()
    timer = threading.Timer(timeout_s, cur.interrupt)
    timer.start()
    try:
        df = cur.execute(wrap_with_limit(cleaned, ROW_LIMIT)).df()
    except duckdb.InterruptException as e:
        raise TimeoutError(f"Query stopped after {timeout_s} seconds.") from e
    finally:
        timer.cancel()
        cur.close()
    return cleaned, df


@st.cache_data(show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Trusted, app-authored SQL only (never user or LLM text)."""
    cur = get_con().cursor()
    try:
        return cur.execute(sql, list(params)).df()
    finally:
        cur.close()


def sources() -> dict[str, dict]:
    df = query("SELECT * FROM data_sources")
    return {r["dataset_id"]: r for r in df.to_dict("records")}


def _fmt(d) -> str:
    return pd.Timestamp(d).strftime("%m/%d/%Y")


def grain_text(include: tuple[str, ...] = ("hrrp", "svi")) -> str:
    s = sources()
    parts = []
    if "hrrp" in include:
        h = s["hrrp"]
        parts.append(f"Hospital-level, risk-adjusted ({h['dataset']}), reporting period {_fmt(h['period_start'])} to {_fmt(h['period_end'])}.")
    if "unplanned" in include:
        u = s["unplanned"]
        parts.append(f"Unplanned visit measures: reporting periods vary by measure, {_fmt(u['period_start'])} to {_fmt(u['period_end'])} overall.")
    if "svi" in include:
        v = s["svi"]
        parts.append(f"SVI: county-level, ACS {v['period_start'].year}-{v['period_end'].year}.")
    short = {"hrrp": "HRRP", "unplanned": "Unplanned visits (latest period end)", "svi": "SVI"}
    lags = ", ".join(f"{short[k]} {s[k]['lag_years']} yrs" for k in include)
    parts.append(f"Data lag at load ({_fmt(s['hrrp']['loaded_at'])}): {lags}.")
    return " ".join(parts)
