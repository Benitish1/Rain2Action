import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { RISK_RANK, prob } from '../lib/format'
import { Icon, RiskBadge } from './ui'

type Hit = { key: string; title: string; sub: string; category?: string; score?: number | null; go: () => void }

const norm = (s: string) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

/** Ctrl/⌘+K palette: jump to any sector's latest assessment, a district on the map, or a page. */
export function QuickSearch() {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [idx, setIdx] = useState(0)
  const nav = useNavigate()
  const { can } = useAuth()
  const map = useQuery({
    queryKey: ['map', 'sector', 'latest'],
    queryFn: () => api('/assessments/map', { params: { level: 'sector' } }),
    enabled: open,
  })

  useEffect(() => {
    const show = () => {
      setQ('')
      setIdx(0)
      setOpen(true)
    }
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen((o) => {
          if (!o) { setQ(''); setIdx(0) }
          return !o
        })
      } else if (e.key === '/' && !(e.target as HTMLElement)?.closest('input,textarea,select,[contenteditable]')) {
        e.preventDefault()
        show()
      }
    }
    const onOpen = show
    window.addEventListener('keydown', onKey)
    window.addEventListener('r2a-search', onOpen)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('r2a-search', onOpen)
    }
  }, [])

  const hits = useMemo<Hit[]>(() => {
    const close = (path: string) => () => {
      setOpen(false)
      nav(path)
    }
    const pages: Hit[] = [
      { key: 'p-dash', title: 'Dashboard', sub: 'Page', go: close('/') },
      { key: 'p-map', title: 'Risk map', sub: 'Page', go: close('/map') },
      { key: 'p-rain', title: 'Rainfall analysis', sub: 'Page', go: close('/rainfall') },
      { key: 'p-reports', title: 'Community reports', sub: 'Page', go: close('/reports') },
      { key: 'p-notes', title: 'Notifications', sub: 'Page', go: close('/notifications') },
      ...(can('view_recommendations') ? [{ key: 'p-recs', title: 'Recommendations', sub: 'Page', go: close('/recommendations') }] : []),
      ...(can('view_details') ? [{ key: 'p-hist', title: 'Historical validation', sub: 'Page', go: close('/history') }] : []),
      ...(can('view_details') ? [{ key: 'p-exposure', title: 'Exposure and vulnerability', sub: 'Page', go: close('/exposure') }] : []),
      ...(can('run_scenarios') ? [{ key: 'p-scen', title: 'Scenario simulator', sub: 'Page', go: close('/scenarios') }] : []),
      ...(can('view_models') ? [{ key: 'p-models', title: 'Model performance', sub: 'Page', go: close('/models') }] : []),
      ...(can('view_data_management') ? [{ key: 'p-data', title: 'Data management', sub: 'Page', go: close('/data') }] : []),
      ...(can('manage_users') ? [{ key: 'p-users', title: 'Users', sub: 'Page', go: close('/users') }] : []),
      ...(can('view_audit') ? [{ key: 'p-audit', title: 'Audit log', sub: 'Page', go: close('/audit') }] : []),
    ]
    const rows: any[] = map.data?.areas ?? []
    const districts = new Map<number, { name: string; province: string; worst: string; n: number }>()
    for (const r of rows) {
      const d = districts.get(r.district_id) ?? { name: r.district, province: r.province, worst: 'Insufficient Data', n: 0 }
      d.n += 1
      if ((RISK_RANK[r.risk_category] ?? -1) > (RISK_RANK[d.worst] ?? -1)) d.worst = r.risk_category
      districts.set(r.district_id, d)
    }
    const term = norm(q.trim())
    if (!term) {
      const top = [...rows].filter((r) => (RISK_RANK[r.risk_category] ?? 0) >= 2)
        .sort((a, b) => (b.risk_score ?? 0) - (a.risk_score ?? 0)).slice(0, 6)
      return [
        ...top.map((r) => sectorHit(r)),
        ...pages,
      ]
    }
    function sectorHit(r: any): Hit {
      return {
        key: `s-${r.area_id}`, title: r.area_name, sub: `Sector · ${r.district}, ${r.province}`, category: r.risk_category,
        score: r.risk_score, go: close(can('view_details') ? `/assessments/${r.assessment_id}` : `/map?district=${r.district_id}`),
      }
    }
    const starts = (s: string) => norm(s).startsWith(term)
    const has = (s: string) => norm(s).includes(term)
    const ds: Hit[] = [...districts.entries()].filter(([, d]) => has(d.name)).map(([id, d]) => ({
      key: `d-${id}`, title: d.name, sub: `District · ${d.province} · ${d.n} sectors`, category: d.worst, go: close(`/map?district=${id}`),
    }))
    const ss = rows.filter((r) => has(r.area_name))
      .sort((a, b) => Number(starts(b.area_name)) - Number(starts(a.area_name)) || a.area_name.localeCompare(b.area_name))
      .slice(0, 12).map(sectorHit)
    return [...ds, ...ss, ...pages.filter((p) => has(p.title))].slice(0, 16)
  }, [q, map.data, can, nav])

  if (!open) return null
  const pick = hits[Math.min(idx, hits.length - 1)]
  return (
    <div className="palette-backdrop" onMouseDown={() => setOpen(false)}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Search" onMouseDown={(e) => e.stopPropagation()}>
        <div className="palette-input">
          <Icon name="search" />
          <input autoFocus value={q} placeholder="Search a sector, district or page…"
            onChange={(e) => { setQ(e.target.value); setIdx(0) }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setOpen(false)
              else if (e.key === 'ArrowDown') { e.preventDefault(); setIdx((i) => Math.min(i + 1, hits.length - 1)) }
              else if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)) }
              else if (e.key === 'Enter' && pick) pick.go()
            }}
            aria-activedescendant={pick ? `hit-${pick.key}` : undefined} />
          <kbd>Esc</kbd>
        </div>
        <ul className="palette-list" role="listbox">
          {!q && hits.length > 0 && map.data && <li className="palette-group">Highest likelihood now</li>}
          {map.isLoading && <li className="palette-group">Loading sectors…</li>}
          {hits.length === 0 && <li className="palette-empty">No sector, district or page matches “{q}”.</li>}
          {hits.map((h, i) => (
            <li key={h.key} id={`hit-${h.key}`} role="option" aria-selected={i === idx}
              className={i === idx ? 'on' : ''} onMouseEnter={() => setIdx(i)} onClick={h.go}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <b>{h.title}</b>
                <div className="subtle">{h.sub}</div>
              </div>
              {h.score != null && <span className="subtle num">{prob(h.score)}</span>}
              {h.category && <RiskBadge category={h.category} pill={false} />}
            </li>
          ))}
        </ul>
        <div className="palette-foot subtle">
          <span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Ctrl</kbd>+<kbd>K</kbd> or <kbd>/</kbd> anywhere</span>
        </div>
      </div>
    </div>
  )
}
