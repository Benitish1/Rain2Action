import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { downloadCsv } from '../lib/csv'
import { n0, n1, windowLabel } from '../lib/format'
import { RiskMap, type AreaRow } from '../components/RiskMap'
import { Alert, Bar, Card, ErrorBox, Icon, KindTag, Loading, RiskBadge, Stat } from '../components/ui'

const CLASS_FILL: Record<string, string> = { Low: '#dbe9fb', Medium: '#9dc8f7', High: '#4a93e6', 'Very high': '#17508f' }
const ASSET: Record<string, string> = {
  trunk: 'Trunk road', primary: 'Primary road', secondary: 'Secondary road', tertiary: 'Tertiary road', health: 'Health facility', school: 'School',
}
const label = (s?: string) => ASSET[s ?? ''] ?? (s ? s[0].toUpperCase() + s.slice(1).replace(/_/g, ' ') : '')

export default function Exposure() {
  const [tab, setTab] = useState<'vulnerability' | 'exposed'>('vulnerability')
  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Exposure and vulnerability</h1>
          <p>Where people, roads and facilities are more exposed to rain damage, and what lies in the sectors at risk now.</p>
        </div>
      </div>
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'vulnerability'} className={tab === 'vulnerability' ? 'on' : ''} onClick={() => setTab('vulnerability')}>Vulnerability map</button>
        <button role="tab" aria-selected={tab === 'exposed'} className={tab === 'exposed' ? 'on' : ''} onClick={() => setTab('exposed')}>Exposed in the latest assessment</button>
      </div>
      {tab === 'vulnerability' ? <Vulnerability /> : <Exposed />}
    </>
  )
}

