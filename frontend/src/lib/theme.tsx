import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { flushSync } from 'react-dom'

export type Theme = 'light' | 'dark'
const KEY = 'r2a-theme'

function initial(): Theme {
  const saved = localStorage.getItem(KEY)
  if (saved === 'light' || saved === 'dark') return saved
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

const Ctx = createContext<{ theme: Theme; toggle: () => void }>({ theme: 'light', toggle: () => {} })

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [chosen, setTheme] = useState<Theme>(initial)
  const [printing, setPrinting] = useState(false)
  const theme: Theme = printing ? 'light' : chosen // paper is always printed light
  useEffect(() => {
    const before = () => {
      document.documentElement.dataset.theme = 'light'
      flushSync(() => setPrinting(true))
    }
    const after = () => setPrinting(false)
    window.addEventListener('beforeprint', before)
    window.addEventListener('afterprint', after)
    return () => {
      window.removeEventListener('beforeprint', before)
      window.removeEventListener('afterprint', after)
    }
  }, [])
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    if (!printing) localStorage.setItem(KEY, chosen)
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#0b1a22' : '#0d3b4f')
  }, [theme, chosen, printing])
  return <Ctx.Provider value={{ theme, toggle: () => setTheme((t) => (t === 'dark' ? 'light' : 'dark')) }}>{children}</Ctx.Provider>
}

export const useTheme = () => useContext(Ctx)

/** Chart ink colours per theme; Plotly cannot read CSS variables. */
export const CHART_INK = {
  light: { text: '#15212b', axis: '#4f5d69', grid: '#edf1f4', line: '#cfd6dd', hoverBg: '#ffffff' },
  dark: { text: '#e3ebf0', axis: '#a3b1bc', grid: '#22323d', line: '#3a4b57', hoverBg: '#16252f' },
} as const
