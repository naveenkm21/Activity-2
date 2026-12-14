# REST API

Base URL: `http://localhost:8000` by default. The running server publishes interactive documentation at `/docs` (Swagger UI) and the machine-readable schema at `/openapi.json`. Those are generated from the code and are the authoritative reference. This page summarises the endpoints.

## Conventions

- **Authentication.** `POST /api/auth/login` or `/register` returns `{access_token, token_type}`. Send it as `Authorization: Bearer <token>` on every other request. A missing or expired token gives `401`.
- **Ownership.** Every resource belongs to one user. Requesting another user's resource returns `404`, which does not reveal that the resource exists.
- **Errors.** Error responses have the shape `{"error": "<code>", "message": "...", "details": {...}}`. Status codes: `401` unauthenticated, `404` not found, `409` conflict, `422` validation (field errors in `details.errors`), `400` unsafe SQL.
- **IDs.** All IDs are UUIDs.

## Auth

| Method | Path | Body | Notes |
|---|---|---|---|
| POST | `/api/auth/register` | `{full_name, email, password}` | The password needs at least 8 characters, including letters and digits. Creates a default project and provisions the demo pipeline. |
| POST | `/api/auth/login` | `{email, password}` | |
| POST | `/api/auth/logout` | – | Recorded in the audit log. Tokens are stateless, so the client discards its token. |
| GET / PUT | `/api/auth/me` | PUT: `{full_name}` | |
| POST | `/api/auth/change-password` | `{current_password, new_password}` | |

## Pipelines

| Method | Path | Notes |
|---|---|---|
| GET | `/api/pipelines` | List your pipelines, with counts and their metric names. |
| POST | `/api/pipelines` | `{name, description}` |
| GET | `/api/pipelines/samples` | List the synthetic benchmark scenarios that can be added as sample pipelines. |
| POST | `/api/pipelines/samples` | `{scenario_id}` provisions a sample pipeline, including its artefacts and warehouse copy. |
| GET | `/api/pipelines/{id}` | Pipeline plus `graph`: `{nodes, edges, is_dag, discrepancies}`. Nodes include `layer`/`order`, `last_run` and `failing_tests`. |
| DELETE | `/api/pipelines/{id}` | |
| GET | `/api/pipelines/{id}/assets/{key}` | Asset detail: columns, SQL, direct and transitive up/downstream, commits, tests. |
| POST | `/api/pipelines/{id}/files` | Multipart `files[]`. Each file is validated (extension allow-list, size, UTF-8, JSON/CSV parse) and its type detected. The pipeline is then re-parsed, re-indexed, and its lineage rebuilt. CSV files become tables in the pipeline's read-only diagnostic database. |
| POST | `/api/pipelines/{id}/edges` | `{upstream, downstream}` adds a manual lineage edge (provenance `manual`). |

Recognised artefact types: dbt `manifest.json`, `run_results.json` (test results), OpenLineage events (`.json` / `.jsonl`), `lineage.json` (manual edges), SQL models, `commits.json` or `.patch` / `.diff`, logs, schema snapshots, CSV extracts, and Markdown/text documents.

## Investigations

| Method | Path | Notes |
|---|---|---|
| GET | `/api/investigations` | Summaries. |
| POST | `/api/investigations` | Multipart form: `title`, `description`, `pipeline_id`, optional `metric`, `period_start`, `period_end` (YYYY-MM-DD), `mode` (`full`, `no_dependency_graph`, `no_dependency_retrieval`, `no_correlation`, `no_validation`), and optional `files[]` scoped to this investigation. Returns `201 {id, status}`. The run happens in a background worker. |
| GET | `/api/investigations/{id}` | Full detail: agents (status, progress log, output), findings, hypotheses, diagnostic queries with results, the structured incident, dependency path and stats. |
| GET | `/api/investigations/{id}/stream` | Server-Sent Events. Sends a `snapshot` event whenever the persisted state changes and a final `done`. Use `fetch` with the Authorization header, because `EventSource` cannot send headers. |
| POST | `/api/investigations/{id}/rerun` | Runs the investigation again on the current pipeline state. |
| GET | `/api/investigations/{id}/report` | `{investigation, report, created_at}`. Returns `404` until the run completes. |
| GET | `/api/investigations/{id}/report.pdf` | PDF export. |
| DELETE | `/api/investigations/{id}` | Refused while the investigation is running. |

## Evidence repository

| Method | Path | Notes |
|---|---|---|
| GET | `/api/evidence?q=&doc_type=&pipeline_id=` | Searches file names and chunk content. |
| GET | `/api/evidence/{id}?q=` | Raw content (the first 200,000 characters) and its chunks, with line ranges, asset tags and flags such as `instruction_like`. |
| DELETE | `/api/evidence/{id}` | Deletes the document and rebuilds the pipeline's lineage. |

## Evaluation

| Method | Path | Notes |
|---|---|---|
| GET | `/api/evaluation/options` | Methods and scenarios (suites A and B). |
| GET / POST | `/api/evaluation/experiments` | POST: `{name, modes[], scenario_ids[], use_llm}`. Only one experiment per user can run at a time. |
| GET | `/api/evaluation/experiments/{id}` | Summary (overall and by suite) plus each individual run. |
| DELETE | `/api/evaluation/experiments/{id}` | |

## Settings, dashboard, audit

| Method | Path | Notes |
|---|---|---|
| GET | `/api/dashboard` | Totals, recent investigations, categories, 14-day activity and pipeline health. |
| GET | `/api/settings` | Effective LLM configuration (never includes the API key, only whether one is set), embedder status, masked database location, SQL policy, upload limits and preferences. |
| PUT / DELETE | `/api/settings/llm` | Per-user provider override: `{provider, model, base_url?}`. `base_url` is ignored when `ALLOW_USER_LLM_ENDPOINTS=false`. |
| POST | `/api/settings/llm/test` | Checks connectivity to the configured LLM. |
| PUT | `/api/settings/preferences` | `{default_mode, retrieval_top_k, use_llm}` |
| POST | `/api/settings/embeddings/warmup` | Loads the embedding model. |
| GET | `/api/audit?limit=` | Your audit trail, including every diagnostic query (accepted or rejected). |
| GET | `/api/health` | No authentication required. |
