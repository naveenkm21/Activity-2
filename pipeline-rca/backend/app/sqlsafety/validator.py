"""Static validation for diagnostic SQL.

Policy (all must hold):
  1. Exactly one statement.
  2. Statement is a SELECT (optionally with CTEs / set operations). No DDL, DML, PRAGMA, ATTACH, COPY, ...
  3. Every referenced base table is in the allow-list (the pipeline's warehouse tables).
  4. No denied functions (file readers, environment access, extension loading, ...).
  5. A LIMIT is enforced (added or tightened).
This is defence in depth: the executor *also* opens DuckDB read-only with external access disabled.
"""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

DIALECT = "duckdb"

DENIED_FUNCTIONS = {
    "read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto", "read_text", "read_blob",
    "parquet_scan", "csv_scan", "json_scan", "glob", "getenv", "current_setting", "load_extension",
    "duckdb_secrets", "duckdb_settings", "duckdb_extensions", "query", "query_table", "iceberg_scan",
    "delta_scan", "sqlite_scan", "postgres_scan", "mysql_scan", "http_get", "system",
}

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Merge, exp.Command,
    exp.Pragma, exp.Copy, exp.Set, exp.Use, exp.Attach if hasattr(exp, "Attach") else exp.Command,
    exp.Detach if hasattr(exp, "Detach") else exp.Command, exp.TruncateTable if hasattr(exp, "TruncateTable") else exp.Command,
    exp.Transaction, exp.Commit, exp.Rollback, exp.LoadData if hasattr(exp, "LoadData") else exp.Command,
)


@dataclass
class ValidationResult:
    ok: bool
    sql: str  # normalised SQL with enforced LIMIT (when ok)
    reason: str | None = None
    tables: tuple[str, ...] = ()


def validate_select(sql: str, allowed_tables: set[str], max_rows: int = 200) -> ValidationResult:
    if not sql or not sql.strip():
        return ValidationResult(False, sql, "empty query")
    if len(sql) > 20_000:
        return ValidationResult(False, sql, "query too long")
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except ParseError as e:
        return ValidationResult(False, sql, f"could not parse SQL: {str(e).splitlines()[0][:200]}")
    if len(statements) != 1:
        return ValidationResult(False, sql, f"exactly one statement is allowed (got {len(statements)})")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)):
        return ValidationResult(False, sql, f"only SELECT queries are allowed (got {tree.key.upper()})")
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return ValidationResult(False, sql, f"forbidden operation: {node.key.upper()}")
        if isinstance(node, (exp.Anonymous, exp.Func)):
            fname = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if fname in DENIED_FUNCTIONS:
                return ValidationResult(False, sql, f"function not permitted: {fname}")
        if isinstance(node, exp.Into):
            return ValidationResult(False, sql, "SELECT INTO is not permitted")
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables}
    tables: list[str] = []
    for t in tree.find_all(exp.Table):
        if isinstance(t.this, exp.Func) or t.find(exp.Func) is not None and not t.name:
            return ValidationResult(False, sql, "table functions are not permitted")
        name = t.name.lower()
        if not name:
            return ValidationResult(False, sql, "unsupported table expression")
        if t.args.get("catalog") is not None:
            return ValidationResult(False, sql, "cross-database references are not permitted")
        if name in cte_names:
            continue
        if name not in allowed:
            return ValidationResult(False, sql, f"table not in allow-list: {name}")
        tables.append(name)
    # enforce limit on the outermost query
    limit = tree.args.get("limit")
    current = None
    if limit is not None:
        try:
            current = int(limit.expression.this) if limit.expression is not None else None
        except (AttributeError, ValueError, TypeError):
            current = None
    if current is None or current > max_rows:
        tree = tree.limit(max_rows) if hasattr(tree, "limit") else tree
    return ValidationResult(True, tree.sql(dialect=DIALECT), None, tuple(sorted(set(tables))))
