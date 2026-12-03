import type {
  AgentEvent, ApproveResponse, GuardrailResponse, Itinerary, ReplanTrigger, SearchResponse, TripPreferences,
} from './types'

async function postJSON<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok && res.status !== 403) {
    throw new Error((data as { detail?: string }).detail || `Request failed (${res.status})`)
  }
  return data as T
}

/** Phase 1: semantic search over local places. */
export const searchPlaces = (prefs: TripPreferences) => postJSON<SearchResponse>('/api/search', prefs)

/** Reads an NDJSON stream, calling onEvent for every agent event as it arrives. */
async function streamEvents(path: string, body: unknown, onEvent: (e: AgentEvent) => void, signal?: AbortSignal) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Request failed (${res.status})`)
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    let nl: number
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim()
      buf = buf.slice(nl + 1)
      if (line) onEvent(JSON.parse(line) as AgentEvent)
    }
  }
  if (buf.trim()) onEvent(JSON.parse(buf) as AgentEvent)
}

/** Phase 2: agent builds the itinerary, streaming its steps. */
export const streamPlan = (prefs: TripPreferences, onEvent: (e: AgentEvent) => void, signal?: AbortSignal) =>
  streamEvents('/api/plan', prefs, onEvent, signal)

/** Phase 2: agent replans after a change (weather, running late, closure, custom request). */
export const streamReplan = (
  prefs: TripPreferences, itinerary: Itinerary, trigger: ReplanTrigger,
  onEvent: (e: AgentEvent) => void, signal?: AbortSignal,
) => streamEvents('/api/replan', { prefs, itinerary, trigger }, onEvent, signal)

/** Human-in-the-loop gate: only after this succeeds are calendar events produced. */
export const approvePlan = (itinerary: Itinerary, approved: boolean, feedback = '') =>
  postJSON<ApproveResponse>('/api/approve', { itinerary, approved, approver: 'traveler', feedback })

/** Always blocked by the backend guardrail; used to show the guardrail working. */
export const attemptBooking = (plan_id: string, stop_id: string) =>
  postJSON<GuardrailResponse>('/api/book', { plan_id, stop_id })
