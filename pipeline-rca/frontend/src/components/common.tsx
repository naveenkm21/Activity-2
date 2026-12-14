"use client"

import { AlertTriangle, CheckCircle2, CircleDashed, Loader2, MinusCircle, XCircle } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { CONCLUSION_LABELS } from "@/lib/format"
import type { ApiError } from "@/lib/api"

const STATUS_STYLE: Record<string, string> = {
  completed: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/20",
  supported: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/20",
  confirmed: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/20",
  accepted: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/20",
  running: "bg-blue-500/10 text-blue-700 dark:text-blue-400 border-blue-500/20",
  pending: "bg-slate-500/10 text-slate-600 dark:text-slate-400 border-slate-500/20",
  strongly_supported: "bg-sky-500/10 text-sky-700 dark:text-sky-400 border-sky-500/20",
  unresolved: "bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/20",
  inconclusive: "bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/20",
  failed: "bg-red-500/10 text-red-700 dark:text-red-400 border-red-500/20",
  rejected: "bg-red-500/10 text-red-700 dark:text-red-400 border-red-500/20",
  skipped: "bg-slate-500/10 text-slate-500 border-slate-500/20",
}

export function StatusBadge({ status, className }: { status?: string | null; className?: string }) {
  if (!status) return <span className="text-muted-foreground">—</span>
  const label = CONCLUSION_LABELS[status] ?? status.replace(/_/g, " ")
  return (
    <Badge variant="outline" className={cn("capitalize", STATUS_STYLE[status] ?? "", className)}>
      {status === "running" && <Loader2 className="animate-spin" />}
      {label}
    </Badge>
  )
}

export function StatusIcon({ status, className }: { status: string; className?: string }) {
  const c = cn("size-4 shrink-0", className)
  if (status === "completed") return <CheckCircle2 className={cn(c, "text-emerald-600 dark:text-emerald-400")} aria-label="completed" />
  if (status === "running") return <Loader2 className={cn(c, "animate-spin text-blue-600 dark:text-blue-400")} aria-label="running" />
  if (status === "failed") return <XCircle className={cn(c, "text-red-600")} aria-label="failed" />
  if (status === "skipped") return <MinusCircle className={cn(c, "text-muted-foreground")} aria-label="skipped" />
  return <CircleDashed className={cn(c, "text-muted-foreground")} aria-label="pending" />
}

export function PageHeader({ title, description, actions }: { title: string; description?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: ApiError | Error; onRetry?: () => void }) {
  return (
    <Alert variant="destructive">
      <AlertTriangle />
      <AlertTitle>Something went wrong</AlertTitle>
      <AlertDescription>
        <p className="whitespace-pre-line">{"full" in error ? (error as ApiError).full : error.message}</p>
        {onRetry && (
          <Button size="sm" variant="outline" className="mt-2" onClick={onRetry}>
            Try again
          </Button>
        )}
      </AlertDescription>
    </Alert>
  )
}

export function EmptyState({ icon: Icon, title, description, action }: {
  icon: React.ComponentType<{ className?: string }>; title: string; description?: string; action?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-6 py-12 text-center">
      <Icon className="mb-3 size-8 text-muted-foreground" />
      <p className="font-medium">{title}</p>
      {description && <p className="mt-1 max-w-md text-sm text-muted-foreground">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function LoadingBlock({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-16 w-full" />
      ))}
    </div>
  )
}

export function KeyValue({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 truncate text-sm">{children}</dd>
    </div>
  )
}

export function Code({ children, className }: { children: React.ReactNode; className?: string }) {
  return <pre className={cn("code-block max-h-96", className)}>{children}</pre>
}

export function ScoreBar({ value, className }: { value: number | null | undefined; className?: string }) {
  if (value === null || value === undefined) return <span className="text-xs text-muted-foreground">not measured</span>
  const v = Math.max(0, Math.min(1, value))
  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-muted" role="meter" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded-full bg-primary" style={{ width: `${v * 100}%` }} />
      </div>
      <span className="text-xs tabular-nums text-muted-foreground">{Math.round(value * 100)}%</span>
    </div>
  )
}
