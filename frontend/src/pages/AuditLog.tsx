import { Fragment, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { downloadCsv } from '../lib/csv'
import { dt } from '../lib/format'
import { Card, ErrorBox, Icon, Loading } from '../components/ui'

type Log = { log_id: number; user: string | null; action: string; entity: string | null; entity_id: string | number | null; details: unknown; created_at: string }

const LIMITS = [100, 250, 500, 1000]

export default function AuditLog() {
  const [limit, setLimit] = useState(250)
  const [q, setQ] = useState('')
  const [action, setAction] = useState('')
  const [who, setWho] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const logs = useQuery<Log[]>({ queryKey: ['audit', limit], queryFn: () => api('/audit-logs', { params: { limit } }) })

  const all = logs.data ?? []
  const actions = useMemo(() => [...new Set(all.map((l) => l.action))].sort(), [all])
  const users = useMemo(() => [...new Set(all.map((l) => l.user ?? 'System'))].sort(), [all])
  const rows = useMemo(() => {
    const term = q.trim().toLowerCase()
    return all.filter((l) =>
      (!action || l.action === action) &&
      (!who || (l.user ?? 'System') === who) &&
      (!term || [l.action, l.user, l.entity, l.entity_id, l.details ? JSON.stringify(l.details) : '']
        .some((v) => v != null && String(v).toLowerCase().includes(term))),
    )
  }, [all, q, action, who])
  const filtered = !!(q || action || who)

  const exportCsv = () =>
    downloadCsv(
      `rain2action-audit-log-${new Date().toISOString().slice(0, 10)}.csv`,
      [
        { key: 'created_at', label: 'When (UTC)' },
        { key: 'user', label: 'User' },
        { key: 'action', label: 'Action' },
        { key: 'entity', label: 'Entity' },
        { key: 'entity_id', label: 'Entity ID' },
        { key: 'details', label: 'Details' },
      ],
      rows.map((l) => ({ ...l, user: l.user ?? 'System', details: l.details ? JSON.stringify(l.details) : '' })),
      'Rain2Action AI audit log export',
    )

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Audit log</h1>
          <p>Who did what, and when: sign-ins, account changes, assessments, reviews and data uploads (NFR-012). Entries cannot be edited.</p>
        </div>
        <button className="btn" disabled={!rows.length} onClick={exportCsv} title="Download the entries shown as CSV">
          <Icon name="download" size={16} /> Export CSV
        </button>
      </div>

      <div className="row wrap" style={{ gap: 8 }}>
        <input className="input" type="search" placeholder="Search action, user, entity or details…" value={q}
          onChange={(e) => setQ(e.target.value)} aria-label="Search the audit log" style={{ minWidth: 280, flex: 1 }} />
        <select className="input" value={action} onChange={(e) => setAction(e.target.value)} aria-label="Action">
          <option value="">All actions</option>
          {actions.map((a) => <option key={a} value={a}>{a}</option>)}
        </select>
        <select className="input" value={who} onChange={(e) => setWho(e.target.value)} aria-label="User">
          <option value="">All users</option>
          {users.map((u) => <option key={u} value={u}>{u}</option>)}
        </select>
        <select className="input" value={limit} onChange={(e) => setLimit(Number(e.target.value))} aria-label="Entries to load">
          {LIMITS.map((n) => <option key={n} value={n}>Last {n}</option>)}
        </select>
        {filtered && <button className="btn ghost" onClick={() => { setQ(''); setAction(''); setWho('') }}>Clear filters</button>}
      </div>

      {logs.error && <ErrorBox error={logs.error} />}
      <Card
        title="Entries"
        subtitle={logs.isLoading ? undefined : filtered ? `${rows.length} of ${all.length} loaded entries match` : `Most recent ${all.length} entries`}
        bodyClass="card-body scroll"
      >
        {logs.isLoading ? <Loading /> : !rows.length ? (
          <div className="empty">{filtered ? 'No entries match these filters.' : 'No activity has been recorded yet.'}</div>
        ) : (
          <table className="tbl">
            <thead><tr><th>When</th><th>User</th><th>Action</th><th>Entity</th><th>Details</th></tr></thead>
            <tbody>
              {rows.map((l) => {
                const hasDetails = l.details != null && JSON.stringify(l.details) !== '{}'
                const isOpen = open === l.log_id
                return (
                  <Fragment key={l.log_id}>
                    <tr className={hasDetails ? 'click' : undefined} onClick={() => hasDetails && setOpen(isOpen ? null : l.log_id)}
                      aria-expanded={hasDetails ? isOpen : undefined}>
                      <td className="nowrap small">{dt(l.created_at)}</td>
                      <td className="small">{l.user ?? <span className="subtle">System</span>}</td>
                      <td><code>{l.action}</code></td>
                      <td className="small">{l.entity ?? '–'}{l.entity_id != null ? ` #${l.entity_id}` : ''}</td>
                      <td className="small" style={{ maxWidth: 420, wordBreak: 'break-word' }}>
                        {hasDetails ? (isOpen ? 'Hide' : `${JSON.stringify(l.details).slice(0, 120)}${JSON.stringify(l.details).length > 120 ? '…' : ''}`) : ''}
                      </td>
                    </tr>
                    {isOpen && (
                      <tr>
                        <td colSpan={5}>
                          <pre className="small" style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{JSON.stringify(l.details, null, 2)}</pre>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        )}
      </Card>
    </>
  )
}
