"use client"

import { useEffect, useState } from "react"
import { useTheme } from "next-themes"
import { CheckCircle2, Eye, EyeOff, Loader2, RotateCcw, Save, Wifi, XCircle, Zap } from "lucide-react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ErrorState, KeyValue, LoadingBlock, PageHeader } from "@/components/common"
import { api, ApiError, API_URL } from "@/lib/api"
import { useApi } from "@/lib/use-api"
import { useAuth } from "@/lib/auth"
import { bytes, fmtDate, MODE_LABELS } from "@/lib/format"

type Settings = {
  llm: { provider: string; model: string; base_url: string; api_key_configured: boolean; server_default: { provider: string; model: string; base_url: string }
    user_override: { provider?: string; model?: string; base_url?: string } | null; user_endpoints_allowed: boolean }
  embeddings: { configured: string; model: string; active: string | null; load_error: string | null }
  database: { dialect: string; location: string }
  diagnostic_sql: { engine: string; row_limit: number; timeout_seconds: number; policy: string }
  uploads: { max_bytes: number; max_files: number; allowed: string[] }
  preferences: { default_mode: string; retrieval_top_k: number; use_llm: boolean }
}

const err = (e: unknown) => (e instanceof ApiError ? e.full : String(e))

export default function SettingsPage() {
  const { data, error, loading, reload, setData } = useApi<Settings>("/api/settings")
  if (error) return <ErrorState error={error} onRetry={reload} />
  if (loading || !data) return <LoadingBlock rows={5} />
  return (
    <>
      <PageHeader title="Settings" description="Account, AI model, preferences and system information." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Profile />
        <Password />
        <LLM s={data} onSaved={setData} />
        <Preferences s={data} onSaved={setData} />
        <Appearance />
        <System s={data} onChanged={reload} />
        <Audit />
      </div>
    </>
  )
}

