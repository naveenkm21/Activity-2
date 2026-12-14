# Architecture — Dependency-Aware Multi-Agent RCA for Data Pipelines

This document describes how the system is built and *why* each design decision was made.
It is written for the project team and for examiners who need to verify the research claims.

## 1. Goals and non-goals

**Goal.** Given an incident report about a data pipeline output ("revenue dropped 35%"),
locate the most likely technical root cause, show the evidence for and against each
explanation, and say clearly when the evidence is insufficient.

**Non-goals.** The system never modifies pipelines, SQL, or data. It is diagnostic only.
All diagnostic SQL is read-only and runs on a separate, restricted DuckDB connection.

**Claims we do not make.** This is not the first lineage-based or multi-agent fault
diagnosis system. The contribution is the *integration* of dependency-aware retrieval,
multi-agent evidence correlation and read-only hypothesis validation for incident-specific
diagnosis in data-engineering pipelines, and its *controlled evaluation* against baselines.

## 2. High-level view

```
 Next.js (React, Tailwind, shadcn/ui, React Flow, Recharts)
        │  REST (JSON, Bearer JWT)          SSE-over-fetch (live agent progress)
        ▼
 FastAPI ── api/routes ──► services ──► agents (LangGraph) ──► retrieval / graph / sqlsafety / llm
        │                                   │
        ▼                                   ▼
 PostgreSQL (SQLAlchemy, Alembic)      DuckDB warehouse files (read-only diagnostic connection)
 users, projects, pipelines, assets,   FAISS (in-memory, built from stored chunk embeddings)
 incidents, investigations, evidence,  BM25 (rank-bm25, identifier-aware tokenizer)
 hypotheses, queries, reports, evals
```

## 3. Backend modules (`backend/app`)

| Package | Responsibility |
|---|---|
| `core/` | settings (env-driven), JWT + bcrypt security, logging, error types |
| `db/` | SQLAlchemy models, session factory, portable UUID/JSON types |
| `schemas/` | Pydantic request/response models (no secrets ever serialised) |
| `api/routes/` | thin HTTP layer: auth, dashboard, pipelines, investigations, evidence, reports, evaluation, settings |
| `services/` | business logic: ingestion, chunking, pipeline provisioning, investigation jobs, reports, PDF |
| `graph/` | lineage integration: dbt manifest + OpenLineage + manual edges → reconciled NetworkX DiGraph |
| `retrieval/` | embeddings (BGE-small or hashing fallback), FAISS store, BM25, dependency-aware hybrid ranker |
| `llm/` | provider abstraction (`none`, `ollama`, `openai_compatible`), prompt-injection sanitiser |
| `sqlsafety/` | SQL validator (sqlglot AST, allow-list) + read-only DuckDB executor + audit |
| `agents/` | the five agents, shared state, LangGraph orchestration |
| `evaluation/` | synthetic scenario generator with fault injection, baselines, ablations, metrics |
| `demo/` | builds the reproducible revenue-drop demonstration |

### 3.1 The `PipelineContext` abstraction
Agents never talk to the HTTP layer or the ORM directly. They receive a `PipelineContext`
(graph, asset metadata, artifacts such as git history / logs / schema snapshots / DQ results,
a retriever, the read-only SQL executor and the LLM client). The context is built either from
the database (user investigations) or straight from a scenario bundle (evaluation runs).
This keeps evaluation fast, isolated and reproducible, and guarantees that the *same agent
code* is measured in experiments and used in the product.

## 4. Lineage integration (dbt + OpenLineage)

dbt and OpenLineage do not describe the same thing:

* **dbt manifest** — *declared* transformation dependencies (`depends_on.nodes`), SQL, columns,
  tests, exposures (dashboards). Static; reflects the code at compile time.
* **OpenLineage events** — *observed* runtime inputs/outputs per job run, run state
  (`START`/`COMPLETE`/`FAIL`), timestamps, schema facets. Dynamic; may be incomplete.

`graph/lineage.py` merges both into one directed graph. Each node and edge keeps a
`provenance` list (`dbt`, `openlineage`, `manual`, `upload`). Discrepancies are reported, not
silently resolved: an edge seen only at runtime, an edge declared but never observed, and an
asset whose last run failed or is stale are surfaced as findings by the Dependency Discovery
agent. Asset identity is normalised (`raw.transactions` ≡ `raw_transactions`).

## 5. The five agents

All agents are deterministic, evidence-producing programs. The LLM is an *optional
enhancer* (extraction, extra hypotheses, narrative), never the source of evidence, query
results or scores. Every agent execution records whether an LLM was used.

