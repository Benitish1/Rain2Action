import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { d, n0, n1, pct } from '../lib/format'
import { Card, ErrorBox, Icon, Loading } from './ui'

/** Checks on a model in use: inputs, results so far, and the evidence from real events. */
export function ModelMonitoring({ id, feat }: { id: number; feat: Record<string, string> }) {
  const q = useQuery({ queryKey: ['monitoring', id], queryFn: () => api(`/models/${id}/monitoring`), staleTime: 300_000 })
  if (q.isLoading) return <Loading label="Checking the model…" />
  if (q.error) return <ErrorBox error={q.error} />
  const { drift, performance: p, real_world: r } = q.data
  return (
    <div className="grid g3">
      <Card title="Results since use" actions={<State s={p.status} />}>
        {p.events != null && p.assessments ? (
          <dl className="kv">
            <dt>Period</dt><dd>{d(p.period[0])} – {d(p.period[1])}</dd>
            <dt>Impact windows</dt><dd>{n0(p.events)} seen, {n0(p.expected_events)} expected</dd>
            <dt>Caught at High or above</dt><dd>{pct(p.recall_high)}{p.test_recall_high != null && ` (testing: ${pct(p.test_recall_high)})`}</dd>
            <dt>High alerts that were right</dt><dd>{pct(p.precision_high)}</dd>
          </dl>
        ) : null}
        {p.problems?.map((x: string) => <p key={x} className="small" style={{ color: 'var(--err-ink)', marginTop: 6 }}>{x}</p>)}
        {p.note && <p className="subtle" style={{ marginTop: 6 }}>{p.note}</p>}
      </Card>
      <Card title="Inputs compared with training" actions={<State s={drift.status} />}>
        {drift.features?.length > 0 && (
          <table className="tbl">
            <thead><tr><th>Input</th><th className="r">Shift</th><th className="r">Usual limit</th></tr></thead>
            <tbody>{drift.features.map((f: any) => <tr key={f.feature}><td>{feat[f.feature] ?? f.feature} {f.status === 'unusual' && <span className="badge warn">unusual</span>}</td><td className="r num">{n1(f.psi)}</td><td className="r num">{n1(f.usual_max_psi)}</td></tr>)}</tbody>
          </table>
        )}
        <p className="subtle" style={{ marginTop: 6 }}>{drift.note}</p>
      </Card>
      <Card title="Evidence from real events" actions={<State s={r.status} />}>
        <ul className="checks">
          {r.checks.map((c: any) => <li key={c.label}><Icon name={c.ok ? 'ok' : 'warning'} size={16} color={c.ok ? 'var(--ok-ink)' : 'var(--warn-ink)'} /><span><b>{c.label}</b><span className="subtle" style={{ display: 'block' }}>{c.detail}</span></span></li>)}
        </ul>
        {r.metrics ? <p className="small">On real events: caught {pct(r.metrics.recall_high)}, right {pct(r.metrics.precision_high)}.</p> : <p className="subtle" style={{ marginTop: 6 }}>{r.note}</p>}
      </Card>
    </div>
  )
}

const LABEL: Record<string, [string, string]> = {
  ok: ['Normal', 'ok'], normal: ['Normal', 'ok'], ready: ['Ready', 'ok'], review: ['Needs review', 'err'], unusual: ['Unusual', 'warn'],
  not_available: ['Not available', ''], not_enough_data: ['Not enough data', ''], insufficient_evidence: ['Not enough evidence', 'warn'],
}
const State = ({ s }: { s: string }) => <span className={`badge ${LABEL[s]?.[1] ?? ''}`}>{LABEL[s]?.[0] ?? s}</span>
