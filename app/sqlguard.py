"""Validation of LLM-generated or canned SQL before it touches DuckDB.

Layers: this tokenizer-based check, a read-only connection with external access
disabled (see db.py), a row limit wrapper and a query timeout.
"""
import re

ROW_LIMIT = 1000

FORBIDDEN_WORDS = {
    "DROP", "CREATE", "ALTER", "INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "ATTACH", "DETACH",
    "COPY", "PRAGMA", "INSTALL", "LOAD", "EXPORT", "IMPORT", "CALL", "SET", "RESET", "USE",
    "EXECUTE", "PREPARE", "DEALLOCATE", "GRANT", "REVOKE", "VACUUM", "CHECKPOINT", "COMMENT",
    "BEGIN", "COMMIT", "ROLLBACK", "TRANSACTION", "FORCE", "GLOB",
}
# Table/file functions and settings accessors (matched as exact names or prefixes/suffixes).
FORBIDDEN_FUNCS = {"query", "query_table", "sniff_csv", "getenv", "current_setting", "glob", "read_text", "read_blob"}
FORBIDDEN_PREFIXES = ("read_", "pragma_", "duckdb_", "sqlite_", "parquet_", "json_each", "which_secret")
FORBIDDEN_SUFFIXES = ("_scan",)
FROM_FUNCS = {"EXTRACT", "SUBSTRING", "TRIM", "OVERLAY"}  # FROM here is not a table reference
KEYWORDS_AFTER_TABLE = {
    "WHERE", "GROUP", "ORDER", "LIMIT", "HAVING", "UNION", "INTERSECT", "EXCEPT", "JOIN", "INNER",
    "LEFT", "RIGHT", "FULL", "CROSS", "NATURAL", "ON", "USING", "QUALIFY", "WINDOW", "OFFSET", "FETCH",
    "SELECT", "LATERAL", "POSITIONAL", "ASOF", "SEMI", "ANTI", "OUTER", "TABLESAMPLE", "USING",
}


class SQLValidationError(ValueError):
    """Raised when SQL is rejected by the guard."""


def tokenize(sql: str) -> list[tuple[str, str]]:
    """Return (kind, value) tokens. Comments are dropped, string literals become ('str', '')."""
    toks: list[tuple[str, str]] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j == -1:
                raise SQLValidationError("Unterminated block comment.")
            i = j + 2
        elif ch == "'":
            j = i + 1
            while True:
                j = sql.find("'", j)
                if j == -1:
                    raise SQLValidationError("Unterminated string literal.")
                if sql.startswith("''", j):
                    j += 2
                    continue
                break
            toks.append(("str", ""))
            i = j + 1
        elif ch == '"':
            j = sql.find('"', i + 1)
            if j == -1:
                raise SQLValidationError("Unterminated quoted identifier.")
            toks.append(("qid", sql[i + 1 : j]))
            i = j + 1
        elif ch.isalpha() or ch == "_":
            m = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*").match(sql, i)
            toks.append(("word", m.group(0)))
            i = m.end()
        elif ch.isdigit():
            m = re.compile(r"\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?").match(sql, i)
            toks.append(("num", m.group(0)))
            i = m.end()
        else:
            toks.append(("sym", ch))
            i += 1
    return toks


def _is_forbidden_func(name: str) -> bool:
    low = name.lower()
    return low in FORBIDDEN_FUNCS or low.startswith(FORBIDDEN_PREFIXES) or low.endswith(FORBIDDEN_SUFFIXES)


def _cte_names(toks) -> set[str]:
    names = set()
    for i in range(1, len(toks) - 2):
        k, v = toks[i]
        if k in ("word", "qid") and toks[i + 1][1].upper() == "AS" and toks[i + 2] == ("sym", "("):
            prev = toks[i - 1][1].upper()
            if prev in ("WITH", ",", "RECURSIVE"):
                names.add(v.lower())
    return names


def _skip_parens(toks, i) -> int:
    """toks[i] is '('. Return index just after the matching ')'."""
    depth = 0
    for j in range(i, len(toks)):
        if toks[j] == ("sym", "("):
            depth += 1
        elif toks[j] == ("sym", ")"):
            depth -= 1
            if depth == 0:
                return j + 1
    raise SQLValidationError("Unbalanced parentheses.")


