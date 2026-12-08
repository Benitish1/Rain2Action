import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, tokenStore } from './api'

export type User = {
  user_id: number
  full_name: string
  email: string
  role: string
  role_label: string
  area_id: number | null
  area_name: string | null
  permissions: string[]
}

type Ctx = {
  user: User | null
  loading: boolean
  login: (email: string, password: string) => Promise<void>
  logout: () => void
  can: (perm: string) => boolean
}

const AuthContext = createContext<Ctx | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const qc = useQueryClient()

  useEffect(() => {
    if (!tokenStore.get()) {
      setLoading(false)
      return
    }
    api<User>('/auth/me')
      .then(setUser)
      .catch(() => tokenStore.clear())
      .finally(() => setLoading(false))
  }, [])

  const logout = useCallback(() => {
    tokenStore.clear()
    setUser(null)
    qc.clear()
  }, [qc])

  useEffect(() => {
    const h = () => setUser(null)
    window.addEventListener('r2a:logout', h)
    return () => window.removeEventListener('r2a:logout', h)
  }, [])

  const login = async (email: string, password: string) => {
    const r = await api<{ access_token: string; user: User }>('/auth/login', { body: { email, password } })
    tokenStore.set(r.access_token)
    qc.clear()
    setUser(r.user)
  }

  const can = (perm: string) => !!user?.permissions.includes(perm)

  return <AuthContext.Provider value={{ user, loading, login, logout, can }}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const c = useContext(AuthContext)
  if (!c) throw new Error('useAuth outside provider')
  return c
}
