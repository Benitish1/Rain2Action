import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { d, dt, n0, n1 } from '../lib/format'
import { Chart } from './Chart'
import { Alert, Card, ErrorBox, Loading, Stat } from './ui'

const STATUS: Record<string, [string, string]> = { fresh: ['Up to date', 'ok'], late: ['Late', 'warn'], stale: ['Out of date', 'err'], no_data: ['No data yet', ''] }
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** Real climate products: how current they are, manual sync, and checks against each other. */
export function ClimateSources() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['climate-sources'], queryFn: () => api('/climate/sources'), refetchInterval: (x) => (x.state.data?.job.running ? 5000 : 120_000) })
  const v = useQuery({ queryKey: ['climate-validation'], queryFn: () => api('/climate/validation'), staleTime: 300_000 })
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const sync = useMutation({
    mutationFn: (key: string) => api('/climate/sync', { body: { source_key: key, start: start || null, end: end || null } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['climate-sources'] }),
  })
  const toggle = useMutation({
    mutationFn: (x: any) => api(`/climate/sources/${x.source_key}`, { method: 'PATCH', body: { enabled: !x.enabled } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['climate-sources'] }),
  })
  const running = !!q.data?.job.running
  const was = useRef(false)
  useEffect(() => {
    if (was.current && !running) for (const k of ['climate-validation', 'climate-series', 'imports']) qc.invalidateQueries({ queryKey: [k] })
    was.current = running
  }, [running, qc])
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const { schedule, job, demo_mode } = q.data
  return (
    <>
      {demo_mode && <Alert level="info" title="Real data is kept apart from the demonstration">These products are stored and checked, but the demonstration assessments still use the simulated series.</Alert>}
      <p className="muted">{schedule.enabled ? `Automatic sync runs every ${schedule.every_hours} hours.` : 'Automatic sync is switched off on this server. Start it here, or set R2A_SCHEDULER_ENABLED=true.'}</p>
      {(sync.error || toggle.error) && <ErrorBox error={sync.error ?? toggle.error} />}
      {job.error && <Alert level="error" title="The last sync had a problem">{job.error}</Alert>}
      <div className="grid g2">
        {q.data.sources.map((s: any) => (
          <Card key={s.source_key} title={s.label} subtitle={s.provider} actions={<span className={`badge ${STATUS[s.status][1]}`}>{STATUS[s.status][0]}</span>}>
            <dl className="kv">
              <dt>Latest day</dt><dd>{s.latest_date ? `${d(s.latest_date)} (${s.age_days} days ago)` : '–'}</dd>
              {s.latest_final_date && s.latest_final_date !== s.latest_date && <><dt>Final values until</dt><dd>{d(s.latest_final_date)}</dd></>}
              <dt>Stored</dt><dd>{n0(s.days)} days, {n0(s.records)} values{s.first_date ? ` since ${d(s.first_date)}` : ''}</dd>
              <dt>Missing days</dt><dd>{n0(s.missing_days)}</dd>
              <dt>Flagged values</dt><dd>{n0(s.suspect_values)}</dd>
              <dt>Last success</dt><dd>{dt(s.last_success_at)}</dd>
              {s.last_error && <><dt>Last error</dt><dd style={{ color: 'var(--err-ink)' }}>{s.last_error}</dd></>}
            </dl>
            <p className="subtle" style={{ margin: '10px 0' }}>{s.note}</p>
            {!s.feed_configured && <Alert level="warning">No automatic feed is configured. Import station files under Imports, or set the feed address on the server.</Alert>}
            {can('import_data') && (
              <div className="row wrap" style={{ marginTop: 10 }}>
                <button className="btn sm primary" disabled={running || sync.isPending || !s.enabled || !s.feed_configured} onClick={() => sync.mutate(s.source_key)}>{running ? 'Syncing…' : 'Sync now'}</button>
                <button className="btn sm" disabled={toggle.isPending} onClick={() => toggle.mutate(s)}>{s.enabled ? 'Pause source' : 'Resume source'}</button>
                {s.source_key === 'chirps_v3' && <>
                  <label className="subtle">From <input className="input" type="date" min="1998-01-01" value={start} onChange={(e) => setStart(e.target.value)} /></label>
                  <label className="subtle">To <input className="input" type="date" min={start || '1998-01-01'} value={end} onChange={(e) => setEnd(e.target.value)} /></label>
                  <span className="subtle">Leave empty for the newest days.</span></>}
              </div>
            )}
          </Card>
        ))}
      </div>
      {v.data && <Validation v={v.data} />}
    </>
  )
}

function Validation({ v }: { v: any }) {
  const r = v.simulation_realism
  const g = v.gauge_comparison
  return (
    <div className="grid g2">
      <Card title="Simulated rain compared with CHIRPS" subtitle="Mean monthly rainfall over the same months (mm)">
        {r.status !== 'ok' ? <p className="muted">Needs CHIRPS data for every calendar month.</p> : <>
          <Chart height={250} data={[
            { type: 'bar', name: 'CHIRPS (real)', x: r.months.map((m: any) => MONTHS[m.month - 1]), y: r.months.map((m: any) => m.chirps_mm), marker: { color: '#257de0' }, hovertemplate: '%{y:.0f} mm' },
            { type: 'bar', name: 'Simulated', x: r.months.map((m: any) => MONTHS[m.month - 1]), y: r.months.map((m: any) => m.simulated_mm), marker: { color: '#c2571a' }, hovertemplate: '%{y:.0f} mm' },
          ]} layout={{ yaxis: { title: { text: 'mm per month' } }, bargroupgap: 0.08 }} />
          <p className="small">Per year: CHIRPS {n0(r.annual_chirps_mm)} mm, simulated {n0(r.annual_simulated_mm)} mm. Match of the seasonal pattern (correlation): {r.seasonal_correlation}.</p>
        </>}
      </Card>
      <Card title="CHIRPS compared with Meteo Rwanda stations" subtitle="Same sectors, same days">
        {g.daily.status !== 'ok' ? <p className="muted">Needs at least {g.daily.needed} matching sector-days. There are {g.daily.pairs}. Import Meteo Rwanda station data to see this check.</p> : (
          <div className="grid g2">{[['Daily', g.daily], ['5-day totals', g.five_day]].map(([k, x]: any) => x.status === 'ok'
            ? <Stat key={k} label={`${k}: average difference`} value={`${n1(x.bias_mm)} mm`} foot={`typical error ${n1(x.mae_mm)} mm · correlation ${x.correlation ?? '–'} · ${n0(x.pairs)} pairs`} />
            : <Stat key={k} label={k} value="–" foot={`only ${x.pairs} pairs`} />)}</div>
        )}
      </Card>
    </div>
  )
}
