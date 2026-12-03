import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle, CalendarPlus, Check, Compass, Download, HelpCircle, Home, Mountain, Users, Utensils, X,
} from 'lucide-react'
import { fetchShare, sendRsvp } from './api'
import { fmtDate, fmtTime, money } from './format'
import TripMap, { type MapPoint } from './components/TripMap'
import type { RSVPStatus, ShareView } from './types'

const NAME_KEY = 'daymaker.name'
const STATUS: Record<RSVPStatus, { label: string; Icon: typeof Check }> = {
  going: { label: 'Going', Icon: Check },
  maybe: { label: 'Maybe', Icon: HelpCircle },
  no: { label: 'Can’t make it', Icon: X },
}

function savedName() {
  try {
    return localStorage.getItem(NAME_KEY) ?? ''
  } catch {
    return ''
  }
}

/** Read-only page an invitee sees at /share/<token>. */
export default function SharePage({ token }: { token: string }) {
  const [share, setShare] = useState<ShareView | null>(null)
  const [error, setError] = useState('')
  const [name, setName] = useState(savedName)
  const [sending, setSending] = useState<RSVPStatus | null>(null)
  const [replied, setReplied] = useState<RSVPStatus | null>(null)

  useEffect(() => {
    fetchShare(token).then(setShare).catch((e) => setError(e instanceof Error ? e.message : String(e)))
  }, [token])

  useEffect(() => {
    if (share) document.title = `${share.organizer ? `${share.organizer}'s` : 'A'} DayMaker plan`
  }, [share])

  const points = useMemo<MapPoint[]>(
    () => (share?.itinerary.stops ?? []).map((s, i) => ({
      id: s.id, lat: s.place.lat, lng: s.place.lng, label: String(i + 1), title: s.place.name,
      subtitle: `${fmtTime(s.start)}–${fmtTime(s.end)}`, kind: s.place.category,
    })),
    [share],
  )

  async function reply(status: RSVPStatus) {
    if (!name.trim()) return
    setSending(status)
    setError('')
    try {
      try { localStorage.setItem(NAME_KEY, name.trim()) } catch { /* private mode */ }
      setShare(await sendRsvp(token, name.trim(), status))
      setReplied(status)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSending(null)
    }
  }

  const header = (
    <header className="topbar">
      <a className="brand" href="/">
        <div className="logo"><Compass size={20} /></div>
        <div>
          <h1>DayMaker</h1>
          <p>Your whole day, planned in minutes</p>
        </div>
      </a>
    </header>
  )

  if (!share) {
    return (
      <div className="app">
        {header}
        <div className="share-page">
          <div className="card">{error ? <p className="error-text">{error}</p> : <p className="muted"><span className="spinner" /> Loading the plan…</p>}</div>
        </div>
      </div>
    )
  }

  const it = share.itinerary
  const counts = { going: 0, maybe: 0, no: 0 }
  share.rsvps.forEach((r) => { counts[r.status] += 1 })
  const mine = share.rsvps.find((r) => r.name.trim().toLowerCase() === name.trim().toLowerCase())

  return (
    <div className="app">
      {header}
      <div className="share-page">
        <div className="card share-hero">
          <p className="itin-kicker"><Users size={14} /> {share.organizer ? `${share.organizer} invited you` : 'You’re invited'}</p>
          <h2 className="itin-title">{fmtDate(it.date)}</h2>
          <p className="muted">
            {it.area} · {fmtTime(it.stops[0]?.start ?? '09:00')}–{fmtTime(it.stops[it.stops.length - 1]?.end ?? '17:00')} ·
            about {money(it.total_cost)} per person
            {it.weather ? ` · ${Math.round(it.weather.high_f)}°, ${it.weather.condition}` : ''}
          </p>
        </div>

        {share.plan_changed && (
          <div className="card share-stale" role="status">
            <AlertTriangle size={18} />
            <div>
              <b>This plan has changed since this link was shared.</b>{' '}
              {share.newer_token ? (
                <a href={`/share/${share.newer_token}`}>See the latest version</a>
              ) : (
                <span className="muted">Ask {share.organizer || 'the organizer'} for a new link before adding it to your calendar.</span>
              )}
            </div>
          </div>
        )}

        <div className="share-grid">
          <div className="share-main">
            <div className="card itin">
              <ol className="timeline">
                {it.stops.map((s, i) => (
                  <li key={s.id + s.place.id}>
                    {s.travel_from_prev && (
                      <div className="leg">{s.travel_from_prev.minutes} min {s.travel_from_prev.mode} · {s.travel_from_prev.distance_mi} mi</div>
                    )}
                    <div className="stop">
                      <div className="stop-time">
                        <b>{fmtTime(s.start)}</b>
                        <span className="muted small">{fmtTime(s.end)}</span>
                      </div>
                      <div className={`num ${s.place.category}`}>{i + 1}</div>
                      <div className="stop-body">
                        <div className="stop-top"><h3>{s.place.name}</h3></div>
                        <div className="meta">
                          <span>
                            {s.place.category === 'food' ? <Utensils size={13} /> : s.place.indoor ? <Home size={13} /> : <Mountain size={13} />}{' '}
                            {s.place.subcategory} · {s.place.address}
                          </span>
                          <span>{s.est_cost ? `~${money(s.est_cost)}/person` : 'Free'}</span>
                        </div>
                        <p className="small">{s.place.description}</p>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
            <div className="card">
              <TripMap points={points} route height={300} />
            </div>
          </div>

          <aside className="share-side">
            <div className="card">
              <h2 className="card-title"><Users size={18} /> Are you in?</h2>
              <form className="rsvp" onSubmit={(e) => { e.preventDefault(); reply('going') }}>
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Your name" maxLength={60} aria-label="Your name" />
                <div className="rsvp-buttons">
                  {(Object.keys(STATUS) as RSVPStatus[]).map((st) => {
                    const { label, Icon } = STATUS[st]
                    return (
                      <button key={st} type="button" className={`btn ${mine?.status === st ? 'primary' : 'ghost'} sm`}
                        disabled={!name.trim() || sending !== null} onClick={() => reply(st)}>
                        <Icon size={14} /> {sending === st ? 'Sending…' : label}
                      </button>
                    )
                  })}
                </div>
              </form>
              {replied && <p className="muted small">Thanks! {share.organizer || 'The organizer'} can see your reply here.</p>}
              {error && <p className="error-text small">{error}</p>}

              <h3 className="sub-title">
                Replies <span className="muted small">{counts.going} going · {counts.maybe} maybe · {counts.no} can’t</span>
              </h3>
              {share.rsvps.length === 0 ? (
                <p className="muted small">No replies yet. Be the first.</p>
              ) : (
                <ul className="rsvp-list">
                  {share.rsvps.map((r) => {
                    const { label, Icon } = STATUS[r.status]
                    return (
                      <li key={r.name} className={r.status}>
                        <span>{r.name}</span>
                        <span className="small"><Icon size={13} /> {label}</span>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            <div className="card">
              <h2 className="card-title"><CalendarPlus size={18} /> Add to your calendar</h2>
              <a className="btn primary" href={share.ics_url}><Download size={16} /> Download the day (.ics)</a>
              <p className="muted small">Works with Apple Calendar, Outlook and Google Calendar. Or add stops one at a time:</p>
              <ul className="cal-list">
                {share.calendar_events.map((e) => (
                  <li key={e.stop_id}>
                    <span><b>{fmtTime(e.start.slice(11, 16))}</b> {e.title}</span>
                    <a className="btn ghost sm" href={e.google_calendar_url} target="_blank" rel="noreferrer">
                      <CalendarPlus size={14} /> Google
                    </a>
                  </li>
                ))}
              </ul>
            </div>
            <p className="muted small share-foot">Planned with DayMaker. Nothing was purchased; pay at each venue.</p>
          </aside>
        </div>
      </div>
    </div>
  )
}
