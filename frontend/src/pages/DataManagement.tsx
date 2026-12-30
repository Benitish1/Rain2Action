import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, tokenStore } from '../lib/api'
import { useAuth } from '../lib/auth'
import { d, dt, n0, pct } from '../lib/format'
import { ClimateSources } from '../components/ClimateSources'
import { Alert, Bar, Card, ErrorBox, Icon, KindTag, Loading } from '../components/ui'

const TYPE_LABEL: Record<string, string> = {
  station_observations: 'Station observations',
  area_rainfall: 'Sector daily rainfall',
  forecasts: 'Sector forecasts',
  impact_reports: 'Impact reports',
  rainfall_grid: 'Gridded rainfall (e.g. CHIRPS)',
}

export default function DataManagement() {
  const { can } = useAuth()
  const [tab, setTab] = useState<'sources' | 'import' | 'datasets' | 'quality'>('sources')
  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Data management</h1>
          <p>Register datasets with their source and licence, import files, and review data quality (FR-005 to FR-009, SRS 5.4).</p>
        </div>
      </div>
      <div className="tabs" role="tablist">
        {(['sources', 'import', 'datasets', 'quality'] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? 'on' : ''} onClick={() => setTab(t)}>
            {t === 'sources' ? 'Live sources' : t === 'import' ? 'Imports' : t === 'datasets' ? 'Dataset registry' : 'Data quality'}
          </button>
        ))}
      </div>
      {tab === 'sources' && <ClimateSources />}
      {tab === 'import' && (can('import_data') ? <ImportTab /> : <><Alert level="info">Your role can view imports but not upload data.</Alert><ImportHistory /></>)}
      {tab === 'datasets' && <Datasets />}
      {tab === 'quality' && <Quality />}
    </>
  )
}

function ImportTab() {
  const qc = useQueryClient()
  const types = useQuery({ queryKey: ['import-types'], queryFn: () => api('/data/import-types') })
  const datasets = useQuery({ queryKey: ['datasets'], queryFn: () => api('/data/datasets') })
  const samples = useQuery({ queryKey: ['samples'], queryFn: () => api('/data/samples') })
  const [type, setType] = useState('station_observations')
  const [dsId, setDsId] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [gridDate, setGridDate] = useState('')
  const up = useMutation({
    mutationFn: () => {
      const f = new FormData()
      f.append('file', file!)
      f.append('import_type', type)
      f.append('dataset_id', dsId)
      if (gridDate) f.append('grid_date', gridDate)
      return api('/data/import', { form: f })
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['imports'] }); qc.invalidateQueries({ queryKey: ['dashboard'] }) },
  })
  const spec = (types.data ?? []).find((t: any) => t.import_type === type)

  const download = async (name: string) => {
    const res = await fetch(`/api/data/samples/${name}`, { headers: { Authorization: `Bearer ${tokenStore.get()}` } })
    const url = URL.createObjectURL(await res.blob())
    Object.assign(document.createElement('a'), { href: url, download: name }).click()
    URL.revokeObjectURL(url)
  }

  return (
    <>
      <div className="grid g-main">
        <Card title="Import a file" subtitle="Every import is validated; rejected rows are reported, never silently dropped">
          <div className="col" style={{ gap: 12 }}>
            <div className="row wrap" style={{ gap: 10 }}>
              <label className="field">Type
                <select className="input" value={type} onChange={(e) => setType(e.target.value)}>
                  {(types.data ?? []).map((t: any) => <option key={t.import_type} value={t.import_type}>{TYPE_LABEL[t.import_type] ?? t.import_type}</option>)}
                </select>
              </label>
              <label className="field" style={{ flex: 1, minWidth: 220 }}>Dataset (provenance)
                <select className="input" value={dsId} onChange={(e) => setDsId(e.target.value)}>
                  <option value="">Choose a registered dataset…</option>
                  {(datasets.data ?? []).map((x: any) => <option key={x.dataset_id} value={x.dataset_id}>{x.name} ({x.data_kind})</option>)}
                </select>
              </label>
              {type === 'rainfall_grid' && (
                <label className="field">Date (GeoTIFF without a date in its name)
                  <input className="input" type="date" value={gridDate} onChange={(e) => setGridDate(e.target.value)} />
                </label>
              )}
            </div>
            {spec && (
              <p className="small muted">
                Formats: <b>{spec.formats.join(', ')}</b>
                {spec.required_columns.length > 0 && <> · Required columns: <code>{spec.required_columns.join(', ')}</code></>}
                {spec.optional_columns.length > 0 && <> · Optional: <code>{spec.optional_columns.join(', ')}</code></>}
              </p>
            )}
            <input className="input" type="file" accept=".csv,.json,.geojson,.nc,.nc4,.tif,.tiff" onChange={(e) => setFile(e.target.files?.[0] ?? null)} aria-label="File" />
            <div className="row">
              <button className="btn primary" disabled={!file || !dsId || up.isPending} onClick={() => up.mutate()}>
                <Icon name="upload" size={16} /> {up.isPending ? 'Validating and importing…' : 'Validate & import'}
              </button>
              {!dsId && <span className="subtle">Register the dataset first in the Dataset registry tab if it is not listed.</span>}
            </div>
            {up.error && <ErrorBox error={up.error} />}
          </div>
        </Card>
        <Card title="Sample files" subtitle="For trying the import and validation workflow">
          <div className="col">
            {(samples.data ?? []).map((s: any) => (
              <div key={s.name} className="row between">
                <div><code>{s.name}</code><div className="subtle">{s.description}</div></div>
                <button className="btn sm" onClick={() => download(s.name)}>Download</button>
              </div>
            ))}
            <p className="subtle">Register sample data as <b>simulated</b> so it is never mistaken for observations.</p>
          </div>
        </Card>
      </div>
      {up.data && <ImportResult r={up.data} />}
      <ImportHistory />
    </>
  )
}

