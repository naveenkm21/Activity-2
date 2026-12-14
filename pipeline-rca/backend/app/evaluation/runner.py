"""Evaluation runner: baselines, the proposed framework, ablations and metrics.

Modes
  vector_rag                     conventional RAG: FAISS top-k over all chunks; asset/category voted from retrieved text
  hybrid_rag                     same with BM25 + vector (RRF), no dependency prior
  graph_only                     lineage graph + metadata signals (runs, commits, tests, schemas); no retrieval, no data validation
  multi_agent_no_dependency      the five agents without the dependency graph (scope = all assets, no lineage prior)
  full                           proposed framework
  ablation_no_dependency_retrieval   full, but retrieval without the dependency prior
  ablation_no_correlation            full, but no cross-source / cross-asset evidence correlation
  ablation_no_validation             full, but no hypothesis validation queries

Metric definitions (denominators are explicit; see docs/EVALUATION.md)
"""
from __future__ import annotations

import copy
import logging
import statistics
import time
from pathlib import Path
from typing import Callable

import networkx as nx

from app.agents import metric_interpreter
from app.agents.builders import bundle_from_directory, chunks_from_bundle, context_from_bundle
from app.agents.context import InvestigationConfig, PipelineContext, null_emitter
from app.agents.orchestrator import run_investigation
from app.core.config import get_settings
from app.evaluation.scenarios import GroundTruth, ScenarioBundle, build_scenario, catalog, get_spec
from app.graph.lineage import upstream_closure
from app.graph.sql_analysis import diff_sql
from app.agents.change_investigation import CHANGE_CATEGORY
from app.llm.provider import LLMClient, LLMError
from app.llm.sanitize import wrap_untrusted
from app.retrieval.embeddings import Embedder

log = logging.getLogger(__name__)

AGENT_MODES = {
    "multi_agent_no_dependency": dict(use_dependency_graph=False, dependency_aware_retrieval=False),
    "full": {},
    "ablation_no_dependency_retrieval": dict(dependency_aware_retrieval=False),
    "ablation_no_correlation": dict(evidence_correlation=False),
    "ablation_no_validation": dict(hypothesis_validation=False),
}
BASELINE_MODES = ["vector_rag", "hybrid_rag", "graph_only"]
ALL_MODES = BASELINE_MODES + list(AGENT_MODES)
MODE_LABELS = {
    "vector_rag": "Conventional vector RAG", "hybrid_rag": "Hybrid RAG (BM25 + vector)", "graph_only": "Graph-only dependency analysis",
    "multi_agent_no_dependency": "Multi-agent RAG without dependency-aware retrieval", "full": "Proposed framework (full)",
    "ablation_no_dependency_retrieval": "Ablation: no dependency-aware retrieval",
    "ablation_no_correlation": "Ablation: no multi-agent evidence correlation",
    "ablation_no_validation": "Ablation: no hypothesis validation",
}
ARTIFACT_PREFIXES = ("commit:", "log:", "dq:", "schema:", "run:", "doc:")
_LEX = {
    "filter_change": r"\bwhere\b|filter|exclud", "join_change": r"\bjoin\b", "aggregation_change": r"\bsum\(|\bavg\(|aggregat",
    "duplicate_records": r"duplicat|re-?deliver|de-?dup", "missing_data": r"partial|timed out|skipped|missing",
    "schema_change": r"schema|contract|type|minor units", "pipeline_failure": r"\berror\b|failed|out of memory|stale",
}


def scenario_dir(sid: str) -> Path:
    return get_settings().data_dir / "scenarios" / sid


def load_or_build(sid: str) -> ScenarioBundle:
    import json
    d = scenario_dir(sid)
    if not (d / "ground_truth.json").exists() or not (d / "warehouse.duckdb").exists():
        return build_scenario(get_spec(sid), d)
    gt = GroundTruth(**json.loads((d / "ground_truth.json").read_text(encoding="utf-8")))
    incident = json.loads((d / "incident.json").read_text(encoding="utf-8"))
    return ScenarioBundle(get_spec(sid), d, d / "warehouse.duckdb", [], gt, incident)


# ============================================================================ baselines

