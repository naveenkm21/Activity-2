export const CATEGORY_LABELS: Record<string, string> = {
  filter_change: "Incorrect filter condition",
  join_change: "Incorrect join",
  aggregation_change: "Aggregation error",
  transformation_logic: "Transformation logic change",
  duplicate_records: "Duplicate records",
  missing_data: "Missing records / partial ingestion",
  schema_change: "Schema or type change",
  pipeline_failure: "Pipeline failure / stale data",
  data_quality: "Data quality issue",
  business_change: "Genuine business change",
  inconclusive: "Inconclusive",
}

export const MODE_LABELS: Record<string, string> = {
  full: "Full framework",
  no_dependency_graph: "Without dependency graph",
  no_dependency_retrieval: "Without dependency-aware retrieval",
  no_correlation: "Without evidence correlation",
  no_validation: "Without hypothesis validation",
}

export const CONCLUSION_LABELS: Record<string, string> = {
  confirmed: "Confirmed",
  strongly_supported: "Strongly supported",
  inconclusive: "Inconclusive",
}

export function categoryLabel(c?: string | null) {
  return c ? CATEGORY_LABELS[c] ?? c.replace(/_/g, " ") : "—"
}

/** Parse an API timestamp. Naive timestamps (SQLite) are UTC. Date-only strings stay calendar dates. */
export function parseTs(iso: string) {
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return new Date(`${iso}T00:00:00`)
  return new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`)
}

export function fmtDate(iso?: string | null, withTime = true) {
  if (!iso) return "—"
  const d = parseTs(iso)
  return d.toLocaleString(undefined, withTime ? { dateStyle: "medium", timeStyle: "short" } : { dateStyle: "medium" })
}

export function fmtRelative(iso?: string | null) {
  if (!iso) return "—"
  const s = (Date.now() - parseTs(iso).getTime()) / 1000
  if (s < 60) return "just now"
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return fmtDate(iso, false)
}

export function pct(v: number | null | undefined, digits = 0, signed = false) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—"
  const s = (v * 100).toFixed(digits)
  return `${signed && v > 0 ? "+" : ""}${s}%`
}

/** For values that are already percentages (e.g. -35.6 means -35.6%). */
export function pctPoints(v: number | null | undefined, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—"
  return `${v > 0 ? "+" : ""}${v.toFixed(digits)}%`
}

export function num(v: unknown, digits = 2) {
  if (typeof v !== "number") return v === null || v === undefined ? "—" : String(v)
  return v.toLocaleString(undefined, { maximumFractionDigits: digits })
}

export function bytes(n: number) {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export const ALLOWED_UPLOADS = [".sql", ".csv", ".json", ".jsonl", ".ndjson", ".log", ".txt", ".md", ".yml", ".yaml", ".diff", ".patch"]
export const MAX_UPLOAD_BYTES = 5 * 1024 * 1024
