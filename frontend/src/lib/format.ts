export const CATEGORIES = ['Very High', 'High', 'Moderate', 'Low', 'Insufficient Data'] as const
export type Category = (typeof CATEGORIES)[number]

export const RISK_COLOR: Record<string, string> = {
  Low: '#0aac23',
  Moderate: '#fbb315',
  High: '#f18a59',
  'Very High': '#dc3c3d',
  'Insufficient Data': '#8d97a1',
}
/** Map fills: Low recedes so attention goes to the elevated categories. */
export const RISK_FILL: Record<string, string> = { ...RISK_COLOR, Low: '#c9e9ce' }
export const RISK_RANK: Record<string, number> = { 'Insufficient Data': -1, Low: 0, Moderate: 1, High: 2, 'Very High': 3 }

export const DESCRIPTIONS: Record<string, string> = {
  Low: 'No significant rainfall impact is expected on current information.',
  Moderate: 'Impacts are possible. Monitor and review preparedness.',
  High: 'Impacts are likely somewhere in the area. Preparedness actions recommended.',
  'Very High': 'Impacts are very likely. Coordinate with the responsible institutions.',
  'Insufficient Data': 'Inputs are missing, so the area cannot be assessed. This is NOT the same as low risk.',
}

const nf0 = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 })
const nf1 = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 })

export const n0 = (v: number | null | undefined) => (v == null || Number.isNaN(v) ? '–' : nf0.format(v))
export const n1 = (v: number | null | undefined) => (v == null || Number.isNaN(v) ? '–' : nf1.format(v))
export const mm = (v: number | string | null | undefined) => (v == null || v === '' ? '–' : `${nf0.format(Number(v))} mm`)
export const pct = (v: number | null | undefined, digits = 0) =>
  v == null ? '–' : `${(v * 100).toFixed(digits)}%`
export const prob = (v: number | null | undefined) => {
  if (v == null) return '–'
  if (v < 0.01) return '<1%'
  return `${Math.round(v * 100)}%`
}

export function d(v: string | null | undefined, opts: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short', year: 'numeric' }) {
  if (!v) return '–'
  const dt = v.length === 10 ? new Date(v + 'T00:00:00') : new Date(v)
  return dt.toLocaleDateString('en-GB', opts)
}
export const dt = (v: string | null | undefined) =>
  v ? new Date(v).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '–'

export function windowLabel(from: string, to: string) {
  const a = new Date(from + 'T00:00:00')
  const b = new Date(to + 'T00:00:00')
  if (a.getMonth() === b.getMonth()) return `${a.getDate()}–${b.getDate()} ${b.toLocaleDateString('en-GB', { month: 'short', year: 'numeric' })}`
  return `${d(from, { day: 'numeric', month: 'short' })} – ${d(to)}`
}

export const KIND_LABEL: Record<string, string> = {
  simulated: 'Simulated',
  observed: 'Observed',
  forecast: 'Forecast',
  reported: 'Reported',
  derived: 'Derived',
  reference: 'Reference',
}
