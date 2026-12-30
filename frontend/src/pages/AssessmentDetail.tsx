import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { DESCRIPTIONS, RISK_COLOR, d, mm, n0, n1, prob, windowLabel } from '../lib/format'
import { Alert, Card, ConfidenceBadge, Disclaimer, ErrorBox, Icon, KindTag, Loading, RiskBadge } from '../components/ui'
import { Chart } from '../components/Chart'
import { RecommendationItem } from '../components/RecommendationItem'

export default function AssessmentDetail() {
  const { id } = useParams()
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['assessment', Number(id)], queryFn: () => api(`/assessments/${id}`) })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const a = q.data
  if (a.restricted) {
    return (
      <>
        <div style={{ marginBottom: 10 }}><button className="btn sm ghost" onClick={() => nav(-1)}><Icon name="back" size={16} /> Back</button></div>
        <Card>
          <div className="subtle">{[a.province?.area_name, a.district?.area_name && `${a.district.area_name} District`].filter(Boolean).join(' › ')}</div>
          <h1 style={{ margin: '4px 0 6px' }}>{a.area.area_name}</h1>
          <p className="muted">Assessment for <b>{windowLabel(a.valid_from, a.valid_to)}</b>, issued {d(a.run.issue_date)}. <KindTag kind={a.data_kind} /></p>
          <div style={{ margin: '12px 0' }}><RiskBadge category={a.risk_category} size="lg" /></div>
          <p>{DESCRIPTIONS[a.risk_category]}</p>
          <p className="subtle">Rainfall details, explanations and recommended actions are available to authorised institutional roles.</p>
        </Card>
        <Disclaimer />
      </>
    )
  }
  const insufficient = a.risk_category === 'Insufficient Data'
  const fv = a.feature_values ?? {}

  return (
    <>
      <div>
        <button className="btn sm ghost" onClick={() => nav(-1)}><Icon name="back" size={16} /> Back</button>
      </div>
      <div className="card" style={{ padding: 18, borderLeft: `6px solid ${RISK_COLOR[a.risk_category]}` }}>
        <div className="row wrap" style={{ gap: 16, alignItems: 'flex-start' }}>
          <div style={{ flex: 1, minWidth: 260 }}>
            <div className="subtle">{a.province?.area_name} › {a.district?.area_name} District › Sector</div>
            <h1 style={{ fontSize: 26, marginTop: 2 }}>{a.area.area_name}</h1>
            <p className="muted" style={{ marginTop: 4 }}>
              Assessment for <b>{windowLabel(a.valid_from, a.valid_to)}</b>, issued {d(a.run.issue_date)} ({a.run.mode}).
            </p>
            <div className="row wrap" style={{ gap: 6, marginTop: 10 }}>
              <ConfidenceBadge level={a.confidence_level} />
              <span className={`badge ${a.data_quality_status === 'complete' ? 'ok' : a.data_quality_status === 'partial' ? 'warn' : 'err'}`}>
                {a.data_quality_status} data
              </span>
              <KindTag kind={a.data_kind} />
              {a.run.is_stale && <span className="badge err">Not current: issued {Math.round(a.run.age_hours)} h ago</span>}
            </div>
          </div>
          <div className="col" style={{ alignItems: 'flex-end', gap: 6 }}>
            <RiskBadge category={a.risk_category} size="lg" />
            {!insufficient && (
              <div style={{ textAlign: 'right' }}>
                <div style={{ fontSize: 30, fontWeight: 700 }} className="num">{prob(a.risk_score)}</div>
                <div className="subtle">estimated likelihood of a significant impact</div>
                {a.confidence?.probability_range && (
                  <div className="subtle num">range {prob(a.confidence.probability_range[0])} – {prob(a.confidence.probability_range[1])} with forecast error</div>
                )}
              </div>
            )}
          </div>
        </div>
        <p style={{ marginTop: 12 }}>{DESCRIPTIONS[a.risk_category]}</p>
      </div>

      {insufficient && (
        <Alert level="warning" title="This sector could not be assessed">
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
            {a.confidence?.reasons?.map((r: string) => <li key={r}>{r}</li>)}
          </ul>
          Missing data is not treated as low risk. Review this area using other information sources.
        </Alert>
      )}

      <div className="grid g-main">
        <Card title="Why this assessment" subtitle="Contribution of each input to the estimate, relative to a typical sector-day">
          {insufficient ? <p className="muted">No model estimate was produced.</p> : <Factors factors={a.contributing_factors} />}
          <div style={{ marginTop: 12 }}>
            <h3>Inputs not yet available</h3>
            <ul className="small muted" style={{ margin: '4px 0 0', paddingLeft: 18 }}>
              {Object.entries(a.unavailable_inputs ?? {}).map(([k, v]) => <li key={k}><b>{k.replace('_', ' ')}</b>: {String(v)}</li>)}
            </ul>
          </div>
        </Card>
        <Card title="Confidence and limitations">
          <div className="col">
            <ConfidenceBadge level={a.confidence_level} />
            {a.confidence?.reasons?.length > 0 && (
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                {a.confidence.reasons.map((r: string) => <li key={r}>{r}</li>)}
              </ul>
            )}
            {a.confidence?.range_method && <p className="subtle">{a.confidence.range_method}</p>}
            <h3 style={{ marginTop: 6 }}>Limitations</h3>
            <ul className="small muted" style={{ margin: 0, paddingLeft: 18 }}>
              {a.confidence?.limitations?.map((r: string) => <li key={r}>{r}</li>)}
            </ul>
          </div>
        </Card>
      </div>

      <div className="grid g2">
        <Card title="Potential impact and exposure" subtitle={a.impact_summary?.disclaimer}>
          <p>{a.impact_summary?.summary}</p>
          <Exposure e={a.impact_summary?.exposure} />
          <p className="subtle" style={{ marginTop: 8 }}>
            Sources: WorldPop 2020 (population), Copernicus GLO-90 DEM (terrain), OpenStreetMap (facilities; may be incomplete).
          </p>
        </Card>
        <Card title="Rainfall thresholds" subtitle="Configured thresholds. Placeholders are not official warning criteria.">
          <table className="tbl">
            <thead><tr><th>Threshold</th><th>Compared with</th><th className="r">Value</th><th>Result</th></tr></thead>
            <tbody>
              {a.rainfall.thresholds.map((t: any) => (
                <tr key={t.threshold_id}>
                  <td>{t.name} <span className="subtle">≥ {t.threshold_mm} mm</span><br />
                    <span className={`badge ${t.approval_status === 'approved' ? 'ok' : 'warn'}`}>{t.approval_status}</span></td>
                  <td className="small">{t.applies_to}</td>
                  <td className="r num">{mm(t.value_mm)}</td>
                  <td>{t.exceeded == null ? '–' : t.exceeded ? <span className="badge err">Exceeded</span> : <span className="badge">Not exceeded</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      <Card title={`Recommended preparedness actions (${a.recommendations.length})`}
        subtitle="Generated from the approved-rules table. Each needs human review before it is shared.">
        {a.recommendations.length === 0 ? (
          <p className="muted">{a.run.mode === 'backtest' ? 'Recommendations are not generated for backtest runs.' : 'No recommendation rules apply to this assessment.'}</p>
        ) : a.recommendations.map((r: any) => <RecommendationItem key={r.recommendation_id} rec={r} />)}
      </Card>

      {!insufficient && <Sensitivity id={a.assessment_id} />}

      <RainfallContext a={a} fv={fv} />

      {a.outcome && <Outcome a={a} />}

      <AreaHistory areaId={a.area.area_id} currentId={a.assessment_id} />

      <div className="grid g2">
        <Card title="Neighbouring sectors">
          <div className="col" style={{ gap: 4 }}>
            {a.neighbours.map((n: any) => (
              <Link key={n.area_id} to={`/assessments/${n.assessment_id}`} className="row between small" style={{ color: 'inherit' }}>
                <span>{n.area_name}</span><span className="row"><span className="num muted">{prob(n.risk_score)}</span><RiskBadge category={n.risk_category} pill={false} /></span>
              </Link>
            ))}
          </div>
        </Card>
        <TechnicalDetails a={a} />
      </div>
      <Disclaimer />
    </>
  )
}

function Sensitivity({ id }: { id: number }) {
  const q = useQuery({ queryKey: ['sensitivity', id], queryFn: () => api(`/assessments/${id}/sensitivity`), staleTime: Infinity })
  if (q.isLoading) return <Loading label="Calculating the response to rain…" />
  if (q.error || q.data.status !== 'ok') return null
  const s = q.data
  return (
    <Card title="What if more or less rain falls?" subtitle={s.note}>
      <div className="grid g-main">
        <Chart height={240} data={[{
          type: 'scatter', mode: 'lines', x: s.points.map((p: any) => p.forecast_mm), y: s.points.map((p: any) => p.risk_score),
          line: { color: '#257de0', width: 2 }, name: 'Likelihood', hovertemplate: '%{x:.0f} mm: %{y:.0%}<extra></extra>',
        }]} layout={{
          showlegend: false, hovermode: 'closest', xaxis: { title: { text: 'forecast rain in 72 h (mm)' } }, yaxis: { title: { text: 'likelihood of impact' }, tickformat: '.0%' },
          shapes: [{ type: 'line', yref: 'paper', x0: s.current_mm, x1: s.current_mm, y0: 0, y1: 1, line: { color: '#15212b', width: 1.5, dash: 'dash' } }],
          annotations: [{ yref: 'paper', y: 1, x: s.current_mm, text: `Forecast ${n0(s.current_mm)} mm`, showarrow: false, xanchor: 'left', yanchor: 'top', xshift: 4, font: { size: 11, color: '#15212b' } }],
        }} />
        <div>
          <table className="tbl">
            <thead><tr><th>Category</th><th className="r">Starts at</th></tr></thead>
            <tbody>{s.category_starts.map((c: any) => <tr key={c.category}><td><RiskBadge category={c.category} pill={false} /></td><td className="r num">{c.forecast_mm == null ? 'not reached' : c.forecast_mm === 0 ? 'any forecast' : `about ${c.forecast_mm} mm`}</td></tr>)}</tbody>
          </table>
          {s.beyond_training_range && <p className="subtle" style={{ marginTop: 8 }}>The right end of the curve goes beyond the rain the model has seen.</p>}
        </div>
      </div>
    </Card>
  )
}

function Factors({ factors }: { factors: any[] }) {
  const max = Math.max(...factors.map((f) => Math.abs(f.contribution)), 0.5)
  return (
    <div>
      {factors.map((f) => {
        const w = (Math.abs(f.contribution) / max) * 50
        const up = f.contribution > 0
        return (
          <div key={f.feature} className="factor">
            <div>
              <b>{f.label}</b>
              <div className="subtle">{f.group}</div>
            </div>
            <div className="num">{f.value_text}</div>
            <div>
              <div className="diverge" title={`${up ? 'Raises' : 'Lowers'} the estimate (${f.contribution.toFixed(2)} log-odds)`}>
                <div className="mid" />
                <div className="b" style={{ left: up ? '50%' : `${50 - w}%`, width: `${w}%`, background: up ? '#dc3c3d' : '#257de0' }} />
              </div>
              <div className="subtle" style={{ textAlign: up ? 'right' : 'left' }}>{up ? 'raises risk' : 'lowers risk'}</div>
            </div>
          </div>
        )
      })}
      <p className="subtle" style={{ marginTop: 8 }}>
        Bars show how far each input moves this estimate up (red) or down (blue) compared with an average sector-day.
      </p>
    </div>
  )
}

function Exposure({ e }: { e?: any }) {
  if (!e) return null
  const items = [
    ['Residents (est.)', n0(e.population_estimate)],
    ['Population density', e.population_density != null ? `${n0(e.population_density)} /km²` : '–'],
    ['Health facilities', e.health_facilities ?? '–'],
    ['Schools', e.schools ?? '–'],
    ['Main roads', e.main_roads_km != null ? `${n1(e.main_roads_km)} km` : 'not available'],
    ['Steep terrain (≥15°)', e.steep_area_fraction != null ? `${Math.round(e.steep_area_fraction * 100)}% of area` : '–'],
    ['Area', e.area_km2 != null ? `${n1(e.area_km2)} km²` : '–'],
  ]
  return (
    <div className="grid g3" style={{ marginTop: 12, gap: 10 }}>
      {items.map(([k, v]) => (
        <div key={k as string} className="card" style={{ padding: '8px 10px', boxShadow: 'none' }}>
          <div className="subtle">{k}</div>
          <div style={{ fontWeight: 650 }} className="num">{v}</div>
        </div>
      ))}
    </div>
  )
}

function RainfallContext({ a, fv }: { a: any; fv: any }) {
  const r = a.rainfall
  const h = r.forecast_vs_history
  const h30 = r.last_30_days_vs_history
  return (
    <div className="grid g2">
      <Card title="Observed rainfall before the issue date" subtitle="Daily sector rainfall, last 45 days (mm)" actions={<KindTag kind={a.data_kind} />}>
        <Chart height={230} data={[{
          type: 'bar', x: r.recent_observed.map((x: any) => x.date), y: r.recent_observed.map((x: any) => x.rainfall_mm),
          marker: { color: '#257de0' }, name: 'Daily rainfall', hovertemplate: '%{y:.1f} mm<extra></extra>',
        }]} layout={{ showlegend: false, hovermode: 'closest', yaxis: { title: { text: 'mm/day' } } }} />
        <p className="small" style={{ marginTop: 6 }}>
          Past 7 days: <b>{mm(fv.observed_7d_mm)}</b>
          {fv.observed_7d_anomaly_ratio != null && <> ({n1(fv.observed_7d_anomaly_ratio)}× the normal for this time of year)</>}.
          Past 30 days: <b>{mm(fv.observed_30d_mm)}</b>
          {h30?.status === 'ok' && <>, {h30.label} (rank {h30.rank} of {h30.years_compared + 1} years)</>}.
        </p>
      </Card>
      <Card title="Forecast compared with history" subtitle="72-hour rainfall for the same calendar window in each past year (mm)">
        {h?.status === 'ok' ? (
          <>
            <Chart height={230} data={[{
              type: 'bar', x: h.yearly_totals.map((y: any) => String(y.year)), y: h.yearly_totals.map((y: any) => y.total_mm),
              marker: { color: '#9dc8f7' }, name: 'Past years (observed)', hovertemplate: '%{x}: %{y:.0f} mm<extra></extra>',
            }]} layout={{
              showlegend: false, hovermode: 'closest', yaxis: { title: { text: 'mm in 72 h' } },
              shapes: [{ type: 'line', xref: 'paper', x0: 0, x1: 1, y0: h.current_mm, y1: h.current_mm, line: { color: '#f47230', width: 2, dash: 'dash' } }],
              annotations: [{ xref: 'paper', x: 1, y: h.current_mm, text: `Forecast ${n0(h.current_mm)} mm`, showarrow: false, xanchor: 'right', yanchor: 'bottom', font: { size: 11, color: '#15212b' } }],
            }} />
            <p className="small" style={{ marginTop: 6 }}>
              The forecast of <b>{mm(h.current_mm)}</b> is <b>{h.label}</b>: {n1(h.ratio_to_mean)}× the {h.years_compared}-year mean
              of {mm(h.mean_mm)}; higher than {h.percentile}% of past years.
            </p>
          </>
        ) : <p className="muted">Not enough history for a comparison.</p>}
      </Card>
    </div>
  )
}

function Outcome({ a }: { a: any }) {
  const o = a.outcome
  return (
    <Card title="What happened afterwards" subtitle="Retrospective check of this assessment (FR-041)">
      <div className="row wrap" style={{ gap: 24 }}>
        <div><div className="subtle">Forecast 72 h</div><b>{mm(a.feature_values.forecast_72h_mm)}</b></div>
        <div><div className="subtle">Observed 72 h</div><b>{mm(o.observed_window?.total_mm)}</b> <KindTag kind={o.observed_window?.data_kind} /></div>
        <div><div className="subtle">Impact reports in window</div><b>{o.impacts_reported.length}</b></div>
      </div>
      {o.impacts_reported.length > 0 && (
        <table className="tbl" style={{ marginTop: 10 }}>
          <thead><tr><th>Date</th><th>Type</th><th>Severity</th><th>Description</th><th>Status</th></tr></thead>
          <tbody>
            {o.impacts_reported.map((i: any) => (
              <tr key={i.report_id}><td>{d(i.date)}</td><td>{i.impact_category.replace('_', ' ')}</td><td>{i.severity}</td>
                <td>{i.description}</td><td><span className={`badge ${i.verification_status === 'simulated' ? 'sim' : 'info'}`}>{i.verification_status}</span></td></tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}

function AreaHistory({ areaId, currentId }: { areaId: number; currentId: number }) {
  const q = useQuery({ queryKey: ['area-history', areaId], queryFn: () => api(`/assessments/area/${areaId}/history`, { params: { days: 75 } }) })
  if (!q.data || q.data.assessments.length < 2) return null
  const xs = q.data.assessments
  const impactDates = new Set(q.data.impacts.map((i: any) => i.date))
  return (
    <Card title="Assessment history for this sector" subtitle="Estimated likelihood by issue date (backtest and operational runs); impact reports marked below">
      <div className="grid g2">
        <Chart height={220} data={[
          {
            type: 'scatter', mode: 'lines+markers', x: xs.map((x: any) => x.issue_date), y: xs.map((x: any) => x.risk_score),
            line: { color: '#15212b', width: 2 }, name: 'Likelihood',
            marker: { size: 8, color: xs.map((x: any) => x.assessment_id === currentId ? '#15212b' : (RISK_COLOR[x.risk_category] ?? '#999')), line: { color: '#fff', width: 2 } },
            customdata: xs.map((x: any) => x.risk_category), hovertemplate: '%{y:.0%} · %{customdata}<extra></extra>',
          },
        ]} layout={{ showlegend: false, yaxis: { tickformat: '.0%', title: { text: 'likelihood' } } }} />
        <Chart height={220} data={[
          {
            type: 'bar', x: q.data.observed.map((o: any) => o.date), y: q.data.observed.map((o: any) => o.rainfall_mm),
            marker: { color: q.data.observed.map((o: any) => impactDates.has(o.date) ? '#dc3c3d' : '#257de0') }, name: 'Daily rainfall',
            hovertemplate: '%{y:.1f} mm<extra></extra>',
          },
        ]} layout={{ showlegend: false, hovermode: 'closest', yaxis: { title: { text: 'mm/day' } } }} />
      </div>
      <p className="subtle">Right: observed daily rainfall; red bars are days with a reported impact ({q.data.impacts.length} in this period).</p>
    </Card>
  )
}

function TechnicalDetails({ a }: { a: any }) {
  const [open, setOpen] = useState(false)
  return (
    <Card title="Technical details" actions={<button className="btn sm" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'}</button>}>
      <dl className="kv">
        <dt>Model</dt><dd>{a.model_version}</dd>
        <dt>Assessment ID</dt><dd>{a.assessment_id} (run {a.run.run_id})</dd>
        <dt>Sector code</dt><dd>{a.area.code}</dd>
      </dl>
      {open && (
        <table className="tbl" style={{ marginTop: 10 }}>
          <thead><tr><th>Input</th><th className="r">Value</th></tr></thead>
          <tbody>
            {Object.entries(a.feature_values).map(([k, v]) => (
              <tr key={k}><td><code>{k}</code></td><td className="r num">{v == null ? 'missing' : n1(v as number)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}
