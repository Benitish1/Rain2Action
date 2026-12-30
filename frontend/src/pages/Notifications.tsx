import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { dt } from '../lib/format'
import { DeliveryLog, NotificationChannels } from '../components/NotificationChannels'
import { Alert, Card, ErrorBox, Loading } from '../components/ui'

export default function Notifications() {
  const [tab, setTab] = useState<'inbox' | 'channels' | 'log'>('inbox')
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['notifications'], queryFn: () => api('/notifications') })
  const m = useMutation({
    mutationFn: ({ id, status }: { id: number; status: string }) => api(`/notifications/${id}`, { method: 'PATCH', body: { status } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Notifications</h1>
          <p>Internal alerts when new high-priority assessments are issued (FR-037 to FR-039). They are not public warnings.</p>
        </div>
      </div>
      <Alert level="info">External public warnings are distributed only through approved institutional procedures.</Alert>
      <div className="tabs" role="tablist">
        {([['inbox', 'Inbox'], ['channels', 'Email and SMS'], ['log', 'Delivery log']] as const).map(([k, v]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{v}</button>
        ))}
      </div>
      {tab === 'channels' ? <NotificationChannels /> : tab === 'log' ? <DeliveryLog /> : q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (
        <Card title="Your notifications" subtitle={Object.entries(q.data.counts).map(([k, v]) => `${v} ${k}`).join(' · ') || 'none'}>
          {q.data.items.length === 0 ? <div className="empty">No notifications for your role.</div> : q.data.items.map((n: any) => (
            <div key={n.notification_id} style={{ padding: '12px 0', borderBottom: '1px solid var(--line)' }}>
              <div className="row wrap" style={{ gap: 6 }}>
                <span className={`badge ${n.priority === 'urgent' ? 'err' : 'warn'}`}>{n.priority}</span>
                <span className={`badge ${n.status === 'pending' ? 'warn' : n.status === 'reviewed' ? 'info' : 'ok'}`}>{n.status}</span>
                <b>{n.title}</b>
                <span className="subtle" style={{ marginLeft: 'auto' }}>{dt(n.created_at)}</span>
              </div>
              <p className="small" style={{ marginTop: 6 }}>{n.message}</p>
              <div className="row" style={{ marginTop: 8, gap: 6 }}>
                {n.assessment_id && <Link className="btn sm" to={`/assessments/${n.assessment_id}`}>Review the information</Link>}
                <Link className="btn sm" to="/map">Open map</Link>
                {n.status !== 'reviewed' && <button className="btn sm" onClick={() => m.mutate({ id: n.notification_id, status: 'reviewed' })}>Mark reviewed</button>}
                {n.status !== 'resolved' && <button className="btn sm success" onClick={() => m.mutate({ id: n.notification_id, status: 'resolved' })}>Resolve</button>}
                {n.status !== 'pending' && <button className="btn sm ghost" onClick={() => m.mutate({ id: n.notification_id, status: 'pending' })}>Reopen</button>}
              </div>
            </div>
          ))}
        </Card>
      )}
    </>
  )
}
