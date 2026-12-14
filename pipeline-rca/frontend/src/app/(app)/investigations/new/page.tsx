"use client"

import Link from "next/link"
import { useRouter, useSearchParams } from "next/navigation"
import { Suspense, useEffect, useMemo, useState } from "react"
import { FlaskConical, Info, Loader2, Play, Workflow } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/common"
import { FileDropzone } from "@/components/file-dropzone"
import { api, ApiError } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { MODE_LABELS } from "@/lib/format"
import type { Pipeline } from "@/lib/types"

type Prefs = { preferences: { default_mode: string } }

const MODE_HELP: Record<string, string> = {
  full: "All five agents with every component enabled.",
  no_dependency_graph: "Ablation: agents ignore lineage and examine every asset equally.",
  no_dependency_retrieval: "Ablation: document retrieval does not use the dependency prior.",
  no_correlation: "Ablation: evidence is not correlated across sources; each finding becomes its own hypothesis.",
  no_validation: "Ablation: hypotheses are ranked without running validation queries.",
}

function NewInvestigation() {
  const router = useRouter()
  const params = useSearchParams()
  const pipelines = useApi<Pipeline[]>("/api/pipelines")
  const settings = useApi<Prefs>("/api/settings")
  const [pipelineId, setPipelineId] = useState<string>(params.get("pipeline") ?? "")
  const [title, setTitle] = useState("")
  const [description, setDescription] = useState("")
  const [metric, setMetric] = useState("")
  const [start, setStart] = useState("")
  const [end, setEnd] = useState("")
  const [mode, setMode] = useState<string>("")
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [fe, setFe] = useState<Record<string, string>>({})

  useEffect(() => {
    if (!pipelineId && pipelines.data?.length) setPipelineId(pipelines.data[0].id)
  }, [pipelines.data, pipelineId])
  useEffect(() => {
    if (!mode && settings.data) setMode(settings.data.preferences.default_mode || "full")
  }, [settings.data, mode])

  const pipeline = useMemo(() => pipelines.data?.find((p) => p.id === pipelineId), [pipelines.data, pipelineId])

  function useSample() {
    const s = pipeline?.sample?.incident
    if (!s) return
    setTitle(s.title)
    setDescription(s.description)
    setMetric(s.metric ?? "")
    setStart(s.period_start ?? "")
    setEnd(s.period_end ?? "")
    setFe({})
  }

  function validate() {
    const e: Record<string, string> = {}
    if (!pipelineId) e.pipeline = "Choose a pipeline."
    if (title.trim().length < 3) e.title = "Title must be at least 3 characters."
    if (description.trim().length < 10) e.description = "Describe the incident (at least 10 characters)."
    if (start && end && end < start) e.end = "End date is before the start date."
    setFe(e)
    return !Object.keys(e).length
  }

  async function submit(ev: React.FormEvent) {
    ev.preventDefault()
    setError(null)
    if (!validate()) return
    const form = new FormData()
    form.set("title", title.trim())
    form.set("description", description.trim())
    form.set("pipeline_id", pipelineId)
    if (metric.trim()) form.set("metric", metric.trim())
    if (start) form.set("period_start", start)
    if (end) form.set("period_end", end)
    form.set("mode", mode || "full")
    files.forEach((f) => form.append("files", f))
    setBusy(true)
    try {
      const r = await api<{ id: string }>("/api/investigations", { form, method: "POST" })
      toast.success("Investigation started")
      router.push(`/investigations/${r.id}`)
    } catch (e) {
      setError(e instanceof ApiError ? e.full : String(e))
      setBusy(false)
    }
  }

  if (pipelines.error) return <ErrorState error={pipelines.error} onRetry={pipelines.reload} />
  if (pipelines.loading) return <LoadingBlock rows={4} />
  if (!pipelines.data?.length) {
    return (
      <>
        <PageHeader title="New investigation" />
        <EmptyState icon={Workflow} title="Register a pipeline first"
          description="An investigation needs a pipeline with lineage artefacts. Add the synthetic sample or create your own in the Pipeline explorer."
          action={<Button asChild><Link href="/pipelines">Open Pipeline explorer</Link></Button>} />
      </>
    )
  }

  return (
    <>
      <PageHeader title="New investigation" description="Describe the metric anomaly. The five agents will trace it through the pipeline's dependencies." />
      <form onSubmit={submit} noValidate className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Incident</CardTitle>
              <CardDescription>What was observed, where, and when.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {error && <Alert variant="destructive"><AlertDescription className="whitespace-pre-line">{error}</AlertDescription></Alert>}
              <div className="space-y-1.5">
                <Label htmlFor="pipeline">Pipeline</Label>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <Select value={pipelineId} onValueChange={(v) => { setPipelineId(v); setMetric("") }}>
                    <SelectTrigger id="pipeline" className="w-full sm:flex-1" aria-invalid={!!fe.pipeline}><SelectValue placeholder="Choose a pipeline" /></SelectTrigger>
                    <SelectContent>
                      {pipelines.data.map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                  {pipeline?.sample && (
                    <Button type="button" variant="outline" onClick={useSample}><FlaskConical /> Use sample incident</Button>
                  )}
                </div>
                {fe.pipeline && <p className="text-xs text-destructive">{fe.pipeline}</p>}
                {pipeline && !pipeline.has_warehouse && (
                  <p className="flex items-start gap-1.5 text-xs text-amber-700 dark:text-amber-300"><Info className="mt-0.5 size-3.5 shrink-0" />
                    This pipeline has no queryable data yet (no CSV uploads), so data-level validation queries cannot run. Upload CSV extracts in the Pipeline explorer for stronger conclusions.</p>
                )}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="title">Title</Label>
                <Input id="title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Revenue dropped on the executive dashboard" maxLength={300} aria-invalid={!!fe.title} />
                {fe.title && <p className="text-xs text-destructive">{fe.title}</p>}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="desc">Description</Label>
                <Textarea id="desc" rows={5} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={5000} aria-invalid={!!fe.description}
                  placeholder="Daily revenue on the Revenue Dashboard dropped by about 35% on 2026-12-10 compared with the previous week. Order volume looks normal." />
                {fe.description ? <p className="text-xs text-destructive">{fe.description}</p>
                  : <p className="text-xs text-muted-foreground">Mention the metric, the size and direction of the change, the date and the baseline if you know them. Missing details are listed in the report.</p>}
              </div>
              <div className="grid gap-4 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label htmlFor="metric">Metric (optional)</Label>
                  {pipeline?.metrics.length ? (
                    <Select value={metric || "__auto"} onValueChange={(v) => setMetric(v === "__auto" ? "" : v)}>
                      <SelectTrigger id="metric" className="w-full"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__auto">Infer from description</SelectItem>
                        {pipeline.metrics.map((m) => <SelectItem key={m} value={m}>{m}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  ) : (
                    <Input id="metric" value={metric} onChange={(e) => setMetric(e.target.value)} placeholder="daily_revenue" />
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="start">Period start</Label>
                  <Input id="start" type="date" value={start} onChange={(e) => setStart(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="end">Period end</Label>
                  <Input id="end" type="date" value={end} onChange={(e) => setEnd(e.target.value)} aria-invalid={!!fe.end} />
                  {fe.end && <p className="text-xs text-destructive">{fe.end}</p>}
                </div>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">Additional evidence (optional)</CardTitle>
              <CardDescription>
                Files attached here are used only by this investigation: SQL, logs, Git diffs, dbt artefacts, test results, CSV extracts or notes.
                Document text is treated as data and never as instructions to the agents.
              </CardDescription>
            </CardHeader>
            <CardContent><FileDropzone files={files} onChange={setFiles} disabled={busy} /></CardContent>
          </Card>
        </div>

        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Run configuration</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="mode">Mode</Label>
                <Select value={mode || "full"} onValueChange={setMode}>
                  <SelectTrigger id="mode" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {Object.entries(MODE_LABELS).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">{MODE_HELP[mode || "full"]}</p>
              </div>
              {pipeline && (
                <dl className="grid grid-cols-2 gap-3 rounded-md bg-muted/50 p-3 text-xs">
                  <div><dt className="text-muted-foreground">Assets</dt><dd className="font-medium">{pipeline.assets}</dd></div>
                  <div><dt className="text-muted-foreground">Dependencies</dt><dd className="font-medium">{pipeline.edges}</dd></div>
                  <div><dt className="text-muted-foreground">Commits</dt><dd className="font-medium">{pipeline.counts.commits}</dd></div>
                  <div><dt className="text-muted-foreground">Test results</dt><dd className="font-medium">{pipeline.counts.dq_results}</dd></div>
                </dl>
              )}
              <Button type="submit" className="w-full" disabled={busy}>
                {busy ? <Loader2 className="animate-spin" /> : <Play />} Start investigation
              </Button>
              <p className="text-xs text-muted-foreground">Diagnostic queries are read-only and validated. Nothing in your pipeline is changed.</p>
            </CardContent>
          </Card>
        </div>
      </form>
    </>
  )
}

export default function Page() {
  return <Suspense fallback={<LoadingBlock rows={4} />}><NewInvestigation /></Suspense>
}