def _check_table_refs(toks, allowed: set[str]) -> None:
    ctes = _cte_names(toks)
    paren_owner: list[str] = []  # word preceding each open paren
    i = 0
    while i < len(toks):
        kind, val = toks[i]
        if val == "(" and kind == "sym":
            prev = toks[i - 1][1].upper() if i else ""
            paren_owner.append(prev)
        elif val == ")" and kind == "sym" and paren_owner:
            paren_owner.pop()
        elif kind == "word" and val.upper() in ("FROM", "JOIN"):
            is_distinct_from = i > 0 and toks[i - 1][1].upper() == "DISTINCT"
            in_func = val.upper() == "FROM" and paren_owner and paren_owner[-1] in FROM_FUNCS
            if not (is_distinct_from or in_func):
                j = i + 1
                while True:  # table list: ref [alias] [, ref [alias]]
                    j = _check_one_ref(toks, j, allowed, ctes)
                    if j < len(toks) and toks[j] == ("sym", ","):
                        j += 1
                        continue
                    break
        i += 1


def _check_one_ref(toks, j: int, allowed: set[str], ctes: set[str]) -> int:
    if j >= len(toks):
        raise SQLValidationError("Incomplete FROM clause.")
    kind, val = toks[j]
    if kind == "str":
        raise SQLValidationError("File paths in FROM are not allowed.")
    if kind == "sym" and val == "(":
        j = _skip_parens(toks, j)
    elif kind in ("word", "qid"):
        name = val.lower()
        if j + 1 < len(toks) and toks[j + 1] == ("sym", "("):
            raise SQLValidationError(f"Table functions are not allowed: {val}()")
        if j + 1 < len(toks) and toks[j + 1] == ("sym", "."):
            raise SQLValidationError("Schema-qualified table names are not allowed.")
        if name not in allowed and name not in ctes:
            raise SQLValidationError(f"Unknown table or view: {val}. Allowed: {', '.join(sorted(allowed))}.")
        j += 1
    else:
        raise SQLValidationError("Unsupported FROM clause.")
    # optional alias
    if j < len(toks) and toks[j][0] == "word" and toks[j][1].upper() == "AS":
        j += 2
    elif j < len(toks) and toks[j][0] in ("word", "qid") and toks[j][1].upper() not in KEYWORDS_AFTER_TABLE:
        j += 1
    return j


def validate_sql(sql: str, allowed_tables: set[str]) -> str:
    """Return the cleaned single SELECT/WITH statement (no trailing semicolon) or raise SQLValidationError."""
    if not sql or not sql.strip():
        raise SQLValidationError("Empty query.")
    allowed = {t.lower() for t in allowed_tables}
    toks = tokenize(sql)
    semis = [i for i, t in enumerate(toks) if t == ("sym", ";")]
    if semis and (len(semis) > 1 or semis[0] != len(toks) - 1):
        raise SQLValidationError("Only a single statement is allowed.")
    if semis:
        toks = toks[:-1]
    if not toks:
        raise SQLValidationError("Empty query.")
    first = toks[0][1].upper() if toks[0][0] == "word" else ""
    if first not in ("SELECT", "WITH"):
        raise SQLValidationError("Only SELECT or WITH queries are allowed.")
    for idx, (kind, val) in enumerate(toks):
        if kind != "word":
            continue
        if val.upper() in FORBIDDEN_WORDS:
            raise SQLValidationError(f"Keyword not allowed: {val.upper()}.")
        if _is_forbidden_func(val):
            raise SQLValidationError(f"Function not allowed: {val}.")
    _check_table_refs(toks, allowed)
    # Rebuild the statement text without the trailing semicolon.
    cleaned = sql.strip()
    if semis:
        cleaned = cleaned[: cleaned.rindex(";")].rstrip()
    return cleaned


def wrap_with_limit(sql: str, limit: int = ROW_LIMIT) -> str:
    # Newline before the closing paren so a trailing line comment cannot swallow it.
    return f"SELECT * FROM (\n{sql}\n) AS guarded LIMIT {int(limit)}"