def _rag_baseline(ctx: PipelineContext, incident: dict, mode: str, llm: LLMClient | None) -> dict:
    query = f"{incident['title']} {incident['description']}"
    hits = ctx.retriever.search(query, top_k=5, mode="vector" if mode == "vector_rag" else "hybrid", dependency_distances=None) \
        if ctx.retriever else []
    import re
    asset_score: dict[str, float] = {}
    cat_score: dict[str, float] = {}
    for rank, h in enumerate(hits):
        for a in h.chunk.asset_keys:
            if ctx.asset(a).get("asset_type") != "dashboard":
                asset_score[a] = asset_score.get(a, 0) + 1 / (rank + 1)
        for cat, rx in _LEX.items():
            if re.search(rx, h.chunk.content, re.I):
                cat_score[cat] = cat_score.get(cat, 0) + 1 / (rank + 1)
    ranked_assets = sorted(asset_score, key=lambda a: -asset_score[a])
    asset = ranked_assets[0] if ranked_assets else None
    category = max(cat_score, key=cat_score.get) if cat_score else None
    used_llm = False
    if llm and llm.enabled and hits:
        try:
            ctx_text = "\n---\n".join(wrap_untrusted(h.chunk.content, h.chunk.source.get("document", "doc"), 800) for h in hits)
            out = llm.chat_json(
                "Identify the most likely root cause of a data pipeline incident from the retrieved context. Reply JSON: "
                '{"asset": <one of the allowed assets or null>, "category": <one of the allowed categories or null>}',
                f"Incident: {query}\nAllowed assets: {sorted(ctx.graph.nodes)}\nAllowed categories: {list(_LEX)}\n{ctx_text}")
            used_llm = True
            if out.get("asset") in ctx.graph:
                asset = out["asset"]
            if out.get("category") in _LEX:
                category = out["category"]
        except LLMError:
            pass
    cited = [_chunk_ev(h.chunk.source) for h in hits]
    return {"pred_asset": asset, "pred_category": category if asset else None,
            "conclusion": "strongly_supported" if asset else "inconclusive",
            "top3": ranked_assets[:3], "pred_path": [asset] if asset else [], "cited": cited,
            "assets_investigated": len({a for h in hits for a in h.chunk.asset_keys}), "steps": 1, "used_llm": used_llm}


def _chunk_ev(src: dict) -> str:
    if src.get("doc_type") == "git_commits" and src.get("commit"):
        return f"commit:{src['commit']}"
    if src.get("doc_type") == "log":
        return f"log:{src.get('document')}"
    return f"doc:{src.get('document')}"


def _graph_baseline(ctx: PipelineContext, incident: dict) -> dict:
    nctx = copy.copy(ctx)
    nctx.executor = None
    nctx._col_cache = {}
    si = metric_interpreter.interpret(nctx, incident, use_llm=False, emit=null_emitter)
    target = si.get("dashboard") or si.get("metric_asset")
    if not target or target not in ctx.graph:
        return {"pred_asset": None, "pred_category": None, "conclusion": "inconclusive", "top3": [], "pred_path": [],
                "cited": [], "assets_investigated": 0, "steps": 0}
    dist = upstream_closure(ctx.graph, target)
    D = si.get("period_end")
    signals: dict[str, list[tuple[float, str, str]]] = {}
    for c in ctx.commits:
        recent = bool(D and c.get("date") and 0 <= (_d(D) - _d(c["date"][:10])).days <= 2)
        for f in c["files"]:
            a = f.get("asset_key")
            if a in dist and recent:
                cat = "transformation_logic"
                if f.get("before") and f.get("after"):
                    ch = diff_sql(f["before"], f["after"])
                    if ch:
                        cat = CHANGE_CATEGORY.get(ch[0].change_type, "transformation_logic")
                signals.setdefault(a, []).append((2.0, cat, f"commit:{c['sha']}"))
    for r in ctx.runs:
        if r.get("asset_key") in dist and r.get("state") in ("FAIL", "ABORT"):
            signals.setdefault(r["asset_key"], []).append((3.0, "pipeline_failure", f"run:{r['asset_key']}"))
    for t in ctx.dq_results:
        if t.get("asset_key") in dist and t.get("status") == "fail":
            n = t.get("test", "")
            cat = "duplicate_records" if n.startswith("unique") else "missing_data" if "row_count" in n else "schema_change"
            signals.setdefault(t["asset_key"], []).append((1.0, cat, f"dq:{n}"))
    by_asset: dict[str, list[dict]] = {}
    for s in ctx.schema_snapshots:
        by_asset.setdefault(s["asset_key"], []).append(s)
    for a, snaps in by_asset.items():
        if a not in dist or len(snaps) < 2:
            continue
        snaps.sort(key=lambda s: s.get("captured_at") or "")
        p = {c["name"]: c.get("type") for c in snaps[-2]["columns"]}
        q = {c["name"]: c.get("type") for c in snaps[-1]["columns"]}
        if any(p.get(k) not in (None, v) for k, v in q.items()):
            signals.setdefault(a, []).append((2.0, "schema_change", f"schema:{a}"))
    if not signals:
        return {"pred_asset": None, "pred_category": None, "conclusion": "inconclusive", "top3": [], "pred_path": [],
                "cited": [], "assets_investigated": len(dist), "steps": 0}
    ranked = sorted(signals, key=lambda a: (-sum(s[0] for s in signals[a]), dist[a]))
    best = ranked[0]
    cat = max(signals[best], key=lambda s: s[0])[1]
    path = nx.shortest_path(ctx.graph, best, target)
    return {"pred_asset": best, "pred_category": cat, "conclusion": "strongly_supported", "top3": ranked[:3],
            "pred_path": path, "cited": [s[2] for s in signals[best]], "assets_investigated": len(dist), "steps": 0}


