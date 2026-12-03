import { useEffect, useMemo, useRef, useState } from 'react'
import { Compass, Sparkles, Search, FlaskConical } from 'lucide-react'
import PreferencesForm from './components/PreferencesForm'
import DiscoverResults from './components/DiscoverResults'
import ItineraryView from './components/ItineraryView'
import AgentFeed from './components/AgentFeed'
import ReplanPanel from './components/ReplanPanel'
import ApprovalPanel from './components/ApprovalPanel'
import TripMap, { type MapPoint } from './components/TripMap'
import { decideActions, replanTrip, reviewTrip, searchPlaces, startTrip } from './api'
import { nextSaturday } from './format'
import type {
  ActionRequest, AgentEvent, BookingResult, Decision, Itinerary, ReplanTrigger, SearchResponse, TripPreferences, TripStage,
} from './types'

type Mode = 'discover' | 'plan'

const DEFAULT_PREFS: TripPreferences = {
  area: 'Anywhere',
  date: nextSaturday(),
  start_time: '09:00',
  end_time: '21:00',
  budget: 100,
  party_size: 2,
  vibes: ['relaxed', 'cultural'],
  food_prefs: [],
  transport: 'driving',
  notes: '',
  kids: false,
  indoor_only: false,
}

export default function App() {
  const [mode, setMode] = useState<Mode>('plan')
  const [prefs, setPrefs] = useState<TripPreferences>(DEFAULT_PREFS)
  const [health, setHealth] = useState<{ phase1_mock: boolean; phase2_mock: boolean } | null | undefined>(undefined)

  // Phase 1
  const [search, setSearch] = useState<SearchResponse | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchErr, setSearchErr] = useState<string | null>(null)

  // Phase 2 (a trip session that pauses twice for the traveler)
  const [events, setEvents] = useState<AgentEvent[]>([])
  const [itinerary, setItinerary] = useState<Itinerary | null>(null)
  const [newStopIds, setNewStopIds] = useState<Set<string>>(new Set())
  const [running, setRunning] = useState(false)
  const [planErr, setPlanErr] = useState<string | null>(null)
  const [tripId, setTripId] = useState<string | null>(null)
  const [stage, setStage] = useState<TripStage>('idle')
  const [requests, setRequests] = useState<ActionRequest[]>([])
  const [booking, setBooking] = useState<BookingResult | null>(null)
  const [cancelled, setCancelled] = useState('')
  const [activeStop, setActiveStop] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const itinRef = useRef<Itinerary | null>(null)

  // Re-check the backend every 15 s so "Backend offline" clears (or appears) on its own.
  useEffect(() => {
    const check = () =>
      fetch('/api/health')
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then(setHealth)
        .catch(() => setHealth(null))
    check()
    const id = window.setInterval(check, 15000)
    return () => window.clearInterval(id)
  }, [])

  async function runSearch() {
    setSearching(true)
    setSearchErr(null)
    try {
      setSearch(await searchPlaces(prefs))
    } catch (e) {
      setSearchErr(`Search failed: ${(e as Error).message}. Is the backend running on port 8000?`)
    } finally {
      setSearching(false)
    }
  }

  /** Runs one streamed step of the trip and updates state from its events. */
  async function runStep(step: (onEvent: (e: AgentEvent) => void, signal: AbortSignal) => Promise<void>) {
    abortRef.current?.abort()
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setRunning(true)
    setStage('running')
    setPlanErr(null)
    const before = itinRef.current
    let paused = false
    let failed = false
    try {
      await step((ev) => {
        setEvents((list) => [...list, ev])
        switch (ev.type) {
          case 'session':
            setTripId(ev.trip_id)
            break
          case 'itinerary': {
            const oldIds = new Set(before?.stops.map((s) => s.place.id) ?? [])
            itinRef.current = ev.itinerary
            setItinerary(ev.itinerary)
            setNewStopIds(before ? new Set(ev.itinerary.stops.map((s) => s.place.id).filter((id) => !oldIds.has(id))) : new Set())
            break
          }
          case 'awaiting':
            paused = true
            setStage(ev.stage)
            setRequests(ev.requests ?? [])
            break
          case 'booking':
            paused = true
            setBooking(ev)
            setStage('booked')
            if (ev.calendar_events.length && itinRef.current) {
              itinRef.current = { ...itinRef.current, status: 'approved' }
              setItinerary(itinRef.current)
            }
            break
          case 'cancelled':
            paused = true
            setCancelled(ev.message)
            setStage('cancelled')
            break
          case 'error':
            failed = true
            setPlanErr(ev.message)
            break
        }
      }, ctrl.signal)
    } catch (e) {
      if ((e as Error).name !== 'AbortError') {
        failed = true
        setPlanErr((e as Error).message)
      }
    } finally {
      setRunning(false)
      // A failed step can't be resumed: offer a fresh start instead of buttons that no longer work.
      if (failed && !paused) setStage(itinRef.current ? 'failed' : 'idle')
      else if (!paused) setStage((s) => (s === 'running' ? (itinRef.current ? 'review' : 'idle') : s))
    }
  }

  function runPlan() {
    setPlanErr(null)
    setEvents([])
    setItinerary(null)
    itinRef.current = null
    setBooking(null)
    setTripId(null)
    runStep((on, sig) => startTrip(prefs, on, sig))
  }

  function review(action: 'approve' | 'revise' | 'cancel', feedback = '') {
    if (tripId) runStep((on, sig) => reviewTrip(tripId, action, feedback, on, sig))
  }

  function decide(decisions: Decision[]) {
    if (tripId) runStep((on, sig) => decideActions(tripId, decisions, on, sig))
  }

  function runReplan(trigger: ReplanTrigger) {
    if (!tripId) return
    setBooking(null)
    runStep((on, sig) => replanTrip(tripId, trigger, on, sig))
  }

  const stopPoints: MapPoint[] = useMemo(
    () =>
      (itinerary?.stops ?? []).map((s, i) => ({
        id: s.id, lat: s.place.lat, lng: s.place.lng, label: String(i + 1), title: s.place.name, subtitle: s.place.subcategory, kind: s.place.category,
      })),
    [itinerary],
  )

  const mock = health && (health.phase1_mock || health.phase2_mock)

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <div className="logo"><Compass size={20} /></div>
          <div>
            <h1>DayMaker</h1>
            <p>Your whole day, planned in minutes</p>
          </div>
        </div>
        <nav className="tabs" aria-label="Mode">
          <button className={mode === 'discover' ? 'on' : ''} onClick={() => setMode('discover')}>
            <Search size={15} /> Discover <span className="phase">Phase 1</span>
          </button>
          <button className={mode === 'plan' ? 'on' : ''} onClick={() => setMode('plan')}>
            <Sparkles size={15} /> Plan my day <span className="phase">Phase 2</span>
          </button>
        </nav>
        {mock && (
          <span className="mock-pill" title="Mock responses are on for this phase. See README for the DAYMAKER_PHASE1_MOCK / DAYMAKER_PHASE2_MOCK switches.">
            <FlaskConical size={13} /> {health!.phase1_mock && health!.phase2_mock ? 'Mock data' : health!.phase2_mock ? 'Phase 2 is mock' : 'Phase 1 is mock'}
          </span>
        )}
        {health === null && <span className="mock-pill bad">Backend offline</span>}
      </header>

      <div className="layout">
        <aside className="sidebar">
          <PreferencesForm prefs={prefs} onChange={setPrefs} mode={mode} busy={mode === 'discover' ? searching : running} onSubmit={mode === 'discover' ? runSearch : runPlan} />
        </aside>

        <main className="main">
          {mode === 'discover' ? (
            <DiscoverResults data={search} busy={searching} error={searchErr} />
          ) : (
            <div className="plan-grid">
              <section className="plan-left">
                {planErr && <div className="card error-text">{planErr}</div>}
                {!itinerary && !running && events.length === 0 && (
                  <div className="card empty">
                    <h3>Phase 2: Plan my day</h3>
                    <p className="muted">
                      Press <b>Plan my day</b>. The agent checks the weather, searches for places that match, works out travel
                      times, checks hours on the web, and builds a full itinerary. You approve the plan, then each mock reservation
                      hold and the calendar add. It never buys anything.
                    </p>
                  </div>
                )}
                {!itinerary && running && (
                  <div className="card empty">
                    <div className="spinner" /> The agent is building your day…
                    {health && !health.phase2_mock && <p className="muted small">With the local model this usually takes 1–3 minutes.</p>}
                  </div>
                )}
                {itinerary && (
                  <>
                    <ItineraryView itinerary={itinerary} activeId={activeStop} onSelect={setActiveStop} newStopIds={newStopIds} />
                    {running && (
                      <div className="card working">
                        <div className="spinner" />
                        <span>The agent is working. Follow along in the activity feed.</span>
                      </div>
                    )}
                    <ApprovalPanel stage={stage} busy={running} tripId={tripId} version={itinerary?.version ?? 0} stopCount={itinerary.stops.length} onRestart={runPlan} requests={requests} booking={booking} cancelledMessage={cancelled} onReview={review} onDecide={decide} />
                    {(stage === 'review' || stage === 'booked') && (
                      <ReplanPanel key={`${itinerary.plan_id}-${itinerary.version}`} itinerary={itinerary} busy={running} onReplan={runReplan} />
                    )}
                  </>
                )}
              </section>
              <section className="plan-right">
                {stopPoints.length > 0 && (
                  <div className="card pad-sm">
                    <TripMap points={stopPoints} route activeId={activeStop} onSelect={setActiveStop} height={300} />
                  </div>
                )}
                <AgentFeed events={events} running={running} />
              </section>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}
