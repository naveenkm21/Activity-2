"""LangGraph orchestration of the five agents.

  metric_interpreter → dependency_discovery → change_investigation → hypothesis_testing → explanation

Non-serialisable runtime objects (graph, retriever, executor, LLM) live in the PipelineContext captured by
the node closures; the LangGraph state carries only JSON-able agent outputs, so it can be persisted.
Each node reports start/finish/progress through `emit`, which the service layer writes to the database.
"""
from __future__ import annotations

import time
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.agents import change_investigation, dependency_discovery, explanation, hypothesis_testing, metric_interpreter
from app.agents.context import Emitter, InvestigationConfig, PipelineContext, null_emitter


class InvestigationState(TypedDict, total=False):
    incident: dict
    structured_incident: dict
    dependency: dict
    investigation: dict
    hypotheses: dict
    report: dict
    timings: dict


def build_graph(ctx: PipelineContext, config: InvestigationConfig, emit: Emitter):
    def wrap(name: str, fn):
        def node(state: InvestigationState) -> dict[str, Any]:
            emit(name, "start", None)
            t0 = time.perf_counter()
            try:
                update = fn(state)
            except Exception as e:
                emit(name, "fail", {"error": f"{type(e).__name__}: {e}"})
                raise
            ms = round((time.perf_counter() - t0) * 1000, 1)
            timings = dict(state.get("timings") or {})
            timings[name] = ms
            update["timings"] = timings
            key = next(k for k in update if k != "timings")
            emit(name, "complete", {"duration_ms": ms, "output_key": key, "output": update[key]})
            return update
        return node

    def n_interpret(s: InvestigationState) -> dict:
        si = metric_interpreter.interpret(ctx, s["incident"], use_llm=config.use_llm, emit=emit)
        si["_raw_text"] = f"{s['incident'].get('title', '')} {s['incident'].get('description', '')}"
        return {"structured_incident": si}

    def n_discover(s: InvestigationState) -> dict:
        return {"dependency": dependency_discovery.discover(ctx, s["structured_incident"], config, emit)}

    def n_investigate(s: InvestigationState) -> dict:
        return {"investigation": change_investigation.investigate(ctx, s["structured_incident"], s["dependency"], config, emit)}

    def n_test(s: InvestigationState) -> dict:
        return {"hypotheses": hypothesis_testing.test_hypotheses(ctx, s["structured_incident"], s["dependency"],
                                                                 s["investigation"], config, emit)}

    def n_explain(s: InvestigationState) -> dict:
        return {"report": explanation.explain(ctx, s["incident"], s["structured_incident"], s["dependency"],
                                              s["investigation"], s["hypotheses"], config, emit)}

    g = StateGraph(InvestigationState)
    g.add_node("metric_interpreter", wrap("metric_interpreter", n_interpret))
    g.add_node("dependency_discovery", wrap("dependency_discovery", n_discover))
    g.add_node("change_investigation", wrap("change_investigation", n_investigate))
    g.add_node("hypothesis_testing", wrap("hypothesis_testing", n_test))
    g.add_node("explanation", wrap("explanation", n_explain))
    g.set_entry_point("metric_interpreter")
    g.add_edge("metric_interpreter", "dependency_discovery")
    g.add_edge("dependency_discovery", "change_investigation")
    g.add_edge("change_investigation", "hypothesis_testing")
    g.add_edge("hypothesis_testing", "explanation")
    g.add_edge("explanation", END)
    return g.compile()


def run_investigation(ctx: PipelineContext, incident: dict, config: InvestigationConfig | None = None,
                      emit: Emitter = null_emitter) -> InvestigationState:
    config = config or InvestigationConfig()
    app = build_graph(ctx, config, emit)
    return app.invoke({"incident": incident, "timings": {}})
