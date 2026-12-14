"use client"

import Link from "next/link"
import { useMemo, useState } from "react"
import { GitCompare, History, PlusCircle, Search, Trash2, X } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Checkbox } from "@/components/ui/checkbox"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, ScoreBar, StatusBadge } from "@/components/common"
import { ConfirmButton } from "@/components/confirm"
import { api, ApiError } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { categoryLabel, fmtDate, MODE_LABELS, pctPoints } from "@/lib/format"
import type { InvestigationDetail, InvestigationSummary, Report } from "@/lib/types"

export default function HistoryPage() {
  const { data, error, loading, reload, setData } = useApi<InvestigationSummary[]>("/api/investigations", { poll: 8000 })
  const [q, setQ] = useState("")
  const [status, setStatus] = useState("all")
  const [category, setCategory] = useState("all")
  const [pipeline, setPipeline] = useState("all")
  const [from, setFrom] = useState("")
  const [to, setTo] = useState("")
  const [selected, setSelected] = useState<string[]>([])
  const [comparing, setComparing] = useState(false)

  const pipelines = useMemo(() => Array.from(new Map((data ?? []).filter((i) => i.pipeline_id).map((i) => [i.pipeline_id!, i.pipeline_name ?? "—"])).entries()), [data])
  const categories = useMemo(() => Array.from(new Set((data ?? []).map((i) => i.root_cause_category).filter(Boolean) as string[])).sort(), [data])
  const rows = (data ?? []).filter((i) =>
    (!q || i.title.toLowerCase().includes(q.toLowerCase()) || (i.metric ?? "").toLowerCase().includes(q.toLowerCase())) &&
    (status === "all" || i.status === status || i.conclusion === status) &&
    (category === "all" || i.root_cause_category === category) &&
    (pipeline === "all" || i.pipeline_id === pipeline) &&
    (!from || i.created_at.slice(0, 10) >= from) && (!to || i.created_at.slice(0, 10) <= to))
  const filtered = q || status !== "all" || category !== "all" || pipeline !== "all" || from || to

  function toggle(id: string) {
    setSelected((s) => s.includes(id) ? s.filter((x) => x !== id) : s.length >= 2 ? [s[1], id] : [...s, id])
  }
  async function remove(id: string) {
    try {
      await api(`/api/investigations/${id}`, { method: "DELETE" })
      setData((d) => d?.filter((x) => x.id !== id) ?? null)
      setSelected((s) => s.filter((x) => x !== id))
      toast.success("Investigation deleted")
    } catch (e) {
      toast.error(e instanceof ApiError ? e.full : String(e))
      throw e
    }
  }

  return (
    <>
      <PageHeader title="Investigation history" description="Open, compare, export or delete past investigations."
        actions={<>
          <Button variant="outline" disabled={selected.length !== 2} onClick={() => setComparing(true)}><GitCompare /> Compare {selected.length}/2</Button>
          <Button asChild><Link href="/investigations/new"><PlusCircle /> New</Link></Button>
        </>} />
      {error && <ErrorState error={error} onRetry={reload} />}
      {loading && !data && <LoadingBlock rows={5} />}
      {data && (
        <Card>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-end gap-2">
              <div className="relative min-w-48 flex-1">
                <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
                <Input placeholder="Search title or metric" value={q} onChange={(e) => setQ(e.target.value)} className="pl-8" aria-label="Search" />
              </div>
              <Select value={status} onValueChange={setStatus}>
                <SelectTrigger className="w-40" aria-label="Status"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">Any status</SelectItem>
                  {["running", "completed", "failed", "confirmed", "strongly_supported", "inconclusive"].map((s) => <SelectItem key={s} value={s} className="capitalize">{s.replace("_", " ")}</SelectItem>)}
                </SelectContent>
              </Select>
              <Select value={category} onValueChange={setCategory}>
                <SelectTrigger className="w-48" aria-label="Root-cause category"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">Any category</SelectItem>
                  {categories.map((c) => <SelectItem key={c} value={c}>{categoryLabel(c)}</SelectItem>)}
                </SelectContent>
              </Select>
              <Select value={pipeline} onValueChange={setPipeline}>
                <SelectTrigger className="w-48" aria-label="Pipeline"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">Any pipeline</SelectItem>
                  {pipelines.map(([id, name]) => <SelectItem key={id} value={id}>{name}</SelectItem>)}
                </SelectContent>
              </Select>
              <Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="w-38" aria-label="From date" />
              <Input type="date" value={to} onChange={(e) => setTo(e.target.value)} className="w-38" aria-label="To date" />
              {filtered && <Button variant="ghost" onClick={() => { setQ(""); setStatus("all"); setCategory("all"); setPipeline("all"); setFrom(""); setTo("") }}><X /> Clear</Button>}
            </div>

            {data.length === 0 ? (
              <EmptyState icon={History} title="No investigations yet" action={<Button asChild size="sm"><Link href="/investigations/new">Start one</Link></Button>} />
            ) : rows.length === 0 ? (
              <p className="py-10 text-center text-sm text-muted-foreground">No investigations match the filters.</p>
            ) : (
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-8"><span className="sr-only">Select for comparison</span></TableHead>
                      <TableHead>Investigation</TableHead>
                      <TableHead>Pipeline</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Root cause</TableHead>
                      <TableHead>Mode</TableHead>
                      <TableHead>Created</TableHead>
                      <TableHead className="text-right">Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((i) => {
                      const busy = i.status === "pending" || i.status === "running"
                      return (
                        <TableRow key={i.id} data-state={selected.includes(i.id) ? "selected" : undefined}>
                          <TableCell><Checkbox checked={selected.includes(i.id)} onCheckedChange={() => toggle(i.id)} aria-label={`Select ${i.title} for comparison`} /></TableCell>
                          <TableCell className="max-w-72"><Link href={`/investigations/${i.id}`} className="block truncate font-medium hover:underline">{i.title}</Link>
                            {i.metric && <span className="text-xs text-muted-foreground">{i.metric}</span>}</TableCell>
                          <TableCell className="max-w-48 truncate">{i.pipeline_name ?? "—"}</TableCell>
                          <TableCell><StatusBadge status={i.status === "completed" ? i.conclusion ?? i.status : i.status} /></TableCell>
                          <TableCell className="max-w-48 truncate">{i.status === "completed" ? categoryLabel(i.root_cause_category) : "—"}</TableCell>
                          <TableCell className="text-xs">{MODE_LABELS[i.mode] ?? i.mode}</TableCell>
                          <TableCell className="text-xs whitespace-nowrap">{fmtDate(i.created_at)}</TableCell>
                          <TableCell className="text-right whitespace-nowrap">
                            <Button variant="ghost" size="sm" asChild><Link href={`/investigations/${i.id}`}>Open</Link></Button>
                            {i.status === "completed" && <Button variant="ghost" size="sm" asChild><Link href={`/investigations/${i.id}/report`}>Report</Link></Button>}
                            <ConfirmButton title="Delete this investigation?" description={`“${i.title}” and all of its findings, queries and report will be removed. This cannot be undone.`}
                              onConfirm={() => remove(i.id)}
                              trigger={<Button variant="ghost" size="icon" disabled={busy} aria-label={`Delete ${i.title}`}><Trash2 /></Button>} />
                          </TableCell>
                        </TableRow>
                      )
                    })}
                  </TableBody>
                </Table>
              </div>
            )}
            {data.length > 0 && <p className="text-xs text-muted-foreground">{rows.length} of {data.length} shown. Tick two rows to compare them.</p>}
          </CardContent>
        </Card>
      )}
      {comparing && selected.length === 2 && <CompareDialog ids={selected as [string, string]} onClose={() => setComparing(false)} />}
    </>
  )
}