function Profile() {
  const { user, refresh } = useAuth()
  const [name, setName] = useState(user?.full_name ?? "")
  const [busy, setBusy] = useState(false)
  async function save(e: React.FormEvent) {
    e.preventDefault()
    if (name.trim().length < 2) return toast.error("Name must be at least 2 characters")
    setBusy(true)
    try {
      await api("/api/auth/me", { method: "PUT", body: { full_name: name.trim() } })
      await refresh()
      toast.success("Profile updated")
    } catch (e) {
      toast.error(err(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Profile</CardTitle><CardDescription>Signed in as {user?.email}</CardDescription></CardHeader>
      <CardContent>
        <form onSubmit={save} className="space-y-3">
          <div className="space-y-1.5"><Label htmlFor="fn">Full name</Label><Input id="fn" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} /></div>
          <Button type="submit" disabled={busy || name.trim() === user?.full_name}>{busy ? <Loader2 className="animate-spin" /> : <Save />} Save</Button>
        </form>
      </CardContent>
    </Card>
  )
}

function Password() {
  const [cur, setCur] = useState("")
  const [next, setNext] = useState("")
  const [show, setShow] = useState(false)
  const [busy, setBusy] = useState(false)
  async function save(e: React.FormEvent) {
    e.preventDefault()
    if (next.length < 8 || !/[A-Za-z]/.test(next) || !/\d/.test(next)) return toast.error("New password: at least 8 characters with letters and digits")
    setBusy(true)
    try {
      await api("/api/auth/change-password", { body: { current_password: cur, new_password: next } })
      setCur(""); setNext("")
      toast.success("Password changed")
    } catch (e) {
      toast.error(err(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Password</CardTitle></CardHeader>
      <CardContent>
        <form onSubmit={save} className="space-y-3">
          <div className="space-y-1.5"><Label htmlFor="cur">Current password</Label><Input id="cur" type={show ? "text" : "password"} autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></div>
          <div className="space-y-1.5"><Label htmlFor="new">New password</Label><Input id="new" type={show ? "text" : "password"} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></div>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !cur || !next}>{busy && <Loader2 className="animate-spin" />} Change password</Button>
            <Button type="button" variant="ghost" onClick={() => setShow(!show)}>{show ? <EyeOff /> : <Eye />} {show ? "Hide" : "Show"}</Button>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}

const DEFAULT_MODELS: Record<string, string> = { ollama: "qwen2.5:3b-instruct", openai_compatible: "gpt-4o-mini", none: "none" }
const DEFAULT_URLS: Record<string, string> = { ollama: "http://localhost:11434", openai_compatible: "http://localhost:8080/v1" }

function LLM({ s, onSaved }: { s: Settings; onSaved: (s: Settings) => void }) {
  const [provider, setProvider] = useState(s.llm.provider)
  const [model, setModel] = useState(s.llm.model)
  const [url, setUrl] = useState(s.llm.base_url)
  const [busy, setBusy] = useState<string | null>(null)
  const [health, setHealth] = useState<{ ok: boolean; detail?: string | null; models?: string[] } | null>(null)
  useEffect(() => { setProvider(s.llm.provider); setModel(s.llm.model); setUrl(s.llm.base_url) }, [s])

  async function save() {
    setBusy("save")
    setHealth(null)
    try {
      const body: Record<string, string> = { provider, model: provider === "none" ? "none" : model.trim() }
      if (provider !== "none" && s.llm.user_endpoints_allowed && url.trim()) body.base_url = url.trim()
      onSaved(await api<Settings>("/api/settings/llm", { method: "PUT", body }))
      toast.success("AI model settings saved")
    } catch (e) {
      toast.error(err(e))
    } finally {
      setBusy(null)
    }
  }
  async function reset() {
    setBusy("reset")
    setHealth(null)
    try {
      onSaved(await api<Settings>("/api/settings/llm", { method: "DELETE" }))
      toast.success("Reverted to the server default")
    } catch (e) {
      toast.error(err(e))
    } finally {
      setBusy(null)
    }
  }
  async function test() {
    setBusy("test")
    try {
      setHealth(await api("/api/settings/llm/test", { method: "POST" }))
    } catch (e) {
      setHealth({ ok: false, detail: err(e) })
    } finally {
      setBusy(null)
    }
  }
  const dirty = provider !== s.llm.provider || model !== s.llm.model || url !== s.llm.base_url

  return (
    <Card className="lg:row-span-2">
      <CardHeader>
        <CardTitle className="text-base">AI model</CardTitle>
        <CardDescription>
          The agents are rule-based and work without any LLM. If one is configured, it is used only to enrich incident interpretation, add candidate hypotheses and write a narrative. Its output is validated, and it never writes the SQL that is run.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="prov">Provider</Label>
          <Select value={provider} onValueChange={(v) => { setProvider(v); setModel(DEFAULT_MODELS[v] ?? ""); setUrl(DEFAULT_URLS[v] ?? "") }}>
            <SelectTrigger id="prov" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="none">None (deterministic agents only)</SelectItem>
              <SelectItem value="ollama">Ollama (local, free)</SelectItem>
              <SelectItem value="openai_compatible">OpenAI-compatible endpoint</SelectItem>
            </SelectContent>
          </Select>
        </div>
        {provider !== "none" && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="model">Model</Label>
              <Input id="model" value={model} onChange={(e) => setModel(e.target.value)} className="font-mono" maxLength={120} />
              {provider === "ollama" && <p className="text-xs text-muted-foreground">Small CPU-friendly models work: qwen2.5:3b-instruct, llama3.2:3b, phi3.5. Pull with <code>ollama pull {model || "qwen2.5:3b-instruct"}</code>.</p>}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="url">Base URL</Label>
              <Input id="url" value={url} onChange={(e) => setUrl(e.target.value)} className="font-mono" disabled={!s.llm.user_endpoints_allowed} maxLength={300} />
              {!s.llm.user_endpoints_allowed && <p className="text-xs text-muted-foreground">Custom endpoints are disabled by the administrator; the server&apos;s configured URL is used.</p>}
            </div>
            {provider === "openai_compatible" && (
              <p className="rounded-md bg-muted/60 p-2 text-xs">
                API key: {s.llm.api_key_configured ? <Badge variant="outline" className="text-emerald-700 dark:text-emerald-400">configured on the server</Badge> : <Badge variant="outline">not configured</Badge>}
                <span className="mt-1 block text-muted-foreground">For security the key is set only through the server&apos;s <code>LLM_API_KEY</code> environment variable. It is never stored per user or sent to the browser.</span>
              </p>
            )}
          </>
        )}
        <div className="flex flex-wrap gap-2">
          <Button onClick={save} disabled={!!busy || !dirty}>{busy === "save" ? <Loader2 className="animate-spin" /> : <Save />} Save</Button>
          <Button variant="outline" onClick={test} disabled={!!busy || dirty}>{busy === "test" ? <Loader2 className="animate-spin" /> : <Wifi />} Test connection</Button>
          <Button variant="ghost" onClick={reset} disabled={!!busy || !s.llm.user_override}>{busy === "reset" ? <Loader2 className="animate-spin" /> : <RotateCcw />} Use server default</Button>
        </div>
        {dirty && <p className="text-xs text-muted-foreground">Save before testing.</p>}
        {health && (
          <div className={`flex items-start gap-2 rounded-md border p-2 text-sm ${health.ok ? "border-emerald-500/40" : "border-red-500/40"}`}>
            {health.ok ? <CheckCircle2 className="mt-0.5 size-4 text-emerald-600" /> : <XCircle className="mt-0.5 size-4 text-red-600" />}
            <div className="min-w-0">
              <p>{health.ok ? "Connection OK" : "Connection failed"}</p>
              {health.detail && <p className="text-xs break-words text-muted-foreground">{health.detail}</p>}
              {health.models && health.models.length > 0 && <p className="text-xs text-muted-foreground">Models available: {health.models.join(", ")}</p>}
            </div>
          </div>
        )}
        <p className="text-xs text-muted-foreground">Server default: {s.llm.server_default.provider}{s.llm.server_default.provider !== "none" && ` · ${s.llm.server_default.model}`}{s.llm.user_override ? " · you have a personal override" : ""}</p>
      </CardContent>
    </Card>
  )
}

function Preferences({ s, onSaved }: { s: Settings; onSaved: (s: Settings) => void }) {
  const [p, setP] = useState(s.preferences)
  const [busy, setBusy] = useState(false)
  useEffect(() => setP(s.preferences), [s])
  async function save() {
    setBusy(true)
    try {
      onSaved(await api<Settings>("/api/settings/preferences", { method: "PUT", body: { default_mode: p.default_mode, retrieval_top_k: p.retrieval_top_k, use_llm: p.use_llm } }))
      toast.success("Preferences saved")
    } catch (e) {
      toast.error(err(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Investigation preferences</CardTitle><CardDescription>Defaults for new investigations</CardDescription></CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="dm">Default mode</Label>
          <Select value={p.default_mode} onValueChange={(v) => setP({ ...p, default_mode: v })}>
            <SelectTrigger id="dm" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>{Object.entries(MODE_LABELS).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="topk">Retrieved document chunks per query (3–20)</Label>
          <Input id="topk" type="number" min={3} max={20} value={p.retrieval_top_k} onChange={(e) => setP({ ...p, retrieval_top_k: Math.max(3, Math.min(20, Number(e.target.value) || 8)) })} className="w-28" />
        </div>
        <label className="flex items-center justify-between gap-2 text-sm">
          <span>Use the configured LLM in investigations</span>
          <Switch checked={p.use_llm} onCheckedChange={(v) => setP({ ...p, use_llm: v })} />
        </label>
        <Button onClick={save} disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <Save />} Save</Button>
      </CardContent>
    </Card>
  )
}

function Appearance() {
  const { theme, setTheme } = useTheme()
  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Appearance</CardTitle></CardHeader>
      <CardContent>
        <Label htmlFor="theme" className="mb-1.5 block">Theme</Label>
        <Select value={theme ?? "system"} onValueChange={setTheme}>
          <SelectTrigger id="theme" className="w-48"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value="light">Light</SelectItem><SelectItem value="dark">Dark</SelectItem><SelectItem value="system">System</SelectItem></SelectContent>
        </Select>
      </CardContent>
    </Card>
  )
}

function System({ s, onChanged }: { s: Settings; onChanged: () => void }) {
  const [busy, setBusy] = useState(false)
  const [apiOk, setApiOk] = useState<boolean | null>(null)
  useEffect(() => {
    fetch(`${API_URL}/api/health`).then((r) => setApiOk(r.ok)).catch(() => setApiOk(false))
  }, [])
  async function warm() {
    setBusy(true)
    try {
      const r = await api<{ active: string }>("/api/settings/embeddings/warmup", { method: "POST" })
      toast.success(`Embedding model ready: ${r.active}`)
      onChanged()
    } catch (e) {
      toast.error(err(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card className="lg:col-span-2">
      <CardHeader><CardTitle className="text-base">System</CardTitle><CardDescription>Read-only information about this deployment</CardDescription></CardHeader>
      <CardContent>
        <dl className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          <KeyValue label="API">
            <span className="flex items-center gap-1.5">{apiOk === null ? <Loader2 className="size-3.5 animate-spin" /> : apiOk ? <CheckCircle2 className="size-3.5 text-emerald-600" /> : <XCircle className="size-3.5 text-red-600" />}<span className="font-mono text-xs">{API_URL}</span></span>
          </KeyValue>
          <KeyValue label="Application database">{s.database.dialect} · <span className="font-mono text-xs">{s.database.location}</span></KeyValue>
          <KeyValue label="Embeddings" className="sm:col-span-1">
            <span className="block truncate">{s.embeddings.active ?? "not loaded yet"}</span>
            {s.embeddings.load_error && <span className="block text-xs whitespace-normal text-amber-700 dark:text-amber-300">Fallback in use: {s.embeddings.load_error}</span>}
            <Button size="sm" variant="outline" className="mt-1" onClick={warm} disabled={busy}>{busy ? <Loader2 className="animate-spin" /> : <Zap />} Load model</Button>
          </KeyValue>
          <KeyValue label="Diagnostic SQL engine" className="lg:col-span-2"><span className="whitespace-normal">{s.diagnostic_sql.engine}</span></KeyValue>
          <KeyValue label="Query limits">{s.diagnostic_sql.row_limit} rows · {s.diagnostic_sql.timeout_seconds} s</KeyValue>
          <KeyValue label="SQL policy" className="sm:col-span-2 lg:col-span-3"><span className="whitespace-normal">{s.diagnostic_sql.policy}</span></KeyValue>
          <KeyValue label="Uploads" className="sm:col-span-2 lg:col-span-3"><span className="whitespace-normal">max {bytes(s.uploads.max_bytes)} per file, {s.uploads.max_files} files per upload · {s.uploads.allowed.join(" ")}</span></KeyValue>
        </dl>
      </CardContent>
    </Card>
  )
}

function Audit() {
  const { data, error, reload } = useApi<{ action: string; target: string | null; detail: Record<string, unknown>; created_at: string }[]>("/api/audit?limit=50")
  return (
    <Card className="lg:col-span-2">
      <CardHeader className="flex flex-row items-center justify-between">
        <div><CardTitle className="text-base">Audit log</CardTitle><CardDescription>Your 50 most recent recorded actions, including every diagnostic query run on your behalf</CardDescription></div>
        <Button variant="ghost" size="sm" onClick={reload}><RotateCcw /> Refresh</Button>
      </CardHeader>
      <CardContent className="max-h-96 overflow-auto">
        {error && <ErrorState error={error} />}
        {data && (data.length === 0 ? <p className="text-sm text-muted-foreground">No entries.</p> : (
          <Table>
            <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Action</TableHead><TableHead>Detail</TableHead></TableRow></TableHeader>
            <TableBody>
              {data.map((a, i) => (
                <TableRow key={i}>
                  <TableCell className="text-xs whitespace-nowrap">{fmtDate(a.created_at)}</TableCell>
                  <TableCell className="font-mono text-xs">{a.action}</TableCell>
                  <TableCell className="max-w-md truncate text-xs text-muted-foreground" title={JSON.stringify(a.detail)}>{Object.entries(a.detail ?? {}).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join(" · ").slice(0, 200)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ))}
      </CardContent>
    </Card>
  )
}
