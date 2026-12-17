import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { d, mm, n1 } from '../lib/format'
import { Alert, Card, ErrorBox, KindTag, Loading, Stat } from '../components/ui'
import { Chart } from '../components/Chart'
import { useConfirm } from '../components/Confirm'

export default function RainfallAnalysis() {
  const health = useQuery({ queryKey: ['health'], queryFn: () => api('/health') })
  const areas = useQuery({ queryKey: ['areas', 'all'], queryFn: () => api('/areas'), staleTime: Infinity })
  const [areaId, setAreaId] = useState<string>('')
  const [days, setDays] = useState(30)
  const [end, setEnd] = useState<string>('')
  const endDate = end || health.data?.reference_date

  const params = { area_id: areaId || undefined, end: endDate }
  const series = useQuery({
    queryKey: ['series', areaId, endDate],
    queryFn: () => api('/rainfall/series', { params: { ...params, start: shift(endDate, -119) } }),
    enabled: !!endDate,
  })
  const anomaly = useQuery({
    queryKey: ['anomaly', areaId, endDate, days],
    queryFn: () => api('/rainfall/anomaly', { params: { area_id: areaId, end: endDate, days } }),
    enabled: !!areaId && !!endDate,
  })

  const grouped = groupAreas(areas.data ?? [])
  const obs = series.data?.observed ?? []
  const rolling = rollingSum(obs.map((o: any) => o.rainfall_mm), days)

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Rainfall analysis</h1>
          <p>Accumulations over a configurable period, compared with the same period in previous years.</p>
        </div>
      </div>
      <div className="card" style={{ padding: 12 }}>
        <div className="row wrap" style={{ gap: 10 }}>
          <label className="field" style={{ minWidth: 260 }}>Area
            <select className="input" value={areaId} onChange={(e) => setAreaId(e.target.value)}>
              <option value="">Rwanda (national mean)</option>
              {grouped.map(([lvl, items]) => (
                <optgroup key={lvl} label={lvl}>
                  {items.map((a: any) => (
                    <option key={a.area_id} value={a.area_id}>{a.area_name}{a.parent_name && lvl === 'Sectors' ? ` (${a.parent_name})` : ''}</option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
          <label className="field">Accumulation period
            <select className="input" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              {[1, 3, 7, 10, 14, 30, 60, 90].map((n) => <option key={n} value={n}>{n} day{n > 1 ? 's' : ''}</option>)}
            </select>
          </label>
          <label className="field">Ending on
            <input className="input" type="date" value={endDate ?? ''} max={health.data?.reference_date} onChange={(e) => setEnd(e.target.value)} />
          </label>
        </div>
      </div>

      {series.error && <ErrorBox error={series.error} />}
      {!areaId && <Alert level="info">Choose a province, district or sector to compare its rainfall with history.</Alert>}

      {anomaly.data && <AnomalyBlock data={anomaly.data} days={days} />}
      {anomaly.isLoading && areaId && <Loading label="Comparing with history…" />}

      <Card title="Daily rainfall, last 120 days" subtitle={`Area-weighted mean (mm/day) with the trailing ${days}-day total as a separate panel`}
        actions={<KindTag kind={[...new Set(obs.map((o: any) => o.data_kind))].join(',')} />}>
        {series.isLoading ? <Loading /> : (
          <div className="grid g2">
            <Chart height={240} data={[{
              type: 'bar', x: obs.map((o: any) => o.date), y: obs.map((o: any) => o.rainfall_mm), marker: { color: '#257de0' },
              name: 'Daily', hovertemplate: '%{y:.1f} mm<extra></extra>',
            }]} layout={{ showlegend: false, hovermode: 'closest', yaxis: { title: { text: 'mm/day' } } }} />
            <Chart height={240} data={[{
              type: 'scatter', mode: 'lines', x: obs.map((o: any) => o.date), y: rolling, line: { color: '#257de0', width: 2 },
              name: `${days}-day total`, hovertemplate: '%{y:.0f} mm<extra></extra>',
            }]} layout={{ showlegend: false, yaxis: { title: { text: `mm per ${days} days` } } }} />
          </div>
        )}
        {obs.some((o: any) => o.coverage < 1) && (
          <p className="subtle" style={{ marginTop: 6 }}>Some days have incomplete spatial coverage; the mean uses the sectors with data.</p>
        )}
      </Card>
      <Thresholds />
    </>
  )
}

function AnomalyBlock({ data, days }: { data: any; days: number }) {
  const a = data.accumulation
  const h = data.historical_comparison
  return (
    <>
      <div className="grid g4">
        <Stat label={`${days}-day total`} value={mm(a.total_mm)} foot={`${d(a.start)} – ${d(a.end)} · ${a.days_with_data}/${a.days} days with data`} />
        <Stat label="Normal for this period" value={h.status === 'ok' ? mm(h.mean_mm) : '–'} foot={h.status === 'ok' ? `mean of ${h.years_compared} years (${h.period[0]}–${h.period[1]})` : 'not enough history'} />
        <Stat label="Compared with normal" value={h.status === 'ok' ? `${n1(h.ratio_to_mean)}×` : '–'} foot={h.status === 'ok' ? h.label : ''} />
        <Stat label="Historical rank" value={h.status === 'ok' ? `${h.rank} of ${h.years_compared + 1}` : '–'} foot={h.status === 'ok' ? `percentile ${h.percentile} · z = ${h.z_score}` : ''} />
      </div>
      {!a.complete && <Alert level="warning" title="Incomplete period">Only {a.days_with_data} of {a.days} days have data. The comparison scales the available days.</Alert>}
      {h.status === 'ok' && (
        <Card title={`Same ${days}-day window in previous years`} subtitle="Totals by year (mm); the dashed line is the current period">
          <Chart height={230} data={[{
            type: 'bar', x: h.yearly_totals.map((y: any) => String(y.year)), y: h.yearly_totals.map((y: any) => y.total_mm),
            marker: { color: '#9dc8f7' }, name: 'Past years', hovertemplate: '%{x}: %{y:.0f} mm<extra></extra>',
          }]} layout={{
            showlegend: false, hovermode: 'closest', yaxis: { title: { text: 'mm' } },
            shapes: [{ type: 'line', xref: 'paper', x0: 0, x1: 1, y0: h.current_mm, y1: h.current_mm, line: { color: '#15212b', width: 2, dash: 'dash' } }],
            annotations: [{ xref: 'paper', x: 1, y: h.current_mm, text: `Current ${Math.round(h.current_mm)} mm`, showarrow: false, xanchor: 'right', yanchor: 'bottom', font: { size: 11 } }],
          }} />
        </Card>
      )}
    </>
  )
}

function Thresholds() {
  const { can } = useAuth()
  const confirm = useConfirm()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['thresholds'], queryFn: () => api('/rainfall/thresholds') })
  const [form, setForm] = useState({ name: '', accumulation_hours: 24, threshold_mm: 50, level: 'advisory' })
  const save = useMutation({
    mutationFn: (v: { id?: number; body: any }) => v.id ? api(`/rainfall/thresholds/${v.id}`, { method: 'PATCH', body: v.body }) : api('/rainfall/thresholds', { body: v.body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['thresholds'] }),
  })
  return (
    <Card title="Rainfall thresholds" subtitle="Configurable thresholds (FR-018). Only meteorologists can approve them; unapproved thresholds are shown as placeholders everywhere.">
      {save.error && <ErrorBox error={save.error} />}
      <table className="tbl">
        <thead><tr><th>Name</th><th className="r">Period</th><th className="r">Threshold</th><th>Level</th><th>Status</th><th></th></tr></thead>
        <tbody>
          {(q.data ?? []).map((t: any) => (
            <tr key={t.threshold_id}>
              <td>{t.name}<div className="subtle">{t.notes}</div></td>
              <td className="r">{t.accumulation_hours} h</td>
              <td className="r num">{t.threshold_mm} mm</td>
              <td>{t.level}</td>
              <td><span className={`badge ${t.approval_status === 'approved' ? 'ok' : t.approval_status === 'retired' ? '' : 'warn'}`}>{t.approval_status}</span></td>
              <td className="r">
                {can('approve_thresholds') && t.approval_status !== 'approved' && (
                  <button className="btn sm success" onClick={async () => {
                    if (await confirm({
                      title: `Approve “${t.name}”?`,
                      message: <>{t.threshold_mm} mm over {t.accumulation_hours} h ({t.level}). Approved thresholds are used in assessments. Your approval is recorded in the audit log.</>,
                      confirmLabel: 'Approve',
                    })) save.mutate({ id: t.threshold_id, body: { approval_status: 'approved' } })
                  }}>Approve</button>
                )}
                {can('manage_thresholds') && t.approval_status !== 'retired' && (
                  <button className="btn sm ghost" onClick={async () => {
                    if (await confirm({
                      title: `Retire “${t.name}”?`,
                      message: 'It will no longer be applied in assessments. Its history is kept.',
                      confirmLabel: 'Retire',
                      danger: true,
                    })) save.mutate({ id: t.threshold_id, body: { approval_status: 'retired' } })
                  }}>Retire</button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {can('manage_thresholds') && (
        <form className="row wrap" style={{ marginTop: 12, gap: 8, alignItems: 'flex-end' }}
          onSubmit={(e) => { e.preventDefault(); save.mutate({ body: form }); setForm({ ...form, name: '' }) }}>
          <label className="field">Name<input className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          <label className="field">Hours<input className="input" type="number" min={1} max={720} value={form.accumulation_hours} onChange={(e) => setForm({ ...form, accumulation_hours: Number(e.target.value) })} style={{ width: 90 }} /></label>
          <label className="field">mm<input className="input" type="number" min={1} value={form.threshold_mm} onChange={(e) => setForm({ ...form, threshold_mm: Number(e.target.value) })} style={{ width: 90 }} /></label>
          <label className="field">Level
            <select className="input" value={form.level} onChange={(e) => setForm({ ...form, level: e.target.value })}>
              <option>advisory</option><option>watch</option><option>warning-criteria</option>
            </select>
          </label>
          <button className="btn">Add threshold</button>
        </form>
      )}
    </Card>
  )
}

function shift(date: string | undefined, days: number) {
  if (!date) return undefined
  const x = new Date(date + 'T00:00:00Z')
  x.setUTCDate(x.getUTCDate() + days)
  return x.toISOString().slice(0, 10)
}

function rollingSum(v: (number | null)[], n: number) {
  return v.map((_, i) => {
    if (i + 1 < n) return null
    const w = v.slice(i + 1 - n, i + 1)
    return w.some((x) => x == null) ? null : w.reduce((s: number, x) => s + (x as number), 0)
  })
}

function groupAreas(areas: any[]): [string, any[]][] {
  const by: Record<string, any[]> = { Provinces: [], Districts: [], Sectors: [] }
  for (const a of areas) by[a.administrative_level === 'province' ? 'Provinces' : a.administrative_level === 'district' ? 'Districts' : 'Sectors'].push(a)
  return Object.entries(by)
}