function useBoth(id: string) {
  const d = useApi<InvestigationDetail>(`/api/investigations/${id}`)
  const r = useApi<{ report: Report }>(d.data?.has_report ? `/api/investigations/${id}/report` : null)
  return { d: d.data, r: r.data?.report, error: d.error }
}

function CompareDialog({ ids, onClose }: { ids: [string, string]; onClose: () => void }) {
  const a = useBoth(ids[0])
  const b = useBoth(ids[1])
  const cols = [a, b]
  const rows: [string, (x: typeof a) => React.ReactNode][] = [
    ["Pipeline", (x) => x.d?.pipeline_name ?? "—"],
    ["Mode", (x) => MODE_LABELS[x.d?.mode ?? ""] ?? x.d?.mode],
    ["Status", (x) => <StatusBadge status={x.d?.status} />],
    ["Conclusion", (x) => <StatusBadge status={x.d?.conclusion} />],
    ["Root-cause category", (x) => categoryLabel(x.r?.root_cause?.category ?? x.d?.root_cause_category)],
    ["Root-cause asset", (x) => <span className="font-mono">{x.r?.root_cause?.asset_key ?? "—"}</span>],
    ["Change explained", (x) => <ScoreBar value={x.r?.root_cause?.explained_fraction} />],
    ["Measured change", (x) => pctPoints(x.d?.structured_incident?.observation?.measured_change_pct)],
    ["Hypotheses", (x) => x.d?.hypotheses.length ?? "—"],
    ["Supported / rejected", (x) => x.d ? `${x.d.hypotheses.filter((h) => h.status === "supported").length} / ${x.d.hypotheses.filter((h) => h.status === "rejected").length}` : "—"],
    ["Findings", (x) => x.d?.findings.length ?? "—"],
    ["Queries run", (x) => x.d?.stats?.queries_executed ?? "—"],
    ["Dependency path", (x) => <span className="font-mono text-xs">{x.d?.dependency_path.join(" → ") || "—"}</span>],
    ["Created", (x) => fmtDate(x.d?.created_at)],
  ]
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[85dvh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>Compare investigations</DialogTitle>
          <DialogDescription>Side-by-side view of two runs, for example the same incident under different modes.</DialogDescription>
        </DialogHeader>
        {cols.some((c) => c.error) ? <ErrorState error={(a.error ?? b.error)!} /> : !a.d || !b.d ? <LoadingBlock rows={3} /> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left">
                  <th className="w-44 py-2 pr-3 text-xs text-muted-foreground" />
                  {cols.map((c, i) => <th key={i} className="py-2 pr-3 font-medium"><Link className="hover:underline" href={`/investigations/${c.d!.id}`}>{c.d!.title}</Link></th>)}
                </tr>
              </thead>
              <tbody>
                {rows.map(([label, f]) => (
                  <tr key={label} className="border-b last:border-0 align-top">
                    <td className="py-2 pr-3 text-xs text-muted-foreground">{label}</td>
                    {cols.map((c, i) => <td key={i} className="py-2 pr-3">{f(c)}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
