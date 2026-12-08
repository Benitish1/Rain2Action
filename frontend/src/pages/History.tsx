import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { RISK_RANK, d, n0, prob, windowLabel } from '../lib/format'
import { Alert, Card, ErrorBox, KindTag, Loading, RiskBadge, Stat } from '../components/ui'
import { Legend, RiskMap } from '../components/RiskMap'
import { Chart } from '../components/Chart'

function impactSummary(impacts: any[]): string {
  const counts = new Map<string, number>()
  for (const i of impacts) counts.set(i.category.replace('_', ' '), (counts.get(i.category.replace('_', ' ')) ?? 0) + 1)
  return [...counts].map(([k, n]) => (n > 1 ? `${n}× ${k}` : k)).join(', ')
}

export default function History() {
  const nav = useNavigate()
  const ver = useQuery({ queryKey: ['verification'], queryFn: () => api('/history/verification', { params: { days: 90 } }) })
  const [date, setDate] = useState<string>('')
  const chosen = date || ver.data?.days?.slice(-1)[0]?.issue_date
  const cmp = useQuery({ queryKey: ['compare', chosen], queryFn: () => api('/history/compare', { params: { issue_date: chosen } }), enabled: !!chosen })
  const [onlyImpacts, setOnlyImpacts] = useState(false)

  const rows = useMemo(() => {
    const r = (cmp.data?.areas ?? []).filter((x: any) => !onlyImpacts || x.impacts.length || RISK_RANK[x.risk_category] >= 2)
    return r.sort((a: any, b: any) => b.impacts.length - a.impacts.length || RISK_RANK[b.risk_category] - RISK_RANK[a.risk_category])
  }, [cmp.data, onlyImpacts])

  const days = ver.data?.days ?? []
  const t = ver.data?.totals
  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Historical validation</h1>
          <p>Past assessments compared with the rainfall and impacts recorded afterwards (FR-036, FR-041).</p>
        </div>
      </div>
      <Alert level="info" title="How to read this page">
        A <b>hit</b> is a sector assessed High or Very High where an impact was later reported in the 72-hour window. A <b>false alarm</b>{' '}
        is an elevated sector with no reported impact, and a <b>miss</b> is an impact in a sector assessed Low. In demo mode the impact records are simulated.
      </Alert>

      {ver.isLoading ? <Loading /> : ver.error ? <ErrorBox error={ver.error} /> : t && (
        <>
          <div className="grid g4">
            <Stat label="Sector windows with impacts" value={t.sectors_with_impacts} foot={`${days.length} assessment days`} />
            <Stat label="Detected at Moderate or above" value={t.sectors_with_impacts ? `${Math.round((100 * t.detected_moderate_plus) / t.sectors_with_impacts)}%` : '–'} foot={`${t.detected_moderate_plus} of ${t.sectors_with_impacts}`} />
            <Stat label="Detected at High or above" value={t.sectors_with_impacts ? `${Math.round((100 * t.detected_high_plus) / t.sectors_with_impacts)}%` : '–'} foot={`${t.detected_high_plus} of ${t.sectors_with_impacts}`} />
            <Stat label="High+ without a reported impact" value={t.high_false_alarms} foot="false alarms (or unreported events)" />
          </div>
          <Card title="Daily verification" subtitle="Sector windows with a reported impact, split by what was assessed beforehand">
            <Chart height={240} data={[
              { type: 'bar', name: 'Assessed High or Very High (hit)', x: days.map((x: any) => x.issue_date), y: days.map((x: any) => x.high_hits), marker: { color: '#dc3c3d' } },
              { type: 'bar', name: 'Assessed Moderate', x: days.map((x: any) => x.issue_date), y: days.map((x: any) => x.moderate_hits - x.high_hits), marker: { color: '#fbb315' } },
              { type: 'bar', name: 'Assessed Low (miss)', x: days.map((x: any) => x.issue_date), y: days.map((x: any) => x.missed), marker: { color: '#257de0' } },
              { type: 'bar', name: 'Not assessed (no data)', x: days.map((x: any) => x.issue_date), y: days.map((x: any) => x.insufficient_with_impacts), marker: { color: '#8d97a1' } },
            ]} layout={{ barmode: 'stack', yaxis: { title: { text: 'sectors with impacts' } }, legend: { orientation: 'h', y: 1.18 } }} />
            <p className="subtle">Click a date below to inspect it. Issue dates on the x-axis; impacts fall in the following 72 hours.</p>
          </Card>
        </>
      )}

      <div className="card" style={{ padding: 12 }}>
        <div className="row wrap" style={{ gap: 10 }}>
          <label className="field">Issue date
            <select className="input" value={chosen ?? ''} onChange={(e) => setDate(e.target.value)}>
              {days.slice().reverse().map((x: any) => (
                <option key={x.issue_date} value={x.issue_date}>{d(x.issue_date)}: {x.sectors_with_impacts} sector(s) with impacts</option>
              ))}
            </select>
          </label>
          <label className="row small" style={{ marginTop: 18 }}>
            <input type="checkbox" checked={onlyImpacts} onChange={(e) => setOnlyImpacts(e.target.checked)} /> Only elevated sectors or sectors with impacts
          </label>
          {cmp.data && <span className="row" style={{ marginTop: 18, gap: 6 }}><span className="badge">{cmp.data.run.mode}</span><span className="badge">Window {windowLabel(cmp.data.run.valid_from, cmp.data.run.valid_to)}</span><KindTag kind={cmp.data.run.data_kind} /></span>}
        </div>
      </div>

      {cmp.data && (
        <div className="map-layout">
          <div className="map-wrap">
            <RiskMap level="sector" rows={cmp.data.areas} onSelect={(r) => nav(`/assessments/${r.assessment_id}`)} />
            <Legend counts={cmp.data.run.category_counts} extra={<div className="subtle" style={{ marginTop: 4 }}>Hover a sector for observed rainfall and impacts</div>} />
          </div>
          <div className="side-panel">
            <Card title="Verification for this date">
              <table className="tbl">
                <thead><tr><th></th><th className="r">Hits</th><th className="r">False alarms</th><th className="r">Misses</th></tr></thead>
                <tbody>
                  {Object.entries(cmp.data.verification).map(([k, v]: any) => (
                    <tr key={k}><td>{k}</td><td className="r">{v.hits}</td><td className="r">{v.false_alarms}</td><td className="r">{v.misses}</td></tr>
                  ))}
                </tbody>
              </table>
            </Card>
            <Card title="Sectors" bodyClass="">
              <div className="scroll" style={{ maxHeight: 420 }}>
                <table className="tbl">
                  <thead><tr><th>Sector</th><th>Assessed</th><th className="r" title="72 h forecast / rainfall observed in the window (mm)">Rain (mm)</th><th>Impacts</th></tr></thead>
                  <tbody>
                    {rows.slice(0, 200).map((r: any) => (
                      <tr key={r.area_id} className="click" onClick={() => nav(`/assessments/${r.assessment_id}`)}>
                        <td><b>{r.area_name}</b><div className="subtle">{r.district}</div></td>
                        <td><RiskBadge category={r.risk_category} pill={false} /><div className="subtle">{prob(r.risk_score)}</div></td>
                        <td className="r num small nowrap"><span className="subtle">fcst</span> {n0(r.forecast_72h_mm)}<br /><span className="subtle">obs</span> {n0(r.observed_72h_mm)}</td>
                        <td>{r.impacts.length ? <span className="badge err" style={{ whiteSpace: "normal" }}>{impactSummary(r.impacts)}</span> : <span className="subtle">none</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          </div>
        </div>
      )}
    </>
  )
}
