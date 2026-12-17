import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { CATEGORIES, RISK_COLOR, RISK_FILL, d, dt, mm, n0, pct, prob, windowLabel } from '../lib/format'
import { downloadCsv } from '../lib/csv'
import { Alert, Card, Disclaimer, ErrorBox, Icon, KindTag, Loading, RiskBadge, Stat } from '../components/ui'
import { useConfirm } from '../components/Confirm'
import { Legend, RiskMap } from '../components/RiskMap'
import { Chart } from '../components/Chart'

export function RunHeader({ run }: { run: any }) {
  if (!run) return null
  return (
    <div className="row wrap" style={{ gap: 6 }}>
      <span className="badge info">Issued {d(run.issue_date)}</span>
      <span className="badge">Valid {windowLabel(run.valid_from, run.valid_to)}</span>
      <span className="badge">{run.model}</span>
      <KindTag kind={run.data_kind} />
      {run.is_stale ? <span className="badge err">Out of date ({Math.round(run.age_hours)} h old)</span> : <span className="badge ok">Current</span>}
    </div>
  )
}

export default function Dashboard() {
  const { can, user } = useAuth()
  const nav = useNavigate()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const q = useQuery({ queryKey: ['dashboard'], queryFn: () => api('/dashboard/summary') })
  const map = useQuery({ queryKey: ['map', 'sector', 'latest'], queryFn: () => api('/assessments/map', { params: { level: 'sector' } }) })
  const run = useMutation({
    mutationFn: (issue_date: string) => api('/assessments/runs', { body: { issue_date } }),
    onSuccess: () => qc.invalidateQueries(),
  })

  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const s = q.data
  const r = s.latest_run
  const c = r?.category_counts ?? {}
  const da = s.data_availability

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Situation overview</h1>
          <p>
            Rainfall-impact assessment for Rwanda’s {da.sectors} sectors
            {r ? `, valid ${windowLabel(r.valid_from, r.valid_to)}` : ''}. Welcome, {user?.full_name}.
          </p>
        </div>
        <button className="btn no-print" onClick={() => window.print()} title="Print or save as PDF">
          <Icon name="print" size={16} /> Print briefing
        </button>
        {can('run_assessment') && (
          <button className="btn primary no-print" disabled={run.isPending} onClick={async () => {
            if (await confirm({
              title: `Run a new assessment for ${d(s.today)}?`,
              message: 'This recalculates impact likelihood for every sector and replaces the current situation view. It can take a minute or more.',
              confirmLabel: 'Run assessment',
            })) run.mutate(s.today)
          }}>
            <Icon name="play" size={16} /> {run.isPending ? 'Running assessment…' : `Run assessment for ${d(s.today)}`}
          </button>
        )}
      </div>
      <div className="print-only print-head">
        <b>Rain2Action AI · Situation briefing</b> · printed {new Date().toLocaleString('en-GB')}
        {r ? ` · assessment issued ${d(r.issue_date)}, valid ${windowLabel(r.valid_from, r.valid_to)}` : ''}
      </div>
      {r && <RunHeader run={r} />}
      {run.error && <ErrorBox error={run.error} />}
      {run.isSuccess && <Alert level="ok" title="New assessment completed">The dashboard now shows the latest run.</Alert>}

      {s.warnings.length > 0 && (
        <div className="col">
          {s.warnings.map((w: any, i: number) => (
            <Alert key={i} level={w.level} title={w.title}>{w.detail}</Alert>
          ))}
        </div>
      )}

      <div className="grid g4">
        <Stat label="Very High" value={c['Very High'] ?? 0} foot={`of ${da.sectors} sectors`} accent={RISK_COLOR['Very High']}
          share={(c['Very High'] ?? 0) / (da.sectors || 1)} />
        <Stat label="High" value={c.High ?? 0} foot={`of ${da.sectors} sectors`} accent={RISK_COLOR.High}
          share={(c.High ?? 0) / (da.sectors || 1)} />
        <Stat label="Moderate" value={c.Moderate ?? 0} foot={`of ${da.sectors} sectors`} accent={RISK_COLOR.Moderate}
          share={(c.Moderate ?? 0) / (da.sectors || 1)} />
        <Stat label="Insufficient data" value={c['Insufficient Data'] ?? 0}
          foot="could not be assessed (not low risk)" accent={RISK_COLOR['Insufficient Data']}
          share={(c['Insufficient Data'] ?? 0) / (da.sectors || 1)} />
      </div>

      {r && <Distribution counts={c} />}

      <div className="grid g-main">
        <Card title="Sector risk map" subtitle="Click a sector to open its assessment"
          actions={<Link className="btn sm" to="/map">Open full map <Icon name="arrow" size={14} /></Link>} bodyClass="">
          <div className="map-wrap" style={{ minHeight: 440, margin: 12, marginTop: 10 }}>
            {map.data && (
              <RiskMap level="sector" rows={map.data.areas} onSelect={(row) => can('view_details') && nav(`/assessments/${row.assessment_id}`)} />
            )}
            <Legend counts={c} />
          </div>
        </Card>
        <Card title="Locations requiring attention" subtitle="Sectors assessed High or Very High, highest likelihood first"
          bodyClass="card-body scroll" className=""
          actions={s.attention.length > 0 && (
            <button className="btn sm no-print" title="Download this list as CSV"
              onClick={() => downloadCsv(`rain2action-attention-${r?.issue_date ?? s.today}.csv`, [
                { key: 'area_name', label: 'Sector' }, { key: 'district', label: 'District' }, { key: 'province', label: 'Province' },
                { key: 'risk_category', label: 'Assessed risk' }, { key: 'likelihood', label: 'Likelihood of impact' },
                { key: 'forecast_72h_mm', label: 'Forecast 72h (mm)' },
              ], s.attention.map((a: any) => ({ ...a, likelihood: prob(a.risk_score) })),
              `Rain2Action AI prototype. ${da.observation_kinds?.includes('simulated') ? 'SIMULATED demonstration data. ' : ''}Decision-support estimate, not an official warning.`)}>
              <Icon name="download" size={14} /> CSV
            </button>
          )}>
          {s.attention.length === 0 ? (
            <div className="empty">No sector is assessed High or Very High.</div>
          ) : (
            <div className="col" style={{ gap: 0, maxHeight: 430, overflowY: 'auto' }}>
              {s.attention.map((a: any) => (
                <Link key={a.assessment_id} to={`/assessments/${a.assessment_id}`} className="row"
                  style={{ padding: '9px 4px', borderBottom: '1px solid var(--line)', color: 'inherit', textDecoration: 'none' }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <b>{a.area_name}</b>
                    <div className="subtle">{a.district} · {a.province}</div>
                  </div>
                  <div className="col" style={{ gap: 2, alignItems: 'flex-end' }}>
                    <RiskBadge category={a.risk_category} pill={false} />
                    <span className="subtle num">{prob(a.risk_score)} · {mm(a.forecast_72h_mm)} forecast</span>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </Card>
      </div>

      <div className="grid g2">
        <Card title="National rainfall, last 30 days" subtitle="Area-weighted mean of all sectors (mm/day)"
          actions={<KindTag kind={da.observation_kinds} />}>
          <Chart height={230}
            data={[{
              type: 'bar', x: s.national_rainfall.map((x: any) => x.date), y: s.national_rainfall.map((x: any) => x.mean_mm),
              name: 'Mean rainfall', marker: { color: '#257de0' }, hovertemplate: '%{y:.1f} mm<extra></extra>',
            }]}
            layout={{ showlegend: false, yaxis: { title: { text: 'mm/day' } }, hovermode: 'closest' }} />
        </Card>
        <Card title="Districts with the most elevated sectors" bodyClass="card-body scroll">
          <table className="tbl">
            <thead>
              <tr><th>District</th><th className="r">Very High</th><th className="r">High</th><th className="r">Moderate</th><th className="r">No data</th></tr>
            </thead>
            <tbody>
              {s.districts.map((x: any) => (
                <tr key={x.area_id} className="click" onClick={() => nav(`/map?district=${x.area_id}`)}>
                  <td><b>{x.district}</b> <span className="subtle">({x.sectors} sectors)</span></td>
                  <td className="r num">{x.very_high || '–'}</td>
                  <td className="r num">{x.high || '–'}</td>
                  <td className="r num">{x.moderate || '–'}</td>
                  <td className="r num">{x.insufficient || '–'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      <div className="grid g3">
        <Card title="Data availability">
          <dl className="kv">
            <dt>Latest rainfall day</dt><dd>{d(da.latest_observation_date)} <KindTag kind={da.observation_kinds} /></dd>
            <dt>Completeness (7 days)</dt><dd>{pct(da.observation_coverage_7d, 1)}</dd>
            <dt>Latest forecast</dt><dd>{dt(da.latest_forecast_issue)} <KindTag kind={da.forecast_kinds} /></dd>
            <dt>Forecast coverage today</dt><dd>{n0(da.forecast_sectors_today)} / {da.sectors} sectors</dd>
            <dt>Last import</dt><dd>{da.last_successful_import ? `${da.last_successful_import.filename} (${dt(da.last_successful_import.at)})` : 'Initial load only'}</dd>
          </dl>
        </Card>
        <Card title="Recent assessments" bodyClass="card-body">
          <div className="col" style={{ gap: 6 }}>
            {s.recent_runs.map((x: any) => (
              <div key={x.run_id} className="row between small">
                <span>{d(x.issue_date)} <span className="subtle">{x.mode}</span></span>
                <span className="row" style={{ gap: 4 }}>
                  {['Very High', 'High', 'Moderate'].map((k) => (
                    <span key={k} className="badge num" title={k} style={{ borderColor: RISK_COLOR[k] }}>
                      <span className="sw" style={{ width: 8, height: 8, borderRadius: 2, background: RISK_COLOR[k], display: 'inline-block' }} />
                      {x.category_counts?.[k] ?? 0}
                    </span>
                  ))}
                </span>
              </div>
            ))}
          </div>
        </Card>
        <Card title="Your notifications" actions={<Link className="btn sm" to="/notifications">All</Link>}>
          {s.notifications.length === 0 ? <div className="subtle">No notifications.</div> : (
            <div className="col">
              {s.notifications.map((n: any) => (
                <Link key={n.notification_id} to={n.assessment_id ? `/assessments/${n.assessment_id}` : '/notifications'} className="small"
                  style={{ color: 'inherit' }}>
                  <span className={`badge ${n.status === 'pending' ? 'warn' : 'ok'}`}>{n.status}</span> {n.title}
                </Link>
              ))}
            </div>
          )}
          {s.pending_recommendations != null && (
            <div style={{ marginTop: 12 }}>
              <Link to="/recommendations?status=pending" className="btn sm">
                {s.pending_recommendations} recommendations awaiting review
              </Link>
            </div>
          )}
        </Card>
      </div>
      <Disclaimer compact />
    </>
  )
}

/** Every sector in one segmented bar, so the share of each category reads at a glance. */
function Distribution({ counts }: { counts: Record<string, number> }) {
  const total = CATEGORIES.reduce((t, k) => t + (counts[k] ?? 0), 0) || 1
  return (
    <section className="card dist" aria-label="National risk distribution">
      <div className="row between wrap" style={{ marginBottom: 8 }}>
        <h2>National risk distribution</h2>
        <span className="subtle">{total} sectors</span>
      </div>
      <div className="dist-bar" role="img"
        aria-label={CATEGORIES.map((k) => `${k}: ${counts[k] ?? 0}`).join(', ')}>
        {CATEGORIES.map((k) => {
          const v = counts[k] ?? 0
          if (!v) return null
          return (
            <span key={k} className={k === 'Insufficient Data' ? 'hatch' : ''} title={`${k}: ${v} sectors (${pct(v / total)})`}
              style={{ flexGrow: v, background: k === 'Low' ? RISK_FILL.Low : RISK_COLOR[k] }} />
          )
        })}
      </div>
      <div className="row wrap dist-legend">
        {CATEGORIES.map((k) => (
          <span key={k} className="row" style={{ gap: 6 }}>
            <span className={`sw ${k === 'Insufficient Data' ? 'hatch' : ''}`}
              style={{ background: k === 'Low' ? RISK_FILL.Low : RISK_COLOR[k] }} />
            {k} <b className="num">{counts[k] ?? 0}</b> <span className="subtle num">{pct((counts[k] ?? 0) / total)}</span>
          </span>
        ))}
      </div>
    </section>
  )
}
