import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import { Alert } from '../components/ui'

const DEMO_ACCOUNTS = [
  ['admin@rain2action.demo', 'System Administrator'],
  ['meteorologist@rain2action.demo', 'Meteorologist'],
  ['officer@rain2action.demo', 'Disaster Management Officer'],
  ['rubavu@rain2action.demo', 'District Authority (Rubavu)'],
  ['analyst@rain2action.demo', 'Researcher / Analyst'],
  ['viewer@rain2action.demo', 'General Viewer'],
]
const DEMO_PASSWORD = 'Rain2Action!demo'

export default function Login() {
  const { login } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const health = useQuery({ queryKey: ['health'], queryFn: () => api('/health') })

  const submit = async (e?: FormEvent, creds?: [string, string]) => {
    e?.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await login(creds?.[0] ?? email, creds?.[1] ?? password)
    } catch (err) {
      setError((err instanceof Error && err.message) || 'Sign-in failed. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-page">
      <div className="login-hero">
        <div className="row">
          <img src="/favicon.svg" width={36} height={36} alt="" />
          <b style={{ fontSize: 18, color: '#fff' }}>Rain2Action AI</b>
        </div>
        <div>
          <h1>From rainfall forecasts to local preparedness decisions.</h1>
          <p className="principle">
            Don’t only communicate what the weather may be. Help people understand what it could mean for their location
            and what they can do to prepare.
          </p>
        </div>
        <p style={{ fontSize: 12, color: '#9fc3cf', maxWidth: 520 }}>
          Weather intelligence and climate-impact decision support for Rwanda. Prototype for research and demonstration.
          It does not replace Meteo Rwanda forecasts and does not issue official warnings.
        </p>
      </div>
      <div className="login-form">
        <form className="login-card" onSubmit={submit}>
          <div>
            <h1>Sign in</h1>
            <p className="muted" style={{ marginTop: 4 }}>Authorised users only.</p>
          </div>
          {error && <Alert level="error">{error}</Alert>}
          <label className="field">
            Email
            <input className="input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </label>
          <label className="field">
            Password
            <input className="input" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          <button className="btn primary" disabled={busy} style={{ justifyContent: 'center', padding: '10px 12px' }}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
          {health.data?.public_reporting && <Link className="btn" to="/report" style={{ justifyContent: 'center' }}>Report rain damage (no account needed)</Link>}
          {health.data?.demo_mode && (
            <div className="card" style={{ padding: 12 }}>
              <div className="row between">
                <b style={{ fontSize: 13 }}>Demo accounts</b>
                <span className="badge sim">Demo only</span>
              </div>
              <p className="subtle" style={{ margin: '4px 0 8px' }}>
                Each role sees different pages and actions. Password for all: <code>{DEMO_PASSWORD}</code>
              </p>
              <div className="col demo-accounts" style={{ gap: 4 }}>
                {DEMO_ACCOUNTS.map(([e, label]) => (
                  <button key={e} type="button" className="btn sm" disabled={busy} onClick={() => submit(undefined, [e, DEMO_PASSWORD])}>
                    <span style={{ flex: 1 }}>{label}</span>
                    <span className="subtle">{e.split('@')[0]}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </form>
      </div>
    </div>
  )
}
