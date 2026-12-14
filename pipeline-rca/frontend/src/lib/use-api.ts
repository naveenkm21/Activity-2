"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { api, ApiError } from "@/lib/api"

/** Small data-fetching hook: loading / error / reload, with optional polling. */
export function useApi<T>(path: string | null, opts: { poll?: number } = {}) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [loading, setLoading] = useState<boolean>(!!path)
  const alive = useRef(true)

  const load = useCallback(async () => {
    if (!path) return
    try {
      const d = await api<T>(path)
      if (alive.current) {
        setData(d)
        setError(null)
      }
    } catch (e) {
      if (alive.current) setError(e instanceof ApiError ? e : new ApiError(String(e), 0))
    } finally {
      if (alive.current) setLoading(false)
    }
  }, [path])

  useEffect(() => {
    alive.current = true
    setLoading(!!path)
    load()
    if (!opts.poll) return () => void (alive.current = false)
    const id = setInterval(load, opts.poll)
    return () => {
      alive.current = false
      clearInterval(id)
    }
  }, [load, opts.poll, path])

  return { data, error, loading, reload: load, setData }
}
