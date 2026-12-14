"use client"

import Link from "next/link"
import { useParams } from "next/navigation"
import { useState } from "react"
import { ArrowLeft, ArrowRight, Download, Loader2, Printer, Sparkles } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Code, ErrorState, KeyValue, LoadingBlock, PageHeader, ScoreBar, StatusBadge } from "@/components/common"
import { EvidenceItem, MetricChart, ResultTable } from "@/components/investigation"
import { download, ApiError } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { categoryLabel, fmtDate, pctPoints } from "@/lib/format"
import type { InvestigationSummary, Report } from "@/lib/types"

const CLASS_LABELS: Record<string, string> = {
  confirmed: "Confirmed by validation",
  strongly_supported: "Strongly supported",
  unverified: "Not verified",
  rejected: "Rejected",
}

export default function ReportPage() {
  const { id } = useParams<{ id: string }>()
  const { data, error, loading, reload } = useApi<{ investigation: InvestigationSummary; report: Report; created_at: string }>(`/api/investigations/${id}/report`)
  const [pdfBusy, setPdfBusy] = useState(false)

  async function pdf() {
    setPdfBusy(true)
    try {
      await download(`/api/investigations/${id}/report.pdf`, `rca-report-${id.slice(0, 8)}.pdf`)
    } catch (e) {
      toast.error(e instanceof ApiError ? e.full : String(e))
    } finally {
      setPdfBusy(false)
    }
  }

  if (error) return <ErrorState error={error} onRetry={reload} />
  if (loading || !data) return <LoadingBlock rows={6} />
  const r = data.report
  const rc = r.root_cause

  return (
    <article className="mx-auto max-w-5xl">
      <div className="mb-4 print:hidden">
        <Button variant="ghost" size="sm" asChild><Link href={`/investigations/${id}`}><ArrowLeft /> Back to workspace</Link></Button>
      </div>
      <PageHeader title="Root-cause report"
        description={<>{data.investigation.title} · {data.investigation.pipeline_name ?? "—"} · generated {fmtDate(data.created_at)}</>}
        actions={<div className="flex gap-2 print:hidden">
          <Button variant="outline" onClick={() => window.print()}><Printer /> Print</Button>
          <Button onClick={pdf} disabled={pdfBusy}>{pdfBusy ? <Loader2 className="animate-spin" /> : <Download />} Download PDF</Button>
        </div>} />

      <Card className={r.conclusion === "inconclusive" ? "mb-6 border-amber-500/50" : "mb-6 border-emerald-500/50"}>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center gap-2"><StatusBadge status={r.conclusion} />{rc && <Badge variant="secondary">{categoryLabel(rc.category)}</Badge>}</div>
          <h2 className="text-xl font-semibold tracking-tight">{r.headline}</h2>
          <p className="text-sm text-muted-foreground">{r.uncertainty}</p>
        </CardContent>
      </Card>

      <div className="space-y-6">
        <Section title="1. Incident summary">
          <p className="text-sm whitespace-pre-line">{r.incident_summary}</p>
          {r.metric_observation && r.metric_observation.series?.length > 0 && (
            <div className="mt-4">
              <p className="mb-1 text-xs text-muted-foreground">
                {r.metric_observation.asset}.{r.metric_observation.column}: measured change {pctPoints(r.metric_observation.measured_change_pct)} on {r.metric_observation.date} vs {r.metric_observation.baseline}
              </p>
              <MetricChart obs={r.metric_observation} />
            </div>
          )}
        </Section>

        <Section title="2. Most likely root cause">
          {rc ? (
            <div className="space-y-4">
              <div>
                <h3 className="font-medium">{rc.title}</h3>
                <p className="mt-1 text-sm text-muted-foreground">{rc.description}</p>
              </div>
              <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <KeyValue label="Category">{categoryLabel(rc.category)}</KeyValue>
                <KeyValue label="Asset"><span className="font-mono">{rc.asset_key ?? "—"}</span></KeyValue>
                <KeyValue label="Status"><StatusBadge status={rc.status} /></KeyValue>
                <KeyValue label="Change explained"><ScoreBar value={rc.explained_fraction} /></KeyValue>
              </dl>
              {rc.validation?.summary && <p className="rounded-md bg-muted/60 p-3 text-sm">{rc.validation.summary}</p>}
              <div className="grid gap-4 md:grid-cols-2">
                <div>
                  <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Supporting evidence</h4>
                  <ul className="space-y-2">{rc.supporting.map((e, i) => <EvidenceItem key={i} e={e} />)}</ul>
                </div>
                <div>
                  <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Contradicting evidence</h4>
                  {rc.contradicting.length ? <ul className="space-y-2">{rc.contradicting.map((e, i) => <EvidenceItem key={i} e={e} negative />)}</ul>
                    : <p className="text-sm text-muted-foreground">None found.</p>}
                </div>
              </div>
            </div>
          ) : (
            <p className="text-sm">The root cause could not be conclusively identified from the available evidence. See the alternative hypotheses and limitations below.</p>
          )}
        </Section>

        <Section title="3. Affected components and propagation">
          <dl className="mb-4 grid gap-4 sm:grid-cols-2">
            <KeyValue label="Origin">{r.affected_components.root ?? "not determined"}</KeyValue>
            <KeyValue label="Also affected (outside the path)">{r.affected_components.downstream_impact.join(", ") || "none"}</KeyValue>
          </dl>
          {r.propagation.length > 0 ? (
            <ol className="space-y-3">
              {r.propagation.map((p) => (
                <li key={p.step} className="flex gap-3">
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary">{p.step}</span>
                  <div className="text-sm"><span className="font-mono font-medium">{p.asset}</span> <span className="text-muted-foreground">({p.name})</span><p>{p.text}</p></div>
                </li>
              ))}
            </ol>
          ) : r.dependency_path.length > 0 && (
            <p className="flex flex-wrap items-center gap-1 font-mono text-sm">{r.dependency_path.map((k, i) => <span key={k} className="flex items-center gap-1">{i > 0 && <ArrowRight className="size-3 text-muted-foreground" />}{k}</span>)}</p>
          )}
        </Section>

        <Section title="4. Findings by strength">
          <div className="grid gap-4 md:grid-cols-2">
            {(Object.keys(CLASS_LABELS) as (keyof typeof r.findings_by_class)[]).map((k) => (
              <div key={k}>
                <h4 className="mb-2 flex items-center gap-2 text-sm font-medium">{CLASS_LABELS[k]} <Badge variant="secondary">{r.findings_by_class[k]?.length ?? 0}</Badge></h4>
                {r.findings_by_class[k]?.length ? (
                  <ul className="space-y-2">
                    {r.findings_by_class[k].map((f) => <li key={f.key} className="text-sm"><span className="font-medium">{f.title}</span><p className="text-xs text-muted-foreground">{f.summary}</p></li>)}
                  </ul>
                ) : <p className="text-sm text-muted-foreground">None.</p>}
              </div>
            ))}
          </div>
        </Section>

        <Section title="5. Alternative hypotheses">
          {r.hypotheses.length <= 1 ? <p className="text-sm text-muted-foreground">No other hypotheses were generated.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="border-b text-left text-xs text-muted-foreground"><th className="py-2 pr-3">#</th><th className="pr-3">Hypothesis</th><th className="pr-3">Status</th><th className="pr-3">Evidence score</th><th>Explains</th></tr></thead>
                <tbody>
                  {r.hypotheses.map((h) => (
                    <tr key={h.key ?? h.rank} className="border-b last:border-0 align-top">
                      <td className="py-2 pr-3 tabular-nums">{h.rank}</td>
                      <td className="py-2 pr-3"><div>{h.title}</div><div className="text-xs text-muted-foreground">{h.validation?.summary ?? h.validation_summary}</div></td>
                      <td className="py-2 pr-3"><StatusBadge status={h.status} /></td>
                      <td className="py-2 pr-3 tabular-nums">{h.score.toFixed(2)}</td>
                      <td className="py-2"><ScoreBar value={h.explained_fraction} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-xs text-muted-foreground">Evidence score is the sum of weighted evidence items, not a probability.</p>
            </div>
          )}
        </Section>

        <Section title="6. Diagnostic queries">
          {r.diagnostic_queries.length === 0 ? <p className="text-sm text-muted-foreground">No queries were executed.</p> : (
            <div className="space-y-4">
              {r.diagnostic_queries.map((q, i) => (
                <div key={i} className="space-y-2 break-inside-avoid">
                  <div className="flex flex-wrap items-center gap-2 text-sm"><StatusBadge status={q.validation_status} /> {q.purpose}
                    <span className="text-xs text-muted-foreground">{q.row_count} rows{q.duration_ms != null ? ` · ${q.duration_ms} ms` : ""}</span></div>
                  {q.rejection_reason && <p className="text-xs text-red-600">{q.rejection_reason}</p>}
                  {q.error && <p className="text-xs text-red-600">{q.error}</p>}
                  <Code className="max-h-40">{q.sql}</Code>
                  {q.columns?.length > 0 && <ResultTable columns={q.columns} rows={q.rows} max={5} />}
                </div>
              ))}
            </div>
          )}
        </Section>

        <Section title="7. Recommended actions">
          <ul className="list-disc space-y-1 pl-5 text-sm">{r.recommended_actions.map((a, i) => <li key={i}>{a}</li>)}</ul>
          <p className="mt-3 text-xs text-muted-foreground">These are recommendations for a person to review. The system does not apply changes to pipelines or data.</p>
        </Section>

        <Section title="8. Limitations and uncertainty">
          <ul className="list-disc space-y-1 pl-5 text-sm">{r.limitations.map((a, i) => <li key={i}>{a}</li>)}</ul>
        </Section>

        {r.llm_narrative && (
          <Section title="LLM narrative" icon={<Sparkles className="size-4" />}>
            <p className="text-sm whitespace-pre-line">{r.llm_narrative}</p>
            <p className="mt-2 text-xs text-muted-foreground">Written by {r.generated_with.llm} from the structured findings above. If it disagrees with them, the structured findings take precedence.</p>
          </Section>
        )}

        <p className="text-xs text-muted-foreground">Generated with: LLM {r.generated_with.llm}; configuration {Object.entries(r.generated_with.config).map(([k, v]) => `${k}=${String(v)}`).join(", ")}.</p>
      </div>
    </article>
  )
}

function Section({ title, children, icon }: { title: string; children: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <Card className="break-inside-avoid">
      <CardHeader><CardTitle className="flex items-center gap-2 text-base">{icon}{title}</CardTitle></CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  )
}
