"use client"

import { useEffect, useState } from "react"
import { FileSearch, Search, ShieldAlert, Trash2, X } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Code, EmptyState, ErrorState, LoadingBlock, PageHeader } from "@/components/common"
import { ConfirmButton } from "@/components/confirm"
import { api, ApiError } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { bytes, fmtDate } from "@/lib/format"
import type { Pipeline } from "@/lib/types"

type Doc = {
  id: string; filename: string; doc_type: string; size_bytes: number; sha256: string; origin: string; pipeline_id: string | null
  investigation_id: string | null; meta: Record<string, unknown>; chunks: number; created_at: string
}
type DocDetail = {
  id: string; filename: string; doc_type: string; size_bytes: number; origin: string; content: string; truncated: boolean
  embedding_model: string | null; meta: Record<string, unknown>
  chunks: { index: number; start_line: number | null; end_line: number | null; asset_keys: string[]; flags: string[]; content: string }[]
}

export default function EvidencePage() {
  const [q, setQ] = useState("")
  const [debounced, setDebounced] = useState("")
  const [type, setType] = useState("all")
  const [pipeline, setPipeline] = useState("all")
  const [open, setOpen] = useState<string | null>(null)
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 300)
    return () => clearTimeout(t)
  }, [q])
  const qs = new URLSearchParams()
  if (debounced) qs.set("q", debounced)
  if (type !== "all") qs.set("doc_type", type)
  if (pipeline !== "all") qs.set("pipeline_id", pipeline)
  const { data, error, loading, reload, setData } = useApi<{ types: string[]; documents: Doc[] }>(`/api/evidence?${qs}`)
  const pipelines = useApi<Pipeline[]>("/api/pipelines")
  const pname = (id: string | null) => pipelines.data?.find((p) => p.id === id)?.name ?? "—"

  async function remove(id: string) {
    try {
      await api(`/api/evidence/${id}`, { method: "DELETE" })
      setData((d) => d ? { ...d, documents: d.documents.filter((x) => x.id !== id) } : d)
      toast.success("Document deleted; the pipeline's lineage was rebuilt")
    } catch (e) {
      toast.error(e instanceof ApiError ? e.full : String(e))
      throw e
    }
  }

  return (
    <>
      <PageHeader title="Evidence repository" description="All uploaded and sample artefacts, typed, chunked and indexed for hybrid retrieval." />
      <Card>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2">
            <div className="relative min-w-56 flex-1">
              <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input placeholder="Search file names and content" value={q} onChange={(e) => setQ(e.target.value)} className="pl-8" maxLength={200} aria-label="Search evidence" />
            </div>
            <Select value={type} onValueChange={setType}>
              <SelectTrigger className="w-44" aria-label="Document type"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All types</SelectItem>
                {(data?.types ?? []).map((t) => <SelectItem key={t} value={t}>{t.replace(/_/g, " ")}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={pipeline} onValueChange={setPipeline}>
              <SelectTrigger className="w-56" aria-label="Pipeline"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All pipelines</SelectItem>
                {(pipelines.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}
              </SelectContent>
            </Select>
            {(q || type !== "all" || pipeline !== "all") && <Button variant="ghost" onClick={() => { setQ(""); setType("all"); setPipeline("all") }}><X /> Clear</Button>}
          </div>
          {error && <ErrorState error={error} onRetry={reload} />}
          {loading && !data && <LoadingBlock rows={4} />}
          {data && (data.documents.length === 0 ? (
            <EmptyState icon={FileSearch} title={q || type !== "all" || pipeline !== "all" ? "No documents match" : "No evidence yet"}
              description="Upload artefacts in the Pipeline explorer or attach files to an investigation." />
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>File</TableHead><TableHead>Type</TableHead><TableHead>Pipeline</TableHead><TableHead>Scope</TableHead>
                    <TableHead className="text-right">Size</TableHead><TableHead className="text-right">Chunks</TableHead><TableHead>Added</TableHead><TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.documents.map((d) => (
                    <TableRow key={d.id}>
                      <TableCell className="max-w-72"><button className="truncate text-left font-mono text-xs hover:underline" onClick={() => setOpen(d.id)}>{d.filename}</button></TableCell>
                      <TableCell><Badge variant="secondary">{d.doc_type.replace(/_/g, " ")}</Badge></TableCell>
                      <TableCell className="max-w-48 truncate text-xs">{pname(d.pipeline_id)}</TableCell>
                      <TableCell className="text-xs">{d.investigation_id ? "investigation" : d.origin === "demo" ? "sample" : "pipeline"}</TableCell>
                      <TableCell className="text-right text-xs tabular-nums">{bytes(d.size_bytes)}</TableCell>
                      <TableCell className="text-right text-xs tabular-nums">{d.chunks}</TableCell>
                      <TableCell className="text-xs whitespace-nowrap">{fmtDate(d.created_at)}</TableCell>
                      <TableCell className="text-right whitespace-nowrap">
                        <Button variant="ghost" size="sm" onClick={() => setOpen(d.id)}>View</Button>
                        <ConfirmButton title={`Delete ${d.filename}?`} onConfirm={() => remove(d.id)}
                          description="The file and its index entries are removed and the pipeline's lineage is rebuilt without it. Past reports are not changed. This cannot be undone."
                          trigger={<Button variant="ghost" size="icon" aria-label={`Delete ${d.filename}`}><Trash2 /></Button>} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="mt-2 text-xs text-muted-foreground">{data.documents.length} document(s)</p>
            </div>
          ))}
        </CardContent>
      </Card>
      {open && <DocDialog id={open} q={debounced} onClose={() => setOpen(null)} />}
    </>
  )
}

function DocDialog({ id, q, onClose }: { id: string; q: string; onClose: () => void }) {
  const { data, error } = useApi<DocDetail>(`/api/evidence/${id}${q ? `?q=${encodeURIComponent(q)}` : ""}`)
  const flagged = data?.chunks.filter((c) => c.flags.length) ?? []
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[88dvh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle className="font-mono text-base">{data?.filename ?? "Loading…"}</DialogTitle>
          {data && <DialogDescription>{data.doc_type.replace(/_/g, " ")} · {bytes(data.size_bytes)} · {data.chunks.length} chunk(s){q ? ` matching “${q}”` : ""} · embeddings: {data.embedding_model ?? "none"}</DialogDescription>}
        </DialogHeader>
        {error && <ErrorState error={error} />}
        {!data && !error && <LoadingBlock rows={3} />}
        {data && (
          <>
            {flagged.length > 0 && (
              <p className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/5 p-2 text-xs text-amber-800 dark:text-amber-200">
                <ShieldAlert className="mt-0.5 size-4 shrink-0" />
                {flagged.length} chunk(s) contain instruction-like text. Agents treat it as data and never follow it.
              </p>
            )}
            <Tabs defaultValue="chunks">
              <TabsList><TabsTrigger value="chunks">Indexed chunks</TabsTrigger><TabsTrigger value="raw">Raw content</TabsTrigger></TabsList>
              <TabsContent value="chunks" className="mt-3 space-y-3">
                {data.chunks.length === 0 && <p className="text-sm text-muted-foreground">No chunks{q ? " match the search" : ""}.</p>}
                {data.chunks.map((c) => (
                  <div key={c.index} className="space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                      <span>#{c.index}</span>{c.start_line != null && <span>lines {c.start_line}–{c.end_line}</span>}
                      {c.asset_keys.map((k) => <Badge key={k} variant="outline" className="font-mono">{k}</Badge>)}
                      {c.flags.map((f) => <Badge key={f} variant="outline" className="border-amber-500/50 text-amber-700 dark:text-amber-300">{f.replace(/_/g, " ")}</Badge>)}
                    </div>
                    <Code className="max-h-56 whitespace-pre-wrap">{c.content}</Code>
                  </div>
                ))}
              </TabsContent>
              <TabsContent value="raw" className="mt-3">
                <Code className="max-h-[60dvh]">{data.content}</Code>
                {data.truncated && <p className="mt-1 text-xs text-muted-foreground">Showing the first 200,000 characters.</p>}
              </TabsContent>
            </Tabs>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
