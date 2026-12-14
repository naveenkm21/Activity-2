"""Agent 5 — Explanation.

Builds the final report from the other agents' structured outputs. Nothing in the report is invented:
every claim is traceable to a finding, a hypothesis validation, or a recorded diagnostic query.
An optional LLM narrative is generated from those facts only and is labelled as such.
"""
from __future__ import annotations

from app.agents.context import CATEGORIES, Emitter, InvestigationConfig, PipelineContext
from app.llm.provider import LLMError

NAME = "explanation"

CONCLUSION_LABELS = {
    "confirmed": "Root cause confirmed by evidence and validation",
    "strongly_supported": "Root cause strongly supported (not fully verified)",
    "inconclusive": "Root cause could not be conclusively identified",
}

ARTIFACT_KINDS = {"git_commit", "schema_snapshot", "dq_test", "log", "openlineage_run"}


def explain(ctx: PipelineContext, incident: dict, si: dict, dep: dict, inv: dict, hyp: dict,
            config: InvestigationConfig, emit: Emitter) -> dict:
    hyps = hyp["hypotheses"]
    top = hyps[0] if hyps else None
    technical = [h for h in hyps if h["category"] != "business_change"]
    supported = [h for h in technical if h["status"] == "supported"]
    root = supported[0] if supported else None

    if root:
        has_artifact = any(s["kind"] in ARTIFACT_KINDS for s in root["supporting"])
        ef = root["explained_fraction"]
        conclusion = "confirmed" if has_artifact and (ef is None or ef >= 0.6) and root["validation"]["status"] == "confirmed" \
            else "strongly_supported"
    elif not config.hypothesis_validation and technical:
        cand = max(technical, key=lambda h: h["score"])
        if cand["score"] >= 3:
            root, conclusion = cand, "strongly_supported"
        else:
            conclusion = "inconclusive"
    else:
        conclusion = "inconclusive"

    obs = si.get("observation") or {}
    path_to_metric = _propagation_path(ctx, dep, root["asset_key"] if root else None)
    propagation = _propagation_steps(ctx, path_to_metric, inv.get("profiles") or {}, obs)
    business = next((h for h in hyps if h["category"] == "business_change"), None)

    if root:
        headline = (f"{CATEGORIES.get(root['category'], root['category'])} in "
                    f"{ctx.asset(root['asset_key']).get('name', root['asset_key'])} ({root['asset_key']})")
    elif business and business["validation"]["status"] == "inconclusive" and not any(h["status"] == "supported" for h in technical):
        headline = "No technical root cause found; the change is already present in the source data"
    else:
        headline = "Root cause could not be conclusively identified"

    queries = [r.to_dict() for r in (ctx.executor.records if ctx.executor else [])]
    report = {
        "headline": headline,
        "conclusion": conclusion,
        "conclusion_label": CONCLUSION_LABELS[conclusion],
        "incident_summary": _incident_summary(incident, si),
        "structured_incident": {k: v for k, v in si.items() if not k.startswith("_")},
        "metric_observation": obs or None,
        "root_cause": _hyp_view(root) if root else None,
        "hypotheses": [_hyp_view(h) for h in hyps],
        "findings_by_class": _classify(hyps, root, conclusion),
        "affected_components": {"root": root["asset_key"] if root else None, "propagation_path": path_to_metric,
                                "downstream_impact": dep.get("downstream_impact") or [],
                                "investigated": inv.get("assets_examined") or []},
        "dependency_path": dep.get("primary_path") or [],
        "propagation": propagation,
        "diagnostic_queries": queries,
        "recommended_actions": _actions(root, conclusion, business),
        "limitations": _limitations(ctx, si, dep, inv, config, conclusion),
        "uncertainty": _uncertainty(root, conclusion, hyps),
        "generated_with": {"llm": ctx.llm.label if (ctx.llm and config.use_llm) else "none",
                           "config": config.to_dict()},
        "llm_narrative": None,
    }
    if config.use_llm and ctx.llm and ctx.llm.enabled:
        try:
            facts = {"headline": headline, "conclusion": report["conclusion_label"], "metric": si.get("metric"),
                     "observed_change_pct": obs.get("measured_change_pct"),
                     "root_cause": report["root_cause"] and {k: report["root_cause"][k] for k in ("title", "description", "status")},
                     "propagation": [p["text"] for p in propagation], "actions": report["recommended_actions"][:4]}
            report["llm_narrative"] = ctx.llm.chat(
                "Write a concise (max 150 words) incident explanation for data engineers using ONLY the facts given. "
                "Do not add numbers, causes or certainty that are not in the facts. If the conclusion is inconclusive, say so.",
                str(facts), max_tokens=350).strip()
            emit(NAME, "log", {"message": f"LLM narrative generated ({ctx.llm.label}); labelled as model-generated"})
        except LLMError as e:
            emit(NAME, "log", {"message": f"LLM narrative unavailable: {e}"})
    emit(NAME, "log", {"message": f"Conclusion: {conclusion} — {headline}"})
    return report