def _d(s: str):
    import datetime as dt
    return dt.date.fromisoformat(s[:10])


def _agent_run(ctx: PipelineContext, incident: dict, overrides: dict, use_llm: bool) -> dict:
    cfg = InvestigationConfig(use_llm=use_llm, **overrides)
    ctx.executor.records.clear()
    st = run_investigation(ctx, incident, cfg)
    r = st["report"]
    rc = r["root_cause"]
    inconclusive = r["conclusion"] == "inconclusive" or rc is None
    hyps = [h for h in r["hypotheses"] if h["category"] != "business_change"]
    top3, seen = [], set()
    for h in hyps:
        if h["asset_key"] and h["asset_key"] not in seen and h["status"] != "rejected":
            seen.add(h["asset_key"])
            top3.append(h["asset_key"])
    cited = [] if inconclusive else sorted({s["evidence_id"] for s in rc["supporting"]
                                             if s.get("evidence_id") and s["evidence_id"].startswith(ARTIFACT_PREFIXES)})
    executed = sum(1 for q in r["diagnostic_queries"] if q["validation_status"] == "accepted")
    return {"pred_asset": None if inconclusive else rc["asset_key"],
            "pred_category": "no_technical_fault" if inconclusive else rc["category"],
            "conclusion": r["conclusion"], "top3": top3[:3],
            "pred_path": [] if inconclusive else r["affected_components"]["propagation_path"], "cited": cited,
            "assets_investigated": len(st["investigation"]["assets_examined"]),
            "steps": executed + (1 if st["investigation"]["retrieved"] is not None and ctx.retriever else 0),
            "rejected_queries": sum(1 for q in r["diagnostic_queries"] if q["validation_status"] == "rejected")}


# ============================================================================ metrics

def score_run(pred: dict, gt: GroundTruth) -> dict:
    is_control = gt.root_asset is None
    pred_asset = pred.get("pred_asset")
    pred_cat = pred.get("pred_category") or ("no_technical_fault" if pred_asset is None else None)
    if is_control:
        asset_ok = pred_asset is None
        cat_ok = pred_asset is None
    else:
        asset_ok = pred_asset == gt.root_asset
        cat_ok = pred_cat == gt.root_category
    correct = asset_ok and cat_ok
    confident = pred.get("conclusion") in ("confirmed", "strongly_supported") and pred_asset is not None
    m = {"correct": correct, "asset_correct": asset_ok, "category_correct": cat_ok,
         "top3_asset": (gt.root_asset in pred.get("top3", [])) if not is_control else asset_ok,
         "false_diagnosis": confident and not correct, "control": is_control,
         "assets_investigated": pred.get("assets_investigated", 0), "steps": pred.get("steps", 0)}
    if not is_control:
        P, T = set(pred.get("pred_path") or []), set(gt.propagation_path)
        m["path_precision"] = len(P & T) / len(P) if P else 0.0
        m["path_recall"] = len(P & T) / len(T) if T else None
    C, R = set(pred.get("cited") or []), set(gt.relevant_evidence)
    if C:
        m["evidence_precision"] = len(C & R) / len(C)
    if R:
        m["evidence_recall"] = len(C & R) / len(R)
    return m


