"use client"

import Link from "next/link"
import { useRouter, useSearchParams } from "next/navigation"
import { Suspense, useEffect, useState } from "react"
import { AlertTriangle, FlaskConical, GitCommit, Link2, Loader2, Play, Plus, Trash2, Upload, Workflow, X } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Code, EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/common"
import { GraphLegend, PipelineGraph } from "@/components/pipeline-graph"
import { FileDropzone } from "@/components/file-dropzone"
import { ConfirmButton } from "@/components/confirm"
import { api, ApiError } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { categoryLabel, fmtDate } from "@/lib/format"
import type { Pipeline } from "@/lib/types"

type AssetDetail = {
  key: string; name: string; asset_type: string; description: string; sql: string | null; file_path: string | null
  columns: { name: string; type?: string | null; description?: string }[]; metrics: { name: string; column?: string; description?: string }[]
  provenance: string[]; direct_upstream: string[]; direct_downstream: string[]; all_upstream: string[]; all_downstream: string[]
  commits: { sha: string; date: string; author: string; message: string }[]
  dq_results: { test: string; status: string; column?: string; message?: string }[]
}
type Sample = { id: string; title: string; fault_type: string; suite: string }

function errText(e: unknown) {
  return e instanceof ApiError ? e.full : String(e)
}

function Explorer() {
  const router = useRouter()
  const params = useSearchParams()
  const list = useApi<Pipeline[]>("/api/pipelines")
  const [pid, setPid] = useState<string | null>(params.get("id"))
  useEffect(() => {
    if (list.data?.length && (!pid || !list.data.some((p) => p.id === pid))) setPid(list.data[0].id)
  }, [list.data, pid])
  const detail = useApi<Pipeline>(pid ? `/api/pipelines/${pid}` : null)
  const [selected, setSelected] = useState<string | null>(null)
  const [focus, setFocus] = useState<"both" | "upstream" | "downstream" | "none">("both")
  const asset = useApi<AssetDetail>(pid && selected ? `/api/pipelines/${pid}/assets/${encodeURIComponent(selected)}` : null)

  function choose(id: string) {
    setPid(id)
    setSelected(null)
    router.replace(`/pipelines?id=${id}`)
  }
  async function refreshAll(newId?: string) {
    await list.reload()
    if (newId) choose(newId)
    else detail.reload()
  }
  async function remove() {
    try {
      await api(`/api/pipelines/${pid}`, { method: "DELETE" })
      toast.success("Pipeline deleted")
      setPid(null)
      setSelected(null)
      await list.reload()
    } catch (e) {
      toast.error(errText(e))
      throw e
    }
  }

  const p = detail.data
  const graph = p?.graph
  return (
    <>
      <PageHeader title="Pipeline explorer" description="Inspect lineage, assets, code and recent changes. Upload artefacts to register or update a pipeline."
        actions={<>
          <SampleDialog onDone={(id) => refreshAll(id)} />
          <CreateDialog onDone={(id) => refreshAll(id)} />
        </>} />
      {list.error && <ErrorState error={list.error} onRetry={list.reload} />}
      {list.loading && <LoadingBlock rows={4} />}
      {list.data && list.data.length === 0 && (
        <EmptyState icon={Workflow} title="No pipelines yet" description="Add a synthetic sample pipeline or create one and upload its dbt manifest, SQL, logs and Git history." />
      )}
      {list.data && list.data.length > 0 && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Select value={pid ?? undefined} onValueChange={choose}>
              <SelectTrigger className="w-72" aria-label="Pipeline"><SelectValue placeholder="Choose a pipeline" /></SelectTrigger>
              <SelectContent>{list.data.map((x) => <SelectItem key={x.id} value={x.id}>{x.name}</SelectItem>)}</SelectContent>
            </Select>
            {p && <>
              <UploadDialog pipeline={p} onDone={() => refreshAll()} />
              <EdgeDialog pipeline={p} onDone={() => detail.reload()} />
              <Button variant="outline" asChild><Link href={`/investigations/new?pipeline=${p.id}`}><Play /> Investigate</Link></Button>
              <ConfirmButton title={`Delete “${p.name}”?`} onConfirm={remove}
                description="The pipeline, its assets, lineage and uploaded evidence will be removed. Investigations that used it keep their reports. This cannot be undone."
                trigger={<Button variant="outline" size="icon" aria-label="Delete pipeline"><Trash2 /></Button>} />
            </>}
          </div>
          {detail.error && <ErrorState error={detail.error} onRetry={detail.reload} />}
          {p && (
            <>
              <div className="flex flex-wrap gap-2 text-xs">
                {p.is_demo && <Badge variant="secondary"><FlaskConical /> synthetic sample</Badge>}
                <Badge variant="outline">{p.assets} assets</Badge>
                <Badge variant="outline">{p.edges} dependencies</Badge>
                <Badge variant="outline">{p.counts.commits} commits</Badge>
                <Badge variant="outline">{p.counts.dq_results} test results</Badge>
                <Badge variant="outline">{p.counts.runs} run events</Badge>
                <Badge variant="outline">{p.has_warehouse ? "queryable data" : "no queryable data"}</Badge>
                {graph && !graph.is_dag && <Badge variant="destructive">graph contains a cycle</Badge>}
              </div>
              {p.description && <p className="text-sm text-muted-foreground">{p.description}</p>}
              {graph && graph.nodes.length === 0 ? (
                <EmptyState icon={Upload} title="No lineage yet" description="Upload a dbt manifest.json, OpenLineage events, a lineage.json or SQL models to build the dependency graph." />
              ) : graph && (
                <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_380px]">
                  <div className="min-w-0 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <GraphLegend />
                      <Select value={focus} onValueChange={(v) => setFocus(v as typeof focus)}>
                        <SelectTrigger size="sm" className="w-48" aria-label="Highlight on selection"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="both">Highlight up- and downstream</SelectItem>
                          <SelectItem value="upstream">Highlight upstream only</SelectItem>
                          <SelectItem value="downstream">Highlight downstream only</SelectItem>
                          <SelectItem value="none">No highlighting</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <PipelineGraph graph={graph} selected={selected} onSelect={setSelected} focus={focus} height={520} />
                    {graph.discrepancies && graph.discrepancies.length > 0 && (
                      <Alert>
                        <AlertTriangle />
                        <AlertDescription>
                          <p className="font-medium text-foreground">Lineage discrepancies ({graph.discrepancies.length})</p>
                          <ul className="mt-1 list-disc pl-4 text-xs">{graph.discrepancies.map((d, i) => <li key={i}>{d.message}</li>)}</ul>
                        </AlertDescription>
                      </Alert>
                    )}
                  </div>
                  <AssetPanel selected={selected} asset={asset} onSelect={setSelected} onClose={() => setSelected(null)} />
                </div>
              )}
            </>
          )}
          {pid && detail.loading && !p && <LoadingBlock rows={3} />}
        </div>
      )}
    </>
  )
}

