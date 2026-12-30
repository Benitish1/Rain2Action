import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { dt } from '../lib/format'
import { Alert, Card, ErrorBox, Loading } from './ui'

const STATUS: Record<string, [string, string]> = {
  queued: ['Waiting', 'info'], sending: ['Sending', 'info'], sent: ['Sent', 'info'], delivered: ['Delivered', 'ok'], failed: ['Failed', 'err'], dry_run: ['Test mode, not sent', 'warn'],
}

export function NotificationChannels() {
  const q = useQuery({ queryKey: ['channel-prefs'], queryFn: () => api('/notifications/preferences') })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  return (
    <>
      {Object.values(q.data.providers).includes('dry_run') && (
        <Alert level="info" title="Test mode">Messages through {Object.entries(q.data.providers).filter(([, v]) => v === 'dry_run').map(([k]) => (k === 'sms' ? 'SMS' : 'email')).join(' and ')} are recorded but not sent, because no provider is set up on this server.</Alert>
      )}
      <div className="grid g2">
        {['email', 'sms'].map((c) => <Channel key={c} channel={c} pref={q.data.items.find((i: any) => i.channel === c)} />)}
      </div>
    </>
  )
}

function Channel({ channel, pref }: { channel: string; pref?: any }) {
  const { user } = useAuth()
  const qc = useQueryClient()
  const [dest, setDest] = useState(pref?.destination ?? (channel === 'email' ? user?.email ?? '' : ''))
  const [on, setOn] = useState<boolean>(pref?.enabled ?? false)
  const [min, setMin] = useState(pref?.min_priority ?? 'high')
  const done = () => { qc.invalidateQueries({ queryKey: ['channel-prefs'] }); setTimeout(() => qc.invalidateQueries({ queryKey: ['deliveries'] }), 1500) }
  const save = useMutation({ mutationFn: () => api(`/notifications/preferences/${channel}`, { method: 'PUT', body: { destination: dest, enabled: on, min_priority: min } }), onSuccess: (r) => { setDest(r.destination); done() } })
  const test = useMutation({ mutationFn: () => api(`/notifications/preferences/${channel}/test`, { method: 'POST' }), onSuccess: done })
  return (
    <Card title={channel === 'sms' ? 'SMS' : 'Email'} subtitle="Sent in addition to the notifications in this platform">
      <form className="col" style={{ gap: 12 }} onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
        <label className="row"><input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} /> Send me {channel === 'sms' ? 'SMS messages' : 'emails'}</label>
        <label className="field">{channel === 'sms' ? 'Mobile number' : 'Email address'}
          <input className="input" type={channel === 'sms' ? 'tel' : 'email'} required placeholder={channel === 'sms' ? '+250 78x xxx xxx' : undefined} value={dest} onChange={(e) => setDest(e.target.value)} />
        </label>
        <label className="field">Send for
          <select className="input" value={min} onChange={(e) => setMin(e.target.value)}>
            <option value="urgent">Urgent notifications only</option><option value="high">High priority and urgent</option><option value="normal">All notifications</option>
          </select>
        </label>
        {(save.error || test.error) && <ErrorBox error={save.error ?? test.error} />}
        <div className="row wrap">
          <button className="btn primary" disabled={save.isPending}>Save</button>
          <button type="button" className="btn" disabled={!pref?.enabled || test.isPending} onClick={() => test.mutate()}>Send a test</button>
          {save.isSuccess && !save.isPending && <span className="badge ok">Saved</span>}
          {test.isSuccess && !test.isPending && <span className="subtle">Test queued. See Delivery log.</span>}
        </div>
      </form>
    </Card>
  )
}

export function DeliveryLog() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const [all, setAll] = useState(false)
  const q = useQuery({ queryKey: ['deliveries', all], queryFn: () => api('/notifications/deliveries', { params: { all_users: all } }), refetchInterval: 15_000 })
  const retry = useMutation({ mutationFn: (id: number) => api(`/notifications/deliveries/${id}/retry`, { method: 'POST' }), onSuccess: () => qc.invalidateQueries({ queryKey: ['deliveries'] }) })
  return (
    <Card title="Delivery log" subtitle="“Sent” means the provider accepted the message. “Delivered” needs a delivery report, which only SMS providers send." bodyClass="card-body scroll"
      actions={can('view_deliveries') && <label className="row small"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> All users</label>}>
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : q.data.items.length === 0 ? <div className="empty">No email or SMS messages yet.</div> : (
        <table className="tbl">
          <thead><tr><th>Created</th><th>Message</th><th>Channel</th><th>To</th><th>Status</th><th className="r">Attempts</th><th></th></tr></thead>
          <tbody>{q.data.items.map((x: any) => (
            <tr key={x.delivery_id}><td className="nowrap">{dt(x.created_at)}</td><td>{x.title}</td><td>{x.channel === 'sms' ? 'SMS' : 'Email'}</td><td className="nowrap">{x.destination}</td>
              <td><span className={`badge ${STATUS[x.status]?.[1] ?? ''}`}>{STATUS[x.status]?.[0] ?? x.status}</span>{x.error && <div className="subtle">{x.error}</div>}{x.next_attempt_at && x.attempts > 0 && <div className="subtle">next try {dt(x.next_attempt_at)}</div>}</td>
              <td className="r num">{x.attempts}</td><td>{can('view_deliveries') && x.status === 'failed' && <button className="btn sm" disabled={retry.isPending} onClick={() => retry.mutate(x.delivery_id)}>Try again</button>}</td></tr>
          ))}</tbody>
        </table>
      )}
      {retry.error && <ErrorBox error={retry.error} />}
    </Card>
  )
}
