import { useState } from 'react'
import { CalendarCheck, CalendarPlus, Download, ShieldCheck, ThumbsDown, UserCheck } from 'lucide-react'
import type { ApproveResponse, Itinerary } from '../types'
import { fmtTime } from '../format'

interface Props {
  itinerary: Itinerary
  busy: boolean
  result: ApproveResponse | null
  onApprove: () => void
  onReject: (feedback: string) => void
}

export default function ApprovalPanel({ itinerary, busy, result, onApprove, onReject }: Props) {
  const [rejecting, setRejecting] = useState(false)
  const [feedback, setFeedback] = useState('')

  if (result?.status === 'approved' && itinerary.status === 'approved') {
    return (
      <div className="card approval done">
        <h2 className="card-title"><CalendarCheck size={18} /> Approved and ready for your calendar</h2>
        <p className="muted small">{result.message} Nothing was purchased. Bookings stay in your hands.</p>
        <ul className="cal-list">
          {result.calendar_events.map((e) => (
            <li key={e.stop_id}>
              <span><b>{fmtTime(e.start.slice(11, 16))}</b> {e.title}</span>
              <a className="btn ghost sm" href={e.google_calendar_url} target="_blank" rel="noreferrer">
                <CalendarPlus size={14} /> Google Calendar
              </a>
            </li>
          ))}
        </ul>
        <a className="btn primary" href={result.ics_url}>
          <Download size={16} /> Download all (.ics)
        </a>
      </div>
    )
  }

  return (
    <div className="card approval">
      <div className="gate">
        <ShieldCheck size={20} />
        <div>
          <b>Your approval is required</b>
          <p className="muted small">
            The agent can't add anything to your calendar until you approve this plan, and it never buys tickets or makes paid
            reservations.
          </p>
        </div>
      </div>

      {!rejecting ? (
        <div className="approval-actions">
          <button className="btn primary" disabled={busy || itinerary.stops.length === 0} onClick={onApprove}>
            <UserCheck size={16} /> Approve and add to calendar
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => setRejecting(true)}>
            <ThumbsDown size={16} /> Not quite
          </button>
        </div>
      ) : (
        <form
          className="ask"
          onSubmit={(e) => {
            e.preventDefault()
            onReject(feedback.trim())
            setRejecting(false)
            setFeedback('')
          }}
        >
          <input autoFocus value={feedback} onChange={(e) => setFeedback(e.target.value)} placeholder="What should change? (optional, the agent will replan)" />
          <button className="btn primary" type="submit">Send</button>
          <button className="btn ghost" type="button" onClick={() => setRejecting(false)}>Cancel</button>
        </form>
      )}
      {result?.status === 'rejected' && <p className="muted small">{result.message}</p>}
    </div>
  )
}