function AssetPanel({ selected, asset, onSelect, onClose }: {
  selected: string | null; asset: ReturnType<typeof useApi<AssetDetail>>; onSelect: (k: string) => void; onClose: () => void
}) {
  if (!selected) {
    return <Card><CardContent className="py-10 text-center text-sm text-muted-foreground">Select an asset in the graph to see its columns, SQL, dependencies, commits and tests.</CardContent></Card>
  }
  const a = asset.data
  return (
    <Card className="min-w-0">
      <CardHeader className="flex flex-row items-start justify-between gap-2">
        <div className="min-w-0">
          <CardTitle className="truncate text-base">{a?.name ?? selected}</CardTitle>
          <CardDescription className="truncate font-mono text-xs">{selected}</CardDescription>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close asset panel"><X /></Button>
      </CardHeader>
      <CardContent>
        {asset.error && <ErrorState error={asset.error} />}
        {!a && !asset.error && <LoadingBlock rows={2} />}
        {a && (
          <Tabs defaultValue="info">
            <TabsList className="w-full">
              <TabsTrigger value="info">Info</TabsTrigger>
              <TabsTrigger value="sql" disabled={!a.sql}>SQL</TabsTrigger>
              <TabsTrigger value="changes">Changes</TabsTrigger>
            </TabsList>
            <TabsContent value="info" className="mt-3 space-y-4 text-sm">
              <div className="flex flex-wrap gap-1.5">
                <Badge variant="secondary">{a.asset_type}</Badge>
                {a.provenance.map((x) => <Badge key={x} variant="outline">{x}</Badge>)}
              </div>
              {a.description && <p className="text-muted-foreground">{a.description}</p>}
              <DepList label="Direct upstream" keys={a.direct_upstream} onSelect={onSelect} />
              <DepList label="Direct downstream" keys={a.direct_downstream} onSelect={onSelect} />
              <p className="text-xs text-muted-foreground">{a.all_upstream.length} assets upstream in total, {a.all_downstream.length} downstream.</p>
              {a.metrics.length > 0 && (
                <div>
                  <h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Metrics</h4>
                  <ul className="space-y-0.5">{a.metrics.map((m) => <li key={m.name}><span className="font-mono">{m.name}</span>{m.description && <span className="text-muted-foreground"> · {m.description}</span>}</li>)}</ul>
                </div>
              )}
              {a.columns.length > 0 && (
                <div>
                  <h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Columns ({a.columns.length})</h4>
                  <ul className="max-h-48 overflow-y-auto rounded border text-xs">
                    {a.columns.map((c) => <li key={c.name} className="flex justify-between border-b px-2 py-1 last:border-0"><span className="font-mono">{c.name}</span><span className="text-muted-foreground">{c.type ?? ""}</span></li>)}
                  </ul>
                </div>
              )}
              {a.file_path && <p className="truncate text-xs text-muted-foreground">File: <span className="font-mono">{a.file_path}</span></p>}
            </TabsContent>
            <TabsContent value="sql" className="mt-3">{a.sql && <Code className="max-h-[420px]">{a.sql}</Code>}</TabsContent>
            <TabsContent value="changes" className="mt-3 space-y-4 text-sm">
              <div>
                <h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Commits touching this asset</h4>
                {a.commits.length === 0 ? <p className="text-muted-foreground">None recorded.</p> : (
                  <ul className="space-y-2">{a.commits.map((c) => (
                    <li key={c.sha} className="flex gap-2"><GitCommit className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                      <div className="min-w-0"><div className="break-words">{c.message}</div><div className="text-xs text-muted-foreground"><span className="font-mono">{c.sha.slice(0, 8)}</span> · {c.author} · {fmtDate(c.date)}</div></div></li>
                  ))}</ul>
                )}
              </div>
              <div>
                <h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Data-quality tests</h4>
                {a.dq_results.length === 0 ? <p className="text-muted-foreground">No test results uploaded.</p> : (
                  <ul className="space-y-1">{a.dq_results.map((t, i) => (
                    <li key={i} className="flex items-start justify-between gap-2"><span className="break-all font-mono text-xs">{t.test}</span>
                      <Badge variant={t.status === "fail" ? "destructive" : "outline"}>{t.status}</Badge></li>
                  ))}</ul>
                )}
              </div>
            </TabsContent>
          </Tabs>
        )}
      </CardContent>
    </Card>
  )
}

