"use client"

import { useState } from "react"
import { CartesianGrid, Line, LineChart, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import {
  ChevronDown, ChevronRight, CircleCheck, CircleMinus, Database, FileText, GitCommit, ListChecks, ScrollText,
  ShieldAlert, Sparkles, Table2, Workflow,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Code, ScoreBar, StatusBadge, StatusIcon } from "@/components/common"
import { Tooltip as UITooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { categoryLabel, fmtDate, num, parseTs } from "@/lib/format"
import type { Agent, DiagnosticQuery, EvidenceRef, Finding, Hypothesis, MetricObservation } from "@/lib/types"
import { cn } from "@/lib/utils"

// --------------------------------------------------------------------------- agents

export function AgentPanel({ agents }: { agents: Agent[] }) {
  const [open, setOpen] = useState<string | null>(null)
  return (
    <ol className="space-y-2" aria-label="Agent execution">
      {agents.map((a, i) => {
        const isOpen = open === a.agent_name || (open === null && a.status === "running")
        const last = a.progress_log[a.progress_log.length - 1]
        const dur = a.started_at && a.completed_at ? parseTs(a.completed_at).getTime() - parseTs(a.started_at).getTime() : null
        return (
          <li key={a.agent_name} className={cn("rounded-lg border bg-card", a.status === "running" && "border-blue-500/40 shadow-sm")}>
            <button type="button" onClick={() => setOpen(isOpen ? "__none__" : a.agent_name)} aria-expanded={isOpen}
              className="flex w-full items-start gap-3 p-3 text-left">
              <StatusIcon status={a.status} className="mt-0.5" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium">{i + 1}. {a.label}</span>
                  <StatusBadge status={a.status} />
                  {a.used_llm && <Badge variant="outline" className="gap-1"><Sparkles className="size-3" /> LLM</Badge>}
                  {a.finding_count > 0 && <Badge variant="secondary">{a.finding_count} findings</Badge>}
                  {dur !== null && <span className="text-xs text-muted-foreground">{(dur / 1000).toFixed(1)} s</span>}
                </div>
                <p className="mt-0.5 text-xs text-muted-foreground">{a.task}</p>
                {!isOpen && last && a.status !== "pending" && <p className="mt-1 truncate text-xs text-foreground/80">{last.message}</p>}
                {a.error && <p className="mt-1 text-xs text-red-600">{a.error}</p>}
              </div>
              {isOpen ? <ChevronDown className="size-4 text-muted-foreground" /> : <ChevronRight className="size-4 text-muted-foreground" />}
            </button>
            {isOpen && a.progress_log.length > 0 && (
              <div className="border-t px-3 py-2">
                <ul className="max-h-56 space-y-1 overflow-y-auto font-mono text-[11px] leading-relaxed">
                  {a.progress_log.map((l, j) => (
                    <li key={j} className={cn("flex gap-2", l.type === "error" && "text-red-600")}>
                      <span className="shrink-0 text-muted-foreground">{parseTs(l.t).toLocaleTimeString()}</span>
                      <span className="break-words">{l.message}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </li>
        )
      })}
    </ol>
  )
}

// --------------------------------------------------------------------------- evidence refs

const KIND_ICON: Record<string, React.ComponentType<{ className?: string }>> = {
  git_commit: GitCommit, log: ScrollText, dq_test: ListChecks, schema_snapshot: Table2, openlineage_run: Workflow,
  sql_profile: Database, propagation_analysis: Workflow, document_chunk: FileText, sql_query: Database, lineage_graph: Workflow,
}

export function EvidenceItem({ e, negative = false }: { e: EvidenceRef; negative?: boolean }) {
  const Icon = KIND_ICON[e.kind] ?? FileText
  const where = e.source?.document || e.source?.ref || ""
  return (
    <li className="flex items-start gap-2 text-sm">
      {negative ? <CircleMinus className="mt-0.5 size-4 shrink-0 text-red-500" /> : <CircleCheck className="mt-0.5 size-4 shrink-0 text-emerald-600" />}
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5">
          <Icon className="size-3.5 text-muted-foreground" />
          <span className="break-words">{e.title}</span>
        </div>
        <div className="text-xs text-muted-foreground">
          {e.reason} · weight {negative ? "−" : "+"}{e.weight}
          {where && <> · <span className="font-mono">{String(where).slice(0, 60)}</span></>}
          {e.source?.start_line ? ` (lines ${e.source.start_line}–${e.source.end_line})` : ""}
        </div>
      </div>
    </li>
  )
}

// --------------------------------------------------------------------------- hypotheses

export function HypothesisCard({ h, queries = [], defaultOpen = false }: { h: Hypothesis; queries?: DiagnosticQuery[]; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  const summary = h.validation?.summary ?? h.validation_summary
  const vstatus = h.validation?.status
  return (
    <Card className={cn("gap-0 py-0", h.status === "supported" && "border-emerald-500/40", h.status === "rejected" && "opacity-80")}>
      <button type="button" className="flex w-full items-start gap-3 p-4 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold">{h.rank}</span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{h.title}</span>
            <StatusBadge status={h.status} />
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>{categoryLabel(h.category)}</span>
            {h.asset_key && <span className="font-mono">{h.asset_key}</span>}
            <UITooltip>
              <TooltipTrigger asChild><span className="underline decoration-dotted">evidence score {h.score.toFixed(2)}</span></TooltipTrigger>
              <TooltipContent>Sum of the listed evidence weights. Not a probability.</TooltipContent>
            </UITooltip>
            <span className="flex items-center gap-1.5">explains <ScoreBar value={h.explained_fraction} /></span>
          </div>
          {summary && <p className="mt-2 text-sm text-foreground/90">{summary}</p>}
        </div>
        {open ? <ChevronDown className="size-4 text-muted-foreground" /> : <ChevronRight className="size-4 text-muted-foreground" />}
      </button>
      {open && (
        <CardContent className="space-y-4 border-t pt-4 pb-4">
          {vstatus && <p className="text-xs text-muted-foreground">Validation: <StatusBadge status={vstatus === "confirmed" ? "accepted" : vstatus === "refuted" ? "rejected" : "pending"} className="ml-1" /> <span className="ml-1">{vstatus.replace("_", " ")}</span></p>}
          <div className="grid gap-4 lg:grid-cols-2">
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Supporting evidence ({h.supporting.length})</h4>
              {h.supporting.length ? <ul className="space-y-2">{h.supporting.map((e, i) => <EvidenceItem key={i} e={e} />)}</ul>
                : <p className="text-sm text-muted-foreground">None.</p>}
            </div>
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Contradicting evidence ({h.contradicting.length})</h4>
              {h.contradicting.length ? <ul className="space-y-2">{h.contradicting.map((e, i) => <EvidenceItem key={i} e={e} negative />)}</ul>
                : <p className="text-sm text-muted-foreground">None found.</p>}
            </div>
          </div>
          <div>
            <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Score breakdown</h4>
            <ul className="grid gap-1 text-xs sm:grid-cols-2">
              {h.score_breakdown.map((b, i) => (
                <li key={i} className="flex justify-between gap-3 rounded bg-muted/50 px-2 py-1">
                  <span className="truncate">{b.label}</span>
                  <span className={cn("tabular-nums font-medium", b.weight >= 0 ? "text-emerald-700 dark:text-emerald-400" : "text-red-600")}>{b.weight > 0 ? "+" : ""}{b.weight}</span>
                </li>
              ))}
            </ul>
          </div>
          {queries.length > 0 && (
            <div>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Validation queries</h4>
              <div className="space-y-3">{queries.map((q) => <QueryCard key={q.id} q={q} compact />)}</div>
            </div>
          )}
        </CardContent>
      )}
    </Card>
  )
}

// --------------------------------------------------------------------------- queries

export function ResultTable({ columns, rows, max = 10 }: { columns: string[]; rows: unknown[][]; max?: number }) {
  if (!columns.length) return null
  return (
    <div className="overflow-x-auto rounded-md border">
      <table className="w-full text-xs">
        <thead className="bg-muted/60">
          <tr>{columns.map((c) => <th key={c} className="px-2 py-1.5 text-left font-medium">{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.slice(0, max).map((r, i) => (
            <tr key={i} className="border-t">
              {r.map((v, j) => <td key={j} className="px-2 py-1 font-mono tabular-nums">{typeof v === "number" ? num(v, 4) : String(v ?? "NULL")}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > max && <p className="border-t px-2 py-1 text-xs text-muted-foreground">{rows.length - max} more rows not shown</p>}
    </div>
  )
}

export function QueryCard({ q, compact = false }: { q: DiagnosticQuery; compact?: boolean }) {
  const [open, setOpen] = useState(!compact)
  return (
    <div className="rounded-lg border bg-card">
      <button type="button" className="flex w-full items-start gap-2 p-3 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        {q.validation_status === "accepted" ? <Database className="mt-0.5 size-4 text-primary" /> : <ShieldAlert className="mt-0.5 size-4 text-red-600" />}
        <div className="min-w-0 flex-1">
          <div className="text-sm">{q.purpose}</div>
          <div className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted-foreground">
            <StatusBadge status={q.validation_status} />
            <span>{q.agent.replace(/_/g, " ")}</span>
            {q.result && <span>{q.result.row_count} rows</span>}
            {q.duration_ms !== null && <span>{q.duration_ms} ms</span>}
            {q.rejection_reason && <span className="text-red-600">{q.rejection_reason}</span>}
            {q.result?.error && <span className="text-red-600">{q.result.error}</span>}
          </div>
        </div>
        {open ? <ChevronDown className="size-4 text-muted-foreground" /> : <ChevronRight className="size-4 text-muted-foreground" />}
      </button>
      {open && (
        <div className="space-y-2 border-t p-3">
          <Code className="max-h-48">{q.sql}</Code>
          {q.result && <ResultTable columns={q.result.columns} rows={q.result.rows} />}
        </div>
      )}
    </div>
  )
}

// --------------------------------------------------------------------------- metric

export function MetricChart({ obs }: { obs: MetricObservation }) {
  const data = obs.series.map((p) => ({ date: p.date.slice(5), value: p.value }))
  const last = obs.series.find((p) => p.date === obs.date)
  return (
    <div className="h-48 w-full">
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
          <XAxis dataKey="date" tick={{ fontSize: 11 }} stroke="var(--muted-foreground)" />
          <YAxis tick={{ fontSize: 11 }} width={64} stroke="var(--muted-foreground)" tickFormatter={(v) => Intl.NumberFormat(undefined, { notation: "compact" }).format(v)} />
          <Tooltip contentStyle={{ background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
            formatter={(v) => [num(v as number), obs.column]} />
          <Line type="monotone" dataKey="value" stroke="var(--chart-1)" strokeWidth={2} dot={{ r: 2.5 }} connectNulls={false} isAnimationActive={false} />
          {last?.value != null && <ReferenceDot x={obs.date.slice(5)} y={last.value} r={5} fill="var(--chart-5)" stroke="none" />}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

// --------------------------------------------------------------------------- findings

export function FindingList({ findings }: { findings: Finding[] }) {
  const [open, setOpen] = useState<string | null>(null)
  if (!findings.length) return <p className="text-sm text-muted-foreground">No findings.</p>
  return (
    <ul className="divide-y rounded-lg border">
      {findings.map((f) => {
        const Icon = KIND_ICON[f.source?.kind] ?? FileText
        const flagged = (f.data?.flags as string[] | undefined)?.includes("instruction_like")
        return (
          <li key={f.id}>
            <button type="button" className="flex w-full items-start gap-3 px-3 py-2.5 text-left hover:bg-muted/40" onClick={() => setOpen(open === f.id ? null : f.id)} aria-expanded={open === f.id}>
              <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="break-words">{f.title}</span>
                  {f.severity === "high" && <Badge variant="destructive">high</Badge>}
                  {flagged && <Badge variant="outline" className="border-amber-500/50 text-amber-700 dark:text-amber-300"><ShieldAlert className="size-3" /> instruction-like text (treated as data)</Badge>}
                </div>
                <div className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted-foreground">
                  <span>{f.finding_type.replace(/_/g, " ")}</span>
                  {f.asset_key && <span className="font-mono">{f.asset_key}</span>}
                  {f.source?.evidence_id && <span className="font-mono">{String(f.source.evidence_id).slice(0, 48)}</span>}
                  {f.source?.date && <span>{fmtDate(f.source.date)}</span>}
                </div>
              </div>
            </button>
            {open === f.id && (
              <div className="space-y-2 px-10 pb-3">
                {f.detail && <Code className="max-h-60 whitespace-pre-wrap">{f.detail}</Code>}
                {typeof f.data?.diff === "string" && <Code className="max-h-72">{f.data.diff}</Code>}
                {Array.isArray(f.data?.states) && (
                  <ResultTable columns={["asset", "deviates", "rows_ratio", "measure_ratio"]}
                    rows={(f.data.states as Record<string, unknown>[]).map((s) => [s.asset, String(s.deviates), s.rows_ratio, s.measure_ratio])} />
                )}
                <p className="text-xs text-muted-foreground">Source: {Object.entries(f.source).filter(([k]) => !["finding_id", "query"].includes(k)).map(([k, v]) => `${k}=${String(v).slice(0, 80)}`).join(" · ")}</p>
              </div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

export function SectionCard({ title, description, children, action, className }: {
  title: string; description?: string; children: React.ReactNode; action?: React.ReactNode; className?: string
}) {
  return (
    <Card className={className}>
      <CardHeader className="flex flex-row items-start justify-between gap-2">
        <div>
          <CardTitle className="text-base">{title}</CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </div>
        {action}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  )
}
