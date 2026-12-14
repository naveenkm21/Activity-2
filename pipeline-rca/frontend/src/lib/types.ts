export type User = { id: string; email: string; full_name: string; created_at: string; preferences: Record<string, unknown> }

export type InvestigationSummary = {
  id: string
  title: string
  status: "pending" | "running" | "completed" | "failed"
  mode: string
  metric: string | null
  pipeline_id: string | null
  pipeline_name: string | null
  conclusion: "confirmed" | "strongly_supported" | "inconclusive" | null
  root_cause_category: string | null
  current_agent: string | null
  created_at: string
  completed_at: string | null
  error: string | null
}

export type AgentLogEntry = { t: string; type: string; message: string }
export type Agent = {
  agent_name: string
  label: string
  order: number
  status: "pending" | "running" | "completed" | "failed" | "skipped"
  task: string
  progress_log: AgentLogEntry[]
  used_llm: boolean
  error: string | null
  started_at: string | null
  completed_at: string | null
  finding_count: number
  output: Record<string, any> | null // eslint-disable-line @typescript-eslint/no-explicit-any
}

export type Finding = {
  id: string
  agent: string
  finding_type: string
  title: string
  detail: string
  severity: string
  asset_key: string | null
  source: Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
  data: Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
  created_at: string
}

export type EvidenceRef = {
  finding_id: string | null
  evidence_id: string | null
  title: string
  kind: string
  source: Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
  weight: number
  reason: string
}

export type Hypothesis = {
  id?: string
  key?: string
  rank: number
  category: string
  category_label?: string
  title: string
  description: string
  asset_key: string | null
  status: "supported" | "rejected" | "unresolved"
  score: number
  explained_fraction: number | null
  supporting: EvidenceRef[]
  contradicting: EvidenceRef[]
  validation_summary?: string
  validation?: { status: string; summary: string; metrics?: Record<string, unknown>; excluded?: Record<string, unknown>[] }
  score_breakdown: { label: string; weight: number }[]
}

export type QueryResult = { columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean; error: string | null }
export type DiagnosticQuery = {
  id: string
  agent: string
  hypothesis_key: string | null
  purpose: string
  sql: string
  validation_status: "accepted" | "rejected"
  rejection_reason: string | null
  duration_ms: number | null
  created_at: string
  result: QueryResult | null
}

export type MetricObservation = {
  asset: string
  column: string
  date: string
  value: number | null
  baseline_value: number | null
  baseline: string
  status: string
  measured_change_pct: number | null
  series: { date: string; value: number | null }[]
  trailing_cv: number | null
  latest_date?: string
}

export type StructuredIncident = {
  metric: string | null
  metric_source: string | null
  metric_asset: string | null
  metric_column: string | null
  dashboard: string | null
  symptom: string
  direction: string | null
  reported_change_pct: number | null
  baseline: string | null
  incident_type: string
  period_start: string | null
  period_end: string | null
  missing_information: string[]
  observation: MetricObservation | null
  used_llm: boolean
}

export type InvestigationDetail = InvestigationSummary & {
  incident: { title: string; description: string; metric: string | null; period_start: string | null; period_end: string | null }
  config: Record<string, unknown>
  structured_incident: StructuredIncident | null
  dependency_path: string[]
  stats: Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
  agents: Agent[]
  findings: Finding[]
  hypotheses: Hypothesis[]
  queries: DiagnosticQuery[]
  uploads: { id: string; filename: string; doc_type: string; size_bytes: number }[]
  has_report: boolean
}

export type GraphNode = {
  key: string
  name: string
  asset_type: string
  description: string
  provenance: string[]
  columns: { name: string; type?: string }[]
  metrics: { name: string }[]
  layer: number
  order: number
  last_run: { state: string; time: string; message?: string } | null
  failing_tests: string[]
  has_sql?: boolean
}
export type GraphEdge = { source: string; target: string; provenance: string[] }
export type GraphPayload = { nodes: GraphNode[]; edges: GraphEdge[]; is_dag: boolean; discrepancies?: { type: string; message: string }[] }

export type Pipeline = {
  id: string
  name: string
  description: string
  is_demo: boolean
  has_warehouse: boolean
  assets: number
  edges: number
  metrics: string[]
  sample: { scenario_id: string; incident: { title: string; description: string; metric: string; period_start: string; period_end: string } } | null
  created_at: string
  counts: { commits: number; schema_snapshots: number; dq_results: number; runs: number }
  graph?: GraphPayload
}

export type Report = {
  headline: string
  conclusion: "confirmed" | "strongly_supported" | "inconclusive"
  conclusion_label: string
  incident_summary: string
  structured_incident: StructuredIncident
  metric_observation: MetricObservation | null
  root_cause: Hypothesis | null
  hypotheses: Hypothesis[]
  findings_by_class: Record<"confirmed" | "strongly_supported" | "unverified" | "rejected", { key: string; title: string; summary: string }[]>
  affected_components: { root: string | null; propagation_path: string[]; downstream_impact: string[]; investigated: string[] }
  dependency_path: string[]
  propagation: { asset: string; name: string; step: number; text: string }[]
  diagnostic_queries: { purpose: string; sql: string; agent: string; validation_status: string; rejection_reason: string | null; columns: string[]; rows: unknown[][]; row_count: number; duration_ms: number | null; hypothesis_key: string | null; error: string | null }[]
  recommended_actions: string[]
  limitations: string[]
  uncertainty: string
  generated_with: { llm: string; config: Record<string, unknown> }
  llm_narrative: string | null
}
