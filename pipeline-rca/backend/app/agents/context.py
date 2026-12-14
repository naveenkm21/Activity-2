"""Shared runtime context and data types for the agents."""
from __future__ import annotations

import datetime as dt
import itertools
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import networkx as nx
import sqlglot
from sqlglot import exp

from app.graph.sql_analysis import DIALECT, compile_dbt_sql
from app.llm.provider import LLMClient
from app.retrieval.hybrid import HybridRetriever
from app.sqlsafety.executor import ReadOnlyExecutor

AGENT_ORDER = ["metric_interpreter", "dependency_discovery", "change_investigation", "hypothesis_testing", "explanation"]
AGENT_LABELS = {
    "metric_interpreter": "Metric Interpreter",
    "dependency_discovery": "Dependency Discovery",
    "change_investigation": "Change Investigation",
    "hypothesis_testing": "Hypothesis Testing",
    "explanation": "Explanation",
}
AGENT_TASKS = {
    "metric_interpreter": "Interpret the incident: metric, symptom, magnitude, period; verify against the metric table",
    "dependency_discovery": "Trace the lineage of the affected metric: upstream assets, paths, downstream impact",
    "change_investigation": "Collect technical evidence: code changes, schemas, logs, tests, runs, data profiles, documents",
    "hypothesis_testing": "Generate competing root-cause hypotheses and validate them with read-only queries",
    "explanation": "Rank causes, explain propagation and uncertainty, recommend corrective actions",
}

CATEGORIES = {
    "filter_change": "Incorrect filter condition",
    "join_change": "Incorrect join",
    "aggregation_change": "Aggregation error",
    "transformation_logic": "Transformation logic change",
    "duplicate_records": "Duplicate records",
    "missing_data": "Missing records / partial ingestion",
    "schema_change": "Schema or type change",
    "pipeline_failure": "Pipeline execution failure / stale data",
    "data_quality": "Data quality issue",
    "business_change": "Genuine business change (no technical fault)",
}


@dataclass
class InvestigationConfig:
    use_dependency_graph: bool = True
    dependency_aware_retrieval: bool = True
    evidence_correlation: bool = True
    hypothesis_validation: bool = True
    use_llm: bool = True
    retrieval_mode: str = "hybrid"  # vector|bm25|hybrid
    retrieval_top_k: int = 8
    lookback_days: int = 14

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict | None) -> "InvestigationConfig":
        c = cls()
        for k, v in (d or {}).items():
            if hasattr(c, k):
                setattr(c, k, v)
        return c


@dataclass
class PipelineContext:
    name: str
    graph: nx.DiGraph
    commits: list[dict] = field(default_factory=list)
    schema_snapshots: list[dict] = field(default_factory=list)
    dq_results: list[dict] = field(default_factory=list)
    runs: list[dict] = field(default_factory=list)  # OpenLineage run states
    discrepancies: list[dict] = field(default_factory=list)
    logs: list[dict] = field(default_factory=list)  # {name, content}
    retriever: HybridRetriever | None = None
    executor: ReadOnlyExecutor | None = None
    llm: LLMClient | None = None
    _col_cache: dict[str, list[str]] = field(default_factory=dict)

    # ---------------------------------------------------------------- catalogue helpers
    def asset(self, key: str) -> dict:
        return self.graph.nodes[key] if key in self.graph else {}

    def metric_catalog(self) -> list[dict]:
        out, seen = [], set()
        for key, d in self.graph.nodes(data=True):
            for m in d.get("metrics") or []:
                asset = m.get("asset") or key
                ident = (m.get("name", "").lower(), asset)
                if ident in seen:
                    continue
                seen.add(ident)
                dashboards = [n for n, dd in self.graph.nodes(data=True) if dd.get("asset_type") == "dashboard"
                              and any(mm.get("name", "").lower() == m.get("name", "").lower() for mm in dd.get("metrics") or [])]
                out.append({**m, "asset": asset, "dashboard": dashboards[0] if dashboards else None})
        return out

    def date_column(self, key: str) -> str | None:
        meta = self.asset(key).get("meta") or {}
        if meta.get("date_column"):
            return meta["date_column"]
        cols = self.columns(key)
        for c in cols:
            if c.lower() in ("txn_date", "event_date", "date", "day", "ds", "order_date"):
                return c
        for c in cols:
            if c.lower().endswith(("_date", "_ts", "_at", "_time")) and not c.startswith("_"):
                return c
        return None

    def columns(self, key: str) -> list[str]:
        if key not in self._col_cache:
            cols = [c for c, _ in self.executor.columns(key)] if self.executor and self.executor.available else []
            if not cols:
                cols = [c.get("name") for c in self.asset(key).get("columns") or [] if c.get("name")]
            self._col_cache[key] = cols
        return self._col_cache[key]

    def unique_key(self, key: str) -> str | None:
        meta = self.asset(key).get("meta") or {}
        if meta.get("unique_key"):
            return meta["unique_key"]
        for c in self.columns(key):
            if c.lower().endswith("_id") and c.lower().split("_")[0] in key:
                return c
        return None

    def in_warehouse(self, key: str) -> bool:
        return bool(self.executor and self.executor.available and key in self.executor.tables())

    def measure_chain(self, metric_asset: str, metric_column: str, path: list[str]) -> dict[str, str]:
        """Follow a metric column upstream along `path`, e.g. total_revenue@agg -> revenue@fct -> amount@stg -> amount@raw."""
        chain = {metric_asset: metric_column}
        if metric_asset not in path:
            return chain
        idx = path.index(metric_asset)
        current_col = metric_column
        for i in range(idx, 0, -1):
            child, parent = path[i], path[i - 1]
            sql = self.asset(child).get("sql")
            nxt = None
            if sql:
                try:
                    tree = sqlglot.parse_one(compile_dbt_sql(sql), read=DIALECT)
                    for sel in tree.find_all(exp.Select):
                        for proj in sel.expressions:
                            if proj.alias_or_name.lower() == current_col.lower():
                                parent_cols = {c.lower() for c in self.columns(parent)}
                                for col in proj.find_all(exp.Column):
                                    if col.name.lower() in parent_cols:
                                        nxt = col.name
                                        break
                            if nxt:
                                break
                        if nxt:
                            break
                except Exception:  # noqa: BLE001
                    nxt = None
            if nxt is None and current_col.lower() in {c.lower() for c in self.columns(parent)}:
                nxt = current_col
            if nxt is None:
                break
            chain[parent] = nxt
            current_col = nxt
        return chain


class Emitter(Protocol):
    def __call__(self, agent: str, event: str, payload: dict | None = None) -> None: ...


def null_emitter(agent: str, event: str, payload: dict | None = None) -> None:
    return None


_finding_counter = itertools.count(1)


def make_finding(agent: str, finding_type: str, title: str, *, detail: str = "", severity: str = "info",
                 asset_key: str | None = None, source: dict | None = None, evidence_id: str | None = None,
                 category_hint: str | None = None, data: dict | None = None, timestamp: str | None = None) -> dict:
    return {"id": f"F{next(_finding_counter):05d}", "agent": agent, "finding_type": finding_type, "title": title,
            "detail": detail, "severity": severity, "asset_key": asset_key, "source": source or {},
            "evidence_id": evidence_id, "category_hint": category_hint, "data": data or {}, "timestamp": timestamp}


def parse_date(s: str | None) -> dt.date | None:
    if not s:
        return None
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def ratio(a: float | None, b: float | None) -> float | None:
    if a is None or b in (None, 0):
        return None
    return float(a) / float(b)


Progress = Callable[[str, str, dict | None], None]
Any_ = Any
