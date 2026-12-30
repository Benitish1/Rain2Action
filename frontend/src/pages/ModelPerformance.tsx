import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { d, dt, n0, pct } from '../lib/format'
import { Alert, Card, ErrorBox, Loading, Stat } from '../components/ui'
import { useConfirm } from '../components/Confirm'
import { ModelMonitoring } from '../components/ModelMonitoring'
import { Chart } from '../components/Chart'

const f3 = (v: number | null | undefined) => (v == null ? '–' : v.toFixed(3))
const ALG: Record<string, string> = {
  logistic_regression: 'Logistic regression (baseline)', logistic_regression_extended: 'Logistic regression (more inputs)',
  xgboost: 'XGBoost (monotone-constrained)' }
const FEAT: Record<string, string> = {
  forecast_72h_mm: 'Forecast 72 h rainfall', forecast_72h_percentile: 'Forecast vs climatology', observed_7d_mm: 'Rain past 7 days',
  observed_30d_mm: 'Rain past 30 days', elevation_m: 'Elevation', slope_deg: 'Mean slope', steep_area_fraction: 'Steep terrain share',
  log_population_density: 'Population density', observed_3d_mm: 'Rain past 3 days', antecedent_index_mm: 'Ground wetness index',
  rain_on_steep_mm: 'Forecast rain on steep land', drainage_density: 'River and stream density', built_up_fraction: 'Built-up share',
}

const bandStart = (label: string) => (label.startsWith('<') ? -1 : label.startsWith('>') ? 1e9 : parseFloat(label))

