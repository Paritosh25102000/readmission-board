import streamlit as st

import db
import nl2sql
import theme
from canned import CANNED
from sqlguard import ROW_LIMIT, SQLValidationError


def _show(sql: str) -> None:
    con = db.get_con()
    try:
        cleaned, df = db.run_guarded(con, sql)
    except SQLValidationError as e:
        st.error(f"Query rejected by the safety guard: {e}")
        st.code(sql, language="sql")
        return
    except TimeoutError as e:
        st.error(str(e))
        return
    except Exception as e:  # SQL the database could not run (bad column, etc.)
        st.error(f"The query could not be run: {e}")
        st.code(sql, language="sql")
        return
    theme.label("SQL that was run")
    st.code(cleaned, language="sql")
    theme.label(f"Result ({len(df):,} rows)")
    st.dataframe(theme.display(df), hide_index=True, use_container_width=True)
    if len(df) >= ROW_LIMIT:
        st.caption(f"Result truncated to {ROW_LIMIT:,} rows.")


def render() -> None:
    theme.grain_strip(db.grain_text(("hrrp", "unplanned", "svi")))
    name, model = nl2sql.provider()
    if name is None:
        st.info("No LLM key is configured, so free-text questions are switched off. Choose one of the example questions below; "
                "each runs hand-written SQL through the same safety guard. Set ANTHROPIC_API_KEY or OPENAI_API_KEY to enable free text.")
        q = st.selectbox("Example question", [c[0] for c in CANNED])
        if st.button("Run example"):
            _show(dict(CANNED)[q])
        return

    st.caption(f"Provider: {name}, model: {model}. The model writes SQL from the schema; it never sees row data. "
               "Generated SQL is validated, row-limited and run read-only.")
    q = st.text_area("Question", placeholder="Which Ohio hospitals have the highest COPD ERR with at least 50 discharges?")
    if st.button("Ask") and q.strip():
        try:
            with st.spinner("Writing SQL"):
                sql = nl2sql.generate_sql(q.strip(), nl2sql.schema_text(db.get_con()))
        except Exception as e:
            st.error(f"The language model request failed: {type(e).__name__}. Check the key and model name.")
            return
        if sql.upper().startswith("CANNOT_ANSWER"):
            st.warning(sql.split(":", 1)[-1].strip() or "This cannot be answered from the available data.")
            return
        _show(sql)
    with st.expander("Example questions"):
        for question, _ in CANNED:
            st.markdown(f"- {question}")
