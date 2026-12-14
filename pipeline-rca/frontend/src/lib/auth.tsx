"use client"

import { createContext, useCallback, useContext, useEffect, useState } from "react"
import { api, tokenStore } from "@/lib/api"
import type { User } from "@/lib/types"

type AuthState = {
  user: User | null
  loading: boolean
  login: (email: string, password: string) => Promise<void>
  register: (fullName: string, email: string, password: string) => Promise<void>
  logout: () => Promise<void>
  refresh: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    if (!tokenStore.get()) {
      setUser(null)
      setLoading(false)
      return
    }
    try {
      setUser(await api<User>("/api/auth/me"))
    } catch {
      setUser(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    refresh()
  }, [refresh])

  const login = async (email: string, password: string) => {
    const t = await api<{ access_token: string }>("/api/auth/login", { body: { email, password } })
    tokenStore.set(t.access_token)
    await refresh()
  }
  const register = async (full_name: string, email: string, password: string) => {
    const t = await api<{ access_token: string }>("/api/auth/register", { body: { full_name, email, password } })
    tokenStore.set(t.access_token)
    await refresh()
  }
  const logout = async () => {
    try {
      await api("/api/auth/logout", { method: "POST" })
    } catch {
      /* token may already be invalid */
    }
    tokenStore.clear()
    setUser(null)
  }
  return <AuthContext.Provider value={{ user, loading, login, register, logout, refresh }}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider")
  return ctx
}
