import { useState } from 'react'
import {
  CalendarCheck, CalendarPlus, Check, Download, RotateCcw, ShieldCheck, ThumbsDown, Ticket, UserCheck, X, XCircle, CalendarDays,
} from 'lucide-react'
import type { ActionRequest, BookingResult, Decision, TripStage } from '../types'
import { fmtTime } from '../format'
import SharePanel from './SharePanel'

interface Props {
  stage: TripStage
  busy: boolean
  tripId: string | null
  version: number
  stopCount: number
  onRestart: () => void
  requests: ActionRequest[]
  booking: BookingResult | null
  cancelledMessage: string
  onReview: (action: 'approve' | 'revise' | 'cancel', feedback?: string) => void
  onDecide: (decisions: Decision[]) => void
}

/** Step 1: approve / revise / cancel the plan. */
function ReviewStep({ busy, stopCount, onReview }: Pick<Props, 'busy' | 'stopCount' | 'onReview'>) {
  const [revising, setRevising] = useState(false)
  const [feedback, setFeedback] = useState('')
  return (
    <div className="card approval">
      <div className="gate">
        <ShieldCheck size={20} />
        <div>
          <b>Step 1 of 2: approve the plan</b>
          <p className="muted small">
            Nothing is booked or added to your calendar until you approve. DayMaker never buys anything.
          </p>
        </div>
      </div>
      {stopCount === 0 && (
        <p className="error-text small">
          No stops fit this day, so there's nothing to approve. Revise it, or start over with a longer day or a bigger budget.
        </p>
      )}
      {!revising ? (
        <div className="approval-actions">
          <button className="btn primary" disabled={busy || stopCount === 0} onClick={() => onReview('approve')}>
            <UserCheck size={16} /> Approve plan
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => setRevising(true)}>
            <ThumbsDown size={16} /> Revise
          </button>
          <button className="btn ghost" disabled={busy} onClick={() => onReview('cancel')}>
            <XCircle size={16} /> Cancel
          </button>
        </div>
      ) : (
        <form
          className="ask"
          onSubmit={(e) => {
            e.preventDefault()
            if (!feedback.trim()) return
            onReview('revise', feedback.trim())
            setRevising(false)
            setFeedback('')
          }}
        >
          <input autoFocus value={feedback} onChange={(e) => setFeedback(e.target.value)} placeholder="What should change? The agent will replan." />
          <button className="btn primary" type="submit" disabled={!feedback.trim()}>Send</button>
          <button className="btn ghost" type="button" onClick={() => setRevising(false)}>Back</button>
        </form>
      )}
    </div>
  )
}

/** Step 2: approve / reject each mock hold and the calendar add. */
function ActionsStep({ busy, requests, onDecide }: Pick<Props, 'busy' | 'requests' | 'onDecide'>) {
  const [choice, setChoice] = useState<Record<string, 'approve' | 'reject'>>(
    () => Object.fromEntries(requests.map((r) => [r.id, 'approve'])),
  )
  return (
    <div className="card approval">
      <div className="gate">
        <ShieldCheck size={20} />
        <div>
          <b>Step 2 of 2: confirm each action</b>
          <p className="muted small">The booking agent is paused. Holds are mock reservations: no payment is taken.</p>
        </div>
      </div>
      <ul className="action-list">
        {requests.map((r) => {
          const Icon = r.tool === 'mock_book' ? Ticket : CalendarDays
          const label = r.tool === 'mock_book'
            ? `Mock hold: ${String(r.args.stop_name ?? '')}${r.args.party_size ? ` for ${r.args.party_size}` : ''}`
            : 'Add the itinerary to your calendar'
          return (
            <li key={r.id} className={choice[r.id] === 'reject' ? 'rejected' : ''}>
              <Icon size={16} className="ficon" />
              <div className="action-text">
                <b>{label}</b>
                <span className="muted small">{r.description}</span>
              </div>
              <div className="seg small">
                <button type="button" className={choice[r.id] === 'approve' ? 'on' : ''} onClick={() => setChoice({ ...choice, [r.id]: 'approve' })}>
                  <Check size={13} /> Approve
                </button>
                <button type="button" className={choice[r.id] === 'reject' ? 'on' : ''} onClick={() => setChoice({ ...choice, [r.id]: 'reject' })}>
                  <X size={13} /> Reject
                </button>
              </div>
            </li>
          )
        })}
      </ul>
      <button
        className="btn primary"
        disabled={busy}
        onClick={() => onDecide(requests.map((r) => ({ type: choice[r.id] ?? 'approve' })))}
      >
        <UserCheck size={16} /> Confirm choices
      </button>
    </div>
  )
}

function BookedStep({ booking, tripId, version }: { booking: BookingResult; tripId: string | null; version: number }) {
  return (
    <div className="card approval done">
      <h2 className="card-title"><CalendarCheck size={18} /> Your day is set</h2>
      <p className="muted small">Nothing was purchased. Pay for anything at the venue or on its website.</p>
      {booking.holds.length > 0 && (
        <>
          <h3 className="sub-title">Mock reservation holds</h3>
          <ul className="cal-list">
            {booking.holds.map((h) => (
              <li key={h.code}>
                <span><b>{fmtTime(h.time)}</b> {h.stop} · party of {h.party_size}</span>
                <code>{h.code}</code>
              </li>
            ))}
          </ul>
        </>
      )}
      {booking.calendar_events.length > 0 ? (
        <>
          <h3 className="sub-title">Calendar</h3>
          <ul className="cal-list">
            {booking.calendar_events.map((e) => (
              <li key={e.stop_id}>
                <span><b>{fmtTime(e.start.slice(11, 16))}</b> {e.title}</span>
                <a className="btn ghost sm" href={e.google_calendar_url} target="_blank" rel="noreferrer">
                  <CalendarPlus size={14} /> Google Calendar
                </a>
              </li>
            ))}
          </ul>
          {booking.ics_url && (
            <a className="btn primary" href={booking.ics_url}>
              <Download size={16} /> Download all (.ics)
            </a>
          )}
        </>
      ) : (
        <p className="muted small">The calendar add was not approved, so nothing was added.</p>
      )}
      {tripId && <SharePanel tripId={tripId} version={version} />}
    </div>
  )
}

export default function ApprovalPanel(props: Props) {
  const { stage, busy, tripId, version, stopCount, requests, booking, cancelledMessage, onReview, onDecide, onRestart } = props
  if (stage === 'review') return <ReviewStep busy={busy} stopCount={stopCount} onReview={onReview} />
  if (stage === 'actions') return <ActionsStep key={requests.map((r) => r.id).join()} busy={busy} requests={requests} onDecide={onDecide} />
  if (stage === 'booked' && booking) return <BookedStep booking={booking} tripId={tripId} version={version} />
  if (stage === 'failed') {
    return (
      <div className="card approval">
        <div className="gate">
          <XCircle size={20} />
          <div>
            <b>This trip stopped</b>
            <p className="muted small">The agent couldn't finish that step, so this plan can't continue. Nothing was purchased. Start a fresh plan with the same settings.</p>
          </div>
        </div>
        <button className="btn primary" disabled={busy} onClick={onRestart}><RotateCcw size={16} /> Start over</button>
      </div>
    )
  }
  if (stage === 'cancelled') return <div className="card approval"><p className="muted">{cancelledMessage}</p></div>
  return null
}
