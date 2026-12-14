"use client"

import Link from "next/link"
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { AlertTriangle, ArrowRight, CheckCircle2, ClipboardList, Loader2, PlusCircle, Workflow, XCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { EmptyState, ErrorState, LoadingBlock, PageHeader, StatusBadge } from "@/components/common"
import { useApi } from "@/lib/use-api"
import { useAuth } from "@/lib/auth"
import { categoryLabel, fmtRelative } from "@/lib/format"
import type { InvestigationSummary } from "@/lib/types"

type Overview = {
  totals: { total: number; completed: number; running: number; pending: number; failed: number }
  recent: InvestigationSummary[]
  categories: { category: string; count: number }[]
  conclusions: { conclusion: string; count: number }[]
  activity: { date: string; created: number; completed: number }[]
  pipelines: {
    id: string; name: string; assets: number; edges: number; runs_observed: number; failed_runs: number; dq_tests: number
    dq_failures: number; has_run_metadata: boolean; has_dq_results: boolean; last_investigation: InvestigationSummary | null
  }[]
}

const tooltipStyle = { background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12, color: "var(--popover-foreground)" }

export default function DashboardPage() {
  const { user } = useAuth()
  const { data, error, loading, reload } = useApi<Overview>("/api/dashboard", { poll: 10000 })

  return (
    <>
      <PageHeader title={`Welcome${user ? `, ${user.full_name.split(" ")[0]}` : ""}`}
        description="Overview of your investigations and registered pipelines."
        actions={<Button asChild><Link href="/investigations/new"><PlusCircle /> New investigation</Link></Button>} />
      {error && <ErrorState error={error} onRetry={reload} />}
      {loading && !data && <LoadingBlock rows={4} />}
      {data && (
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat icon={ClipboardList} label="Investigations" value={data.totals.total} />
            <Stat icon={CheckCircle2} label="Completed" value={data.totals.completed} tone="text-emerald-600" />
            <Stat icon={Loader2} label="In progress" value={data.totals.pending} tone="text-blue-600" />
            <Stat icon={XCircle} label="Failed" value={data.totals.failed} tone="text-red-600" />
          </div>

          <div className="grid gap-6 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle className="text-base">Activity, last 14 days</CardTitle>
                <CardDescription>Investigations started and completed per day</CardDescription>
              </CardHeader>
              <CardContent>
                {data.totals.total === 0 ? <p className="py-16 text-center text-sm text-muted-foreground">No investigations yet.</p> : (
                  <div className="h-56">
                    <ResponsiveContainer>
                      <BarChart data={data.activity.map((a) => ({ ...a, day: a.date.slice(5) }))} margin={{ left: -20, right: 4, top: 4 }}>
                        <CartesianGrid vertical={false} strokeDasharray="3 3" className="stroke-border" />
                        <XAxis dataKey="day" tick={{ fontSize: 11 }} stroke="var(--muted-foreground)" />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} stroke="var(--muted-foreground)" />
                        <Tooltip contentStyle={tooltipStyle} cursor={{ fill: "var(--muted)" }} />
                        <Legend wrapperStyle={{ fontSize: 12 }} />
                        <Bar dataKey="created" name="Started" fill="var(--chart-1)" radius={[3, 3, 0, 0]} />
                        <Bar dataKey="completed" name="Completed" fill="var(--chart-2)" radius={[3, 3, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-base">Root-cause categories</CardTitle>
                <CardDescription>Completed investigations, by top hypothesis</CardDescription>
              </CardHeader>
              <CardContent>
                {data.categories.length === 0 ? <p className="py-12 text-center text-sm text-muted-foreground">Nothing to show until an investigation completes.</p> : (
                  <ul className="space-y-2.5">
                    {data.categories.map((c) => {
                      const max = Math.max(...data.categories.map((x) => x.count))
                      return (
                        <li key={c.category} className="text-sm">
                          <div className="flex justify-between gap-2"><span className="truncate">{categoryLabel(c.category)}</span><span className="tabular-nums text-muted-foreground">{c.count}</span></div>
                          <div className="mt-1 h-1.5 rounded-full bg-muted"><div className="h-full rounded-full bg-primary" style={{ width: `${(c.count / max) * 100}%` }} /></div>
                        </li>
                      )
                    })}
                  </ul>
                )}
                {data.conclusions.length > 0 && (
                  <div className="mt-4 flex flex-wrap gap-2 border-t pt-4">
                    {data.conclusions.map((c) => <span key={c.conclusion} className="flex items-center gap-1.5 text-xs"><StatusBadge status={c.conclusion} /> {c.count}</span>)}
                  </div>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader className="flex flex-row items-center justify-between">
                <div><CardTitle className="text-base">Recent investigations</CardTitle></div>
                <Button variant="ghost" size="sm" asChild><Link href="/history">View all <ArrowRight /></Link></Button>
              </CardHeader>
              <CardContent>
                {data.recent.length === 0 ? (
                  <EmptyState icon={ClipboardList} title="No investigations yet" description="Start with the demo pipeline: its sample incident is pre-filled."
                    action={<Button asChild size="sm"><Link href="/investigations/new">New investigation</Link></Button>} />
                ) : (
                  <ul className="divide-y">
                    {data.recent.map((i) => (
                      <li key={i.id}>
                        <Link href={`/investigations/${i.id}`} className="flex items-center gap-3 py-2.5 hover:bg-muted/40 -mx-2 px-2 rounded-md">
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-sm font-medium">{i.title}</div>
                            <div className="truncate text-xs text-muted-foreground">{i.pipeline_name ?? "—"} · {fmtRelative(i.created_at)}
                              {i.root_cause_category && <> · {categoryLabel(i.root_cause_category)}</>}</div>
                          </div>
                          <StatusBadge status={i.status === "completed" ? i.conclusion ?? i.status : i.status} />
                        </Link>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="flex flex-row items-center justify-between">
                <div>
                  <CardTitle className="text-base">Pipeline health</CardTitle>
                  <CardDescription>From the latest uploaded run metadata and test results</CardDescription>
                </div>
                <Button variant="ghost" size="sm" asChild><Link href="/pipelines">Explorer <ArrowRight /></Link></Button>
              </CardHeader>
              <CardContent>
                {data.pipelines.length === 0 ? <EmptyState icon={Workflow} title="No pipelines" action={<Button size="sm" asChild><Link href="/pipelines">Add a pipeline</Link></Button>} /> : (
                  <ul className="divide-y">
                    {data.pipelines.map((p) => (
                      <li key={p.id} className="py-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <Link href={`/pipelines?id=${p.id}`} className="truncate text-sm font-medium hover:underline">{p.name}</Link>
                          <span className="text-xs text-muted-foreground">{p.assets} assets · {p.edges} edges</span>
                        </div>
                        <div className="mt-1 flex flex-wrap gap-1.5 text-xs">
                          {p.has_run_metadata ? (
                            p.failed_runs ? <Badge variant="destructive"><XCircle /> {p.failed_runs} failed run{p.failed_runs > 1 ? "s" : ""}</Badge>
                              : <Badge variant="outline" className="text-emerald-700 dark:text-emerald-400"><CheckCircle2 /> last runs OK ({p.runs_observed})</Badge>
                          ) : <Badge variant="outline" className="text-muted-foreground">no run metadata</Badge>}
                          {p.has_dq_results ? (
                            p.dq_failures ? <Badge variant="outline" className="border-amber-500/40 text-amber-700 dark:text-amber-300"><AlertTriangle /> {p.dq_failures}/{p.dq_tests} tests failing</Badge>
                              : <Badge variant="outline" className="text-emerald-700 dark:text-emerald-400">{p.dq_tests} tests passing</Badge>
                          ) : <Badge variant="outline" className="text-muted-foreground">no test results</Badge>}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </>
  )
}

function Stat({ icon: Icon, label, value, tone }: { icon: React.ComponentType<{ className?: string }>; label: string; value: number; tone?: string }) {
  return (
    <Card className="py-4">
      <CardContent className="flex items-center gap-3 px-4">
        <span className="flex size-9 items-center justify-center rounded-md bg-muted"><Icon className={`size-4 ${tone ?? "text-primary"}`} /></span>
        <div>
          <div className="text-2xl font-semibold tabular-nums">{value}</div>
          <div className="text-xs text-muted-foreground">{label}</div>
        </div>
      </CardContent>
    </Card>
  )
}
