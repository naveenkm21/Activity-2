"""Agent behaviour on controlled scenarios. These assert *mechanisms* (validation, rejection, inconclusive
reporting), not a headline accuracy number."""
import pytest

from app.agents.builders import bundle_from_directory, context_from_bundle
from app.agents.context import InvestigationConfig
from app.agents.orchestrator import run_investigation
from app.evaluation.runner import run_experiment, score_run, summarise
from app.evaluation.scenarios import build_scenario, get_spec
from app.retrieval.embeddings import HashingEmbedder


def _run(tmp_root, sid, **cfg):
    b = build_scenario(get_spec(sid), tmp_root / "scen" / sid)
    ctx = context_from_bundle(bundle_from_directory(b.root), b.warehouse_path, HashingEmbedder(), None)
    events = []
    st = run_investigation(ctx, b.incident, InvestigationConfig(use_llm=False, **cfg), lambda a, e, p=None: events.append((a, e)))
    return b, st, events, ctx


def test_demo_filter_fault_is_confirmed_with_sql_evidence(tmp_root):
    b, st, events, ctx = _run(tmp_root, "filter_change_a")
    r = st["report"]
    assert [e for e in events if e[1] == "complete"] == [(a, "complete") for a in
            ["metric_interpreter", "dependency_discovery", "change_investigation", "hypothesis_testing", "explanation"]]
    si = st["structured_incident"]
    assert si["metric"] == "Revenue" and si["direction"] == "decrease" and si["observation"]["status"] == "ok"
    assert r["conclusion"] == "confirmed" and r["root_cause"]["asset_key"] == "fct_revenue"
    assert r["root_cause"]["category"] == "filter_change"
    assert any(s["kind"] == "git_commit" for s in r["root_cause"]["supporting"])
    assert r["root_cause"]["validation"]["status"] == "confirmed"
    assert all(q["validation_status"] == "accepted" for q in r["diagnostic_queries"])
    # the injected vendor note is flagged, never used as support
    flagged = [x for x in st["investigation"]["retrieved"] if "instruction_like" in x["flags"]]
    for h in r["hypotheses"]:
        assert not any("vendor_notes" in str(s["source"]) for s in h["supporting"])
    assert r["dependency_path"][-1] == "revenue_dashboard"


def test_control_scenario_reports_inconclusive(tmp_root):
    _, st, _, _ = _run(tmp_root, "no_technical_fault_a")
    r = st["report"]
    assert r["conclusion"] == "inconclusive" and r["root_cause"] is None
    neutral = [h for h in r["hypotheses"] if h["category"] == "transformation_logic" and h["asset_key"] == "fct_revenue"]
    assert neutral and neutral[0]["status"] == "rejected"  # the cosmetic commit is tested and rejected


def test_stale_data_detected(tmp_root):
    _, st, _, _ = _run(tmp_root, "pipeline_failure_a")
    r = st["report"]
    assert st["structured_incident"]["observation"]["status"] == "missing_value"
    assert r["root_cause"]["asset_key"] == "agg_daily_revenue" and r["root_cause"]["category"] == "pipeline_failure"


def test_no_validation_ablation_runs_no_hypothesis_queries(tmp_root):
    _, st, _, ctx = _run(tmp_root, "join_change_a", hypothesis_validation=False)
    assert not any(r.agent == "hypothesis_testing" for r in ctx.executor.records)
    assert all(h["validation"]["status"] == "not_run" for h in st["hypotheses"]["hypotheses"])


def test_metrics_definitions():
    from app.evaluation.scenarios import GroundTruth
    gt = GroundTruth("s", "filter_change", "fct", "filter_change", ["fct", "agg", "dash"], ["commit:abc"], "Revenue", "2026-12-10", -35)
    m = score_run({"pred_asset": "fct", "pred_category": "filter_change", "conclusion": "confirmed", "top3": ["fct"],
                   "pred_path": ["fct", "agg", "dash"], "cited": ["commit:abc", "log:x"]}, gt)
    assert m["correct"] and m["path_precision"] == 1 and m["evidence_precision"] == 0.5 and m["evidence_recall"] == 1
    wrong = score_run({"pred_asset": "stg", "pred_category": "filter_change", "conclusion": "confirmed", "top3": [], "pred_path": ["stg"], "cited": []}, gt)
    assert wrong["false_diagnosis"] and wrong["path_precision"] == 0


@pytest.mark.slow
def test_experiment_runner_smoke(tmp_root):
    runs = run_experiment(["graph_only", "full"], ["filter_change_a"], HashingEmbedder(), None)
    s = summarise(runs)
    assert set(s) == {"graph_only", "full"} and s["full"]["n_scenarios"] == 1 and not s["full"]["errors"]
