import { Fragment, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { CATEGORIES, DESCRIPTIONS, RISK_RANK, mm, prob } from '../lib/format'
import { Card, ConfidenceBadge, Disclaimer, ErrorBox, Icon, Loading, RiskBadge } from '../components/ui'
import { Legend, RiskMap, type AreaRow } from '../components/RiskMap'
import { RunHeader } from './Dashboard'

type Level = 'sector' | 'district' | 'province'

export default function RiskMapPage() {
  const { can } = useAuth()
  const [sp, setSp] = useSearchParams()
  const [level, setLevel] = useState<Level>('sector')
  const [cats, setCats] = useState<string[]>([...CATEGORIES])
  const [quality, setQuality] = useState('')
  const [selected, setSelected] = useState<AreaRow | null>(null)
  const runId = sp.get('run') ? Number(sp.get('run')) : undefined
  const provinceId = sp.get('province') ? Number(sp.get('province')) : undefined
  const districtId = sp.get('district') ? Number(sp.get('district')) : undefined

  const runs = useQuery({ queryKey: ['runs'], queryFn: () => api('/assessments/runs', { params: { limit: 90 } }) })
  const provinces = useQuery({ queryKey: ['areas', 'province'], queryFn: () => api('/areas', { params: { level: 'province' } }), staleTime: Infinity })
  const districts = useQuery({ queryKey: ['areas', 'district'], queryFn: () => api('/areas', { params: { level: 'district' } }), staleTime: Infinity })
  const map = useQuery({ queryKey: ['map', level, runId], queryFn: () => api('/assessments/map', { params: { level, run_id: runId } }) })

  const rows: AreaRow[] = map.data?.areas ?? []
  const filtered = useMemo(() => rows.filter((r) =>
    cats.includes(r.risk_category) &&
    (!quality || r.data_quality_status === quality) &&
    (!provinceId || r.province_id === provinceId || (level === 'province' && r.area_id === provinceId)) &&
    (!districtId || r.district_id === districtId || (level === 'district' && r.area_id === districtId)),
  ).sort((a, b) => RISK_RANK[b.risk_category] - RISK_RANK[a.risk_category] || (b.risk_score ?? 0) - (a.risk_score ?? 0)),
  [rows, cats, quality, provinceId, districtId, level])

  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const r of rows.filter((r) => (!provinceId || r.province_id === provinceId) && (!districtId || r.district_id === districtId)))
      c[r.risk_category] = (c[r.risk_category] ?? 0) + 1
    return c
  }, [rows, provinceId, districtId])

  const setParam = (k: string, v?: string) => {
    const n = new URLSearchParams(sp)
    if (v) n.set(k, v)
    else n.delete(k)
    if (k === 'province') n.delete('district')
    setSp(n, { replace: true })
    setSelected(null)
  }
  const districtOptions = (districts.data ?? []).filter((x: any) => !provinceId || x.parent_area_id === provinceId)
  const focus = level === 'sector' ? { district_id: districtId, province_id: districtId ? undefined : provinceId } : undefined

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Interactive risk map</h1>
          <p>Assessed likelihood of significant rainfall impacts in the 72 hours after the issue date.</p>
        </div>
      </div>
      {map.data && <RunHeader run={map.data.run} />}

      <div className="card" style={{ padding: 12 }}>
        <div className="row wrap" style={{ gap: 10 }}>
          <label className="field">Assessment
            <select className="input" value={runId ?? ''} onChange={(e) => setParam('run', e.target.value)}>
              <option value="">Latest operational</option>
              {(runs.data ?? []).map((r: any) => (
                <option key={r.run_id} value={r.run_id}>{r.issue_date} · {r.mode}</option>
              ))}
            </select>
          </label>
          <label className="field">Show by
            <select className="input" value={level} onChange={(e) => { setLevel(e.target.value as Level); setSelected(null) }}>
              <option value="sector">Sector</option>
              <option value="district">District (highest sector)</option>
              <option value="province">Province (highest sector)</option>
            </select>
          </label>
          <label className="field">Province
            <select className="input" value={provinceId ?? ''} onChange={(e) => setParam('province', e.target.value)}>
              <option value="">All provinces</option>
              {(provinces.data ?? []).map((p: any) => <option key={p.area_id} value={p.area_id}>{p.area_name}</option>)}
            </select>
          </label>
          <label className="field">District
            <select className="input" value={districtId ?? ''} onChange={(e) => setParam('district', e.target.value)}>
              <option value="">All districts</option>
              {districtOptions.map((p: any) => <option key={p.area_id} value={p.area_id}>{p.area_name}</option>)}
            </select>
          </label>
          {level === 'sector' && (
            <label className="field">Data quality
              <select className="input" value={quality} onChange={(e) => setQuality(e.target.value)}>
                <option value="">Any</option>
                <option value="complete">Complete</option>
                <option value="partial">Partial</option>
                <option value="insufficient">Insufficient</option>
              </select>
            </label>
          )}
          <div className="field" style={{ flex: 1, minWidth: 260 }}>
            <span>Risk categories</span>
            <div className="row wrap" style={{ gap: 4 }}>
              {CATEGORIES.map((c) => (
                <label key={c} className="badge" style={{ cursor: 'pointer', opacity: cats.includes(c) ? 1 : 0.45 }}>
                  <input type="checkbox" checked={cats.includes(c)} style={{ margin: 0 }}
                    onChange={() => setCats(cats.includes(c) ? cats.filter((x) => x !== c) : [...cats, c])} />
                  <RiskBadge category={c} pill={false} />
                </label>
              ))}
            </div>
          </div>
        </div>
      </div>

      {map.error && <ErrorBox error={map.error} />}
      <div className="map-layout">
        <div className="map-wrap">
          {map.isLoading ? <Loading /> : (
            <RiskMap level={level} rows={rows} selectedId={selected?.area_id} onSelect={setSelected} focus={focus}
              visibleCategories={cats} />
          )}
          <Legend counts={counts} />
        </div>
        <div className="side-panel">
          {selected ? (
            <SelectedPanel row={selected} level={level} canDetail={can('view_details')} onClose={() => setSelected(null)}
              onDrill={(id) => { setLevel('sector'); setParam(level === 'province' ? 'province' : 'district', String(id)) }} />
          ) : (
            <Card title={`${filtered.length} ${level}${filtered.length === 1 ? '' : 's'}`} subtitle="Highest assessed risk first. Click to select."
              bodyClass="" >
              <div className="scroll" style={{ maxHeight: 'calc(100vh - 330px)' }}>
                <table className="tbl">
                  <thead><tr><th>Area</th><th>Risk</th><th className="r">Likelihood</th></tr></thead>
                  <tbody>
                    {filtered.slice(0, 300).map((r) => (
                      <tr key={r.area_id} className="click" onClick={() => setSelected(r)}>
                        <td><b>{r.area_name}</b>{r.district && <div className="subtle">{r.district}</div>}</td>
                        <td><RiskBadge category={r.risk_category} pill={false} /></td>
                        <td className="r num">{prob(r.risk_score)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {filtered.length === 0 && <div className="empty">No areas match the filters.</div>}
              </div>
            </Card>
          )}
          <Disclaimer />
        </div>
      </div>
    </>
  )
}

function SelectedPanel({ row, level, canDetail, onClose, onDrill }: {
  row: AreaRow; level: Level; canDetail: boolean; onClose: () => void; onDrill: (id: number) => void
}) {
  const nav = useNavigate()
  const detail = useQuery({
    queryKey: ['assessment', row.assessment_id],
    queryFn: () => api(`/assessments/${row.assessment_id}`),
    enabled: level === 'sector' && !!row.assessment_id,
  })
  const a = detail.data
  return (
    <Card title={row.area_name} subtitle={level === 'sector' ? `${row.district} District · ${row.province}` : `${level[0].toUpperCase()}${level.slice(1)}`}
      actions={<button className="btn sm ghost" onClick={onClose} aria-label="Close">✕</button>}>
      <div className="col" style={{ gap: 12 }}>
        <div className="row wrap">
          <RiskBadge category={row.risk_category} size="lg" />
          {row.risk_score != null && <span className="muted">Likelihood of a significant impact: <b>{prob(row.risk_score)}</b></span>}
        </div>
        <p className="small muted">{DESCRIPTIONS[row.risk_category]}</p>
        {level !== 'sector' && (
          <>
            <dl className="kv">
              <dt>Sectors</dt><dd>{row.n_sectors}</dd>
              <dt>Highest sector</dt><dd>{row.worst_sector}</dd>
              {CATEGORIES.map((c) => <Fragment key={c}><dt>{c}</dt><dd>{row.category_counts?.[c] ?? 0}</dd></Fragment>)}
            </dl>
            <button className="btn" onClick={() => onDrill(row.area_id)}>Show sectors <Icon name="arrow" size={14} /></button>
          </>
        )}
        {level === 'sector' && (detail.isLoading ? <Loading /> : a && !a.restricted ? (
          <>
            <div className="row wrap">
              <ConfidenceBadge level={a.confidence_level} />
              <span className="badge">{a.data_quality_status} data</span>
            </div>
            {a.confidence?.probability_range && (
              <p className="small muted">
                Plausible range with forecast error: {prob(a.confidence.probability_range[0])} – {prob(a.confidence.probability_range[1])}
              </p>
            )}
            <dl className="kv">
              <dt>Forecast 72 h</dt><dd>{mm(a.feature_values?.forecast_72h_mm)}{a.rainfall?.forecast_vs_history?.label ? ` (${a.rainfall.forecast_vs_history.label})` : ''}</dd>
              <dt>Past 7 days</dt><dd>{mm(a.feature_values?.observed_7d_mm)}</dd>
              <dt>Past 30 days</dt><dd>{mm(a.feature_values?.observed_30d_mm)}</dd>
            </dl>
            {a.risk_category !== 'Insufficient Data' ? (
              <div>
                <h3 style={{ marginBottom: 4 }}>Main factors</h3>
                {a.contributing_factors.slice(0, 3).map((f: any) => (
                  <div key={f.feature} className="small row between" style={{ padding: '3px 0' }}>
                    <span>{f.label}: <b>{f.value_text}</b></span>
                    <span className={f.contribution > 0 ? 'badge warn' : 'badge ok'}>{f.direction} risk</span>
                  </div>
                ))}
              </div>
            ) : (
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                {a.confidence?.reasons?.map((r: string) => <li key={r}>{r}</li>)}
              </ul>
            )}
            {a.impact_summary?.summary && <p className="small">{a.impact_summary.summary}</p>}
            {a.recommendations?.length > 0 && (
              <p className="small"><b>{a.recommendations.length}</b> recommendation(s) generated, {a.recommendations.filter((x: any) => x.review_status === 'approved').length} approved.</p>
            )}
            {canDetail && <Link className="btn primary" to={`/assessments/${row.assessment_id}`}>Open full assessment <Icon name="arrow" size={14} /></Link>}
          </>
        ) : (
          <p className="small muted">Detailed assessments are available to authorised roles.</p>
        ))}
                {level !== 'sector' && row.worst_assessment_id && canDetail && (
          <button className="btn sm" onClick={() => nav(`/assessments/${row.worst_assessment_id}`)}>Open highest sector</button>
        )}
      </div>
    </Card>
  )
}

