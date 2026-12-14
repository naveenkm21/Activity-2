# Evaluation methodology

This document defines *how* the framework is evaluated. Measured results are produced by running
experiments (Evaluation page, or `python -m app.evaluation.cli`) and are never hard-coded.

## 1. Research question

> To what extent can dependency-aware retrieval, multi-agent evidence correlation and read-only hypothesis
> validation improve root-cause localization in data engineering pipelines compared with conventional RAG
> and graph-based approaches?

## 2. Benchmark: controlled synthetic incidents

`backend/app/evaluation/scenarios.py` generates each scenario deterministically from a seed. Every scenario
is a *real* DuckDB warehouse (≈11–12k transactions over 28 days, 3 sources, 6 dbt models, 2 dashboards)
plus the artifacts an engineer would have: dbt `manifest.json` and `run_results.json`, OpenLineage events,
git history (full before/after file contents), ingestion and dbt logs, source schema snapshots, a runbook.

A single fault is injected on the incident date (2026-12-10). Earlier partitions are built with the previous
code, emulating an incremental pipeline.

| Fault type | Injected fault | Root asset | Observable effect |
|---|---|---|---|
| `filter_change` | new `WHERE` predicate in `fct_revenue` excludes valid orders | `fct_revenue` | revenue ≈ −32…−36% |
| `join_change` | `LEFT JOIN` → `INNER JOIN` to a dimension missing guest customers | `fct_revenue` | revenue ≈ −22…−37% |
| `aggregation_change` | `SUM(revenue)` → `AVG(revenue)` in `agg_daily_revenue` | `agg_daily_revenue` | revenue ≈ −99.7% |
| `duplicate_records` | de-dup removed from `stg_transactions` while upstream re-delivers a partition | `stg_transactions` | revenue ≈ +24…+34% |
| `missing_data` | 1–2 of 5 ingestion partitions skipped | `raw_transactions` | revenue ≈ −39…−41% |
| `schema_change` | source switches amounts to minor units (cents) | `raw_transactions` | revenue ≈ ×100 |
| `pipeline_failure` | `agg_daily_revenue` run fails (OOM); partition never written | `agg_daily_revenue` | metric missing (stale) |
| `no_technical_fault` (control) | genuine volume decline in the source; a cosmetic commit ships the same day | — | revenue ≈ −35% |

**Distractors in every scenario:** an old commit on the faulty model (20 days earlier), a same-week commit on a
downstream model (`agg_marketing_roi`), a docs-only commit, a benign warning in the ingestion log, a failing
test on an unrelated model, an additive schema change on an unrelated source, an OpenLineage instrumentation
gap (one declared edge never observed) and an extra runtime-only landing node. Scenario `filter_change_a`
also contains an untrusted vendor note with a prompt-injection attempt.

**Suites.**
* **Suite A** (16 scenarios): 8 fault types × 2 seeds/variants.
* **Suite B** (8 scenarios): the same fault types, plus a *semantically neutral* change (e.g.
  `lower(trim(status))` → `trim(lower(status))`) deployed the same day on another upstream model. This tests
  whether a method can discriminate between concurrent changes, which are common in practice.

**Ground truth** (`ground_truth.json` per scenario): root asset, fault category, propagation path
(root → … → dashboard) and the set of relevant evidence ids (e.g. `commit:<sha>`, `log:ingestion.log`,
`dq:<test>`, `schema:<asset>`, `run:<asset>`).

### Threats to validity (state these in the thesis)
* The scenarios and the detectors were designed by the same team. Results on this benchmark are
  **in-distribution** and do not demonstrate generalisation to real pipelines.
* Fault magnitudes are large relative to day-to-day noise (CV ≈ 3–5%); subtle faults are not covered.
* One pipeline topology (9–10 nodes). Larger graphs would stress the dependency prior more.
* Baselines are deterministic implementations (no LLM) unless an LLM provider is configured; an LLM-based
  RAG baseline may perform differently. Run with an LLM and report both.
* The architecture is open to a larger benchmark: add a `ScenarioSpec` or load external bundles through
  `bundle_from_directory` with the same `ground_truth.json` schema.

## 3. Compared methods

| Mode | Description |
|---|---|
| `vector_rag` | Conventional RAG: FAISS top-5 over all chunks for the incident text; asset = rank-weighted vote of assets mentioned in retrieved chunks; category = lexical vote. Optional LLM picks asset/category from the retrieved context. |
| `hybrid_rag` | As above with BM25 + vector Reciprocal Rank Fusion. No dependency prior. |
| `graph_only` | Lineage graph + metadata signals only (failed runs, commits within 2 days, failing tests, schema type changes) on the metric's upstream; rank by signal weight, then proximity. No retrieval, no data queries. |
| `multi_agent_no_dependency` | The five agents with the dependency graph disabled: all assets are candidates, no lineage-based retrieval prior, no propagation analysis. |
| `full` | Proposed framework. |
| `ablation_no_dependency_retrieval` | Full, but retrieval without the dependency prior (graph still scopes the investigation). |
| `ablation_no_correlation` | Full, but each finding forms its own hypothesis; no cross-source / cross-asset evidence attachment. |
| `ablation_no_validation` | Full, but no hypothesis validation queries; ranking by evidence score only. |

## 4. Metrics and denominators