export default function ModelPerformance() {
  const { can } = useAuth()
  const confirm = useConfirm()
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['models'], queryFn: () => api('/models'), refetchInterval: (q) => (q.state.data?.training?.running ? 5000 : false) })
  const [sel, setSel] = useState<number | null>(null)
  const active = list.data?.items?.find((m: any) => m.deployment_status === 'active') ?? list.data?.items?.[0]
  const id = sel ?? active?.model_id
  const m = useQuery({ queryKey: ['model', id], queryFn: () => api(`/models/${id}`), enabled: !!id })
  const train = useMutation({ mutationFn: () => api('/models/train', { body: {} }), onSuccess: () => qc.invalidateQueries({ queryKey: ['models'] }) })
  const activate = useMutation({ mutationFn: (mid: number) => api(`/models/${mid}/activate`, { body: {} }), onSuccess: () => qc.invalidateQueries() })

  if (list.isLoading) return <Loading />
  if (list.error) return <ErrorBox error={list.error} />

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Model performance</h1>
          <p>Evaluation on held-out data, by version (FR-040 to FR-043). Training and testing are separated in time.</p>
        </div>
        {can('train_models') && (
          <button className="btn" disabled={list.data.training.running || train.isPending} onClick={async () => {
            if (await confirm({
              title: 'Retrain the model?',
              message: 'A new candidate version is trained on the full history. It is not used for assessments until you activate it. Training takes a few minutes.',
              confirmLabel: 'Start training',
            })) train.mutate()
          }}>
            {list.data.training.running ? 'Training…' : 'Retrain as candidate'}
          </button>
        )}
      </div>
      {list.data.training.error && <Alert level="error" title="Last training job failed">{list.data.training.error}</Alert>}

      <Card title="Versions" bodyClass="card-body scroll">
        <table className="tbl">
          <thead><tr><th>Version</th><th>Algorithm</th><th>Status</th><th>Trained</th><th className="r">ROC-AUC</th><th className="r">PR-AUC</th><th className="r">Recall (High+)</th><th></th></tr></thead>
          <tbody>
            {list.data.items.map((x: any) => (
              <tr key={x.model_id} className="click" onClick={() => setSel(x.model_id)} style={x.model_id === id ? { background: 'var(--accent-soft)' } : undefined}>
                <td><b>{x.version}</b>{x.trained_on_simulated_data && <span className="badge sim" style={{ marginLeft: 6 }}>simulated data</span>}</td>
                <td>{ALG[x.algorithm] ?? x.algorithm}</td>
                <td><span className={`badge ${x.deployment_status === 'active' ? 'ok' : ''}`}>{x.deployment_status}</span></td>
                <td>{dt(x.created_at)}</td>
                <td className="r num">{f3(x.headline.roc_auc)}</td><td className="r num">{f3(x.headline.pr_auc)}</td><td className="r num">{pct(x.recall_high)}</td>
                <td className="r">{can('train_models') && x.deployment_status !== 'active' && (
                  <button className="btn sm" onClick={async (e) => {
                    e.stopPropagation()
                    if (await confirm({
                      title: `Activate model ${x.version}?`,
                      message: 'All new assessments will use this version. The current active model is kept and can be reactivated later.',
                      confirmLabel: 'Activate',
                    })) activate.mutate(x.model_id)
                  }}>Activate</button>
                )}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {m.isLoading ? <Loading /> : m.data && <ModelDetail m={m.data} />}
    </>
  )
}

function ModelDetail({ m }: { m: any }) {
  const ev = m.evaluation_metrics
  const t = ev.test[m.algorithm]
  const td = m.training_dataset
  const thresholdRows = Object.entries(t.at_threshold) as [string, any][]
  const perm = ev.permutation_importance as Record<string, number> | undefined
  const imp = Object.entries((perm ?? ev.feature_importance) as Record<string, number>).sort((a, b) => a[1] - b[1])
  return (
    <>
      {m.trained_on_simulated_data && (
        <Alert level="warning" title="Trained and evaluated on simulated data">
          These figures show that the pipeline (features, training, time-based evaluation, calibration checks) works end to end. They say
          nothing about skill on real events. Replace the simulated rainfall and impact records with Meteo Rwanda and MINEMA data and retrain.
        </Alert>
      )}
      <div className="grid g4">
        <Stat label="ROC-AUC (test)" value={f3(t.roc_auc)} foot="ranking quality; 0.5 = random" />
        <Stat label="PR-AUC (test)" value={f3(t.pr_auc)} foot={`vs base rate ${pct(t.base_rate, 2)}: more informative for rare events`} />
        <Stat label="Recall at High+" value={pct(t.at_threshold['High+']?.recall)} foot="share of impact windows flagged High or Very High" />
        <Stat label="Brier score" value={t.brier.toFixed(4)} foot="probability accuracy; lower is better" />
      </div>

      <ModelMonitoring id={m.model_id} feat={FEAT} />

      <div className="grid g2">
        <Card title="What the model predicts">
          <p>{m.target_definition}</p>
          <dl className="kv" style={{ marginTop: 10 }}>
            <dt>Selected algorithm</dt><dd>{ALG[m.algorithm] ?? m.algorithm}</dd>
            <dt>Selection rule</dt><dd>{ev.selected_by}</dd>
            <dt>Inputs</dt><dd>{m.features.map((f: string) => FEAT[f] ?? f).join(', ')}</dd>
            <dt>Not yet available</dt><dd>{Object.keys(td.unavailable_inputs ?? {}).join(', ').replace(/_/g, ' ')}</dd>
            {ev.uncertainty && <><dt>Uncertainty range</dt><dd>{ev.uncertainty.method} {ev.uncertainty.members} refits.</dd></>}
            <dt>Artifact</dt><dd><code>{m.artifact}</code></dd>
          </dl>
        </Card>
        <Card title="Training data" subtitle={td.split}>
          <table className="tbl">
            <thead><tr><th>Split</th><th>Period</th><th className="r">Rows</th><th className="r">Positives</th></tr></thead>
            <tbody>
              <tr><td>Train</td><td>{d(td.train_period[0])} – {d(td.train_period[1])}</td><td className="r num">{n0(td.train_rows)}</td><td className="r num">{n0(td.train_positives)}</td></tr>
              <tr><td>Validation</td><td>{d(td.validation_period[0])} – {d(td.validation_period[1])}</td><td className="r num">{n0(td.validation_rows)}</td><td className="r num">{n0(td.validation_positives)}</td></tr>
              <tr><td>Test</td><td>{d(td.test_period[0])} – {d(td.test_period[1])}</td><td className="r num">{n0(td.test_rows)}</td><td className="r num">{n0(td.test_positives)}</td></tr>
            </tbody>
          </table>
          <p className="subtle" style={{ marginTop: 8 }}>Rainfall: {td.observed_rainfall_kind}; forecasts: {td.forecast_kind}; labels: {td.impact_labels}. Unit: {td.unit}.</p>
        </Card>
      </div>

      <Card title="Performance at each risk threshold (test period)" subtitle={`Thresholds are ${ev.thresholds_status}: ${Object.entries(ev.thresholds).filter(([, v]: any) => v > 0).sort((a: any, b: any) => a[1] - b[1]).map(([k, v]: any) => `${k} ≥ ${pct(v)}`).join(', ')}`} bodyClass="card-body scroll">
        <table className="tbl">
          <thead><tr><th>Flag when assessed</th><th className="r">Recall</th><th className="r">Precision</th><th className="r">F1</th><th className="r">False-alarm ratio</th><th className="r">Hits</th><th className="r">Misses</th><th className="r">False alarms</th></tr></thead>
          <tbody>
            {thresholdRows.map(([k, v]) => (
              <tr key={k}><td><b>{k.replace('+', ' or above')}</b></td><td className="r num">{pct(v.recall)}</td><td className="r num">{pct(v.precision)}</td>
                <td className="r num">{f3(v.f1)}</td><td className="r num">{pct(v.false_alarm_ratio)}</td>
                <td className="r num">{n0(v.confusion_matrix.tp)}</td><td className="r num">{n0(v.confusion_matrix.fn)}</td><td className="r num">{n0(v.confusion_matrix.fp)}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="subtle" style={{ marginTop: 8 }}>The platform prioritises not missing significant impacts, so lower thresholds trade more false alarms for higher recall.</p>
      </Card>

      <div className="grid g2">
        <Card title="Calibration" subtitle="Predicted likelihood vs observed frequency, by likelihood bin (test period)">
          <Chart height={260} data={[
            { type: 'scatter', mode: 'lines', x: [0, 0.6], y: [0, 0.6], line: { color: '#cfd6dd', dash: 'dot', width: 1.5 }, name: 'Perfect calibration', hoverinfo: 'skip' },
            {
              type: 'scatter', mode: 'lines+markers', x: t.reliability.map((r: any) => r.mean_predicted), y: t.reliability.map((r: any) => r.observed_rate),
              marker: { size: 8, color: '#257de0', line: { color: '#fff', width: 2 } }, line: { color: '#257de0', width: 2 }, name: 'Model',
              customdata: t.reliability.map((r: any) => r.n), hovertemplate: 'predicted %{x:.1%} · observed %{y:.1%} · n=%{customdata:,}<extra></extra>',
            },
          ]} layout={{ hovermode: 'closest', xaxis: { title: { text: 'mean predicted likelihood' }, tickformat: '.0%' }, yaxis: { title: { text: 'observed frequency' }, tickformat: '.0%' } }} />
        </Card>
        <Card title="Average influence of each input" subtitle={perm ? 'Loss of PR-AUC when the input is shuffled' : m.algorithm === 'xgboost' ? 'Mean absolute contribution (log-odds), test period' : 'Absolute standardised coefficient'}>
          <Chart height={260} data={[{
            type: 'bar', orientation: 'h', x: imp.map((x) => x[1]), y: imp.map((x) => FEAT[x[0]] ?? x[0]), marker: { color: '#257de0' },
            hovertemplate: '%{x:.3f}<extra></extra>',
          }]} layout={{ showlegend: false, hovermode: 'closest', margin: { l: 150, r: 12, t: 8, b: 36 }, yaxis: { automargin: true } }} />
        </Card>
      </div>

      <div className="grid g2">
        <Card title="By province (test period)" subtitle="Performance can differ between regions" bodyClass="card-body scroll">
          <table className="tbl">
            <thead><tr><th>Province</th><th className="r">Positives</th><th className="r">ROC-AUC</th><th className="r">PR-AUC</th><th className="r">Recall High+</th></tr></thead>
            <tbody>
              {Object.entries(ev.by_province_test).map(([k, v]: any) => (
                <tr key={k}><td>{k}</td><td className="r num">{v?.positives ?? 0}</td><td className="r num">{f3(v?.roc_auc)}</td><td className="r num">{f3(v?.pr_auc)}</td><td className="r num">{pct(v?.recall_high)}</td></tr>
              ))}
            </tbody>
          </table>
          {ev.spatial_holdout && (
            <p className="small" style={{ marginTop: 8 }}>
              <b>Spatial hold-out:</b> trained without {ev.spatial_holdout.held_out_region}, then tested there: ROC-AUC {f3(ev.spatial_holdout.roc_auc)},
              PR-AUC {f3(ev.spatial_holdout.pr_auc)}, recall at High+ {pct(ev.spatial_holdout.recall_high)}.
            </p>
          )}
        </Card>
        <Card title="By forecast rainfall (test period)" bodyClass="card-body scroll">
          <table className="tbl">
            <thead><tr><th>Forecast 72 h</th><th className="r">Cases</th><th className="r">Impact rate</th><th className="r">Mean predicted</th><th className="r">Recall High+</th></tr></thead>
            <tbody>
              {Object.entries(ev.by_forecast_rainfall_test).sort(([a], [b]) => bandStart(a) - bandStart(b)).map(([k, v]: any) => (
                <tr key={k}><td>{k}</td><td className="r num">{n0(v.n)}</td><td className="r num">{pct(v.observed_rate, 2)}</td><td className="r num">{pct(v.mean_predicted, 2)}</td><td className="r num">{pct(v.recall_high)}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      <Card title="Candidate comparison" subtitle="Validation decides the selection; the test period is reported for every candidate" bodyClass="card-body scroll">
        <table className="tbl">
          <thead><tr><th>Candidate</th><th className="r">Val. PR-AUC</th><th className="r">Val. ROC-AUC</th><th className="r">Test PR-AUC</th><th className="r">Test ROC-AUC</th><th className="r">Test Brier</th><th>Physically consistent</th></tr></thead>
          <tbody>
            {Object.keys(ev.validation).map((k) => (
              <tr key={k}>
                <td><b>{ALG[k] ?? k}</b>{k === ev.selected && <span className="badge ok" style={{ marginLeft: 6 }}>selected</span>}</td>
                <td className="r num">{f3(ev.validation[k].pr_auc)}</td><td className="r num">{f3(ev.validation[k].roc_auc)}</td>
                <td className="r num">{f3(ev.test[k].pr_auc)}</td><td className="r num">{f3(ev.test[k].roc_auc)}</td><td className="r num">{ev.test[k].brier.toFixed(4)}</td>
                <td>{ev.validation[k].eligible === false ? <span className="badge err">No: {ev.validation[k].violates_expected_direction.join(', ')}</span> : <span className="badge ok">Yes</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title="Known limitations">
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {m.known_limitations.map((l: string) => <li key={l} style={{ marginBottom: 4 }}>{l}</li>)}
        </ul>
      </Card>
    </>
  )
}
