"""Command-line experiment runner.

    python -m app.evaluation.cli --modes all --scenarios all --out data/experiments/run.json
    python -m app.evaluation.cli --modes full,graph_only --scenarios suite:B
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path

from app.evaluation.runner import ALL_MODES, run_experiment, summarise
from app.evaluation.scenarios import catalog
from app.llm.provider import get_llm
from app.retrieval.embeddings import get_embedder


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--modes", default="all")
    ap.add_argument("--scenarios", default="all", help="all | suite:A | suite:B | comma-separated ids")
    ap.add_argument("--llm", action="store_true", help="use the configured LLM provider")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    modes = ALL_MODES if a.modes == "all" else a.modes.split(",")
    specs = catalog()
    if a.scenarios == "all":
        sids = [s.id for s in specs]
    elif a.scenarios.startswith("suite:"):
        sids = [s.id for s in specs if s.suite == a.scenarios.split(":", 1)[1]]
    else:
        sids = a.scenarios.split(",")
    emb = get_embedder()
    llm = get_llm() if a.llm else None
    t0 = time.time()
    runs = run_experiment(modes, sids, emb, llm, lambda p: print(f"\r{p['done']}/{p['total']}", end="", flush=True))
    print()
    result = {"environment": {"embedder": emb.name, "llm": llm.label if llm else "none", "python": platform.python_version(),
                              "platform": platform.platform(terse=True), "seconds": round(time.time() - t0, 1)},
              "overall": summarise(runs),
              "by_suite": {s: summarise([r for r in runs if r.get("suite") == s]) for s in sorted({r.get("suite") for r in runs})},
              "runs": runs}
    cols = ["localization_accuracy", "fault_localization_accuracy", "control_correct_rate", "path_precision", "evidence_precision",
            "evidence_recall", "false_diagnosis_rate", "mean_assets_investigated", "mean_diagnostic_steps", "median_latency_ms"]
    for scope, summ in [("overall", result["overall"]), *[(f"suite {k}", v) for k, v in result["by_suite"].items()]]:
        print(f"\n== {scope} ({result['environment']['embedder']}, llm={result['environment']['llm']})")
        print("mode".ljust(34) + "".join(c[:12].rjust(13) for c in cols))
        for m, v in summ.items():
            print(m.ljust(34) + "".join(str(v[c]).rjust(13) for c in cols))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
        print(f"\nwritten to {a.out}")


if __name__ == "__main__":
    main()