def _incident_summary(incident: dict, si: dict) -> str:
    obs = si.get("observation") or {}
    s = f"{incident.get('title', '').strip()}. Reported: {si.get('symptom', '').lower()} of {si.get('metric') or 'an unidentified metric'}"
    if si.get("reported_change_pct") is not None:
        s += f" ({si['reported_change_pct']:+.0f}%)"
    if obs.get("status") == "ok":
        s += (f". Measured in {obs['asset']}.{obs['column']}: {obs['value']:,.2f} on {obs['date']} vs "
              f"{obs['baseline_value']:,.2f} baseline ({obs['measured_change_pct']:+.1f}%)")
    elif obs.get("status") == "missing_value":
        s += f". Measured: no value for {obs['date']} in {obs['asset']} (latest: {obs.get('latest_date')})"
    return s + "."


def _hyp_view(h: dict) -> dict:
    return {k: h.get(k) for k in ("key", "rank", "category", "asset_key", "title", "description", "status", "score",
                                  "explained_fraction", "supporting", "contradicting", "validation", "score_breakdown",
                                  "llm_proposed")} | {"category_label": CATEGORIES.get(h["category"], h["category"])}


def _propagation_path(ctx: PipelineContext, dep: dict, root: str | None) -> list[str]:
    path = dep.get("primary_path") or []
    if root and root in path:
        return path[path.index(root):]
    if root:
        import networkx as nx
        target = dep.get("target")
        if target and root in ctx.graph and target in ctx.graph and nx.has_path(ctx.graph, root, target):
            return nx.shortest_path(ctx.graph, root, target)
        return [root]
    return []


def _propagation_steps(ctx: PipelineContext, path: list[str], profiles: dict, obs: dict) -> list[dict]:
    steps = []
    for i, a in enumerate(path):
        p = profiles.get(a)
        name = ctx.asset(a).get("name", a)
        if p and not p.get("present_today"):
            text = f"{name} ({a}) has no data for the incident date"
        elif p and p.get("measure_ratio") is not None:
            text = f"{name} ({a}): {p['measure']} {(p['measure_ratio'] - 1) * 100:+.1f}% vs median of prior days" + \
                   (f", rows {(p['rows_ratio'] - 1) * 100:+.1f}%" if p.get("rows_ratio") is not None else "")
        elif p and p.get("rows_ratio") is not None:
            text = f"{name} ({a}): rows {(p['rows_ratio'] - 1) * 100:+.1f}% vs median of prior days"
        elif ctx.asset(a).get("asset_type") == "dashboard":
            text = f"{name} displays the affected metric" + (
                f" ({obs['measured_change_pct']:+.1f}% measured)" if obs.get("measured_change_pct") is not None else "")
        else:
            text = f"{name} ({a}) consumes the output of the previous step (not profiled)"
        steps.append({"asset": a, "name": name, "step": i + 1, "text": text, "profile": p and {k: p.get(k) for k in (
            "rows_today", "rows_baseline", "rows_ratio", "measure", "measure_today", "measure_baseline", "measure_ratio")}})
    return steps


def _classify(hyps: list[dict], root: dict | None, conclusion: str) -> dict:
    out = {"confirmed": [], "strongly_supported": [], "unverified": [], "rejected": []}
    for h in hyps:
        item = {"key": h["key"], "title": h["title"], "summary": h["validation"]["summary"] or h["description"]}
        if h["status"] == "supported":
            out["confirmed" if (root and h["key"] == root["key"] and conclusion == "confirmed") else "strongly_supported"].append(item)
        elif h["status"] == "rejected":
            out["rejected"].append(item)
        else:
            out["unverified"].append(item)
    return out


