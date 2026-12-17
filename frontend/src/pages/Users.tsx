import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { dt } from '../lib/format'
import { Link } from 'react-router-dom'
import { useConfirm } from '../components/Confirm'
import { Card, ErrorBox, Loading } from '../components/ui'

export default function Users() {
  const { user: me, can } = useAuth()
  const confirm = useConfirm()
  const qc = useQueryClient()
  const users = useQuery({ queryKey: ['users'], queryFn: () => api('/users') })
  const roles = useQuery({ queryKey: ['roles'], queryFn: () => api('/users/roles') })
  const districts = useQuery({ queryKey: ['areas', 'district'], queryFn: () => api('/areas', { params: { level: 'district' } }), staleTime: Infinity })
  const empty = { full_name: '', email: '', password: '', role: 'viewer', area_id: '' as string | number, organization: '' }
  const [f, setF] = useState(empty)
  const [password2, setPassword2] = useState('')
  const [formError, setFormError] = useState('')
  const create = useMutation({
    mutationFn: () => api('/users', { body: { ...f, full_name: f.full_name.trim(), email: f.email.trim(), area_id: f.area_id ? Number(f.area_id) : null } }),
    onSuccess: () => { setF(empty); setPassword2(''); qc.invalidateQueries({ queryKey: ['users'] }); qc.invalidateQueries({ queryKey: ['audit'] }) },
  })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: any }) => api(`/users/${id}`, { method: 'PATCH', body }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['users'] }); qc.invalidateQueries({ queryKey: ['audit'] }) },
  })

  const roleLabel = (r: string) => roles.data?.find((x: any) => x.role === r)?.label ?? r

  const changeRole = async (u: any, role: string) => {
    const ok = await confirm({
      title: `Change ${u.full_name}'s role?`,
      message: <>From <b>{roleLabel(u.role)}</b> to <b>{roleLabel(role)}</b>. This changes which pages and actions they can use from their next request.</>,
      confirmLabel: 'Change role',
    })
    if (ok) update.mutate({ id: u.user_id, body: { role } })
  }

  const toggleStatus = async (u: any) => {
    const deactivate = u.account_status === 'active'
    const ok = await confirm({
      title: deactivate ? `Deactivate ${u.full_name}?` : `Reactivate ${u.full_name}?`,
      message: deactivate
        ? 'They will be signed out and will not be able to sign in until the account is reactivated. Their past actions stay in the audit log.'
        : 'They will be able to sign in again with their existing password.',
      confirmLabel: deactivate ? 'Deactivate' : 'Reactivate',
      danger: deactivate,
    })
    if (ok) update.mutate({ id: u.user_id, body: { account_status: deactivate ? 'inactive' : 'active' } })
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setFormError('')
    const email = f.email.trim().toLowerCase()
    if (f.full_name.trim().length < 2) return setFormError('Enter the person’s full name.')
    if ((users.data ?? []).some((u: any) => u.email.toLowerCase() === email)) return setFormError(`An account for ${email} already exists.`)
    if (f.password.length < 10) return setFormError('The initial password must be at least 10 characters.')
    if (f.password !== password2) return setFormError('The two passwords do not match.')
    if (f.role === 'district_authority' && !f.area_id) return setFormError('Choose a district for a district authority account.')
    const ok = await confirm({
      title: 'Create this account?',
      message: <><b>{f.full_name.trim()}</b> ({email}) as <b>{roleLabel(f.role)}</b>. Share the initial password with them securely.</>,
      confirmLabel: 'Create account',
    })
    if (ok) create.mutate()
  }

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <h1>Users</h1>
          <p>
            Accounts are created by administrators (FR-001, FR-004). Every change here is recorded
            {can('view_audit') ? <> in the <Link to="/audit">audit log</Link></> : ' in the audit log'} (NFR-012).
          </p>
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
                      onChange={(e) => changeRole(u, e.target.value)} aria-label={`Role for ${u.full_name}`}>
                      {(roles.data ?? []).map((r: any) => <option key={r.role} value={r.role}>{r.label}</option>)}
                    </select>
                  </td>
                  <td>{u.area_name ?? '–'}</td>
                  <td className="small">{dt(u.last_login_at)}</td>
                  <td>
                    <button className={`btn sm ${u.account_status === 'active' ? '' : 'danger'}`} disabled={u.user_id === me?.user_id}
                      onClick={() => toggleStatus(u)}>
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
        <form className="grid g3" style={{ gap: 10 }} onSubmit={submit}>
          <label className="field">Full name<input className="input" required value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></label>
          <label className="field">Email<input className="input" type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          <label className="field">Initial password (min. 10 characters)<input className="input" type="password" minLength={10} required value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
          <label className="field">Confirm password<input className="input" type="password" minLength={10} required value={password2}
            onChange={(e) => setPassword2(e.target.value)} aria-invalid={!!password2 && password2 !== f.password} /></label>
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
          <div className="col" style={{ gap: 6, gridColumn: '1 / -1' }}>
            {formError && <div className="small" role="alert" style={{ color: 'var(--err-ink)' }}>{formError}</div>}
            <div><button className="btn primary" disabled={create.isPending}>{create.isPending ? 'Creating…' : 'Create account'}</button></div>
          </div>
        </form>
      </Card>
    </>
  )
}
