import { useEffect } from 'react'
import L from 'leaflet'
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from 'react-leaflet'
import 'leaflet/dist/leaflet.css'

export interface MapPoint {
  id: string
  lat: number
  lng: number
  label: string
  title: string
  subtitle?: string
  kind: 'activity' | 'food'
}

const SLC: [number, number] = [40.7608, -111.891]

function numberedIcon(label: string, kind: MapPoint['kind'], active: boolean) {
  return L.divIcon({
    className: '',
    html: `<div class="pin ${kind} ${active ? 'active' : ''}">${label}</div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  })
}

function FitBounds({ points }: { points: MapPoint[] }) {
  const map = useMap()
  useEffect(() => {
    if (!points.length) return
    const b = L.latLngBounds(points.map((p) => [p.lat, p.lng] as [number, number]))
    map.fitBounds(b, { padding: [36, 36], maxZoom: 14 })
  }, [points, map])
  return null
}

interface Props {
  points: MapPoint[]
  route?: boolean
  activeId?: string | null
  onSelect?: (id: string) => void
  height?: number
}

export default function TripMap({ points, route = false, activeId, onSelect, height = 320 }: Props) {
  return (
    <div className="map-wrap" style={{ height }}>
      <MapContainer center={SLC} zoom={12} scrollWheelZoom={false} style={{ height: '100%', width: '100%' }}>
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        {route && points.length > 1 && (
          <Polyline positions={points.map((p) => [p.lat, p.lng])} pathOptions={{ className: 'route-line', weight: 3, dashArray: '6 6' }} />
        )}
        {points.map((p) => (
          <Marker
            key={p.id}
            position={[p.lat, p.lng]}
            icon={numberedIcon(p.label, p.kind, p.id === activeId)}
            eventHandlers={{ click: () => onSelect?.(p.id) }}
          >
            <Popup>
              <b>{p.title}</b>
              {p.subtitle && <div>{p.subtitle}</div>}
            </Popup>
          </Marker>
        ))}
        <FitBounds points={points} />
      </MapContainer>
    </div>
  )
}
