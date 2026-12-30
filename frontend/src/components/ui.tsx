import type { ReactNode } from 'react'
import { DESCRIPTIONS, KIND_LABEL, RISK_COLOR } from '../lib/format'

const PATHS: Record<string, string> = {
  dashboard: 'M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z',
  map: 'M15 5.1 9 3 3 5v16l6-2.1 6 2.1 6-2V3l-6 2.1zM15 19l-6-2.1V5l6 2.1V19z',
  rain: 'M12 2.7C8.5 7.3 6 10.6 6 13.6a6 6 0 0 0 12 0c0-3-2.5-6.3-6-10.9z',
  history: 'M13 3a9 9 0 0 0-9 9H1l4 4 4-4H6a7 7 0 1 1 2.1 5l-1.4 1.4A9 9 0 1 0 13 3zm-1 5v5l4.3 2.5.7-1.2-3.5-2.1V8H12z',
  check: 'M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2z',
  bell: 'M12 22a2 2 0 0 0 2-2h-4a2 2 0 0 0 2 2zm6-6V11a6 6 0 0 0-5-5.9V4a1 1 0 0 0-2 0v1.1A6 6 0 0 0 6 11v5l-2 2v1h16v-1l-2-2z',
  data: 'M12 3C7 3 3 4.8 3 7v10c0 2.2 4 4 9 4s9-1.8 9-4V7c0-2.2-4-4-9-4zm0 2c4.4 0 7 1.4 7 2s-2.6 2-7 2-7-1.4-7-2 2.6-2 7-2zm7 12c0 .6-2.6 2-7 2s-7-1.4-7-2v-2.4c1.6.9 4.2 1.4 7 1.4s5.4-.5 7-1.4V17zm0-5c0 .6-2.6 2-7 2s-7-1.4-7-2V9.6c1.6.9 4.2 1.4 7 1.4s5.4-.5 7-1.4V12z',
  model: 'M4 19h16v2H4zM6 10h3v7H6zm5-4h3v11h-3zm5 7h3v4h-3z',
  users: 'M16 11a3 3 0 1 0-3-3 3 3 0 0 0 3 3zm-8 0a3 3 0 1 0-3-3 3 3 0 0 0 3 3zm0 2c-2.3 0-7 1.2-7 3.5V19h14v-2.5C15 14.2 10.3 13 8 13zm8 0c-.3 0-.6 0-1 .1a4.2 4.2 0 0 1 2 3.4V19h6v-2.5c0-2.3-4.7-3.5-7-3.5z',
  shield: 'M12 1 3 5v6c0 5.55 3.84 10.74 9 12 5.16-1.26 9-6.45 9-12V5l-9-4zm-2 16-4-4 1.41-1.41L10 14.17l6.59-6.59L18 9l-8 8z',
  logout: 'M10 17v-3H3v-4h7V7l5 5-5 5zm9-14H12v2h7v14h-7v2h7a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2z',
  info: 'M11 7h2v2h-2zm0 4h2v6h-2zm1-9a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16z',
  warning: 'M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z',
  error: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z',
  ok: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-2 15-5-5 1.4-1.4 3.6 3.6 7.6-7.6L19 8l-9 9z',
  play: 'M8 5v14l11-7z',
  upload: 'M9 16h6v-6h4l-7-7-7 7h4zm-4 2h14v2H5z',
  arrow: 'M8.6 16.6 13.2 12 8.6 7.4 10 6l6 6-6 6z',
  back: 'M15.4 16.6 10.8 12l4.6-4.6L14 6l-6 6 6 6z',
  search: 'M15.5 14h-.8l-.3-.3A6.5 6.5 0 1 0 14 15.5l.3.3v.8l5 5 1.5-1.5-5-5zm-6 0a4.5 4.5 0 1 1 0-9 4.5 4.5 0 0 1 0 9z',
  sun: 'M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM11 1h2v3h-2zm0 19h2v3h-2zM1 11h3v2H1zm19 0h3v2h-3zM4.2 5.6l1.4-1.4 2.1 2.1-1.4 1.4zm12.1 12.1 1.4-1.4 2.1 2.1-1.4 1.4zM4.2 18.4l2.1-2.1 1.4 1.4-2.1 2.1zM16.3 6.3l2.1-2.1 1.4 1.4-2.1 2.1z',
  moon: 'M12.3 2a10 10 0 1 0 9.7 12.4A8 8 0 0 1 12.3 2z',
  print: 'M19 8H5a3 3 0 0 0-3 3v6h4v4h12v-4h4v-6a3 3 0 0 0-3-3zm-3 11H8v-5h8v5zm3-7a1 1 0 1 1 0-2 1 1 0 0 1 0 2zM18 3H6v4h12V3z',
  download: 'M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z',
  home: 'M12 3 2 12h3v8h6v-6h2v6h6v-8h3L12 3z',
  report: 'M4 3h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H8l-5 4V4a1 1 0 0 1 1-1zm7 3v5h2V6h-2zm0 6.5v2h2v-2h-2z',
  sliders: 'M3 6h9v2H3zm13 0h5v2h-5zM13 4h2v6h-2zM3 16h3v2H3zm7 0h11v2H10zM7 14h2v6H7zM3 11h12v2H3zm15 0h3v2h-3zm-2-2h2v6h-2z',
  pulse: 'M3 13h4l3-8 4 14 3-6h4v-2h-5.2L14 14.6 10 1 6.3 11H3z',
}

