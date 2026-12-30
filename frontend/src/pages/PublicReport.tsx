import { useState, type FormEvent } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { dt } from '../lib/format'
import { ReportForm } from '../components/ReportForm'
import { Alert, Card, ErrorBox } from '../components/ui'

/** Public page: no account needed. */
export default function PublicReport() {
  const health = useQuery({ queryKey: ['health'], queryFn: () => api('/health'), staleTime: 300_000 })
  const [sent, setSent] = useState<string | null>(null)
  return (
    <div className="public-page">
      <header className="row">
        <img src="/favicon.svg" width={32} height={32} alt="" />
        <b style={{ fontSize: 16, flex: 1 }}>Rain2Action AI</b>
        <Link className="btn sm" to="/">Staff sign-in</Link>
      </header>
      <div>
        <h1>Report rain damage</h1>
        <p className="muted" style={{ marginTop: 4 }}>Tell us about flooding, landslides or other damage caused by rain. Officers check every report.</p>
      </div>
      <Alert level="warning" title="This page does not call for help">If people are in danger, contact the emergency services first.</Alert>
      {health.data?.demo_mode && (
        <Alert level="info" title="Demonstration">Reports sent here are for testing. No institution receives them.</Alert>
      )}
      {health.data && !health.data.public_reporting ? (
        <Alert level="info">Public reporting is switched off at the moment.</Alert>
      ) : sent ? (
        <Card title="Thank you, your report was received">
          <p>Keep this reference to check its progress:</p>
          <p className="reference">{sent}</p>
          <button className="btn" onClick={() => setSent(null)}>Send another report</button>
        </Card>
      ) : (
        <Card><ReportForm onSent={(r) => { setSent(r.reference); window.scrollTo({ top: 0 }) }} /></Card>
      )}
      <StatusCheck />
    </div>
  )
}

function StatusCheck() {
  const [ref, setRef] = useState('')
  const m = useMutation({ mutationFn: () => api(`/public/reports/${encodeURIComponent(ref.trim())}`) })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    m.mutate()
  }
  return (
    <Card title="Check a report">
      <form className="row wrap" onSubmit={submit}>
        <input className="input" aria-label="Report reference" placeholder="R2A-XXXXXXXX" required value={ref} onChange={(e) => setRef(e.target.value)} />
        <button className="btn" disabled={m.isPending}>Check</button>
      </form>
      {m.error && <div style={{ marginTop: 10 }}><ErrorBox error={m.error} /></div>}
      {m.data && <p style={{ marginTop: 10 }}><b>{m.data.status}</b> <span className="subtle">sent {dt(m.data.submitted_at)}</span></p>}
    </Card>
  )
}
