# PipelineRCA frontend

Next.js 15 (App Router) + React 19 + TypeScript + Tailwind v4 + shadcn/ui, with React Flow (lineage graph) and Recharts.
See the [project README](../README.md) for setup. Configuration: `NEXT_PUBLIC_API_URL` (see `.env.example`).

- `src/app/(app)/…` authenticated pages (dashboard, investigations, report, pipelines, evidence, history, evaluation, settings)
- `src/components/` shared UI: app shell, pipeline graph, investigation widgets, dialogs
- `src/lib/` API client (auth header, SSE over fetch), types, formatting