def _actions(root: dict | None, conclusion: str, business: dict | None) -> list[str]:
    a: list[str] = []
    if root:
        asset = root["asset_key"]
        commit = next((s["source"].get("ref") for s in root["supporting"] if s["kind"] == "git_commit"), None)
        path = next((s["source"].get("location") for s in root["supporting"] if s["kind"] == "git_commit"), None)
        cat = root["category"]
        if commit and cat in ("filter_change", "join_change", "aggregation_change", "transformation_logic", "duplicate_records"):
            a.append(f"Review and revert or correct commit {commit[:10]} in {path or asset} (owner review required).")
            a.append(f"After the fix, backfill the affected partitions of {asset} and every downstream model on the propagation path.")
        if cat == "filter_change":
            a.append(f"Confirm the intended business rule with the metric owner; add a test asserting {asset} row count tracks its input.")
        if cat == "join_change":
            a.append(f"Use a LEFT JOIN or ensure the dimension is complete; add a relationships/row-count test on {asset}.")
        if cat == "aggregation_change":
            a.append(f"Restore the documented aggregation for the metric and add a reconciliation test against {asset}'s input.")
        if cat == "duplicate_records":
            a.append(f"Restore de-duplication on the business key in {asset}; keep the uniqueness test blocking.")
        if cat == "missing_data":
            a.append(f"Re-run ingestion for the missing partitions of {asset}, then rebuild downstream models.")
            a.append("Make the ingestion job fail (not continue) on partial loads; alert on the row-count test.")
        if cat == "schema_change":
            a.append(f"Agree the source contract change with the producer; convert units/types in the staging model for {asset}.")
            a.append("Add schema-contract enforcement so type changes fail the load instead of propagating.")
        if cat == "pipeline_failure":
            a.append(f"Investigate the failed run of {asset} (see run error), re-run it and verify the dashboard refreshes.")
            a.append("Mark the dashboard as stale automatically when its upstream model is older than expected.")
    if conclusion == "inconclusive":
        a.append("Collect more evidence: upload recent code changes, ingestion/run logs and schema snapshots for the upstream assets.")
        if business and business["validation"]["status"] == "inconclusive":
            a.append("Confirm with the business owner whether the source-level change reflects real activity.")
    if conclusion == "strongly_supported":
        a.append("Verify the leading hypothesis manually before acting; it is not fully confirmed by validation.")
    a.append("These are recommendations only: the system made no changes to pipelines, code or data.")
    return a


def _limitations(ctx: PipelineContext, si: dict, dep: dict, inv: dict, config: InvestigationConfig, conclusion: str) -> list[str]:
    out = []
    if si.get("missing_information"):
        out.append("Missing incident information: " + "; ".join(si["missing_information"]) + ".")
    if not (ctx.executor and ctx.executor.available):
        out.append("No warehouse connection: hypotheses could not be validated with data.")
    if not config.hypothesis_validation:
        out.append("Hypothesis validation was disabled for this run (ablation); results are unverified.")
    if not dep.get("enabled"):
        out.append("Dependency graph disabled for this run: scope was not restricted to the metric's lineage.")
    if not ctx.commits:
        out.append("No code history was available.")
    if not ctx.logs:
        out.append("No execution logs were available.")
    if any(f["finding_type"] == "lineage_discrepancy" for f in dep.get("findings") or []):
        out.append("dbt and OpenLineage lineage disagree for some edges (see Dependency Discovery); the union was used.")
    flagged = [r for r in inv.get("retrieved") or [] if "instruction_like" in r.get("flags", [])]
    if flagged:
        out.append(f"{len(flagged)} retrieved document(s) contained instruction-like text and were treated as untrusted data.")
    out.append("Counterfactual checks re-evaluate a single model version change on current upstream data; interacting "
               "changes in several models may not be separated.")
    if conclusion != "confirmed":
        out.append("Correlation between a change and the incident is not proof of causation.")
    return out


def _uncertainty(root: dict | None, conclusion: str, hyps: list[dict]) -> str:
    if conclusion == "inconclusive":
        return ("The evidence does not support any technical root cause strongly enough. No hypothesis was confirmed "
                "by validation with sufficient explanatory power; see unverified possibilities.")
    others = [h for h in hyps if h is not root and h["status"] == "supported"]
    msg = (f"The leading cause was validated with read-only queries" if root and root["validation"]["status"] == "confirmed"
           else "The leading cause was not validated with data")
    if root and root["explained_fraction"] is not None:
        msg += f" and accounts for about {root['explained_fraction']:.0%} of the measured change"
    msg += "."
    if others:
        msg += f" {len(others)} other hypothesis(es) are also supported and may contribute."
    return msg
