import { useEffect, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { GeoJSON, MapContainer, TileLayer, useMap } from 'react-leaflet'
import L, { type Layer, type PathOptions } from 'leaflet'
import type { Feature, FeatureCollection } from 'geojson'
import { api } from '../lib/api'
import { CATEGORIES, RISK_COLOR, RISK_FILL, n0, n1, prob } from '../lib/format'
import { useTheme } from '../lib/theme'

export type AreaRow = {
  area_id: number
  area_name: string
  risk_category: string
  risk_score: number | null
  district?: string
  province?: string
  district_id?: number
  province_id?: number
  [k: string]: any
}

export function useGeo(level: 'sector' | 'district' | 'province') {
  return useQuery<FeatureCollection>({
    queryKey: ['geo', level],
    queryFn: () => api('/areas/geojson', { params: { level, tolerance: level === 'sector' ? 0.0006 : 0.001 } }),
    staleTime: Infinity,
  })
}

function FitTo({ fc, focus }: { fc?: FeatureCollection; focus?: { district_id?: number; province_id?: number } }) {
  const map = useMap()
  useEffect(() => {
    if (!fc) return
    const feats = fc.features.filter((f) => {
      const p = f.properties as any
      if (focus?.district_id) return p.district_id === focus.district_id
      if (focus?.province_id) return p.province_id === focus.province_id
      return true
    })
    if (!feats.length) return
    const b = L.geoJSON({ type: 'FeatureCollection', features: feats } as any).getBounds()
    const fit = () => {
      map.invalidateSize()
      map.fitBounds(b, { padding: [16, 16], maxZoom: 11 })
    }
    fit()
    const t = setTimeout(fit, 250) // container may still be sizing on first paint
    return () => clearTimeout(t)
  }, [fc, focus?.district_id, focus?.province_id, map])
  return null
}

const HATCH_ID = 'r2a-hatch'
function HatchPattern() {
  const map = useMap()
  useEffect(() => {
    const ensure = () => {
      const svg = map.getPanes().overlayPane.querySelector('svg')
      if (!svg || svg.querySelector(`#${HATCH_ID}`)) return
      const ns = 'http://www.w3.org/2000/svg'
      const defs = document.createElementNS(ns, 'defs')
      defs.innerHTML = `<pattern id="${HATCH_ID}" patternUnits="userSpaceOnUse" width="7" height="7" patternTransform="rotate(45)">
      <rect width="7" height="7" fill="#c4cad0"/><line x1="0" y1="0" x2="0" y2="7" stroke="#7b8792" stroke-width="2.4"/></pattern>`
      svg.prepend(defs)
    }
    ensure()
    map.on('layeradd', ensure)
    return () => {
      map.off('layeradd', ensure)
    }
  }, [map])
  return null
}

export function RiskMap({
  level,
  rows,
  selectedId,
  onSelect,
  focus,
  visibleCategories,
  markers,
  height = '100%',
  colorBy,
  tip,
  overlay,
}: {
  level: 'sector' | 'district' | 'province'
  rows: AreaRow[]
  selectedId?: number | null
  onSelect?: (row: AreaRow) => void
  focus?: { district_id?: number; province_id?: number }
  visibleCategories?: string[]
  markers?: { lat: number; lon: number; label: string }[]
  height?: number | string
  colorBy?: (row: AreaRow | undefined) => string | undefined
  /** Tooltip text that replaces the risk lines. Trusted HTML: escape any outside text. */
  tip?: (row: AreaRow | undefined) => string
  /** Roads (lines) and facilities (points) drawn above the areas. */
  overlay?: FeatureCollection
}) {
  const geo = useGeo(level)
  const districts = useGeo('district')
  const dark = useTheme().theme === 'dark'
  const edge = dark ? '#121e26' : '#ffffff'
  const selEdge = dark ? '#5cc8d8' : '#0d3b4f'
  const byId = useMemo(() => new Map(rows.map((r) => [r.area_id, r])), [rows])
  const version = useMemo(
    () => `${dark}-${level}-${rows.length}-${rows.map((r) => r.risk_category.replace(/[a-z ]/g, '') + Math.round((r.risk_score ?? -1) * 1000)).join('')}-${selectedId}-${focus?.district_id}-${focus?.province_id}-${visibleCategories?.join()}`,
    [level, rows, selectedId, focus, visibleCategories, dark],
  )

  const style = (f?: Feature): PathOptions => {
    const p = f?.properties as any
    const r = byId.get(p?.area_id)
    const cat = r?.risk_category ?? 'none'
    const outOfFocus =
      (focus?.district_id && p?.district_id !== focus.district_id) || (focus?.province_id && p?.province_id !== focus.province_id)
    const hidden = visibleCategories && !visibleCategories.includes(cat)
    const sel = p?.area_id === selectedId
    const custom = colorBy?.(r)
    const fill = custom ?? (cat === 'Insufficient Data' ? `url(#${HATCH_ID})` : RISK_FILL[cat] ?? '#f1f3f5')
    return {
      color: sel ? selEdge : edge,
      weight: sel ? 3 : level === 'sector' ? 0.6 : 1.2,
      fillColor: fill,
      fillOpacity: hidden || outOfFocus ? 0.12 : cat === 'Low' ? 0.75 : 0.9,
      opacity: 1,
    }
  }

  const onEach = (f: Feature, layer: Layer) => {
    const p = f.properties as any
    const r = byId.get(p.area_id)
    const where = level === 'sector' && r?.district ? `<div style="color:var(--ink-2)">${r.district} District</div>` : ''
    const cat = r?.risk_category ?? 'Not assessed'
    const sw = `<span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:${RISK_COLOR[cat] ?? '#ccc'};margin-right:5px"></span>`
    const extra =
      r && r.risk_score != null
        ? `<div>Likelihood of impact: <b>${prob(r.risk_score)}</b></div>` +
          (r.forecast_72h_mm != null ? `<div>Forecast 72 h: <b>${n0(r.forecast_72h_mm)} mm</b></div>` : '') +
          (r.observed_72h_mm != null ? `<div>Observed 72 h: <b>${n0(r.observed_72h_mm)} mm</b></div>` : '') +
          (r.impacts?.length ? `<div style="color:var(--err-ink)"><b>${r.impacts.length} impact report(s)</b></div>` : '') +
          (r.category_counts ? `<div>${Object.entries(r.category_counts).map(([k, v]) => `${k}: ${v}`).join(' · ')}</div>` : '')
        : ''
    layer.bindTooltip(
      `<div><b>${p.area_name}</b>${where}${tip ? `<div style="margin-top:3px">${tip(r)}</div>` : `<div style="margin-top:3px">${sw}<b>${cat}</b></div>${extra}`}</div>`,
      { sticky: true, className: 'r2a-tip', direction: 'top', offset: [0, -6] },
    )
    layer.on({
      click: () => r && onSelect?.(r),
      mouseover: (e: any) => e.target.setStyle({ weight: 2.5, color: selEdge }),
      mouseout: (e: any) => e.target.setStyle(style(f)),
    })
  }

  return (
    <div style={{ position: 'absolute', inset: 0, height }}>
      <MapContainer center={[-1.95, 29.9]} zoom={8} minZoom={7} maxZoom={14} style={{ height: '100%', width: '100%' }}
        maxBounds={[[-3.6, 28.0], [-0.4, 31.8]]} scrollWheelZoom>
        <TileLayer
          url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
          opacity={0.45}
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors · Boundaries: geoBoundaries (CC BY 4.0)'
        />
        <HatchPattern />
        {geo.data && <GeoJSON key={version} data={geo.data} style={style} onEachFeature={onEach} />}
        {level === 'sector' && districts.data && (
          <GeoJSON key={`district-lines-${dark}`} data={districts.data} interactive={false}
            style={{ color: dark ? '#c9d6de' : '#2b3a46', weight: 1.4, fill: false, opacity: 0.55 }} />
        )}
        {overlay && <AssetLayer key={`assets-${overlay.features.length}-${(overlay.features[0]?.properties as any)?.asset_id}-${version}`} fc={overlay} dark={dark} />}
        {markers && markers.length > 0 && (
          <GeoJSON key={`m-${markers.length}-${version}`}
            data={{ type: 'FeatureCollection', features: markers.map((m) => ({ type: 'Feature', properties: { label: m.label }, geometry: { type: 'Point', coordinates: [m.lon, m.lat] } })) } as any}
            pointToLayer={(f, ll) => L.circleMarker(ll, { radius: 6, color: '#ffffff', weight: 2, fillColor: '#15212b', fillOpacity: 1 }).bindTooltip((f.properties as any).label, { className: 'r2a-tip' })}
          />
        )}
        <FitTo fc={geo.data} focus={focus} />
      </MapContainer>
    </div>
  )
}

const esc = (s: unknown) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)

