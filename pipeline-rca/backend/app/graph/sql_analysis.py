"""Structural SQL analysis and diffing with sqlglot.

Used by the Change Investigation agent to turn a code change (git diff of a dbt model) into typed,
explainable changes: filter predicates added/removed, join type changes, aggregation changes,
dedup removal, expression changes. Falls back to a line diff when SQL cannot be parsed.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

DIALECT = "duckdb"

_REF = re.compile(r"\{\{\s*ref\(\s*['\"]([\w.]+)['\"]\s*\)\s*\}\}")
_SOURCE = re.compile(r"\{\{\s*source\(\s*['\"](\w+)['\"]\s*,\s*['\"](\w+)['\"]\s*\)\s*\}\}")
_JINJA_EXPR = re.compile(r"\{\{.*?\}\}", re.S)
_JINJA_STMT = re.compile(r"\{%.*?%\}", re.S)
_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.S)


def compile_dbt_sql(sql: str) -> str:
    """Very small dbt-Jinja renderer: refs/sources → table names, other Jinja removed."""
    s = _JINJA_COMMENT.sub("", sql)
    s = _REF.sub(lambda m: m.group(1).split(".")[-1], s)
    s = _SOURCE.sub(lambda m: f"{m.group(1)}_{m.group(2)}", s)
    s = _JINJA_STMT.sub("", s)
    s = _JINJA_EXPR.sub("", s)
    return s.strip().rstrip(";")


@dataclass
class SqlStructure:
    tables: set[str] = field(default_factory=set)
    predicates: list[str] = field(default_factory=list)  # top-level WHERE conjuncts (normalised SQL)
    joins: list[dict] = field(default_factory=list)  # {table, kind, on}
    aggregates: dict[str, str] = field(default_factory=dict)  # output column -> aggregate function sql
    projections: dict[str, str] = field(default_factory=dict)  # output column -> expression sql
    group_by: list[str] = field(default_factory=list)
    has_dedup: bool = False
    parse_ok: bool = True


def _conjuncts(e: exp.Expression | None) -> list[exp.Expression]:
    if e is None:
        return []
    if isinstance(e, exp.And):
        return _conjuncts(e.left) + _conjuncts(e.right)
    if isinstance(e, exp.Paren):
        inner = e.this
        if isinstance(inner, exp.And):
            return _conjuncts(inner)
    return [e]


def analyze_sql(sql: str) -> SqlStructure:
    st = SqlStructure()
    try:
        tree = sqlglot.parse_one(compile_dbt_sql(sql), read=DIALECT)
    except Exception:
        st.parse_ok = False
        return st
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if t.name and t.name.lower() not in cte_names:
            st.tables.add(t.name.lower())
    for sel in tree.find_all(exp.Select):
        where = sel.args.get("where")
        if where is not None:
            st.predicates.extend(c.sql(dialect=DIALECT) for c in _conjuncts(where.this))
        for j in sel.args.get("joins") or []:
            kind = " ".join(x for x in [j.side, j.kind] if x).upper() or "INNER"
            on = j.args.get("on")
            tname = j.this.name if isinstance(j.this, exp.Table) else (j.this.alias_or_name if j.this else "")
            st.joins.append({"table": tname.lower(), "kind": kind,
                             "on": on.sql(dialect=DIALECT) if on is not None else ""})
        for proj in sel.expressions:
            name = proj.alias_or_name.lower()
            st.projections[name] = proj.sql(dialect=DIALECT)
            agg = proj.find(exp.AggFunc)
            if agg is not None:
                st.aggregates[name] = agg.sql(dialect=DIALECT)
            if proj.find(exp.RowNumber) is not None:
                st.has_dedup = True
        if sel.args.get("distinct") is not None or sel.args.get("qualify") is not None:
            st.has_dedup = True
        gb = sel.args.get("group")
        if gb is not None:
            st.group_by.extend(g.sql(dialect=DIALECT) for g in gb.expressions)
    st.predicates = list(dict.fromkeys(st.predicates))
    return st


@dataclass
class SqlChange:
    change_type: str  # predicate_added|predicate_removed|join_type_changed|join_added|join_removed|aggregation_changed|dedup_removed|dedup_added|expression_changed|text_changed
    description: str
    before: str | None = None
    after: str | None = None
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"change_type": self.change_type, "description": self.description, "before": self.before,
                "after": self.after, "detail": self.detail}


def diff_sql(before: str, after: str) -> list[SqlChange]:
    a, b = analyze_sql(before), analyze_sql(after)
    changes: list[SqlChange] = []
    if not (a.parse_ok and b.parse_ok):
        return _text_diff(before, after)
    for p in b.predicates:
        if p not in a.predicates:
            changes.append(SqlChange("predicate_added", f"New filter condition: {p}", None, p,
                                     {"old_predicates": a.predicates, "new_predicates": b.predicates}))
    for p in a.predicates:
        if p not in b.predicates:
            changes.append(SqlChange("predicate_removed", f"Filter condition removed: {p}", p, None,
                                     {"old_predicates": a.predicates, "new_predicates": b.predicates}))
    aj = {j["table"]: j for j in a.joins}
    bj = {j["table"]: j for j in b.joins}
    for t, j in bj.items():
        if t in aj and aj[t]["kind"] != j["kind"]:
            changes.append(SqlChange("join_type_changed", f"Join to {t} changed from {aj[t]['kind']} to {j['kind']}",
                                     aj[t]["kind"], j["kind"], {"table": t, "on": j["on"]}))
        elif t in aj and aj[t]["on"] != j["on"]:
            changes.append(SqlChange("join_condition_changed", f"Join condition to {t} changed",
                                     aj[t]["on"], j["on"], {"table": t}))
        elif t not in aj:
            changes.append(SqlChange("join_added", f"New {j['kind']} JOIN to {t}", None, j["on"], {"table": t, "kind": j["kind"]}))
    for t, j in aj.items():
        if t not in bj:
            changes.append(SqlChange("join_removed", f"JOIN to {t} removed", j["on"], None, {"table": t}))
    for col, fn in b.aggregates.items():
        if col in a.aggregates and _agg_name(a.aggregates[col]) != _agg_name(fn):
            changes.append(SqlChange("aggregation_changed", f"Aggregation for {col} changed: {a.aggregates[col]} -> {fn}",
                                     a.aggregates[col], fn, {"column": col}))
    if a.has_dedup and not b.has_dedup:
        changes.append(SqlChange("dedup_removed", "De-duplication logic (DISTINCT/ROW_NUMBER/QUALIFY) was removed"))
    if b.has_dedup and not a.has_dedup:
        changes.append(SqlChange("dedup_added", "De-duplication logic was added"))
    for col, e in b.projections.items():
        if col in a.projections and a.projections[col] != e and col not in {c.detail.get("column") for c in changes}:
            changes.append(SqlChange("expression_changed", f"Expression for column {col} changed",
                                     a.projections[col], e, {"column": col}))
    if not changes and _normalise(before) != _normalise(after):
        changes.extend(_text_diff(before, after))
    return changes


def _agg_name(sql: str) -> str:
    return sql.split("(", 1)[0].strip().upper()


def _normalise(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().lower()


def _text_diff(before: str, after: str) -> list[SqlChange]:
    lines = [ln for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
             if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))]
    if not lines:
        return []
    return [SqlChange("text_changed", "SQL text changed (structure could not be compared)", None, None,
                      {"diff": "\n".join(lines[:60])})]


def unified_diff(before: str, after: str, path: str = "model.sql") -> str:
    return "\n".join(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{path}", f"b/{path}", lineterm=""))
