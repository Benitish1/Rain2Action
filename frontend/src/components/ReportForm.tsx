import { useState, type FormEvent, type ReactNode } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import { shrinkPhoto } from '../lib/photo'
import { ErrorBox, Icon } from './ui'

export const IMPACT_LABEL: Record<string, string> = {
  flooding: 'Flooding', flash_flood: 'Flash flood', urban_flooding: 'Flooded streets or drains', landslide: 'Landslide or mudslide',
  house_damage: 'Damaged houses', infrastructure_damage: 'Damaged road, bridge or building', crop_damage: 'Damaged crops',
  casualties: 'People hurt or missing', other: 'Something else',
}
const MAX_PHOTOS = 3

/** Local date and time in the format a datetime-local input expects. */
export const localNow = (t = new Date()) => new Date(t.getTime() - t.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)

/** Incident form used by the public page and by signed-in staff. */
export function ReportForm({ staff = false, onSent }: { staff?: boolean; onSent: (r: { reference: string }) => void }) {
  const areas = useQuery({ queryKey: ['public-areas'], queryFn: () => api('/public/areas'), staleTime: Infinity })
  const [district, setDistrict] = useState('')
  const [sector, setSector] = useState('')
  const [pos, setPos] = useState<{ lat: number; lon: number; acc: number } | null>(null)
  const [posError, setPosError] = useState<ReactNode>(null)
  const [locating, setLocating] = useState(false)
  const [when, setWhen] = useState(localNow())
  const [type, setType] = useState('flooding')
  const [severity, setSeverity] = useState('medium')
  const [text, setText] = useState('')
  const [name, setName] = useState('')
  const [contact, setContact] = useState('')
  const [website, setWebsite] = useState('')
  const [photos, setPhotos] = useState<File[]>([])

  const send = useMutation({
    mutationFn: async () => {
      const f = new FormData()
      f.append('event_time', new Date(when).toISOString())
      f.append('impact_category', type)
      f.append('severity', severity)
      f.append('description', text)
      if (pos) {
        f.append('latitude', String(pos.lat))
        f.append('longitude', String(pos.lon))
      } else f.append('area_id', sector)
      if (!staff) {
        if (name) f.append('reporter_name', name)
        if (contact) f.append('reporter_contact', contact)
        f.append('website', website)
      }
      for (const p of photos) f.append('files', await shrinkPhoto(p), 'photo.jpg')
      return api(staff ? '/reports' : '/public/reports', { form: f })
    },
    onSuccess: onSent,
  })

  const locate = () => {
    setPosError(null)
    if (!navigator.geolocation) return setPosError('This device cannot share its location. Choose the sector instead.')
    setLocating(true)
    navigator.geolocation.getCurrentPosition(
      (p) => { setLocating(false); setPos({ lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy }) },
      () => { setLocating(false); setPosError('The location is not available. Choose the sector instead.') },
      { enableHighAccuracy: true, timeout: 15_000 },
    )
  }
  const submit = (e: FormEvent) => {
    e.preventDefault()
    send.mutate()
  }
  const sectors = (areas.data ?? []).find((x: any) => x.district === district)?.sectors ?? []

  return (
    <form className="col report-form" style={{ gap: 14 }} onSubmit={submit}>
      <div className="grid g2" style={{ gap: 12 }}>
        <label className="field">What happened?
          <select className="input" value={type} onChange={(e) => setType(e.target.value)}>
            {Object.entries(IMPACT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label className="field">When?
          <input className="input" type="datetime-local" required value={when} max={localNow()} onChange={(e) => setWhen(e.target.value)} />
        </label>
      </div>
      <fieldset className="plain">
        <legend>Where?</legend>
        {pos ? (
          <div className="row wrap">
            <span className="badge ok">Location added (within about {Math.round(pos.acc)} m)</span>
            <button type="button" className="btn sm" onClick={() => setPos(null)}>Choose the sector instead</button>
          </div>
        ) : (
          <div className="grid g2" style={{ gap: 12 }}>
            <label className="field">District
              <select className="input" required value={district} onChange={(e) => { setDistrict(e.target.value); setSector('') }}>
                <option value="">Choose…</option>
                {(areas.data ?? []).map((x: any) => <option key={x.district}>{x.district}</option>)}
              </select>
            </label>
            <label className="field">Sector
              <select className="input" required value={sector} disabled={!district} onChange={(e) => setSector(e.target.value)}>
                <option value="">Choose…</option>
                {sectors.map((s: any) => <option key={s.area_id} value={s.area_id}>{s.area_name}</option>)}
              </select>
            </label>
            <div>
              <button type="button" className="btn sm" onClick={locate} disabled={locating}>
                <Icon name="map" size={14} /> {locating ? 'Finding your location…' : 'Use my current location'}
              </button>
            </div>
          </div>
        )}
        {posError && <p className="small" style={{ color: 'var(--err-ink)' }}>{posError}</p>}
        {areas.error && <ErrorBox error={areas.error} />}
      </fieldset>
      <fieldset className="plain">
        <legend>How serious is it?</legend>
        <div className="row wrap">
          {[['low', 'Minor'], ['medium', 'Serious'], ['high', 'Very serious']].map(([k, v]) => (
            <label key={k} className={`choice ${severity === k ? 'on' : ''}`}>
              <input type="radio" name="severity" value={k} checked={severity === k} onChange={() => setSeverity(k)} /> {v}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="field">Describe what you see
        <textarea className="input" required minLength={10} maxLength={2000} rows={4} value={text} onChange={(e) => setText(e.target.value)}
          placeholder="For example: water has entered six houses near the market and the road is blocked." />
      </label>
      <label className="field">Photos (up to {MAX_PHOTOS}, optional)
        <input className="input" type="file" accept="image/jpeg,image/png,image/webp" multiple
          onChange={(e) => setPhotos([...(e.target.files ?? [])].slice(0, MAX_PHOTOS))} />
        <span className="subtle">Take photos only from a safe place. The location stored inside photos is removed.</span>
      </label>
      {!staff && (
        <div className="grid g2" style={{ gap: 12 }}>
          <label className="field">Your name (optional)
            <input className="input" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
          </label>
          <label className="field">Phone or email (optional)
            <input className="input" maxLength={120} value={contact} onChange={(e) => setContact(e.target.value)} />
          </label>
          <p className="subtle">Only the officers who check reports can see your name and contact.</p>
          <label className="hp" aria-hidden="true">Website<input tabIndex={-1} autoComplete="off" value={website} onChange={(e) => setWebsite(e.target.value)} /></label>
        </div>
      )}
      {send.error && <ErrorBox error={send.error} />}
      <button className="btn primary" style={{ justifyContent: 'center', padding: '10px 12px' }} disabled={send.isPending}>
        {send.isPending ? 'Sending…' : 'Send report'}
      </button>
    </form>
  )
}
