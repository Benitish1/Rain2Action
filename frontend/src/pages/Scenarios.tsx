import { useMemo, useState } from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useDebounced } from '../lib/hooks'
import { downloadCsv } from '../lib/csv'
import { CATEGORIES, dt, n0, n1, prob, windowLabel } from '../lib/format'
import { Legend, RiskMap } from '../components/RiskMap'
import { useConfirm } from '../components/Confirm'
import { Alert, Card, ErrorBox, Icon, Loading, RiskBadge } from '../components/ui'

type Params = { forecast_multiplier: number; forecast_add_mm: number; antecedent_multiplier: number; area_id: number | null }
const NONE: Params = { forecast_multiplier: 1, forecast_add_mm: 0, antecedent_multiplier: 1, area_id: null }

const describe = (p: Params) => [
  p.forecast_multiplier !== 1 && `forecast × ${p.forecast_multiplier}`, p.forecast_add_mm > 0 && `+${p.forecast_add_mm} mm`,
  p.antecedent_multiplier !== 1 && `past rain × ${p.antecedent_multiplier}`,
].filter(Boolean).join(', ') || 'no change'

export default function Scenarios() {
  const { user } = useAuth()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const [p, setP] = useState<Params>({ ...NONE, forecast_multiplier: 1.3 })
  const [view, setView] = useState<'scenario' | 'baseline'>('scenario')
  const [name, setName] = useState('')
  const [compare, setCompare] = useState<number[]>([])
  const live = useDebounced(p, 350)
  const presets = useQuery({ queryKey: ['scenario-presets'], queryFn: () => api('/scenarios/presets'), staleTime: Infinity })
  const saved = useQuery({ queryKey: ['scenarios'], queryFn: () => api('/scenarios') })
  const districts = useQuery({ queryKey: ['areas', 'district'], queryFn: () => api('/areas', { params: { level: 'district' } }), staleTime: Infinity })
  const sim = useQuery({ queryKey: ['simulate', live], queryFn: () => api('/scenarios/simulate', { body: live }), placeholderData: keepPreviousData })
  const save = useMutation({ mutationFn: () => api('/scenarios', { body: { ...p, name } }), onSuccess: () => { setName(''); qc.invalidateQueries({ queryKey: ['scenarios'] }) } })
  const del = useMutation({ mutationFn: (id: number) => api(`/scenarios/${id}`, { method: 'DELETE' }), onSuccess: (_, id) => { setCompare((c) => c.filter((x) => x !== id)); qc.invalidateQueries({ queryKey: ['scenarios'] }) } })

  const s = sim.data?.summary
  const rows = useMemo(() => (sim.data?.areas ?? []).map((a: any) => (view === 'scenario' ? a : { ...a, risk_category: a.baseline_category, risk_score: a.baseline_score, forecast_72h_mm: a.baseline_forecast_72h_mm })), [sim.data, view])
  const changed = useMemo(() => (sim.data?.areas ?? []).filter((a: any) => a.category_change !== 0).sort((a: any, b: any) => Math.abs(b.delta) - Math.abs(a.delta)), [sim.data])
  const focus = useMemo(() => ({ district_id: live.area_id ?? undefined }), [live.area_id])
  const set = (k: keyof Params) => (e: { target: { value: string } }) => setP({ ...p, [k]: Number(e.target.value) })

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Scenario simulator</h1>
          <p>Change the rain and see how the assessed risk of each sector responds.</p>
        </div>
      </div>
      <Alert level="info">Hypothetical results for planning. They are not forecasts or warnings, and nothing here changes the live assessment.</Alert>
      <Card title="Rainfall change" subtitle={sim.data && `Compared with the assessment for ${windowLabel(sim.data.run.valid_from, sim.data.run.valid_to)}`}
        actions={<button className="btn sm" onClick={() => setP(NONE)}>Reset</button>}>
        <div className="row wrap" style={{ marginBottom: 14 }}>
          {(presets.data ?? []).map((x: any) => {
            const { key, name: label, ...vals } = x
            const next = { ...NONE, ...vals, area_id: p.area_id }
            const on = JSON.stringify(next) === JSON.stringify(p)
            return <button key={key} className={`btn sm ${on ? 'primary' : ''}`} aria-pressed={on} onClick={() => setP(next)}>{label}</button>
          })}
        </div>
        <div className="grid g4">
          <Slider label="Forecast rain" value={`× ${p.forecast_multiplier}`} min={0} max={3} step={0.1} v={p.forecast_multiplier} onChange={set('forecast_multiplier')} />
          <Slider label="Extra rain over 72 h" value={`+${p.forecast_add_mm} mm`} min={0} max={200} step={5} v={p.forecast_add_mm} onChange={set('forecast_add_mm')} />
          <Slider label="Rain already fallen" value={`× ${p.antecedent_multiplier}`} min={0} max={3} step={0.1} v={p.antecedent_multiplier} onChange={set('antecedent_multiplier')} />
          <label className="field">Apply to
            <select className="input" value={p.area_id ?? ''} onChange={(e) => setP({ ...p, area_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">All of Rwanda</option>
              {(districts.data ?? []).map((d: any) => <option key={d.area_id} value={d.area_id}>{d.area_name}</option>)}
            </select>
          </label>
        </div>
      </Card>
      {sim.error && <ErrorBox error={sim.error} />}
      {!sim.data ? sim.isLoading && <Loading label="Simulating…" /> : (
        <div style={{ display: 'contents' }} aria-busy={sim.isFetching}>
          {s.beyond_training_range > 0 && (
            <Alert level="warning" title={`${s.beyond_training_range} sector(s) go beyond the rain the model has seen`}>Treat those results as a rough indication only.</Alert>
          )}
          <div className="grid g-main">
            <div className="map-wrap" style={{ minHeight: 520 }}>
              <RiskMap level="sector" rows={rows} focus={focus} />
              <div className="map-tools">
                {(['scenario', 'baseline'] as const).map((v) => <button key={v} className={`btn sm ${view === v ? 'primary' : ''}`} aria-pressed={view === v} onClick={() => setView(v)}>{v === 'scenario' ? 'Scenario' : 'Current assessment'}</button>)}
              </div>
              <Legend counts={s[view].category_counts} />
            </div>
            <Card title="Effect" subtitle={describe(live)}>
              <Effect items={[{ name: 'Current', s: s.baseline }, { name: 'Scenario', s: s.scenario }]} />
              <p className="small" style={{ marginTop: 10 }}>{s.sectors_up} sector(s) move to a higher category and {s.sectors_down} to a lower one. {s.not_assessed} cannot be assessed because data is missing.</p>
              <form className="row wrap" style={{ marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
                <input className="input" style={{ flex: 1, minWidth: 150 }} aria-label="Scenario name" placeholder="Name this scenario" required minLength={3} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
                <button className="btn" disabled={save.isPending}>Save</button>
              </form>
              {save.error && <ErrorBox error={save.error} />}
            </Card>
          </div>
          <Card title={`Sectors that change category (${changed.length})`} bodyClass="card-body scroll"
            actions={<button className="btn sm" onClick={() => downloadCsv('scenario.csv', [
              { key: 'area_name', label: 'Sector' }, { key: 'district', label: 'District' }, { key: 'baseline_category', label: 'Current risk' }, { key: 'risk_category', label: 'Scenario risk' },
              { key: 'baseline_score', label: 'Current likelihood' }, { key: 'risk_score', label: 'Scenario likelihood' }, { key: 'forecast_72h_mm', label: 'Scenario rain 72 h (mm)' },
            ], sim.data.areas, `Hypothetical scenario (${describe(live)}). Not a forecast or warning. Based on ${sim.data.run.data_kind} data.`)}><Icon name="download" size={14} /> CSV, all sectors</button>}>
            {changed.length === 0 ? <div className="empty">No sector changes category.</div> : (
              <div style={{ maxHeight: 420 }}><table className="tbl">
                <thead><tr><th>Sector</th><th>Now</th><th>Scenario</th><th className="r">Likelihood now</th><th className="r">Scenario</th><th className="r">Rain now</th><th className="r">Scenario</th></tr></thead>
                <tbody>{changed.map((a: any) => (
                  <tr key={a.area_id}><td><b>{a.area_name}</b><div className="subtle">{a.district}</div></td><td><RiskBadge category={a.baseline_category} pill={false} /></td><td><RiskBadge category={a.risk_category} pill={false} /></td>
                    <td className="r num">{prob(a.baseline_score)}</td><td className="r num"><b>{prob(a.risk_score)}</b></td><td className="r num">{n0(a.baseline_forecast_72h_mm)} mm</td><td className="r num">{n0(a.forecast_72h_mm)} mm</td></tr>
                ))}</tbody>
              </table></div>
            )}
          </Card>
        </div>
      )}
      <Card title="Saved scenarios" subtitle="Tick up to three to compare them" bodyClass="card-body scroll">
        {del.error && <ErrorBox error={del.error} />}
        {(saved.data ?? []).length === 0 ? <p className="muted">None yet.</p> : (
          <table className="tbl">
            <thead><tr><th></th><th>Name</th><th>Change</th><th>Area</th><th className="r">Sectors at High+</th><th>Saved</th><th></th></tr></thead>
            <tbody>{saved.data.map((x: any) => (
              <tr key={x.scenario_id}>
                <td><input type="checkbox" aria-label={`Compare ${x.name}`} checked={compare.includes(x.scenario_id)} disabled={!compare.includes(x.scenario_id) && compare.length >= 3}
                  onChange={() => setCompare(compare.includes(x.scenario_id) ? compare.filter((i) => i !== x.scenario_id) : [...compare, x.scenario_id])} /></td>
                <td><b>{x.name}</b></td><td>{describe(x.parameters)}</td><td>{x.parameters.area_name}</td><td className="r num">{x.summary.scenario.sectors_high}</td>
                <td>{dt(x.created_at)}<div className="subtle">{x.created_by}</div></td>
                <td className="r nowrap">
                  <button className="btn sm" onClick={() => { const { forecast_multiplier, forecast_add_mm, antecedent_multiplier, area_id } = x.parameters; setP({ forecast_multiplier, forecast_add_mm, antecedent_multiplier, area_id }); window.scrollTo({ top: 0 }) }}>Open</button>{' '}
                  {(x.created_by_id === user?.user_id || user?.role === 'admin') && <button className="btn sm danger" onClick={async () => { if (await confirm({ title: `Delete “${x.name}”?`, confirmLabel: 'Delete', danger: true })) del.mutate(x.scenario_id) }}>Delete</button>}
                </td>
              </tr>
            ))}</tbody>
          </table>
        )}
        {compare.length > 1 && <div style={{ marginTop: 14 }}><Effect items={saved.data.filter((x: any) => compare.includes(x.scenario_id)).map((x: any) => ({ name: x.name, s: x.summary.scenario }))} />
          {new Set(saved.data.filter((x: any) => compare.includes(x.scenario_id)).map((x: any) => x.run_id)).size > 1 && <p className="subtle">These scenarios start from different assessments, so part of the difference comes from the forecast itself.</p>}</div>}
      </Card>
    </>
  )
}

function Slider({ label, value, v, onChange, ...r }: { label: string; value: string; v: number; min: number; max: number; step: number; onChange: (e: any) => void }) {
  return <label className="field"><span className="row between"><span>{label}</span><b className="num">{value}</b></span><input type="range" {...r} value={v} onChange={onChange} aria-valuetext={value} /></label>
}

function Effect({ items }: { items: { name: string; s: any }[] }) {
  const lines: [string, (s: any) => string][] = [
    ...CATEGORIES.slice(0, 4).map((c) => [c, (s: any) => n0(s.category_counts[c] ?? 0)] as [string, (s: any) => string]),
    ['Residents in High+ sectors', (s) => n0(s.population)], ['Health facilities', (s) => n0(s.health_facilities)], ['Schools', (s) => n0(s.schools)],
    ['Main roads', (s) => `${n0(s.road_km)} km`], ['Roads on steep land or near water', (s) => `${n1(s.at_risk_road_km)} km`],
  ]
  return (
    <table className="tbl">
      <thead><tr><th>Sectors by risk, and what they contain</th>{items.map((i) => <th key={i.name} className="r">{i.name}</th>)}</tr></thead>
      <tbody>{lines.map(([k, f]) => <tr key={k}><td>{(CATEGORIES as readonly string[]).includes(k) ? <RiskBadge category={k} pill={false} /> : k}</td>{items.map((i) => <td key={i.name} className="r num">{f(i.s)}</td>)}</tr>)}</tbody>
    </table>
  )
}