function AssetLayer({ fc, dark }: { fc: FeatureCollection; dark: boolean }) {
  const plain = dark ? '#c9d6de' : '#4f5d69'
  return (
    <GeoJSON data={fc}
      style={(f) => {
        const p = f?.properties as any
        return { color: p.at_risk ? (dark ? '#e8834a' : '#c2571a') : plain, weight: p.at_risk ? 3 : 1.6, opacity: 0.95 }
      }}
      pointToLayer={(f, ll) => L.circleMarker(ll, { radius: 5, color: '#ffffff', weight: 1.5, fillOpacity: 1, fillColor: (f.properties as any).at_risk ? '#c2571a' : '#15212b' })}
      onEachFeature={(f, layer) => {
        const p = f.properties as any
        // names come from OpenStreetMap, which anyone can edit
        layer.bindTooltip(`<b>${esc(p.name ?? 'No name on the map')}</b><div>${esc(p.asset_class)} ${p.kind === 'road' ? 'road' : ''}${p.length_km ? `, ${n1(p.length_km)} km` : ''}</div>` +
          (p.at_risk ? '<div><b>On steep land or near water</b></div>' : ''), { sticky: true, className: 'r2a-tip' })
      }} />
  )
}

export function Legend({ counts, extra }: { counts?: Record<string, number>; extra?: React.ReactNode }) {
  return (
    <div className="legend" aria-label="Map legend">
      <b style={{ fontSize: 11.5 }}>Assessed risk</b>
      {CATEGORIES.map((c) => (
        <div key={c} className="row">
          <span className={`sw ${c === 'Insufficient Data' ? 'hatch' : ''}`}
            style={{ width: 14, height: 14, borderRadius: 3, background: c === 'Low' ? RISK_FILL.Low : RISK_COLOR[c], border: '1px solid rgba(0,0,0,.15)' }} />
          <span style={{ flex: 1 }}>{c}</span>
          {counts && <span className="num muted">{counts[c] ?? 0}</span>}
        </div>
      ))}
      {extra}
    </div>
  )
}