def summarise(runs: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for mode in dict.fromkeys(r["mode"] for r in runs):
        rs = [r for r in runs if r["mode"] == mode and not r.get("error")]
        if not rs:
            continue
        ms = [r["metrics"] for r in rs]
        fault = [m for m in ms if not m["control"]]
        mean = lambda xs: round(statistics.mean(xs), 4) if xs else None  # noqa: E731
        out[mode] = {
            "label": MODE_LABELS.get(mode, mode), "n_scenarios": len(ms), "n_fault": len(fault), "n_control": len(ms) - len(fault),
            "localization_accuracy": mean([float(m["correct"]) for m in ms]),
            "fault_localization_accuracy": mean([float(m["correct"]) for m in fault]),
            "asset_accuracy": mean([float(m["asset_correct"]) for m in fault]),
            "top3_asset_accuracy": mean([float(m["top3_asset"]) for m in fault]),
            "control_correct_rate": mean([float(m["correct"]) for m in ms if m["control"]]),
            "path_precision": mean([m["path_precision"] for m in fault]),
            "path_recall": mean([m["path_recall"] for m in fault if m.get("path_recall") is not None]),
            "evidence_precision": mean([m["evidence_precision"] for m in ms if "evidence_precision" in m]),
            "evidence_recall": mean([m["evidence_recall"] for m in ms if "evidence_recall" in m]),
            "false_diagnosis_rate": mean([float(m["false_diagnosis"]) for m in ms]),
            "mean_assets_investigated": mean([m["assets_investigated"] for m in ms]),
            "mean_diagnostic_steps": mean([m["steps"] for m in ms]),
            "mean_latency_ms": mean([r["latency_ms"] for r in rs]),
            "median_latency_ms": round(statistics.median([r["latency_ms"] for r in rs]), 2),
            "errors": sum(1 for r in runs if r["mode"] == mode and r.get("error")),
        }
    return out


# ============================================================================ runner

def run_experiment(modes: list[str], scenario_ids: list[str], embedder: Embedder, llm: LLMClient | None,
                   progress: Callable[[dict], None] | None = None) -> list[dict]:
    runs: list[dict] = []
    total = len(modes) * len(scenario_ids)
    done = 0
    for sid in scenario_ids:
        sb = load_or_build(sid)
        bundle = bundle_from_directory(sb.root)
        chunks = chunks_from_bundle(bundle)
        ctx = context_from_bundle(bundle, sb.warehouse_path, embedder, llm, name=sid, chunks=chunks)
        for mode in modes:
            ctx._col_cache = {}  # no cache sharing between modes: fair latency / step counts
            ctx.executor._tables = None
            t0 = time.perf_counter()
            rec = {"mode": mode, "scenario_id": sid, "suite": sb.spec.suite, "fault_type": sb.ground_truth.fault_type,
                   "expected_asset": sb.ground_truth.root_asset}
            try:
                if mode in ("vector_rag", "hybrid_rag"):
                    pred = _rag_baseline(ctx, sb.incident, mode, llm)
                elif mode == "graph_only":
                    pred = _graph_baseline(ctx, sb.incident)
                elif mode in AGENT_MODES:
                    pred = _agent_run(ctx, sb.incident, AGENT_MODES[mode], use_llm=bool(llm and llm.enabled))
                else:
                    raise ValueError(f"unknown mode {mode}")
                rec.update(pred_asset=pred["pred_asset"], pred_category=pred["pred_category"], conclusion=pred["conclusion"],
                           metrics=score_run(pred, sb.ground_truth), detail={"top3": pred["top3"], "path": pred["pred_path"],
                                                                             "cited": pred["cited"]})
            except Exception as e:  # noqa: BLE001 - a failing run is recorded, not hidden
                log.exception("evaluation run failed: %s/%s", mode, sid)
                rec.update(error=f"{type(e).__name__}: {e}", metrics={}, pred_asset=None, pred_category=None, conclusion=None)
            rec["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            runs.append(rec)
            done += 1
            if progress:
                progress({"done": done, "total": total, "last": rec})
    return runs


def default_scenarios() -> list[str]:
    return [s.id for s in catalog()]