function Vulnerability() {
  const q = useQuery({ queryKey: ['vulnerability'], queryFn: () => api('/geo/vulnerability'), staleTime: 600_000 })
  const [district, setDistrict] = useState<number | undefined>()
  const [sel, setSel] = useState<AreaRow | null>(null)
  const infra = useQuery({
    queryKey: ['infrastructure', district], queryFn: () => api('/geo/infrastructure', { params: { area_id: district } }), enabled: !!district, retry: false,
  })
  const rows: AreaRow[] = useMemo(() => (q.data?.areas ?? []).map((a: any) => ({ ...a, risk_category: a.vulnerability_class ?? 'Insufficient Data', risk_score: null })), [q.data])
  const districts = useMemo(() => [...new Map(rows.map((r) => [r.district_id, r.district])).entries()].sort((a, b) => a[1]!.localeCompare(b[1]!)), [rows])
  const focus = useMemo(() => ({ district_id: district }), [district])
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const shown = rows.filter((r) => !district || r.district_id === district)
  const pillars = Object.entries(q.data.pillars) as [string, any][]
  return (
    <>
      <Alert level="info" title="A relative ranking, with placeholder weights">{q.data.note} Institutions should review the indicators and weights before use.</Alert>
      <div className="row wrap">
        <label className="field">District
          <select className="input" value={district ?? ''} onChange={(e) => { setDistrict(e.target.value ? Number(e.target.value) : undefined); setSel(null) }}>
            <option value="">All districts</option>
            {districts.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <span className="subtle" style={{ alignSelf: 'flex-end', paddingBottom: 8 }}>
          {!district ? 'Choose a district to see its roads and facilities.' : infra.isLoading ? 'Loading roads and facilities…' : infra.error ? (infra.error as Error).message : `${n0(infra.data?.features.length)} roads and facilities shown.`}
        </span>
        <button className="btn sm" style={{ marginLeft: 'auto', alignSelf: 'flex-end' }} onClick={() => downloadCsv('vulnerability.csv', [
          { key: 'area_name', label: 'Sector' }, { key: 'district', label: 'District' }, { key: 'index', label: 'Index' }, { key: 'vulnerability_class', label: 'Class' },
          ...pillars.map(([k, p]) => ({ key: k, label: p.label })), { key: 'population_estimate', label: 'Population (est.)' }, { key: 'at_risk_road_km', label: 'Roads on steep land or near water (km)' },
        ], shown, q.data.note)}><Icon name="download" size={14} /> CSV</button>
      </div>
      <div className="map-layout">
        <div className="map-wrap">
          <RiskMap level="sector" rows={rows} selectedId={sel?.area_id} onSelect={setSel} focus={focus} overlay={district ? infra.data : undefined}
            colorBy={(r) => CLASS_FILL[r?.risk_category ?? '']}
            tip={(r) => (r ? (r.index != null ? `Vulnerability: <b>${r.risk_category}</b> (${n0(r.index)} of 100)` : 'Not enough data for an index') : '')} />
          <div className="legend" aria-label="Map legend">
            <b style={{ fontSize: 11.5 }}>Vulnerability</b>
            {Object.keys(CLASS_FILL).reverse().map((c) => (
              <div key={c} className="row"><span className="sw" style={{ width: 14, height: 14, borderRadius: 3, background: CLASS_FILL[c], border: '1px solid rgba(0,0,0,.15)' }} />
                <span style={{ flex: 1 }}>{c}</span><span className="num muted">{shown.filter((r) => r.risk_category === c).length}</span></div>
            ))}
            <div className="row"><span className="sw hatch" style={{ width: 14, height: 14, borderRadius: 3, background: '#8d97a1' }} /><span style={{ flex: 1 }}>No index (data missing)</span><span className="num muted">{shown.filter((r) => r.index == null).length}</span></div>
            {district && <>
              <div className="row"><span style={{ width: 14, borderTop: '3px solid #c2571a' }} /><span>Road on steep land or near water</span></div>
              <div className="row"><span style={{ width: 14, borderTop: '2px solid #4f5d69' }} /><span>Other road</span></div>
              <div className="row"><span style={{ width: 14, textAlign: 'center' }}>●</span><span>Health facility or school</span></div>
            </>}
          </div>
        </div>
        <div className="side-panel">
          {sel ? <SectorPanel r={sel} pillars={pillars} onClose={() => setSel(null)} /> : (
            <Card title={`${shown.length} sectors`} subtitle="Most vulnerable first" bodyClass="">
              <div className="scroll" style={{ maxHeight: 'calc(100vh - 330px)' }}>
                <table className="tbl">
                  <thead><tr><th>Sector</th><th>Class</th><th className="r">Index</th></tr></thead>
                  <tbody>{shown.map((r) => (
                    <tr key={r.area_id} className="click" onClick={() => setSel(r)}>
                      <td><b>{r.area_name}</b><div className="subtle">{r.district}</div></td><td>{r.vulnerability_class ?? 'No index'}</td><td className="r num">{n0(r.index)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            </Card>
          )}
        </div>
      </div>
    </>
  )
}

const FORMAT: Record<string, (r: AreaRow) => string> = {
  steep_area_fraction: (r) => `${n0(r.steep_area_fraction * 100)}% of area`, drainage_density: (r) => `${n1(r.drainage_density)} km/km²`,
  tree_cover: (r) => `${n0(r.tree_cover * 100)}% of area`, population_density: (r) => `${n0(r.population_density)} /km²`,
  at_risk_road_km: (r) => `${n1(r.at_risk_road_km)} km`, at_risk_facilities: (r) => n0(r.at_risk_facilities),
  health_per_10k: (r) => n1(r.health_per_10k), road_density: (r) => `${n1(r.road_density)} km/km²`,
}

function SectorPanel({ r, pillars, onClose }: { r: AreaRow; pillars: [string, any][]; onClose: () => void }) {
  return (
    <Card title={r.area_name} subtitle={`${r.district} District · ${r.province}`} actions={<button className="btn sm ghost" onClick={onClose} aria-label="Close">✕</button>}>
      <div className="col" style={{ gap: 12 }}>
        <div><span className="num" style={{ fontSize: 28, fontWeight: 700 }}>{n0(r.index)}</span> <span className="muted">{r.vulnerability_class ? `of 100 · ${r.vulnerability_class}` : 'No index: some data is missing'}</span></div>
        {pillars.map(([k, p]) => (
          <div key={k}>
            <div className="row between"><b>{p.label}</b><span className="num">{n0(r[k])}</span></div>
            <Bar value={r[k] ?? 0} max={100} color="#257de0" />
            <dl className="kv small" style={{ marginTop: 6 }}>
              {Object.entries(p.indicators).map(([i, spec]: any) => (
                <div key={i} style={{ display: 'contents' }}><dt>{spec.label}</dt><dd>{r[i] == null ? 'missing' : FORMAT[i]?.(r) ?? n1(r[i])}</dd></div>
              ))}
            </dl>
          </div>
        ))}
        <p className="subtle">Scores are ranks among all sectors: 100 is the most vulnerable. Residents: about {n0(r.population_estimate)}.</p>
      </div>
    </Card>
  )
}

function Exposed() {
  const [min, setMin] = useState('High')
  const category = min === 'High' ? ['High', 'Very High'] : min === 'Very High' ? ['Very High'] : ['Moderate', 'High', 'Very High']
  const q = useQuery({ queryKey: ['exposure', min], queryFn: () => api('/geo/exposure', { params: { category, limit: 100 } }) })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const t = q.data.totals
  const c = q.data.criteria
  return (
    <>
      <div className="row wrap">
        <label className="field">Sectors assessed as
          <select className="input" value={min} onChange={(e) => setMin(e.target.value)}>
            <option value="Moderate">Moderate or above</option><option value="High">High or above</option><option value="Very High">Very High only</option>
          </select>
        </label>
        <span className="subtle" style={{ alignSelf: 'flex-end', paddingBottom: 8 }}>For {windowLabel(q.data.run.valid_from, q.data.run.valid_to)}</span>
        <span style={{ alignSelf: 'flex-end', paddingBottom: 6 }}><KindTag kind={q.data.run.data_kind} /></span>
      </div>
      <div className="grid g4">
        <Stat label="Sectors" value={n0(t.sectors)} />
        <Stat label="Residents (est.)" value={n0(t.population)} foot="living in these sectors" />
        <Stat label="Roads at risk" value={`${n0(t.at_risk_road_km)} km`} foot={`steep or near water, of ${n0(t.road_km)} km`} />
        <Stat label="Facilities at risk" value={n0(t.at_risk_facilities)} foot={`of ${n0(t.health_facilities)} health facilities and ${n0(t.schools)} schools`} />
      </div>
      <Card title="Roads and facilities to check first" bodyClass="card-body scroll"
        subtitle={`On slopes of ${c.steep_deg}° or more, or within ${c.river_m} m of a river or stream. ${q.data.note}`}>
        {q.data.assets.length === 0 ? <div className="empty">Nothing matches at this level.</div> : (
          <table className="tbl">
            <thead><tr><th>Name</th><th>Type</th><th>Sector</th><th>Risk</th><th className="r">Length</th><th className="r">Slope</th><th className="r">Distance to water</th></tr></thead>
            <tbody>{q.data.assets.map((a: any) => (
              <tr key={a.asset_id}><td>{a.name ?? <span className="muted">No name on the map</span>}</td><td>{label(a.asset_class)}</td>
                <td><Link to={`/assessments/${a.assessment_id}`}>{a.area_name}</Link><div className="subtle">{a.district}</div></td><td><RiskBadge category={a.risk_category} pill={false} /></td>
                <td className="r num">{a.length_km != null ? (a.length_km < 0.1 ? '<0.1 km' : `${n1(a.length_km)} km`) : '–'}</td><td className="r num">{a.slope_deg != null ? `${n0(a.slope_deg)}°` : '–'}</td>
                <td className="r num">{a.river_distance_m != null ? `${n0(a.river_distance_m)} m` : '–'}</td></tr>
            ))}</tbody>
          </table>
        )}
        <p className="subtle" style={{ marginTop: 8 }}>Roads and facilities: OpenStreetMap, which can be incomplete. Terrain: Copernicus GLO-90.</p>
      </Card>
    </>
  )
}
