"""Plain-English to SQL via a pluggable LLM provider, grounded on the live DuckDB schema.

The model only ever returns SQL text. Everything it returns goes through
sqlguard.validate_sql in db.run_guarded before execution.
"""
import os
import re

SYSTEM = """You translate questions about US hospital readmissions into one DuckDB SQL query.
Rules:
- Output ONLY the SQL, no explanation, no markdown. A single SELECT or WITH statement.
- Use only the tables and columns listed in the schema. Do not invent columns.
- ERR (excess readmission ratio) above 1.0 means more readmissions than expected. Suppressed rows have err NULL: filter err IS NOT NULL for ERR statistics, and report counts.
- This data is hospital-level and county-level only. If the question asks about individual patients, predictions or causes, or cannot be answered from the schema, output exactly: CANNOT_ANSWER: <short reason>
- Add LIMIT when listing rows. Join hrrp to hospitals on facility_id.
"""

FEW_SHOT = """Examples:
Q: Which 5 hospitals in Ohio have the highest pneumonia ERR with at least 50 discharges?
SQL: SELECT h.facility_name, h.city, r.err, r.discharges FROM hrrp r JOIN hospitals h USING (facility_id) WHERE h.state = 'OH' AND r.condition_code = 'PN' AND r.err IS NOT NULL AND r.discharges >= 50 ORDER BY r.err DESC LIMIT 5

Q: Median ERR for each condition among critical access hospitals
SQL: SELECT r.condition_label, count(r.err) AS n_reporting, round(median(r.err), 4) AS median_err FROM hrrp r JOIN hospitals h USING (facility_id) WHERE h.hospital_type = 'Critical Access Hospitals' AND r.err IS NOT NULL GROUP BY 1 ORDER BY 3 DESC

Q: How many hospitals per state have heart failure ERR above 1?
SQL: SELECT state, n_reporting, n_err_above_1 FROM state_summary WHERE condition_code = 'HF' ORDER BY n_err_above_1 DESC
"""


def schema_text(con) -> str:
    """Schema from information_schema plus the column comments written at ingest time."""
    cols = con.execute("""
        SELECT c.table_name, c.column_name, c.data_type, d.comment, t.comment
        FROM information_schema.columns c
        LEFT JOIN duckdb_columns() d ON d.table_name = c.table_name AND d.column_name = c.column_name
        LEFT JOIN (SELECT table_name, comment FROM duckdb_tables() UNION ALL
                   SELECT view_name, comment FROM duckdb_views() WHERE NOT internal) t
               ON t.table_name = c.table_name
        WHERE c.table_schema = 'main'
        ORDER BY c.table_name, c.ordinal_position""").fetchall()
    out, current = [], None
    for tbl, col, typ, ccomment, tcomment in cols:
        if tbl != current:
            current = tbl
            out.append(f"\nTABLE {tbl}" + (f": {tcomment}" if tcomment else ""))
        out.append(f"  {col} {typ}" + (f"  -- {ccomment}" if ccomment else ""))
    return "\n".join(out).strip()


def clean_sql(text: str) -> str:
    """Strip markdown fences and a leading 'SQL:' label from a model reply."""
    text = text.strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    if m:
        text = m.group(1).strip()
    return re.sub(r"^SQL:\s*", "", text, flags=re.I).strip()


def _secret(name: str):
    if os.environ.get(name):
        return os.environ[name]
    try:  # st.secrets raises if no secrets.toml exists
        import streamlit as st
        return st.secrets.get(name)
    except Exception:
        return None


def provider() -> tuple[str | None, str | None]:
    """Return (provider_name, model) or (None, None) in no-key mode."""
    model = _secret("READMISSION_LLM_MODEL")
    if _secret("ANTHROPIC_API_KEY"):
        return "anthropic", model or "claude-sonnet-5-5"
    if _secret("OPENAI_API_KEY"):
        return "openai", model or "gpt-4o-mini"
    return None, None


def build_prompt(question: str, schema: str) -> str:
    return f"Schema:\n{schema}\n\n{FEW_SHOT}\nQ: {question}\nSQL:"


def complete(question: str, schema: str, name: str | None = None, model: str | None = None) -> dict:
    """One model call with the production prompt. Returns raw text, cleaned SQL and token usage.

    The app uses generate_sql(); the eval harness (evals/run_evals.py) calls this directly so it
    measures exactly what users get, and can override provider/model to compare models.
    """
    if name is None:
        name, default_model = provider()
        model = model or default_model
    prompt = build_prompt(question, schema)
    if name == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=_secret("ANTHROPIC_API_KEY"))
        msg = client.messages.create(model=model or "claude-sonnet-5-5", max_tokens=1000, system=SYSTEM,
                                     messages=[{"role": "user", "content": prompt}])
        raw = "".join(b.text for b in msg.content if b.type == "text")
        usage = (msg.usage.input_tokens, msg.usage.output_tokens)
    elif name == "openai":
        import openai
        client = openai.OpenAI(api_key=_secret("OPENAI_API_KEY"))
        resp = client.chat.completions.create(model=model or "gpt-4o-mini", temperature=0, messages=[
            {"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}])
        raw = resp.choices[0].message.content or ""
        usage = (resp.usage.prompt_tokens, resp.usage.completion_tokens) if resp.usage else (None, None)
    else:
        raise RuntimeError("No LLM key configured.")
    return {"raw": raw, "sql": clean_sql(raw), "input_tokens": usage[0], "output_tokens": usage[1]}


def generate_sql(question: str, schema: str) -> str:
    return complete(question, schema)["sql"]
