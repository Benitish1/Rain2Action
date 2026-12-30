import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, fetchBlob } from '../lib/api'
import { useAuth } from '../lib/auth'
import { downloadCsv } from '../lib/csv'
import { d, dt, n1 } from '../lib/format'
import { IMPACT_LABEL, ReportForm } from '../components/ReportForm'
import { useConfirm } from '../components/Confirm'
import { Alert, Card, ErrorBox, Icon, Loading } from '../components/ui'

const STATUS: Record<string, { label: string; badge: string }> = {
  submitted: { label: 'New', badge: 'warn' }, under_review: { label: 'Under review', badge: 'info' },
  verified: { label: 'Verified', badge: 'ok' }, rejected: { label: 'Rejected', badge: 'err' }, duplicate: { label: 'Duplicate', badge: '' },
}
const ACTION: Record<string, string> = { under_review: 'Start review', verified: 'Verify', duplicate: 'Mark as duplicate', rejected: 'Reject' }
const PRODUCT: Record<string, string> = { chirps_v3: 'CHIRPS (satellite)', meteo_rwanda: 'Meteo Rwanda stations', imported: 'Imported' }

export default function Reports() {
  const { can } = useAuth()
  const [status, setStatus] = useState('')
  const [sel, setSel] = useState<number | null>(null)
  const [adding, setAdding] = useState(false)
  const qc = useQueryClient()
  const canView = can('view_reports')
  const q = useQuery({ queryKey: ['reports', status], queryFn: () => api('/reports', { params: { status } }), enabled: canView, refetchInterval: 60_000 })
  const total = Object.values((q.data?.counts ?? {}) as Record<string, number>).reduce((a, b) => a + b, 0)
  const items: any[] = q.data?.items ?? []

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Community reports</h1>
          <p>Impacts reported by residents and staff. A report counts as an impact record only after an officer verifies it.</p>
        </div>
        {items.length > 0 && (
          <button className="btn" onClick={() => downloadCsv('community-reports.csv', [
            { key: 'reference', label: 'Reference' }, { key: 'event_time', label: 'Event time' }, { key: 'district', label: 'District' },
            { key: 'area_name', label: 'Sector' }, { key: 'impact_category', label: 'Type' }, { key: 'severity', label: 'Severity' },
            { key: 'status', label: 'Status' }, { key: 'description', label: 'Description' }, { key: 'review_note', label: 'Review note' },
          ], items, 'Community reports. Unverified unless the status is verified.')}><Icon name="download" size={16} /> CSV</button>
        )}
        <button className="btn primary" onClick={() => setAdding(!adding)}>{adding ? 'Close form' : 'New report'}</button>
      </div>
      {adding && (
        <Card title="Report an impact">
          <ReportForm staff onSent={() => { setAdding(false); qc.invalidateQueries({ queryKey: ['reports'] }) }} />
        </Card>
      )}
      {!canView ? <Alert level="info">You can send reports. Reviewing them is available to authorised roles.</Alert> : (
        <>
          <div className="tabs" role="tablist">
            {['', ...Object.keys(STATUS)].map((s) => (
              <button key={s} role="tab" aria-selected={status === s} className={status === s ? 'on' : ''} onClick={() => { setStatus(s); setSel(null) }}>
                {s ? STATUS[s].label : 'All'} ({s ? q.data?.counts?.[s] ?? 0 : total})
              </button>
            ))}
          </div>
          {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (
            <div className={sel ? 'grid g2' : ''}>
              <Card bodyClass="scroll">
                {items.length === 0 ? <div className="empty">No reports here.</div> : (
                  <table className="tbl">
                    <thead><tr><th>Event</th><th>Where</th><th>What</th><th>Severity</th><th>Status</th></tr></thead>
                    <tbody>
                      {items.map((r) => (
                        <tr key={r.report_id} className="click" onClick={() => setSel(r.report_id)} style={r.report_id === sel ? { background: 'var(--accent-soft)' } : undefined}>
                          <td><button className="link" onClick={() => setSel(r.report_id)}>{dt(r.event_time)}</button><div className="subtle">{r.reference}</div></td>
                          <td><b>{r.area_name}</b><div className="subtle">{r.district}</div></td>
                          <td>{IMPACT_LABEL[r.impact_category] ?? r.impact_category}<div className="subtle">{r.source}{r.photos ? ` · ${r.photos} photo${r.photos > 1 ? 's' : ''}` : ''}</div></td>
                          <td>{r.severity}</td>
                          <td><span className={`badge ${STATUS[r.status].badge}`}>{STATUS[r.status].label}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </Card>
              {sel && <Detail key={sel} id={sel} onClose={() => setSel(null)} />}
            </div>
          )}
        </>
      )}
    </>
  )
}

function Detail({ id, onClose }: { id: number; onClose: () => void }) {
  const { can } = useAuth()
  const qc = useQueryClient()
  const confirm = useConfirm()
  const [note, setNote] = useState('')
  const q = useQuery({ queryKey: ['report', id], queryFn: () => api(`/reports/${id}`) })
  const m = useMutation({
    mutationFn: (status: string) => api(`/reports/${id}`, { method: 'PATCH', body: { status, note } }),
    onSuccess: () => {
      setNote('')
      qc.invalidateQueries({ queryKey: ['reports'] })
      qc.invalidateQueries({ queryKey: ['report', id] })
    },
  })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const r = q.data
  const needsNote = (s: string) => s === 'rejected' || s === 'duplicate' || r.status === 'verified'
  const act = async (s: string) => {
    if (s !== 'verified' || await confirm({
      title: 'Verify this report?',
      message: 'It becomes an impact record that is used in history and model evaluation.', confirmLabel: 'Verify',
    })) m.mutate(s)
  }
  const ctx = r.context
  return (
    <Card title={IMPACT_LABEL[r.impact_category] ?? r.impact_category} subtitle={`${r.reference} · ${r.area_name}, ${r.district}`}
      actions={<button className="btn sm ghost" onClick={onClose} aria-label="Close">✕</button>}>
      <div className="col" style={{ gap: 12 }}>
        <div className="row wrap"><span className={`badge ${STATUS[r.status].badge}`}>{STATUS[r.status].label}</span><span className="badge">{r.severity} severity</span></div>
        <p style={{ whiteSpace: 'pre-wrap' }}>{r.description}</p>
        <div className="row wrap">{r.evidence.map((e: any, i: number) => <Photo key={e.evidence_id} report={id} id={e.evidence_id} n={i + 1} />)}</div>
        <dl className="kv">
          <dt>Happened</dt><dd>{dt(r.event_time)}</dd>
          <dt>Sent</dt><dd>{dt(r.created_at)} ({r.source.toLowerCase()})</dd>
          {r.location && <><dt>Position</dt><dd><a href={`https://www.openstreetmap.org/?mlat=${r.location.lat}&mlon=${r.location.lon}#map=16/${r.location.lat}/${r.location.lon}`} target="_blank" rel="noreferrer">{r.location.lat.toFixed(4)}, {r.location.lon.toFixed(4)}</a></dd></>}
          {(r.reporter_name || r.reporter_contact) && <><dt>Reporter</dt><dd>{[r.reporter_name, r.reporter_contact].filter(Boolean).join(' · ')}</dd></>}
          {r.reviewed_by && <><dt>Last review</dt><dd>{r.reviewed_by}, {dt(r.reviewed_at)}</dd></>}
          {r.review_note && <><dt>Note</dt><dd>{r.review_note}</dd></>}
        </dl>
        <div>
          <h3>Supporting information</h3>
          {ctx.same_photo_in.length > 0 && <Alert level="warning">The same photo was sent with {ctx.same_photo_in.join(', ')}.</Alert>}
          {ctx.real_rainfall.length ? (
            <ul className="small" style={{ paddingLeft: 18, margin: '4px 0' }}>
              {ctx.real_rainfall.map((x: any) => <li key={x.product + x.date}>{d(x.date)}: {n1(x.rainfall_mm)} mm, {PRODUCT[x.product] ?? x.product}{x.stage === 'preliminary' && ' (preliminary)'}</li>)}
            </ul>
          ) : <p className="small muted">No real rainfall data yet for these days. Satellite rainfall arrives about 5 days later.</p>}
          {ctx.nearby_reports.length > 0 ? (
            <p className="small">Other reports in the district within 48 hours: {ctx.nearby_reports.map((x: any) => `${x.reference} (${x.area_name}, ${STATUS[x.status].label.toLowerCase()})`).join('; ')}</p>
          ) : <p className="small muted">No other reports in this district within 48 hours.</p>}
        </div>
        {can('review_reports') && (
          <>
            <label className="field">Review note {r.next_statuses.some(needsNote) && <span className="subtle">(needed to {r.status === 'verified' ? 'withdraw the verification' : 'reject or mark as duplicate'})</span>}
              <textarea className="input" rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
            {m.error && <ErrorBox error={m.error} />}
            <div className="row wrap">
              {['verified', 'under_review', 'duplicate', 'rejected'].filter((s) => r.next_statuses.includes(s)).map((s) => (
                <button key={s} className={`btn ${s === 'verified' ? 'success' : s === 'rejected' ? 'danger' : ''}`}
                  disabled={m.isPending || (needsNote(s) && !note.trim())} onClick={() => act(s)}>
                  {r.status !== 'submitted' && s === 'under_review' ? 'Reopen' : ACTION[s]}
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </Card>
  )
}

function Photo({ report, id, n }: { report: number; id: number; n: number }) {
  const [url, setUrl] = useState<string>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let made: string | undefined
    let gone = false
    fetchBlob(`/reports/${report}/evidence/${id}`).then((b) => {
      if (gone) return
      made = URL.createObjectURL(b)
      setUrl(made)
    }).catch(() => setFailed(true))
    return () => {
      gone = true
      if (made) URL.revokeObjectURL(made)
    }
  }, [report, id])
  if (failed) return <span className="badge err">Photo {n} could not be loaded</span>
  return url ? <a href={url} target="_blank" rel="noreferrer"><img className="evidence" src={url} alt={`Evidence ${n}`} /></a> : <div className="spinner" />
}
