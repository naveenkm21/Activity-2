"use client"

import Link from "next/link"
import { useParams, useRouter } from "next/navigation"
import { useEffect, useMemo, useRef, useState } from "react"
import { ClipboardList, Database, FileText, Loader2, RotateCcw, Trash2 } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Progress } from "@/components/ui/progress"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { EmptyState, ErrorState, KeyValue, LoadingBlock, PageHeader, StatusBadge } from "@/components/common"
import { AgentPanel, FindingList, HypothesisCard, MetricChart, QueryCard, SectionCard } from "@/components/investigation"
import { GraphLegend, PipelineGraph } from "@/components/pipeline-graph"
import { ConfirmButton } from "@/components/confirm"
import { api, ApiError, streamEvents } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { categoryLabel, fmtDate, MODE_LABELS, pctPoints, parseTs } from "@/lib/format"
import type { InvestigationDetail, Pipeline, Report } from "@/lib/types"

export default function WorkspacePage() {
  const { id } = useParams<{ id: string }>()
  const router = useRouter()
  const { data: inv, error, loading, reload } = useApi<InvestigationDetail>(`/api/investigations/${id}`)
  const active = inv?.status === "pending" || inv?.status === "running"
  const pipeline = useApi<Pipeline>(inv?.pipeline_id ? `/api/pipelines/${inv.pipeline_id}` : null)
  const report = useApi<{ report: Report }>(inv?.has_report ? `/api/investigations/${id}/report` : null)
  const [live, setLive] = useState<"sse" | "poll" | "off">("off")
  const reloadRef = useRef(reload)
  reloadRef.current = reload

  // Live progress: SSE snapshots trigger a refresh of the detail; fall back to polling if the stream drops.
  useEffect(() => {
    if (!active) return
    let pollId: ReturnType<typeof setInterval> | undefined
    let throttle: ReturnType<typeof setTimeout> | undefined
    setLive("sse")
    const stop = streamEvents(`/api/investigations/${id}/stream`, (ev) => {
      if (ev === "snapshot" || ev === "done") {
        clearTimeout(throttle)
        throttle = setTimeout(() => reloadRef.current(), 150)
      }
    }, () => {
      reloadRef.current()
      setLive("poll")
      pollId = setInterval(() => reloadRef.current(), 2000)
    })
    return () => {
      stop()
      clearInterval(pollId)
      clearTimeout(throttle)
      setLive("off")
    }
  }, [active, id])

  const rep = report.data?.report
  const hypotheses = rep?.hypotheses?.length ? rep.hypotheses : inv?.hypotheses ?? []
  const rootKey = rep?.root_cause?.asset_key ?? null
  const done = inv?.agents.filter((a) => a.status === "completed" || a.status === "skipped").length ?? 0
  const obs = inv?.structured_incident?.observation ?? null

  const timeline = useMemo(() => (inv?.agents ?? [])
    .flatMap((a) => a.progress_log.map((l) => ({ ...l, agent: a.label })))
    .sort((a, b) => a.t.localeCompare(b.t)), [inv])

  const [findingFilter, setFindingFilter] = useState("all")
  const findingTypes = useMemo(() => Array.from(new Set(inv?.findings.map((f) => f.finding_type) ?? [])).sort(), [inv])
  const findings = (inv?.findings ?? []).filter((f) => findingFilter === "all" || f.finding_type === findingFilter)

  async function rerun() {
    try {
      await api(`/api/investigations/${id}/rerun`, { method: "POST" })
      toast.success("Investigation restarted")
      report.setData(null)
      reload()
    } catch (e) {
      toast.error(e instanceof ApiError ? e.full : String(e))
    }
  }
  async function remove() {
    try {
      await api(`/api/investigations/${id}`, { method: "DELETE" })
      toast.success("Investigation deleted")
      router.push("/history")
    } catch (e) {
      toast.error(e instanceof ApiError ? e.full : String(e))
      throw e
    }
  }

  if (error) return <ErrorState error={error} onRetry={reload} />
  if (loading || !inv) return <LoadingBlock rows={5} />

  return (
    <>
      <PageHeader
        title={inv.title}
        description={<span className="flex flex-wrap items-center gap-2">
          <StatusBadge status={inv.status} />
          {inv.conclusion && <StatusBadge status={inv.conclusion} />}
          <span>{inv.pipeline_name ?? "—"}</span>·<span>{MODE_LABELS[inv.mode] ?? inv.mode}</span>·<span>{fmtDate(inv.created_at)}</span>
          {live === "sse" && <Badge variant="outline" className="gap-1"><span className="size-1.5 animate-pulse rounded-full bg-emerald-500" /> live</Badge>}
          {live === "poll" && active && <Badge variant="outline">polling</Badge>}
        </span>}
        actions={<>
          {inv.has_report && <Button asChild><Link href={`/investigations/${id}/report`}><FileText /> Report</Link></Button>}
          <Button variant="outline" onClick={rerun} disabled={active}><RotateCcw /> Re-run</Button>
          <ConfirmButton title="Delete this investigation?" onConfirm={remove}
            description="Its agent outputs, findings, hypotheses, query log, report and any files attached to it will be removed. This cannot be undone."
            trigger={<Button variant="outline" disabled={active} aria-label="Delete investigation"><Trash2 /></Button>} />
        </>}
      />

      {inv.status === "failed" && (
        <Alert variant="destructive" className="mb-6"><AlertTitle>The investigation failed</AlertTitle><AlertDescription>{inv.error}</AlertDescription></Alert>
      )}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,380px)_minmax(0,1fr)]">
        <div className="space-y-4">
          <Card>
            <CardHeader className="pb-0">
              <CardTitle className="flex items-center justify-between text-base">
                Agents <span className="text-xs font-normal text-muted-foreground">{done}/{inv.agents.length}</span>
              </CardTitle>
              <Progress value={(done / Math.max(1, inv.agents.length)) * 100} aria-label="Agent progress" className="mt-2" />
            </CardHeader>
            <CardContent><AgentPanel agents={inv.agents} /></CardContent>
          </Card>
          {inv.stats && Object.keys(inv.stats).length > 0 && (
            <Card>
              <CardHeader><CardTitle className="text-base">Run statistics</CardTitle></CardHeader>
              <CardContent>
                <dl className="grid grid-cols-2 gap-3">
                  <KeyValue label="Assets examined">{inv.stats.assets_examined ?? "—"}</KeyValue>
                  <KeyValue label="Queries run">{inv.stats.queries_executed ?? "—"}</KeyValue>
                  <KeyValue label="Queries rejected">{inv.stats.queries_rejected ?? "—"}</KeyValue>
                  <KeyValue label="Chunks retrieved">{inv.stats.retrieved_chunks ?? "—"}</KeyValue>
                  <KeyValue label="Embeddings">{inv.stats.embedder ?? "—"}</KeyValue>
                  <KeyValue label="LLM">{inv.stats.llm ?? "none"}{inv.stats.llm_calls ? ` (${inv.stats.llm_calls} calls)` : ""}</KeyValue>
                </dl>
              </CardContent>
            </Card>
          )}
        </div>

        <div className="min-w-0 space-y-6">
          {rep && (
            <Alert className={rep.conclusion === "inconclusive" ? "border-amber-500/40" : "border-emerald-500/40"}>
              <ClipboardList />
              <AlertTitle>{rep.headline}</AlertTitle>
              <AlertDescription>
                <p>{rep.uncertainty}</p>
                <Link href={`/investigations/${id}/report`} className="mt-1 text-primary underline-offset-4 hover:underline">Open the full report</Link>
              </AlertDescription>
            </Alert>
          )}

          <Tabs defaultValue="overview">
            <TabsList className="w-full flex-wrap justify-start sm:w-auto">
              <TabsTrigger value="overview">Overview</TabsTrigger>
              <TabsTrigger value="graph">Dependency graph</TabsTrigger>
              <TabsTrigger value="hypotheses">Hypotheses ({hypotheses.length})</TabsTrigger>
              <TabsTrigger value="evidence">Evidence ({inv.findings.length})</TabsTrigger>
              <TabsTrigger value="queries">Queries ({inv.queries.length})</TabsTrigger>
              <TabsTrigger value="timeline">Timeline</TabsTrigger>
            </TabsList>

            <TabsContent value="overview" className="mt-4 space-y-6">
              <SectionCard title="Incident" description="As reported">
                <p className="whitespace-pre-line text-sm">{inv.incident.description}</p>
                {inv.uploads.length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {inv.uploads.map((u) => <Badge key={u.id} variant="secondary" className="font-mono">{u.filename} · {u.doc_type}</Badge>)}
                  </div>
                )}
              </SectionCard>
              {inv.structured_incident ? (
                <SectionCard title="Structured incident" description="Produced by the Metric Interpreter">
                  <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                    <KeyValue label="Metric">{inv.structured_incident.metric ?? "—"}</KeyValue>
                    <KeyValue label="Source">{inv.structured_incident.metric_asset ? `${inv.structured_incident.metric_asset}.${inv.structured_incident.metric_column}` : "—"}</KeyValue>
                    <KeyValue label="Symptom">{inv.structured_incident.symptom.replace(/_/g, " ")}</KeyValue>
                    <KeyValue label="Reported change">{pctPoints(inv.structured_incident.reported_change_pct)}</KeyValue>
                    <KeyValue label="Period">{inv.structured_incident.period_start ?? "—"} → {inv.structured_incident.period_end ?? "—"}</KeyValue>
                    <KeyValue label="Baseline">{inv.structured_incident.baseline ?? "—"}</KeyValue>
                  </dl>
                  {inv.structured_incident.missing_information.length > 0 && (
                    <p className="mt-3 text-xs text-amber-700 dark:text-amber-300">Missing information: {inv.structured_incident.missing_information.join("; ")}</p>
                  )}
                  {obs && (
                    <div className="mt-4 border-t pt-4">
                      <p className="mb-2 text-sm">
                        Measured in the warehouse: <span className="font-medium">{pctPoints(obs.measured_change_pct)}</span> on {obs.date} vs {obs.baseline}
                        <span className="text-muted-foreground"> ({obs.status.replace(/_/g, " ")})</span>
                      </p>
                      {obs.series?.length > 0 && <MetricChart obs={obs} />}
                    </div>
                  )}
                </SectionCard>
              ) : active ? (
                <Card><CardContent className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" /> Interpreting the incident…</CardContent></Card>
              ) : null}
            </TabsContent>

            <TabsContent value="graph" className="mt-4 space-y-3">
              {pipeline.error && <ErrorState error={pipeline.error} onRetry={pipeline.reload} />}
              {pipeline.data?.graph ? (
                <>
                  <PipelineGraph graph={pipeline.data.graph} highlightPath={inv.dependency_path} rootKey={rootKey} height={480} />
                  <GraphLegend showPath />
                  {inv.dependency_path.length > 0 && (
                    <p className="text-sm text-muted-foreground">Investigated path: <span className="font-mono text-foreground">{inv.dependency_path.join(" → ")}</span></p>
                  )}
                </>
              ) : !pipeline.error && <LoadingBlock rows={2} />}
            </TabsContent>

            <TabsContent value="hypotheses" className="mt-4 space-y-3">
              {hypotheses.length === 0 ? (
                <EmptyState icon={ClipboardList} title={active ? "Hypotheses are generated by agent 4" : "No hypotheses"}
                  description={active ? "They appear here once Hypothesis Testing has run." : "No candidate cause had any supporting evidence."} />
              ) : hypotheses.map((h, i) => (
                <HypothesisCard key={h.key ?? h.id ?? i} h={h} defaultOpen={i === 0}
                  queries={h.key ? inv.queries.filter((q) => q.hypothesis_key === h.key) : []} />
              ))}
            </TabsContent>

            <TabsContent value="evidence" className="mt-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <p className="text-sm text-muted-foreground">Every finding records its source so it can be traced.</p>
                <Select value={findingFilter} onValueChange={setFindingFilter}>
                  <SelectTrigger className="w-48" aria-label="Filter findings by type"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All types</SelectItem>
                    {findingTypes.map((t) => <SelectItem key={t} value={t}>{t.replace(/_/g, " ")}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
              <FindingList findings={findings} />
            </TabsContent>

            <TabsContent value="queries" className="mt-4 space-y-3">
              {inv.queries.length === 0 ? (
                <EmptyState icon={Database} title="No diagnostic queries" description="Queries appear here as agents run them. Each one is validated as a read-only SELECT before execution." />
              ) : inv.queries.map((q) => <QueryCard key={q.id} q={q} compact />)}
            </TabsContent>

            <TabsContent value="timeline" className="mt-4">
              {timeline.length === 0 ? <p className="text-sm text-muted-foreground">No events yet.</p> : (
                <ol className="relative space-y-3 border-l pl-5">
                  {timeline.map((t, i) => (
                    <li key={i} className="text-sm">
                      <span className={`absolute -left-[5px] mt-1.5 size-2.5 rounded-full ${t.type === "error" ? "bg-red-500" : t.type === "complete" ? "bg-emerald-500" : "bg-primary/60"}`} />
                      <div className="text-xs text-muted-foreground">{parseTs(t.t).toLocaleTimeString()} · {t.agent}</div>
                      <div className="break-words">{t.message}</div>
                    </li>
                  ))}
                </ol>
              )}
            </TabsContent>
          </Tabs>
          {inv.root_cause_category && !rep && <p className="text-sm text-muted-foreground">Top category: {categoryLabel(inv.root_cause_category)}</p>}
        </div>
      </div>
    </>
  )
}