| # | Agent | Inputs | Core logic | Outputs |
|---|---|---|---|---|
| 1 | Metric Interpreter | incident text, form fields, pipeline metric catalogue | regex/lexicon extraction of metric, direction, magnitude, baseline, dates; category classification; missing-info detection; optional LLM JSON extraction validated against the catalogue | `StructuredIncident` |
| 2 | Dependency Discovery | structured incident, lineage graph | map metric → output asset; upstream closure; source→metric paths; hop distance; downstream impact; lineage discrepancies and run-state anomalies | dependency path, candidate assets, distances |
| 3 | Change Investigation | candidate assets, artifacts, retriever, SQL executor | SQL diff analysis of git commits (predicates, joins, aggregates, dedup); schema snapshot diff; log parsing; DQ test failures; OpenLineage run state; read-only profiling (volume, duplicates, nulls, freshness); hybrid retrieval | findings, each with a source reference |
| 4 | Hypothesis Testing | findings, structured incident | generate competing hypotheses (incl. "genuine business change" null hypothesis); for each, run a *templated* read-only validation query; quantify impact vs. the unexplained gap; mark supported / rejected / unresolved; rank by transparent evidence score | ranked hypotheses + query records |
| 5 | Explanation | everything above | classify conclusion (confirmed / strongly supported / inconclusive); propagation narrative along the dependency path; recommended actions; limitations; optional grounded LLM narrative | persisted report |

### 5.1 Why diagnostic SQL is templated
The LLM never writes SQL that is executed. Validation queries are built from templates whose
slots are filled from *repository evidence* (e.g. the predicate removed in a commit) and from
known asset/column names, then pass the validator. This removes the "LLM executes arbitrary
SQL" risk entirely and makes queries auditable.

### 5.2 Correlation is not causation
A hypothesis is only marked *supported* when an independent data check confirms the
mechanism exists **and** its quantified impact explains a meaningful share of the observed
gap. A successful query is not treated as proof: results are compared against expectations
(e.g. baseline from the previous logic) and the explained fraction is reported.

## 6. Hybrid, dependency-aware retrieval

1. Chunking per type (SQL by statement/CTE with line ranges, logs by line windows, JSON by
   record, text by paragraph). Every chunk records `asset_keys` it mentions.
2. Embeddings: BGE-small-en-v1.5 (384-d, CPU) via sentence-transformers; if unavailable, a
   deterministic feature-hashing embedder (clearly reported in Settings and in results).
3. FAISS `IndexFlatIP` over L2-normalised vectors; BM25 over an identifier-aware tokenizer
   (keeps `fct_revenue`, `order_type`, `SUM(`, error codes intact *and* split).
4. Fusion: Reciprocal Rank Fusion of vector and BM25 ranks.
5. Dependency prior: chunks tied to assets on the incident's upstream lineage are boosted by
   hop distance; chunks tied only to unrelated assets are down-weighted.
6. Retrieved text is untrusted: instruction-like content is flagged and quoted as data.

## 7. Security model

* bcrypt password hashing; short-lived HS256 JWT; every query filtered by owner.
* Upload validation: extension allow-list, size limit, UTF-8 text only, JSON/CSV parse check,
  filename sanitisation, per-owner storage directories.
* SQL safety: single statement, `SELECT`/`WITH` only, no DDL/DML/`PRAGMA`/`ATTACH`/`COPY`/
  `INSTALL`/`LOAD`, function deny-list (`read_csv`, `read_parquet`, `getenv`, …), table
  allow-list = assets of the pipeline, enforced `LIMIT`, DuckDB opened `read_only=True` with
  external access disabled, statement timeout, audit log for accepted *and* rejected queries.
* Secrets only from environment; API key presence is reported as a boolean, never returned.
* Prompt-injection guard on retrieved/uploaded text before it reaches an LLM.

## 8. Execution model

Investigations run in a background worker thread. Every agent transition is persisted
(`agent_executions`), so the SSE stream simply reflects database state: progress shown in the
UI is real, survives a page reload, and an interrupted job is marked failed on restart.

## 9. Evaluation design

See `docs/EVALUATION.md` for scenarios, modes, ablations, metric definitions and
denominators. The dashboard shows only measured results from experiments the user ran.

## 10. Deployment

* Local: `docker compose up` (Postgres + backend + frontend), or run backend with SQLite and
  frontend with `npm run dev` without Docker.
* Cloud: frontend on Vercel (`NEXT_PUBLIC_API_URL`), backend on Render (`DATABASE_URL`,
  `JWT_SECRET`, …), managed PostgreSQL.
