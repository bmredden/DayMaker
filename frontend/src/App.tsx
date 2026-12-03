import { useEffect, useMemo, useRef, useState } from 'react'
import { Compass, Sparkles, Search, FlaskConical } from 'lucide-react'
import PreferencesForm from './components/PreferencesForm'
import DiscoverResults from './components/DiscoverResults'
import ItineraryView from './components/ItineraryView'
import AgentFeed from './components/AgentFeed'
import ReplanPanel from './components/ReplanPanel'
import ApprovalPanel from './components/ApprovalPanel'
import TripMap, { type MapPoint } from './components/TripMap'
import { approvePlan, searchPlaces, streamPlan, streamReplan } from './api'
import { nextSaturday } from './format'
import type { AgentEvent, ApproveResponse, Itinerary, ReplanTrigger, SearchResponse, TripPreferences } from './types'

type Mode = 'discover' | 'plan'

const DEFAULT_PREFS: TripPreferences = {
  area: 'Salt Lake City, UT',
  date: nextSaturday(),
  start_time: '09:00',
  end_time: '21:00',
  budget: 100,
  party_size: 2,
  vibes: ['relaxed', 'cultural'],
  food_prefs: [],
  transport: 'driving',
  notes: '',
}

export default function App() {
  const [mode, setMode] = useState<Mode>('plan')
  const [prefs, setPrefs] = useState<TripPreferences>(DEFAULT_PREFS)
  const [health, setHealth] = useState<{ phase1_mock: boolean; phase2_mock: boolean } | null>(null)

  // Phase 1
  const [search, setSearch] = useState<SearchResponse | null>(null)
  const [searching, setSearching] = useState(false)
  const [searchErr, setSearchErr] = useState<string | null>(null)

  // Phase 2
  const [events, setEvents] = useState<AgentEvent[]>([])
  const [itinerary, setItinerary] = useState<Itinerary | null>(null)
  const [newStopIds, setNewStopIds] = useState<Set<string>>(new Set())
  const [running, setRunning] = useState(false)
  const [planErr, setPlanErr] = useState<string | null>(null)
  const [approval, setApproval] = useState<ApproveResponse | null>(null)
  const [approving, setApproving] = useState(false)
  const [activeStop, setActiveStop] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    fetch('/api/health').then((r) => r.json()).then(setHealth).catch(() => setHealth(null))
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

  async function runAgent(start: (onEvent: (e: AgentEvent) => void, signal: AbortSignal) => Promise<void>, previous: Itinerary | null) {
    abortRef.current?.abort()
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setRunning(true)
    setPlanErr(null)
    setApproval(null)
    const oldIds = new Set(previous?.stops.map((s) => s.place.id) ?? [])
    try {
      await start((ev) => {
        setEvents((list) => [...list, ev])
        if (ev.type === 'itinerary') {
          setItinerary(ev.itinerary)
          setNewStopIds(previous ? new Set(ev.itinerary.stops.map((s) => s.place.id).filter((id) => !oldIds.has(id))) : new Set())
        }
        if (ev.type === 'error') setPlanErr(ev.message)
      }, ctrl.signal)
    } catch (e) {
      if ((e as Error).name !== 'AbortError') setPlanErr(`Agent failed: ${(e as Error).message}. Is the backend running on port 8000?`)
    } finally {
      setRunning(false)
    }
  }

  function runPlan() {
    setEvents([])
    setItinerary(null)
    runAgent((on, sig) => streamPlan(prefs, on, sig), null)
  }

  function runReplan(trigger: ReplanTrigger) {
    if (!itinerary) return
    const current = itinerary
    runAgent((on, sig) => streamReplan(prefs, current, trigger, on, sig), current)
  }

  async function approve() {
    if (!itinerary) return
    setApproving(true)
    try {
      const res = await approvePlan(itinerary, true)
      setApproval(res)
      setItinerary({ ...itinerary, status: 'approved' })
    } catch (e) {
      setPlanErr((e as Error).message)
    } finally {
      setApproving(false)
    }
  }

  async function reject(feedback: string) {
    if (!itinerary) return
    const res = await approvePlan(itinerary, false, feedback).catch(() => null)
    setApproval(res)
    if (feedback) runReplan({ type: 'custom', details: { message: feedback } })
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
          <span className="mock-pill" title="Backend is serving mock Phase 1/2 responses. Set DAYMAKER_MOCK=0 once the real engines are wired up.">
            <FlaskConical size={13} /> Mock data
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
                      Press <b>Plan my day</b>. The agent checks the weather, searches for places that match, verifies hours on the
                      web, works out travel times, and builds a full itinerary. You approve it before anything goes on your calendar,
                      and it never buys anything.
                    </p>
                  </div>
                )}
                {!itinerary && running && <div className="card empty"><div className="spinner" /> The agent is building your day…</div>}
                {itinerary && (
                  <>
                    <ItineraryView itinerary={itinerary} activeId={activeStop} onSelect={setActiveStop} newStopIds={newStopIds} />
                    <ApprovalPanel itinerary={itinerary} busy={running || approving} result={approval} onApprove={approve} onReject={reject} />
                    <ReplanPanel key={`${itinerary.plan_id}-${itinerary.version}`} itinerary={itinerary} busy={running} onReplan={runReplan} />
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
