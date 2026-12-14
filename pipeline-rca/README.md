# PipelineRCA

**An AI-based multi-agent framework for dependency-aware root cause analysis in data engineering pipelines.**

When a business metric such as daily revenue changes unexpectedly, PipelineRCA traces the change through the pipeline's dependency graph. It collects evidence from code changes, schema snapshots, data-quality tests, run metadata, logs, documents and the data itself. It then tests competing hypotheses with validated read-only queries and writes an explainable report. When the evidence is insufficient, the report says so.

This is an academic research prototype (Governance / AI). It is a diagnostic tool and never modifies pipelines, queries or data.

## Contents

- [What it does](#what-it-does)
- [Quick start (local, no Docker)](#quick-start-local-no-docker)
- [Docker Compose (PostgreSQL)](#docker-compose-postgresql)
- [Using the app](#using-the-app)
- [Optional: local LLM with Ollama](#optional-local-llm-with-ollama)
- [Evaluation](#evaluation)
- [Tests](#tests)
- [Deployment (Render + Vercel)](#deployment-render--vercel)
- [Security model](#security-model)
- [Project layout](#project-layout)
- [Status and known limitations](#status-and-known-limitations)

Further documentation: [Architecture](docs/ARCHITECTURE.md) · [API](docs/API.md) · [Evaluation](docs/EVALUATION.md)

## What it does

Five agents run in sequence as a LangGraph state graph:

| # | Agent | Responsibility |
|---|---|---|
| 1 | Metric Interpreter | Turns the free-text incident into a structured problem (metric, direction, magnitude, period, baseline) and checks the reported change against the warehouse. |
| 2 | Dependency Discovery | Reconciles dbt manifest, OpenLineage and manual lineage into one graph (keeping each edge's provenance), then finds the metric's upstream closure, propagation path and downstream impact. |
| 3 | Change Investigation | Gathers evidence along the path: structural SQL diffs of commits, schema changes, failed tests, failed runs, ingestion completeness from logs, per-asset data profiles, anomaly-onset localisation, and hybrid document retrieval. |
| 4 | Hypothesis Testing | Builds competing hypotheses and correlates supporting and contradicting evidence. It validates them with templated read-only SQL, for example a counterfactual that runs the old and new versions of a model on the incident date. Each hypothesis is marked supported, rejected or unresolved. |
| 5 | Explanation | Produces the report: root cause, propagation path, findings grouped by strength, alternatives, diagnostic queries, recommended actions, limitations and uncertainty. |

The agents are deterministic and rule-based, so the full demonstration runs without any LLM or paid API. An optional LLM (Ollama locally, or any OpenAI-compatible endpoint) can enrich incident interpretation, propose extra hypotheses and write a narrative. Its output is validated against the pipeline's catalogue, and it never writes the SQL that is executed.

## Quick start (local, no Docker)

Requirements: Python 3.11 or later (tested on 3.13) and Node.js 20 or later (tested on 22). No database server is needed: the backend defaults to a SQLite file. PostgreSQL is supported; see Docker Compose below.

**Backend**

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-ml.txt    # optional: BGE-small embeddings (CPU). Without it, a hashing embedder is used.
copy .env.example .env                # then edit JWT_SECRET
python -m uvicorn app.main:app --port 8000
```

On first start the schema is created automatically (`AUTO_CREATE_SCHEMA=true`). With PostgreSQL, run `alembic upgrade head` instead. The API docs are served at http://localhost:8000/docs.

**Frontend**

```powershell
cd frontend
npm install
copy .env.example .env.local
npm run dev                           # or: npm run build; npm start
```

Open http://localhost:3000, create an account, and go to **New investigation → Use sample incident → Start investigation**.

## Docker Compose (PostgreSQL)

```powershell
copy .env.example .env    # set POSTGRES_PASSWORD and JWT_SECRET
docker compose up --build
```

This starts PostgreSQL 16, the backend (migrations run on start) and the frontend on ports 5432 (internal), 8000 and 3000. Set `INSTALL_ML=false` in `.env` to build a smaller backend image without torch; it then uses the hashing embedder.

## Using the app

| Page | What you can do |
|---|---|
| Dashboard | See investigation totals, 14-day activity, root-cause categories, recent investigations and pipeline health from run metadata and tests. |
| New investigation | Choose a pipeline, describe the incident or load the sample, set the period and mode (full or an ablation), and attach evidence files. |
| Investigation workspace | Watch live agent progress over SSE. Browse the structured incident and metric chart, the dependency graph with the investigated path and root cause highlighted, hypotheses with evidence for and against, every diagnostic query with its result, and a timeline. You can re-run or delete the investigation. |
| Root-cause report | Read the full explainable report; print it or download it as a PDF. |
| Pipeline explorer | Use the interactive lineage graph: select an asset to highlight upstream and downstream, see its columns, SQL, commits and tests. Upload artefacts, add manual dependencies, add sample pipelines, and review lineage discrepancies. |
| Evidence repository | Search and filter all artefacts, view their indexed chunks (with prompt-injection flags) and raw content, and delete documents. |
| Investigation history | Filter by text, status, category, pipeline and date; compare two investigations side by side; open, report or delete. |
| Evaluation | Run baselines and ablations on the benchmark and view measured metrics, charts and per-run results. |
| Settings | Manage your profile and password, the LLM provider (with a connection test), investigation preferences, theme, system information and your audit log. |

Each new account receives the demo pipeline **Revenue Analytics (demo)**: Raw Transactions → Cleaned Transactions → Revenue Transformation → Daily Aggregation → Revenue Dashboard. A commit on 2026-12-10 adds a filter (`order_type = 'standard'`) to the revenue model, and revenue drops by about 35%. The demo also has an unrelated commit (a join change with no effect) and a vendor note containing instruction-like text, which is flagged and treated as data.

## Optional: local LLM with Ollama

```powershell
ollama pull qwen2.5:3b-instruct
```

Then either set `LLM_PROVIDER=ollama` in `backend/.env`, or choose **Settings → AI model → Ollama** in the app. Any OpenAI-compatible server (llama.cpp, vLLM, LM Studio, or a hosted API) works with `LLM_PROVIDER=openai_compatible`, `LLM_BASE_URL` and `LLM_API_KEY`. The key is read only from the server environment and is never stored per user or returned by the API.

> The LLM integration is implemented, but it has **not been tested against a live model** in this environment, because Ollama was not installed. All results reported so far use `LLM_PROVIDER=none`.

## Evaluation

The benchmark contains 24 synthetic scenarios with known ground truth, built on the same five-stage revenue pipeline:

- Suite A has 16 scenarios with a single fault each: filter, join, aggregation, duplicate records, missing ingestion, schema change, pipeline failure, and genuine business-change controls.
- Suite B has 8 scenarios that add a harmless concurrent code change.

Eight methods are compared: vector RAG, hybrid RAG, graph-only analysis, multi-agent without dependency-aware retrieval, the full framework, and three ablations. Run them from the Evaluation page or the CLI:

```powershell
cd backend
python -m app.evaluation.cli --modes all --scenarios suite:A --out results_A.json
```

Metric definitions, denominators, threats to validity and the first measured results (Suite A, BGE embeddings, no LLM) are in [docs/EVALUATION.md](docs/EVALUATION.md#6-measured-results-preliminary). The benchmark is in-distribution and was designed by the same team that built the system, so its numbers do not measure performance on real pipelines.

## Tests

```powershell
cd backend
python -m pytest
```

The suite has 40 tests:
- SQL safety: the validator, the read-only executor, and attempted destructive statements.
- Lineage and SQL analysis.
- Agents end to end on generated scenarios.
- The API: auth, ownership isolation, uploads, investigations, the report and the PDF.

The frontend is type-checked and linted by `npm run build`.

## Deployment (Render + Vercel)

- **Backend on Render**:
  1. Create a Web Service from `backend/` using its Dockerfile.
  2. Add a Render PostgreSQL instance.
  3. Set `DATABASE_URL` (use the `postgresql+psycopg://` scheme), `JWT_SECRET`, `ENVIRONMENT=production`, `CORS_ORIGINS=https://<your-vercel-app>`, `ALLOW_USER_LLM_ENDPOINTS=false`, and the LLM settings if you use one.
  4. Mount a persistent disk at `/app/data` for uploads and diagnostic databases.
  5. The container runs `alembic upgrade head` on start.
- **Frontend on Vercel**: import `frontend/` as a Next.js project and set `NEXT_PUBLIC_API_URL=https://<your-render-service>`.
- Free Render instances have little memory. Build with `INSTALL_ML=false` there; the app then uses the hashing embedder.

These deployment paths are configured but have not been exercised. See [Status](#status-and-known-limitations).

## Security model

- Passwords are hashed with bcrypt. Sessions use JWT bearer tokens.
- Every query filters by owner. Requests for another user's resources return 404.
- Uploads go through an extension allow-list, size and count limits, and UTF-8, JSON and CSV parsing checks. File names are sanitised and the files are stored outside any web root.
- Diagnostic SQL is validated before it runs:
  - only a single `SELECT` or `WITH` statement is allowed;
  - DDL, DML, `PRAGMA`, `ATTACH`, `COPY` and `INSTALL`/`LOAD` are forbidden;
  - file and network functions are denied;
  - only tables on the allow-list can be used, with no catalogue access;
  - a `LIMIT` is enforced.

  Queries then run on a separate DuckDB connection opened `read_only=True`, with external access disabled, the configuration locked, and a timeout. Every query, accepted or rejected, is written to the audit log.
- Document text is treated as untrusted. Instruction-like passages are flagged, and LLM prompts wrap documents as data.
- Secrets come only from environment variables and are never returned to the frontend. The server refuses to start in production with the default JWT secret.

## Project layout

```
backend/   FastAPI app (app/), Alembic migrations, tests
  app/agents/       five agents, LangGraph orchestrator, PipelineContext
  app/graph/        lineage reconciliation (dbt / OpenLineage / manual), SQL structural diff
  app/retrieval/    BGE / hashing embeddings, FAISS + BM25 hybrid retrieval
  app/sqlsafety/    validator and read-only executor
  app/evaluation/   synthetic scenario generator, baselines, runner, CLI
  app/services/     pipelines, investigations, reports (PDF), evaluation, dashboard
frontend/  Next.js 15 + React 19 + Tailwind v4 + shadcn/ui, React Flow, Recharts
docs/      ARCHITECTURE.md, API.md, EVALUATION.md
```

## Status and known limitations

Tested in this environment (Windows 11, Python 3.13, Node 22):
- the backend test suite;
- Alembic migrations on SQLite;
- the frontend production build;
- an end-to-end browser run: register, demo investigation, report, explorer, evidence, history, settings, and an evaluation experiment.

**Not yet tested:**
- PostgreSQL and Docker Compose (the Docker daemon was unavailable);
- a live Ollama or OpenAI-compatible LLM;
- Render or Vercel deployment.

Other limitations:
- dbt Jinja support is minimal (`ref`, `source`, `config`); complex macros are not compiled.
- Counterfactual validation needs the model's previous SQL from Git history and a queryable copy of its inputs.
- The benchmark is synthetic. There has been no evaluation on real production incidents.
- The first registration takes noticeably longer (tens of seconds) while the embedding model loads and the demo artefacts are indexed.
