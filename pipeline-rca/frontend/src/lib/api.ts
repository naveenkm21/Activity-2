export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "")
const TOKEN_KEY = "rca_token"

export class ApiError extends Error {
  status: number
  details?: Record<string, unknown>
  constructor(message: string, status: number, details?: Record<string, unknown>) {
    super(message)
    this.status = status
    this.details = details
  }
  /** Human readable message including field / file errors returned by the API. */
  get full(): string {
    const errs = (this.details?.errors as Array<string | { field: string; message: string }> | undefined) ?? []
    if (!errs.length) return this.message
    return errs.map((e) => (typeof e === "string" ? e : `${e.field}: ${e.message}`)).join("\n")
  }
}

export const tokenStore = {
  get: () => (typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY)),
  set: (t: string) => window.localStorage.setItem(TOKEN_KEY, t),
  clear: () => window.localStorage.removeItem(TOKEN_KEY),
}

type Opts = { method?: string; body?: unknown; form?: FormData; raw?: boolean; signal?: AbortSignal }

export async function api<T = unknown>(path: string, opts: Opts = {}): Promise<T> {
  const headers: Record<string, string> = {}
  const token = tokenStore.get()
  if (token) headers.Authorization = `Bearer ${token}`
  let body: BodyInit | undefined
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json"
    body = JSON.stringify(opts.body)
  }
  let res: Response
  try {
    res = await fetch(`${API_URL}${path}`, { method: opts.method ?? (body ? "POST" : "GET"), headers, body, signal: opts.signal })
  } catch {
    throw new ApiError(`Cannot reach the API at ${API_URL}. Is the backend running?`, 0)
  }
  if (res.status === 401 && token) {
    tokenStore.clear()
    if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
      window.location.href = `/login?next=${encodeURIComponent(window.location.pathname)}`
    }
  }
  if (!res.ok) {
    let msg = res.statusText || "Request failed"
    let details: Record<string, unknown> | undefined
    try {
      const j = await res.json()
      msg = j.message || j.detail || msg
      details = j.details
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(msg, res.status, details)
  }
  if (opts.raw) return res as unknown as T
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

/** Download a binary endpoint (e.g. the PDF report) with the auth header. */
export async function download(path: string, filename: string) {
  const res = await api<Response>(path, { raw: true })
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

/**
 * Server-Sent Events over fetch (so the Authorization header can be sent; EventSource cannot).
 * Returns an abort function.
 */
export function streamEvents(path: string, onEvent: (event: string, data: unknown) => void, onEnd?: () => void): () => void {
  const ctrl = new AbortController()
  ;(async () => {
    try {
      const res = await api<Response>(path, { raw: true, signal: ctrl.signal })
      const reader = res.body!.getReader()
      const decoder = new TextDecoder()
      let buf = ""
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buf += decoder.decode(value, { stream: true })
        let idx
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx)
          buf = buf.slice(idx + 2)
          let ev = "message"
          let data = ""
          for (const line of chunk.split("\n")) {
            if (line.startsWith("event:")) ev = line.slice(6).trim()
            else if (line.startsWith("data:")) data += line.slice(5).trim()
          }
          if (data) {
            try {
              onEvent(ev, JSON.parse(data))
            } catch {
              onEvent(ev, data)
            }
          }
        }
      }
    } catch {
      /* aborted or network error: caller falls back to polling */
    } finally {
      onEnd?.()
    }
  })()
  return () => ctrl.abort()
}
