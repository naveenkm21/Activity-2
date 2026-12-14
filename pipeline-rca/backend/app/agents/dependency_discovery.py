"""Agent 2 — Dependency Discovery.

Maps the metric to its output asset/dashboard, traces upstream lineage (NetworkX), computes hop distances
(used as the retrieval prior), enumerates source→metric paths, downstream impact and lineage discrepancies.
"""
from __future__ import annotations

import networkx as nx

from app.agents.context import Emitter, InvestigationConfig, PipelineContext, make_finding
from app.graph.lineage import downstream_impact, source_paths, upstream_closure

NAME = "dependency_discovery"


def discover(ctx: PipelineContext, si: dict, config: InvestigationConfig, emit: Emitter) -> dict:
    g = ctx.graph
    non_dash = [n for n, d in g.nodes(data=True) if d.get("asset_type") != "dashboard"]
    if not config.use_dependency_graph:
        emit(NAME, "log", {"message": "Dependency graph disabled for this mode: all assets are candidates"})
        return {"enabled": False, "target": None, "metric_asset": si.get("metric_asset"), "distances": None,
                "candidate_assets": sorted(non_dash), "paths": [], "primary_path": [], "downstream_impact": [],
                "findings": [], "graph_stats": {"nodes": g.number_of_nodes(), "edges": g.number_of_edges()}}

    target = si.get("dashboard") or si.get("metric_asset")
    findings: list[dict] = []
    if not target or target not in g:
        emit(NAME, "log", {"message": "Metric could not be mapped to a lineage node; falling back to all assets"})
        findings.append(make_finding(NAME, "lineage_gap", "Affected metric is not mapped to any pipeline asset",
                                     severity="warning", detail="Investigation scope widened to all assets."))
        return {"enabled": True, "target": None, "metric_asset": None, "distances": None,
                "candidate_assets": sorted(non_dash), "paths": [], "primary_path": [], "downstream_impact": [],
                "findings": findings, "graph_stats": {"nodes": g.number_of_nodes(), "edges": g.number_of_edges()}}

    distances = upstream_closure(g, target)
    paths = source_paths(g, target)
    metric_asset = si.get("metric_asset")
    through_metric = [p for p in paths if metric_asset in p] or paths
    primary = max(through_metric, key=lambda p: (len(p), [-ord(c) for c in p[0][:3]])) if through_metric else [target]
    candidates = sorted(a for a in distances if g.nodes[a].get("asset_type") != "dashboard")
    impact = sorted({d for a in distances for d in downstream_impact(g, a)} - set(distances))
    emit(NAME, "log", {"message": f"Target {target}: {len(candidates)} upstream assets, {len(paths)} source paths"})
    emit(NAME, "log", {"message": "Primary path: " + " → ".join(primary)})

    findings.append(make_finding(
        NAME, "dependency_path", "Dependency path: " + " → ".join(g.nodes[n].get("name", n) for n in primary),
        detail=f"{len(candidates)} upstream assets can influence {si.get('metric') or target}.",
        asset_key=target, source={"kind": "lineage_graph", "ref": "reconciled dbt + OpenLineage graph"},
        data={"path": primary, "all_paths": paths}))
    for d in ctx.discrepancies:
        if d.get("upstream") in distances or d.get("downstream") in distances:
            findings.append(make_finding(NAME, "lineage_discrepancy", d["message"], severity="info",
                                         asset_key=d.get("downstream"), source={"kind": "lineage_reconciliation", "ref": d["type"]},
                                         data=d))
    if impact:
        findings.append(make_finding(NAME, "downstream_impact",
                                     f"{len(impact)} other assets consume the same upstream data",
                                     detail=", ".join(impact), source={"kind": "lineage_graph", "ref": "descendants"},
                                     data={"assets": impact}))
    return {"enabled": True, "target": target, "metric_asset": metric_asset, "distances": distances,
            "candidate_assets": candidates, "paths": paths, "primary_path": primary, "downstream_impact": impact,
            "findings": findings, "graph_stats": {"nodes": g.number_of_nodes(), "edges": g.number_of_edges(),
                                                  "is_dag": nx.is_directed_acyclic_graph(g)}}
