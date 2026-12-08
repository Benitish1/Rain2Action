import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { dt } from '../lib/format'
import { Card, ErrorBox, Loading } from '../components/ui'

export default function Users() {
  const { user: me } = useAuth()
  const qc = useQueryClient()
  const users = useQuery({ queryKey: ['users'], queryFn: () => api('/users') })
  const roles = useQuery({ queryKey: ['roles'], queryFn: () => api('/users/roles') })
  const districts = useQuery({ queryKey: ['areas', 'district'], queryFn: () => api('/areas', { params: { level: 'district' } }), staleTime: Infinity })
  const logs = useQuery({ queryKey: ['audit'], queryFn: () => api('/audit-logs', { params: { limit: 100 } }) })
  const empty = { full_name: '', email: '', password: '', role: 'viewer', area_id: '' as string | number, organization: '' }
  const [f, setF] = useState(empty)
  const create = useMutation({
    mutationFn: () => api('/users', { body: { ...f, area_id: f.area_id ? Number(f.area_id) : null } }),
    onSuccess: () => { setF(empty); qc.invalidateQueries({ queryKey: ['users'] }); qc.invalidateQueries({ queryKey: ['audit'] }) },
  })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: any }) => api(`/users/${id}`, { method: 'PATCH', body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['users'] }); qc.invalidateQueries({ queryKey: ['audit'] }) },
  })

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Users & audit</h1>
          <p>Accounts are created by administrators (FR-001, FR-004). Administrative activity is logged (NFR-012).</p>
        </div>
      </div>
      {(create.error || update.error) && <ErrorBox error={create.error ?? update.error} />}
      <Card title="Accounts" bodyClass="card-body scroll">
        {users.isLoading ? <Loading /> : (
          <table className="tbl">
            <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>District</th><th>Last sign-in</th><th>Status</th></tr></thead>
            <tbody>
              {users.data.map((u: any) => (
                <tr key={u.user_id}>
                  <td><b>{u.full_name}</b><div className="subtle">{u.organization}</div></td>
                  <td>{u.email}</td>
                  <td>
                    <select className="input" value={u.role} disabled={u.user_id === me?.user_id}
                      onChange={(e) => update.mutate({ id: u.user_id, body: { role: e.target.value } })} aria-label={`Role for ${u.full_name}`}>
                      {(roles.data ?? []).map((r: any) => <option key={r.role} value={r.role}>{r.label}</option>)}
                    </select>
                  </td>
                  <td>{u.area_name ?? '–'}</td>
                  <td className="small">{dt(u.last_login_at)}</td>
                  <td>
                    <button className={`btn sm ${u.account_status === 'active' ? '' : 'danger'}`} disabled={u.user_id === me?.user_id}
                      onClick={() => update.mutate({ id: u.user_id, body: { account_status: u.account_status === 'active' ? 'inactive' : 'active' } })}>
                      {u.account_status === 'active' ? 'Active · deactivate' : 'Inactive · activate'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="Create account">
        <form className="grid g3" style={{ gap: 10 }} onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
          <label className="field">Full name<input className="input" required value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></label>
          <label className="field">Email<input className="input" type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          <label className="field">Initial password (min. 10 characters)<input className="input" type="password" minLength={10} required value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
          <label className="field">Role
            <select className="input" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>
              {(roles.data ?? []).map((r: any) => <option key={r.role} value={r.role}>{r.label}</option>)}
            </select>
          </label>
          <label className="field">District {f.role === 'district_authority' ? '(required)' : '(optional)'}
            <select className="input" value={f.area_id} required={f.role === 'district_authority'} onChange={(e) => setF({ ...f, area_id: e.target.value })}>
              <option value="">–</option>
              {(districts.data ?? []).map((x: any) => <option key={x.area_id} value={x.area_id}>{x.area_name}</option>)}
            </select>
          </label>
          <label className="field">Organisation<input className="input" value={f.organization} onChange={(e) => setF({ ...f, organization: e.target.value })} /></label>
          <div><button className="btn primary" disabled={create.isPending}>Create account</button></div>
        </form>
      </Card>
      <Card title="Audit log" subtitle="Most recent 100 entries" bodyClass="card-body scroll">
        <div style={{ maxHeight: 420, overflow: 'auto' }}>
          <table className="tbl">
            <thead><tr><th>When</th><th>User</th><th>Action</th><th>Entity</th><th>Details</th></tr></thead>
            <tbody>
              {(logs.data ?? []).map((l: any) => (
                <tr key={l.log_id}>
                  <td className="nowrap small">{dt(l.created_at)}</td><td className="small">{l.user ?? '–'}</td><td><code>{l.action}</code></td>
                  <td className="small">{l.entity} {l.entity_id}</td>
                  <td className="small" style={{ maxWidth: 420, wordBreak: 'break-word' }}>{l.details ? JSON.stringify(l.details).slice(0, 220) : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  )
}
