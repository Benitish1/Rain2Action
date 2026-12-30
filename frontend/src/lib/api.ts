const TOKEN_KEY = 'r2a.token'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
}

type Params = Record<string, string | number | boolean | undefined | null | (string | number)[]>

export function qs(params?: Params): string {
  if (!params) return ''
  const u = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue
    if (Array.isArray(v)) v.forEach((x) => u.append(k, String(x)))
    else u.append(k, String(v))
  }
  const s = u.toString()
  return s ? `?${s}` : ''
}

// HTTP/2 responses have an empty statusText, so never rely on it alone for a user-facing message.
function fallbackMessage(status: number, statusText: string): string {
  if (status === 404 || status === 502 || status === 503 || status === 504)
    return `The Rain2Action server is unavailable right now (HTTP ${status}). It may be starting up or not deployed; try again in a minute.`
  if (status >= 500) return `The server hit an error (HTTP ${status}). Please try again.`
  return `Request failed (HTTP ${status}${statusText ? ` ${statusText}` : ''}).`
}

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown; params?: Params; form?: FormData } = {}): Promise<T> {
  const headers: Record<string, string> = {}
  const token = tokenStore.get()
  if (token) headers.Authorization = `Bearer ${token}`
  let body: BodyInit | undefined
  if (opts.form) body = opts.form
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  let res: Response
  try {
    res = await fetch(`/api${path}${qs(opts.params)}`, { method: opts.method ?? (body ? 'POST' : 'GET'), headers, body })
  } catch {
    throw new ApiError(0, 'Cannot reach the Rain2Action server. Check your connection and try again.')
  }
  if (res.status === 401 && token) {
    tokenStore.clear()
    window.dispatchEvent(new Event('r2a:logout'))
  }
  if (!res.ok) {
    let msg = ''
    try {
      const j = await res.json()
      msg = typeof j.detail === 'string' ? j.detail : Array.isArray(j.detail) ? j.detail.map((d: any) => d.msg).join('; ') : ''
    } catch {
      /* not json: usually a proxy or host error, not the API itself */
    }
    throw new ApiError(res.status, msg || fallbackMessage(res.status, res.statusText))
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

/** Files that need the sign-in token, such as report photos. */
export async function fetchBlob(path: string): Promise<Blob> {
  const res = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${tokenStore.get()}` } })
  if (!res.ok) throw new ApiError(res.status, fallbackMessage(res.status, res.statusText))
  return res.blob()
}