function ImportResult({ r }: { r: any }) {
  const { _summary, ...counts } = r.issue_counts ?? {}
  const level = r.status === 'success' ? 'ok' : r.status === 'partial' ? 'warning' : 'error'
  return (
    <Card title={`Validation report: ${r.filename}`} actions={<span className={`badge ${level === 'ok' ? 'ok' : level === 'warning' ? 'warn' : 'err'}`}>{r.status}</span>}>
      {r.error_message && <Alert level="error" title="Import failed">{r.error_message}</Alert>}
      <div className="row wrap" style={{ gap: 20, margin: '6px 0 10px' }}>
        <div><div className="subtle">Rows</div><b>{n0(r.rows_total)}</b></div>
        <div><div className="subtle">Accepted</div><b style={{ color: 'var(--ok-ink)' }}>{n0(r.rows_accepted)}</b></div>
        <div><div className="subtle">Rejected</div><b style={{ color: r.rows_rejected ? 'var(--err-ink)' : undefined }}>{n0(r.rows_rejected)}</b></div>
        {Object.entries(counts).map(([k, v]) => <div key={k}><div className="subtle">{k.replace(/_/g, ' ')}</div><b>{String(v)}</b></div>)}
      </div>
      {_summary && <p className="small muted">Stored: {Object.entries(_summary).map(([k, v]) => `${k.replace(/_/g, ' ')} ${Array.isArray(v) ? v.join('/') : v}`).join(' · ')}</p>}
      {r.issues?.length > 0 && (
        <div className="scroll" style={{ maxHeight: 320, marginTop: 8 }}>
          <table className="tbl">
            <thead><tr><th>Row</th><th>Field</th><th>Issue</th><th>Message</th><th>Severity</th></tr></thead>
            <tbody>
              {r.issues.map((i: any, k: number) => (
                <tr key={k}><td className="num">{i.row ?? '–'}</td><td><code>{i.column}</code></td><td>{i.issue.replace(/_/g, ' ')}</td><td>{i.message}</td>
                  <td><span className={`badge ${i.severity === 'error' ? 'err' : 'warn'}`}>{i.severity === 'error' ? 'rejected' : 'flagged'}</span></td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

function ImportHistory() {
  const q = useQuery({ queryKey: ['imports'], queryFn: () => api('/data/imports') })
  return (
    <Card title="Import history" subtitle="Failed imports stay on record (NFR-004, NFR-005)" bodyClass="card-body scroll">
      {q.isLoading ? <Loading /> : (q.data ?? []).length === 0 ? <div className="subtle">No file imports yet. The demo database was loaded by the seed script.</div> : (
        <table className="tbl">
          <thead><tr><th>When</th><th>File</th><th>Type</th><th>Dataset</th><th className="r">Accepted</th><th className="r">Rejected</th><th>Status</th></tr></thead>
          <tbody>
            {q.data.map((i: any) => (
              <tr key={i.import_id}>
                <td className="nowrap">{dt(i.finished_at)}</td><td>{i.filename}{i.error_message && <div className="subtle" style={{ color: 'var(--err-ink)' }}>{i.error_message}</div>}</td>
                <td>{TYPE_LABEL[i.import_type] ?? i.import_type}</td><td>{i.dataset} <KindTag kind={i.data_kind} /></td>
                <td className="r num">{n0(i.rows_accepted)}</td><td className="r num">{n0(i.rows_rejected)}</td>
                <td><span className={`badge ${i.status === 'success' ? 'ok' : i.status === 'partial' ? 'warn' : 'err'}`}>{i.status}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}

function Datasets() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['datasets'], queryFn: () => api('/data/datasets') })
  const empty = { name: '', category: 'rainfall', data_kind: 'observed', source: '', license: '', spatial_coverage: 'Rwanda', spatial_resolution: '', temporal_resolution: 'Daily', description: '', suitable_for_training: false }
  const [f, setF] = useState<any>(empty)
  const m = useMutation({
    mutationFn: () => api('/data/datasets', { body: f }),
    onSuccess: () => { setF(empty); qc.invalidateQueries({ queryKey: ['datasets'] }) },
  })
  return (
    <>
      <Card title="Registered datasets" subtitle="Source, licence, coverage and resolution are recorded for every dataset" bodyClass="card-body scroll">
        {q.isLoading ? <Loading /> : (
          <table className="tbl">
            <thead><tr><th>Dataset</th><th>Kind</th><th>Source & licence</th><th>Coverage</th><th>Resolution</th><th className="r">Records</th><th>Training use</th></tr></thead>
            <tbody>
              {q.data.map((x: any) => (
                <tr key={x.dataset_id}>
                  <td><b>{x.name}</b><div className="subtle">{x.description}</div></td>
                  <td><KindTag kind={x.data_kind} /><div className="subtle">{x.category}</div></td>
                  <td className="small">{x.source_url ? <a href={x.source_url} target="_blank" rel="noreferrer">{x.source}</a> : x.source}<div className="subtle">{x.license}</div></td>
                  <td className="small">{x.spatial_coverage}<div className="subtle">{x.temporal_coverage_start ? `${d(x.temporal_coverage_start)} – ${d(x.temporal_coverage_end)}` : ''}</div></td>
                  <td className="small">{x.spatial_resolution}<div className="subtle">{x.temporal_resolution}</div></td>
                  <td className="r num" title={x.records_approximate ? "Approximate (database statistics)" : undefined}>{x.records_approximate ? "≈ " : ""}{n0(x.records)}</td>
                  <td className="small">{x.suitable_for_training ? <span className="badge ok">suitable</span> : <span className="badge warn">not suitable</span>}<div className="subtle">{x.training_notes}</div></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {can('import_data') && (
        <Card title="Register a dataset" subtitle="Required before importing (SRS 5.4). Respect licensing and request permission for restricted data.">
          <form className="grid g3" style={{ gap: 10 }} onSubmit={(e) => { e.preventDefault(); m.mutate() }}>
            <label className="field">Name<input className="input" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
            <label className="field">Category
              <select className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
                {['rainfall', 'forecast', 'impacts', 'terrain', 'population', 'infrastructure', 'boundaries'].map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            <label className="field">Data kind
              <select className="input" value={f.data_kind} onChange={(e) => setF({ ...f, data_kind: e.target.value })}>
                {['observed', 'forecast', 'reported', 'simulated', 'derived', 'reference'].map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            <label className="field">Source<input className="input" required value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })} /></label>
            <label className="field">Licence / access terms<input className="input" value={f.license} onChange={(e) => setF({ ...f, license: e.target.value })} /></label>
            <label className="field">Spatial resolution<input className="input" value={f.spatial_resolution} onChange={(e) => setF({ ...f, spatial_resolution: e.target.value })} /></label>
            <label className="field" style={{ gridColumn: 'span 2' }}>Description<input className="input" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
            <label className="row small" style={{ marginTop: 18 }}><input type="checkbox" checked={f.suitable_for_training} onChange={(e) => setF({ ...f, suitable_for_training: e.target.checked })} /> Suitable for model training</label>
            <div><button className="btn primary" disabled={m.isPending}>Register dataset</button></div>
          </form>
          {m.error && <ErrorBox error={m.error} />}
        </Card>
      )}
    </>
  )
}

function Quality() {
  const q = useQuery({ queryKey: ['quality'], queryFn: () => api('/data/quality') })
  return (
    <Card title="Rainfall data completeness by district" subtitle="Share of sector-days with a value. Districts with gaps first." bodyClass="card-body scroll">
      {q.isLoading ? <Loading /> : (
        <table className="tbl">
          <thead><tr><th>District</th><th>Province</th><th style={{ width: '22%' }}>Last 7 days</th><th style={{ width: '22%' }}>Last 30 days</th><th className="r">Suspect values</th><th>Latest value</th></tr></thead>
          <tbody>
            {q.data.map((r: any) => (
              <tr key={r.area_id}>
                <td><b>{r.district}</b></td><td className="small">{r.province}</td>
                <td><div className="row"><div style={{ flex: 1 }}><Bar value={r.completeness_7d ?? 0} color={r.completeness_7d < 0.85 ? '#dc3c3d' : '#0aac23'} /></div><span className="num small">{pct(r.completeness_7d)}</span></div></td>
                <td><div className="row"><div style={{ flex: 1 }}><Bar value={r.completeness_30d ?? 0} color={r.completeness_30d < 0.8 ? '#dc3c3d' : '#0aac23'} /></div><span className="num small">{pct(r.completeness_30d)}</span></div></td>
                <td className="r num">{r.suspect_values}</td><td className="small">{d(r.latest)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}
