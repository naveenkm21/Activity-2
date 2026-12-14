"""Lineage integration layer.

Reconciles three kinds of dependency information into one NetworkX DiGraph:
  * dbt manifest   – declared dependencies (static, from code)
  * OpenLineage    – observed runtime inputs/outputs and run states (dynamic, possibly partial)
  * manual/upload  – relationships defined by the user

The sources are *not* assumed to agree. Every node/edge keeps its provenance, and discrepancies are
reported so the Dependency Discovery agent can surface them as findings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import networkx as nx

ASSET_TYPES = ("source", "staging", "transformation", "aggregate", "dashboard", "other")


def normalize_identifier(name: str) -> str:
    n = name.strip().strip('"`[]').lower()
    n = re.sub(r"[^a-z0-9_.]+", "_", n)
    return n


@dataclass
class AssetInfo:
    key: str
    name: str
    asset_type: str = "other"
    description: str = ""
    sql: str | None = None
    file_path: str | None = None
    columns: list[dict] = field(default_factory=list)
    metrics: list[dict] = field(default_factory=list)
    provenance: set[str] = field(default_factory=set)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "asset_type": self.asset_type, "description": self.description,
                "sql": self.sql, "file_path": self.file_path, "columns": self.columns, "metrics": self.metrics,
                "provenance": sorted(self.provenance), "meta": self.meta}


@dataclass
class RunState:
    job: str
    asset_key: str | None
    state: str  # START|COMPLETE|FAIL|ABORT
    event_time: str
    run_id: str
    message: str | None = None


class LineageBuilder:
    def __init__(self) -> None:
        self.assets: dict[str, AssetInfo] = {}
        self.edges: dict[tuple[str, str], set[str]] = {}
        self.runs: list[RunState] = []

    # ------------------------------------------------------------------ identity
    def resolve_key(self, raw_name: str) -> str:
        """Map a dataset name from any source to a canonical asset key.

        `analytics.fct_revenue` and `fct_revenue` are the same asset when `fct_revenue` is known;
        `raw.transactions` becomes `raw_transactions`.
        """
        n = normalize_identifier(raw_name)
        parts = [p for p in n.split(".") if p]
        if not parts:
            return n
        candidates = ["_".join(parts[-2:]) if len(parts) >= 2 else parts[-1], parts[-1], "_".join(parts)]
        for c in candidates:
            if c in self.assets:
                return c
        return candidates[0] if len(parts) >= 2 and parts[-2] in {"raw", "src", "source", "landing"} else parts[-1]

    # ------------------------------------------------------------------ mutation
    def add_asset(self, key: str, provenance: str, **fields: Any) -> AssetInfo:
        key = normalize_identifier(key)
        asset = self.assets.get(key)
        if asset is None:
            asset = AssetInfo(key=key, name=fields.pop("name", None) or key)
            self.assets[key] = asset
        else:
            fields.pop("name", None)
        for k, v in fields.items():
            if v in (None, "", [], {}):
                continue
            if k == "meta":
                asset.meta.update(v)
            elif k == "asset_type" and asset.asset_type not in ("other",) and v == "other":
                continue
            else:
                setattr(asset, k, v)
        asset.provenance.add(provenance)
        return asset

    def add_edge(self, upstream: str, downstream: str, provenance: str) -> None:
        up, down = normalize_identifier(upstream), normalize_identifier(downstream)
        if up == down:
            return
        for k in (up, down):
            if k not in self.assets:
                self.add_asset(k, provenance)
        self.edges.setdefault((up, down), set()).add(provenance)

    # ------------------------------------------------------------------ dbt
    def load_dbt_manifest(self, manifest: dict) -> None:
        id_to_key: dict[str, str] = {}
        for uid, src in (manifest.get("sources") or {}).items():
            key = normalize_identifier(f"{src.get('source_name', 'src')}_{src.get('name', uid.split('.')[-1])}")
            id_to_key[uid] = key
            self.add_asset(key, "dbt", name=src.get("meta", {}).get("display_name") or src.get("name"),
                           asset_type="source", description=src.get("description", ""),
                           columns=_dbt_columns(src.get("columns")), meta={"dbt_unique_id": uid, **(src.get("meta") or {})})
        for uid, node in (manifest.get("nodes") or {}).items():
            rtype = node.get("resource_type", uid.split(".")[0])
            if rtype not in ("model", "seed", "snapshot"):
                continue
            key = normalize_identifier(node.get("alias") or node.get("name") or uid.split(".")[-1])
            id_to_key[uid] = key
            meta = node.get("meta") or node.get("config", {}).get("meta") or {}
            self.add_asset(key, "dbt", name=meta.get("display_name") or node.get("name"),
                           asset_type=meta.get("asset_type") or _guess_type(key),
                           description=node.get("description", ""),
                           sql=node.get("raw_code") or node.get("raw_sql"),
                           file_path=node.get("original_file_path") or node.get("path"),
                           columns=_dbt_columns(node.get("columns")), metrics=meta.get("metrics") or [],
                           meta={"dbt_unique_id": uid, "materialized": node.get("config", {}).get("materialized")})
        for uid, exp in (manifest.get("exposures") or {}).items():
            key = normalize_identifier(exp.get("name", uid.split(".")[-1]))
            id_to_key[uid] = key
            meta = exp.get("meta") or {}
            self.add_asset(key, "dbt", name=exp.get("label") or meta.get("display_name") or exp.get("name"),
                           asset_type="dashboard", description=exp.get("description", ""),
                           metrics=meta.get("metrics") or [], meta={"dbt_unique_id": uid, "url": exp.get("url")})
        # tests are attached to assets as metadata, not graph nodes
        for uid, node in (manifest.get("nodes") or {}).items():
            if node.get("resource_type") == "test":
                for dep in node.get("depends_on", {}).get("nodes", []):
                    if dep in id_to_key:
                        self.assets[id_to_key[dep]].meta.setdefault("tests", []).append(node.get("name", uid))
        for uid, node in list((manifest.get("nodes") or {}).items()) + list((manifest.get("exposures") or {}).items()):
            if uid not in id_to_key:
                continue
            for dep in node.get("depends_on", {}).get("nodes", []):
                if dep in id_to_key:
                    self.add_edge(id_to_key[dep], id_to_key[uid], "dbt")

    # ------------------------------------------------------------------ OpenLineage
    def load_openlineage_events(self, events: list[dict]) -> None:
        for ev in events:
            job = ev.get("job", {}).get("name", "unknown_job")
            run = ev.get("run", {})
            outputs = [self.resolve_key(o.get("name", "")) for o in ev.get("outputs", []) if o.get("name")]
            inputs = [self.resolve_key(i.get("name", "")) for i in ev.get("inputs", []) if i.get("name")]
            for o in outputs:
                self.add_asset(o, "openlineage")
                schema = (ev.get("outputs", [{}])[0].get("facets") or {}).get("schema", {}).get("fields")
                if schema and not self.assets[o].columns:
                    self.assets[o].columns = [{"name": f.get("name"), "type": f.get("type")} for f in schema]
            for i in inputs:
                self.add_asset(i, "openlineage")
                for o in outputs:
                    self.add_edge(i, o, "openlineage")
            err = (run.get("facets") or {}).get("errorMessage", {}).get("message")
            self.runs.append(RunState(job=job, asset_key=outputs[0] if outputs else None,
                                      state=ev.get("eventType", "OTHER"), event_time=ev.get("eventTime", ""),
                                      run_id=run.get("runId", ""), message=err))

    # ------------------------------------------------------------------ manual
    def load_manual(self, spec: dict) -> None:
        """spec = {"assets": [{key, name, asset_type, ...}], "edges": [[up, down], ...]}"""
        for a in spec.get("assets", []):
            a = dict(a)
            key = a.pop("key")
            self.add_asset(key, "manual", **{k: v for k, v in a.items() if k in AssetInfo.__dataclass_fields__})
        for up, down in spec.get("edges", []):
            self.add_edge(up, down, "manual")

    # ------------------------------------------------------------------ outputs
    def build(self) -> nx.DiGraph:
        g = nx.DiGraph()
        for key, a in self.assets.items():
            g.add_node(key, **a.to_dict())
        for (up, down), prov in self.edges.items():
            g.add_edge(up, down, provenance=sorted(prov))
        return g

    def discrepancies(self) -> list[dict]:
        out: list[dict] = []
        has_dbt = any("dbt" in p for p in self.edges.values())
        has_ol = any("openlineage" in p for p in self.edges.values())
        if has_dbt and has_ol:
            for (up, down), prov in self.edges.items():
                if "dbt" in prov and "openlineage" not in prov and self.assets[down].asset_type != "dashboard":
                    out.append({"type": "declared_not_observed", "upstream": up, "downstream": down,
                                "message": f"dbt declares {up} -> {down} but no OpenLineage run observed it"})
                if "openlineage" in prov and "dbt" not in prov:
                    out.append({"type": "observed_not_declared", "upstream": up, "downstream": down,
                                "message": f"OpenLineage observed {up} -> {down} which is not declared in dbt"})
        return out

    def latest_run_states(self) -> dict[str, RunState]:
        latest: dict[str, RunState] = {}
        for r in sorted(self.runs, key=lambda r: r.event_time):
            if r.asset_key and r.state in ("COMPLETE", "FAIL", "ABORT"):
                latest[r.asset_key] = r
        return latest


def _dbt_columns(cols: dict | None) -> list[dict]:
    if not cols:
        return []
    return [{"name": c.get("name", k), "type": c.get("data_type"), "description": c.get("description", "")}
            for k, c in cols.items()]


def _guess_type(key: str) -> str:
    if key.startswith(("raw_", "src_")):
        return "source"
    if key.startswith(("stg_", "clean")):
        return "staging"
    if key.startswith(("agg_", "rpt_", "mart_")):
        return "aggregate"
    if key.endswith("dashboard"):
        return "dashboard"
    if key.startswith(("fct_", "dim_", "int_")):
        return "transformation"
    return "other"


# ------------------------------------------------------------------------------ graph queries

def upstream_closure(g: nx.DiGraph, target: str) -> dict[str, int]:
    """Return {asset: hop distance to target} for target and all its ancestors."""
    rev = g.reverse(copy=False)
    return dict(nx.single_source_shortest_path_length(rev, target))


def source_paths(g: nx.DiGraph, target: str, limit: int = 20) -> list[list[str]]:
    sources = [n for n in nx.ancestors(g, target) if g.in_degree(n) == 0]
    paths: list[list[str]] = []
    for s in sorted(sources):
        for p in nx.all_simple_paths(g, s, target):
            paths.append(p)
            if len(paths) >= limit:
                return paths
    return paths


def downstream_impact(g: nx.DiGraph, asset: str) -> list[str]:
    return sorted(nx.descendants(g, asset))


def graph_to_payload(g: nx.DiGraph) -> dict:
    nodes = [{"key": n, **{k: v for k, v in d.items() if k != "key"}} for n, d in g.nodes(data=True)]
    edges = [{"source": u, "target": v, "provenance": d.get("provenance", [])} for u, v, d in g.edges(data=True)]
    try:
        order = {n: i for i, n in enumerate(nx.topological_sort(g))}
        layers = {}
        for n in nx.topological_sort(g):
            preds = list(g.predecessors(n))
            layers[n] = 0 if not preds else max(layers[p] for p in preds) + 1
    except nx.NetworkXUnfeasible:  # cycle; fall back
        order, layers = {n: i for i, n in enumerate(g.nodes)}, {n: 0 for n in g.nodes}
    for n in nodes:
        n["layer"] = layers.get(n["key"], 0)
        n["order"] = order.get(n["key"], 0)
    return {"nodes": nodes, "edges": edges, "is_dag": nx.is_directed_acyclic_graph(g)}
