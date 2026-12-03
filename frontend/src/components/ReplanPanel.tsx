import { useState } from 'react'
import { CloudRain, Clock, Ban, Send, RefreshCw } from 'lucide-react'
import type { Itinerary, ReplanTrigger } from '../types'

interface Props {
  itinerary: Itinerary
  busy: boolean
  onReplan: (t: ReplanTrigger) => void
}

export default function ReplanPanel({ itinerary, busy, onReplan }: Props) {
  const [late, setLate] = useState(45)
  const [closedId, setClosedId] = useState(itinerary.stops[0]?.id ?? '')
  const [msg, setMsg] = useState('')

  return (
    <div className="card replan">
      <h2 className="card-title"><RefreshCw size={16} /> Something changed?</h2>
      <p className="muted small">Trigger a replan. The agent re-checks what it needs and keeps the stops that still work.</p>
      <div className="replan-grid">
        <button className="btn soft" disabled={busy} onClick={() => onReplan({ type: 'weather', details: { condition: 'rain' } })}>
          <CloudRain size={16} /> Forecast turned to rain
        </button>

        <div className="inline">
          <button className="btn soft" disabled={busy} onClick={() => onReplan({ type: 'running_late', details: { minutes: late } })}>
            <Clock size={16} /> Running late
          </button>
          <select value={late} onChange={(e) => setLate(Number(e.target.value))} aria-label="Minutes late">
            {[15, 30, 45, 60, 90].map((m) => <option key={m} value={m}>{m} min</option>)}
          </select>
        </div>

        <div className="inline">
          <button className="btn soft" disabled={busy || !closedId} onClick={() => onReplan({ type: 'closed', details: { stop_id: closedId } })}>
            <Ban size={16} /> Place is closed
          </button>
          <select value={closedId} onChange={(e) => setClosedId(e.target.value)} aria-label="Which stop is closed">
            {itinerary.stops.map((s, i) => <option key={s.id} value={s.id}>{i + 1}. {s.place.name}</option>)}
          </select>
        </div>
      </div>

      <form
        className="ask"
        onSubmit={(e) => {
          e.preventDefault()
          if (!msg.trim()) return
          onReplan({ type: 'custom', details: { message: msg.trim() } })
          setMsg('')
        }}
      >
        <input value={msg} onChange={(e) => setMsg(e.target.value)} placeholder="Or ask for a change, e.g. “make dinner vegetarian and cheaper”" />
        <button className="btn primary" disabled={busy || !msg.trim()} type="submit" aria-label="Send"><Send size={16} /></button>
      </form>
    </div>
  )
}