export function Icon({ name, size = 18, color = 'currentColor' }: { name: string; size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" style={{ flex: 'none' }}>
      <path d={PATHS[name] ?? PATHS.info} fill={color} />
    </svg>
  )
}

export function RiskBadge({ category, pill = true, size }: { category: string; pill?: boolean; size?: 'lg' }) {
  const insufficient = category === 'Insufficient Data'
  return (
    <span className={`risk ${pill ? 'risk-pill' : ''} ${size ?? ''}`} title={DESCRIPTIONS[category]}>
      <span className={`sw ${insufficient ? 'hatch' : ''}`} style={{ background: RISK_COLOR[category] ?? '#999' }} />
      {category}
    </span>
  )
}

export function KindTag({ kind }: { kind?: string | null }) {
  if (!kind) return null
  const kinds = kind.split(',').filter(Boolean)
  return (
    <>
      {kinds.map((k) => (
        <span key={k} className={`badge ${k === 'simulated' ? 'sim' : k === 'observed' ? 'ok' : 'info'}`}
          title={k === 'simulated' ? 'Synthetic data generated for demonstration. Not real observations.' : undefined}>
          {KIND_LABEL[k] ?? k}
        </span>
      ))}
    </>
  )
}

export function ConfidenceBadge({ level }: { level?: string | null }) {
  if (!level) return <span className="badge">No confidence: not assessed</span>
  const cls = level === 'High' ? 'ok' : level === 'Medium' ? 'info' : 'warn'
  return <span className={`badge ${cls}`}>{level} confidence</span>
}

export function Card({ title, actions, children, className = '', bodyClass = 'card-body', subtitle }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string; subtitle?: ReactNode
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          <div style={{ flex: 1 }}>
            {title && <h2>{title}</h2>}
            {subtitle && <div className="subtle" style={{ marginTop: 2 }}>{subtitle}</div>}
          </div>
          {actions}
        </div>
      )}
      <div className={bodyClass}>{children}</div>
    </section>
  )
}

export function Stat({ label, value, foot, accent, share }: {
  label: string; value: ReactNode; foot?: ReactNode; accent?: string; share?: number
}) {
  return (
    <div className="card stat" style={accent ? { ['--stat-accent' as any]: accent } : undefined}>
      <span className="label">{accent && <span className="stat-dot" />}{label}</span>
      <span className="value">{value}</span>
      {foot && <span className="foot">{foot}</span>}
      {share != null && <Bar value={share} color={accent} />}
    </div>
  )
}

export function Alert({ level = 'info', title, children }: { level?: 'info' | 'warning' | 'error' | 'ok'; title?: ReactNode; children?: ReactNode }) {
  return (
    <div className={`alert ${level}`} role={level === 'error' ? 'alert' : 'status'}>
      <Icon name={level === 'ok' ? 'ok' : level} size={18} />
      <div>
        {title && <div className="t">{title}</div>}
        {children && <div>{children}</div>}
      </div>
    </div>
  )
}

export function Loading({ label = 'Loading…' }: { label?: string }) {
  return (
    <div className="row" style={{ padding: 24, justifyContent: 'center', color: 'var(--ink-3)' }}>
      <div className="spinner" /> {label}
    </div>
  )
}

export function ErrorBox({ error }: { error: unknown }) {
  return <Alert level="error" title="Something went wrong">{error instanceof Error ? error.message : String(error)}</Alert>
}

export function Disclaimer({ compact = false }: { compact?: boolean }) {
  return (
    <p className="subtle" style={compact ? undefined : { marginTop: 4 }}>
      Decision-support estimate for authorised personnel. Not an official warning. Public advisories are issued only
      through approved institutional procedures.
    </p>
  )
}

export function Bar({ value, max = 1, color = 'var(--accent)' }: { value: number; max?: number; color?: string }) {
  return (
    <div className="bar-track" aria-hidden="true">
      <div className="bar-fill" style={{ width: `${Math.max(0, Math.min(1, value / max)) * 100}%`, background: color }} />
    </div>
  )
}