function DepList({ label, keys, onSelect }: { label: string; keys: string[]; onSelect: (k: string) => void }) {
  return (
    <div>
      <h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">{label}</h4>
      {keys.length === 0 ? <p className="text-muted-foreground">None</p> : (
        <div className="flex flex-wrap gap-1">{keys.map((k) => <Button key={k} size="sm" variant="outline" className="h-6 font-mono text-xs" onClick={() => onSelect(k)}>{k}</Button>)}</div>
      )}
    </div>
  )
}

function CreateDialog({ onDone }: { onDone: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState("")
  const [desc, setDesc] = useState("")
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (name.trim().length < 2) return setError("Name must be at least 2 characters.")
    setBusy(true)
    setError(null)
    try {
      const p = await api<Pipeline>("/api/pipelines", { body: { name: name.trim(), description: desc.trim() } })
      if (files.length) {
        const form = new FormData()
        files.forEach((f) => form.append("files", f))
        try {
          await api(`/api/pipelines/${p.id}/files`, { form, method: "POST" })
        } catch (e) {
          toast.error(`Pipeline created, but the upload failed: ${errText(e)}`)
        }
      }
      toast.success("Pipeline created")
      setOpen(false)
      setName(""); setDesc(""); setFiles([])
      onDone(p.id)
    } catch (e) {
      setError(errText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !busy && setOpen(o)}>
      <DialogTrigger asChild><Button><Plus /> New pipeline</Button></DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>Register a pipeline</DialogTitle>
            <DialogDescription>Upload its artefacts now or later: dbt target/manifest.json and run_results.json, OpenLineage events (.json/.jsonl), lineage.json, SQL models, git commits.json or .patch files, logs, schema snapshots and CSV extracts (loaded into a read-only diagnostic database).</DialogDescription>
          </DialogHeader>
          {error && <Alert variant="destructive"><AlertDescription className="whitespace-pre-line">{error}</AlertDescription></Alert>}
          <div className="space-y-1.5"><Label htmlFor="pname">Name</Label><Input id="pname" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} /></div>
          <div className="space-y-1.5"><Label htmlFor="pdesc">Description</Label><Textarea id="pdesc" value={desc} onChange={(e) => setDesc(e.target.value)} maxLength={2000} rows={2} /></div>
          <FileDropzone files={files} onChange={setFiles} disabled={busy} />
          <DialogFooter><Button type="submit" disabled={busy}>{busy && <Loader2 className="animate-spin" />} Create</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function SampleDialog({ onDone }: { onDone: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  const samples = useApi<Sample[]>(open ? "/api/pipelines/samples" : null)
  const [busy, setBusy] = useState<string | null>(null)
  async function add(id: string) {
    setBusy(id)
    try {
      const p = await api<Pipeline>("/api/pipelines/samples", { body: { scenario_id: id } })
      toast.success(`Added ${p.name}`)
      setOpen(false)
      onDone(p.id)
    } catch (e) {
      toast.error(errText(e))
    } finally {
      setBusy(null)
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !busy && setOpen(o)}>
      <DialogTrigger asChild><Button variant="outline"><FlaskConical /> Add sample</Button></DialogTrigger>
      <DialogContent className="max-h-[85dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Synthetic sample pipelines</DialogTitle>
          <DialogDescription>Each sample is the same five-stage revenue pipeline with one controlled fault (or none, for controls) injected on 2026-12-10, plus its artefacts and a sample incident. These are the evaluation benchmark scenarios.</DialogDescription>
        </DialogHeader>
        {samples.error && <ErrorState error={samples.error} />}
        {samples.loading && <LoadingBlock rows={3} />}
        {samples.data && (
          <ul className="divide-y rounded-md border">
            {samples.data.map((s) => (
              <li key={s.id} className="flex items-center justify-between gap-3 px-3 py-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{s.title}</div>
                  <div className="text-xs text-muted-foreground"><span className="font-mono">{s.id}</span> · suite {s.suite} · {categoryLabel(s.fault_type)}</div>
                </div>
                <Button size="sm" variant="outline" disabled={!!busy} onClick={() => add(s.id)}>{busy === s.id ? <Loader2 className="animate-spin" /> : <Plus />} Add</Button>
              </li>
            ))}
          </ul>
        )}
      </DialogContent>
    </Dialog>
  )
}

function UploadDialog({ pipeline, onDone }: { pipeline: Pipeline; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function submit() {
    if (!files.length) return
    setBusy(true)
    setError(null)
    try {
      const form = new FormData()
      files.forEach((f) => form.append("files", f))
      const r = await api<{ documents: { filename: string; doc_type: string }[] }>(`/api/pipelines/${pipeline.id}/files`, { form, method: "POST" })
      toast.success(`Uploaded ${r.documents.length} file(s): ${r.documents.map((d) => `${d.filename} (${d.doc_type})`).join(", ")}`)
      setFiles([])
      setOpen(false)
      onDone()
    } catch (e) {
      setError(errText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !busy && setOpen(o)}>
      <DialogTrigger asChild><Button variant="outline"><Upload /> Upload artefacts</Button></DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Upload to {pipeline.name}</DialogTitle>
          <DialogDescription>Files are validated, typed automatically, indexed for retrieval and used to rebuild the lineage graph.{pipeline.is_demo ? " CSV files are not loaded into sample pipelines' data." : " CSV files are loaded as tables into this pipeline's read-only diagnostic database."}</DialogDescription>
        </DialogHeader>
        {error && <Alert variant="destructive"><AlertDescription className="whitespace-pre-line">{error}</AlertDescription></Alert>}
        <FileDropzone files={files} onChange={setFiles} disabled={busy} />
        <DialogFooter><Button onClick={submit} disabled={busy || !files.length}>{busy && <Loader2 className="animate-spin" />} Upload</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function EdgeDialog({ pipeline, onDone }: { pipeline: Pipeline; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const keys = pipeline.graph?.nodes.map((n) => n.key) ?? []
  const [up, setUp] = useState("")
  const [down, setDown] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!up.trim() || !down.trim() || up.trim() === down.trim()) return setError("Enter two different asset keys.")
    setBusy(true)
    setError(null)
    try {
      await api(`/api/pipelines/${pipeline.id}/edges`, { body: { upstream: up.trim(), downstream: down.trim() } })
      toast.success("Dependency added")
      setOpen(false); setUp(""); setDown("")
      onDone()
    } catch (e) {
      setError(errText(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !busy && setOpen(o)}>
      <DialogTrigger asChild><Button variant="outline"><Link2 /> Add dependency</Button></DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>Add a manual dependency</DialogTitle>
            <DialogDescription>For links that no artefact records, such as a dashboard reading a table. Manual edges are marked with provenance “manual”. Unknown keys are created as new assets.</DialogDescription>
          </DialogHeader>
          {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
          <datalist id="asset-keys">{keys.map((k) => <option key={k} value={k} />)}</datalist>
          <div className="space-y-1.5"><Label htmlFor="up">Upstream asset</Label><Input id="up" list="asset-keys" value={up} onChange={(e) => setUp(e.target.value)} className="font-mono" /></div>
          <div className="space-y-1.5"><Label htmlFor="down">Downstream asset</Label><Input id="down" list="asset-keys" value={down} onChange={(e) => setDown(e.target.value)} className="font-mono" /></div>
          <DialogFooter><Button type="submit" disabled={busy}>{busy && <Loader2 className="animate-spin" />} Add</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export default function Page() {
  return <Suspense fallback={<LoadingBlock rows={4} />}><Explorer /></Suspense>
}