Let *S* be the evaluated scenarios, *F ⊆ S* the fault scenarios and *C = S \ F* the controls.

| Metric | Definition | Denominator |
|---|---|---|
| **Localization accuracy** | fault scenario: predicted root asset = true asset **and** predicted category = true category; control: system reports no technical root cause | \|S\| |
| Fault localization accuracy | as above, faults only | \|F\| |
| Asset accuracy (top-1) | predicted root asset = true asset | \|F\| |
| Top-3 asset accuracy | true asset among the first 3 distinct non-rejected candidate assets | \|F\| |
| Control correct rate | control reported as "no technical root cause" | \|C\| |
| **Dependency-path precision** | \|P ∩ T\| / \|P\|, P = predicted propagation path (root → metric), T = true path; P = ∅ counts as 0 | \|F\| |
| Dependency-path recall | \|P ∩ T\| / \|T\| | \|F\| |
| **Evidence precision** | \|E ∩ R\| / \|E\|, E = artifact evidence ids cited for the top diagnosis (RAG: ids of the top-5 chunks), R = relevant ids | scenarios with \|E\| > 0 |
| **Evidence recall** | \|E ∩ R\| / \|R\| | scenarios with \|R\| > 0 |
| **False diagnosis rate** | system states a root cause with conclusion *confirmed* or *strongly supported* and it is wrong (on controls: any confident diagnosis) | \|S\| |
| Assets investigated | assets the method examined (agents: assets with any evidence collected or profiled) | mean over \|S\| |
| Diagnostic steps | accepted read-only queries + retrieval calls | mean over \|S\| |
| Latency | wall-clock time per scenario and mode, excluding one-off scenario build and chunk embedding | mean / median over \|S\| |

An *inconclusive* answer on a fault scenario is counted as incorrect but **not** as a false diagnosis.

## 5. Running experiments

* UI: Evaluation → *New experiment*, choose modes and scenarios, optionally enable the LLM.
* CLI (writes JSON to `backend/data/experiments/`):
  ```
  cd backend
  python -m app.evaluation.cli --modes all --scenarios all --out results.json
  ```
Record the environment the run reports (embedder, LLM, Python, platform) with every result table.

## 6. Measured results (preliminary)

Run on **2026-12-14** from the Evaluation page, with embeddings **bge-small-en-v1.5** (CPU), **no LLM**, Python 3.13.1, Windows 11, on a laptop CPU. Suite A has 16 scenarios: 14 with a fault and 2 controls. Percentages are over the denominators defined in section 4, and latency is the mean per scenario.

| Method | Loc. acc. (n=16) | Fault scen. (n=14) | Controls (n=2) | Top-3 asset | Path recall | Evid. P | Evid. R | False diag. | Steps | Latency ms |
|---|---|---|---|---|---|---|---|---|---|---|
| Conventional vector RAG | 0.0% | 0.0% | 0.0% | 57.1% | 25.9% | 5.6% | 28.6% | 100.0% | 1 | 64 |
| Hybrid RAG (BM25 + vector) | 0.0% | 0.0% | 0.0% | 57.1% | 25.9% | 3.1% | 14.3% | 100.0% | 1 | 59 |
| Graph-only dependency analysis | 87.5% | 100.0% | 0.0% | 100.0% | 100.0% | 87.5% | 71.4% | 12.5% | 0 | 4 |
| Multi-agent without dependency-aware retrieval | 87.5% | 100.0% | 0.0% | 100.0% | 33.1% | 76.2% | 90.5% | 12.5% | 23 | 2,478 |
| **Proposed framework (full)** | **100.0%** | **100.0%** | **100.0%** | 100.0% | 100.0% | 70.5% | 100.0% | **0.0%** | 11 | 1,216 |
| Ablation: no dependency-aware retrieval | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 77.6% | 100.0% | 0.0% | 11 | 1,237 |
| Ablation: no evidence correlation | 87.5% | 100.0% | 0.0% | 100.0% | 100.0% | 87.5% | 66.7% | 12.5% | 11 | 1,228 |
| Ablation: no hypothesis validation | 87.5% | 85.7% | 100.0% | 100.0% | 100.0% | 70.5% | 95.2% | 12.5% | 8 | 888 |

How to read these numbers:

* **Small n.** There are 16 scenarios and only 2 controls, so one scenario moves an accuracy by 6.25 points and one control by 50 points. Confidence intervals would be wide. Do not report these as general accuracy figures.
* **The single-fault suite is easy for lineage.** Graph-only analysis localises every fault scenario. In Suite A the full framework's advantage comes entirely from the controls, where it correctly reports "no technical fault", and from the absence of false diagnoses. Suite B, which adds concurrent harmless changes, is the harder test and should be run and reported separately.
* **Dependency-aware retrieval showed no measurable effect** on localisation in this benchmark: the full framework and its ablation score the same. This is a null result and should be reported as one.
* **Evidence precision of the full framework (70.5%) is lower than graph-only (87.5%)**, because it cites more supporting items (for example retrieved documents and profiles). Evidence recall is higher.
* **Latency** is measured on one machine and includes the validation queries. It is useful only for comparing methods within this run.
* The RAG baselines name a plausible asset among their top 3 in 57% of fault scenarios, but they mis-categorise the fault. Their "confident" answers therefore all count as false diagnoses under the definition in section 4.
