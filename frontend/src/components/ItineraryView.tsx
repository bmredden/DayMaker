import { useState } from 'react'
import { Car, Bus, Footprints, CloudSun, CloudRain, Snowflake, Sun, Cloud, Ticket, ShieldAlert, ExternalLink, Utensils, Mountain, Home, AlertTriangle } from 'lucide-react'
import type { Itinerary, Stop, GuardrailResponse } from '../types'
import { attemptBooking } from '../api'
import { fmtDate, fmtTime, money } from '../format'

const MODE_ICON = { driving: Car, transit: Bus, walking: Footprints } as const

function WeatherIcon({ condition }: { condition: string }) {
  const c = condition.toLowerCase()
  if (c.includes('rain')) return <CloudRain size={16} />
  if (c.includes('snow')) return <Snowflake size={16} />
  if (c.includes('partly')) return <CloudSun size={16} />
  if (c.includes('cloud')) return <Cloud size={16} />
  return <Sun size={16} />
}

interface Props {
  itinerary: Itinerary
  activeId: string | null
  onSelect: (stopId: string) => void
  newStopIds: Set<string>
}

export default function ItineraryView({ itinerary: it, activeId, onSelect, newStopIds }: Props) {
  const [blocked, setBlocked] = useState<Record<string, GuardrailResponse>>({})
  const pct = Math.min(100, (it.total_cost / Math.max(it.budget, 1)) * 100)

  async function tryBook(stop: Stop) {
    const res = await attemptBooking(it.plan_id, stop.id)
    setBlocked((b) => ({ ...b, [stop.id]: res }))
  }

  return (
    <div className="card itin">
      <div className="itin-head">
        <div>
          <div className="itin-kicker">
            <span className={`badge ${it.status}`}>{it.status === 'draft' ? 'Draft, needs approval' : it.status}</span>
            <span className="muted small">v{it.version}</span>
          </div>
          <h2 className="itin-title">{fmtDate(it.date)}</h2>
          <p className="muted">{it.summary}</p>
        </div>
        {it.weather && (
          <div className={`weather ${it.weather.precip_chance >= 60 ? 'wet' : ''}`}>
            <WeatherIcon condition={it.weather.condition} />
            <div>
              <b>{Math.round(it.weather.high_f)}° / {Math.round(it.weather.low_f)}°</b>
              <div className="small">{it.weather.summary}</div>
            </div>
          </div>
        )}
      </div>

      <div className="budget">
        <div className="budget-label">
          <span>Estimated cost</span>
          <span><b>{money(it.total_cost)}</b> of {money(it.budget)} per person</span>
        </div>
        <div className="budget-bar"><span className={pct > 100 ? 'over' : ''} style={{ width: `${pct}%` }} /></div>
      </div>

      {it.warnings.length > 0 && (
        <ul className="warnings">
          {it.warnings.map((w) => <li key={w}><AlertTriangle size={14} /> {w}</li>)}
        </ul>
      )}

      <ol className="timeline">
        {it.stops.map((s, i) => {
          const ModeIcon = s.travel_from_prev ? MODE_ICON[s.travel_from_prev.mode as keyof typeof MODE_ICON] ?? Car : Car
          const g = blocked[s.id]
          return (
            <li key={s.id + s.place.id}>
              {s.travel_from_prev && (
                <div className="leg">
                  <ModeIcon size={13} /> {s.travel_from_prev.minutes} min {s.travel_from_prev.mode} · {s.travel_from_prev.distance_mi} mi
                </div>
              )}
              <div
                className={`stop ${activeId === s.id ? 'active' : ''} ${newStopIds.has(s.place.id) ? 'is-new' : ''}`}
                onMouseEnter={() => onSelect(s.id)}
              >
                <div className="stop-time">
                  <b>{fmtTime(s.start)}</b>
                  <span className="muted small">{fmtTime(s.end)}</span>
                </div>
                <div className={`num ${s.place.category}`}>{i + 1}</div>
                <div className="stop-body">
                  <div className="stop-top">
                    <h3>{s.place.name}</h3>
                    {newStopIds.has(s.place.id) && <span className="badge new">new</span>}
                  </div>
                  <div className="meta">
                    <span>
                      {s.place.category === 'food' ? <Utensils size={13} /> : s.place.indoor ? <Home size={13} /> : <Mountain size={13} />}{' '}
                      {s.place.subcategory} · {s.place.indoor ? 'Indoor' : 'Outdoor'}
                    </span>
                    <span>{s.est_cost ? `~${money(s.est_cost)}/person` : 'Free'}</span>
                  </div>
                  <p className="small">{s.place.description}</p>
                  {s.notes && <p className="note small">{s.notes}</p>}
                  {s.place.booking_required && (
                    <div className="book">
                      <button className="btn ghost sm" onClick={() => tryBook(s)}>
                        <Ticket size={14} /> Have DayMaker buy tickets
                      </button>
                      {s.booking_url && (
                        <a className="btn ghost sm" href={s.booking_url} target="_blank" rel="noreferrer">
                          Book it yourself <ExternalLink size={13} />
                        </a>
                      )}
                    </div>
                  )}
                  {g?.blocked && (
                    <div className="blocked small">
                      <ShieldAlert size={14} /> <b>Blocked by guardrail ({g.guardrail}).</b> {g.message} {g.safe_alternative}
                    </div>
                  )}
                </div>
              </div>
            </li>
          )
        })}
      </ol>
    </div>
  )
}
