import type {
  AgentEvent, AreaGroup, Decision, GuardrailResponse, ReplanTrigger, RSVPStatus, SearchResponse, ShareView,
  TripPreferences,
} from './types'

/** Turns a failed response into a sentence a traveler can read. */
async function errorText(res: Response): Promise<string> {
  const raw = await res.text().catch(() => '')
  try {
    const detail = (JSON.parse(raw) as { detail?: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail
        .map((d: { msg?: string }) => (d.msg ?? '').replace(/^Value error, /, ''))
        .filter(Boolean)
        .join(' ')
    }
  } catch { /* not JSON */ }
  return raw || `Request failed (${res.status})`
}

/** fetch, but a network failure says what probably happened. */
async function call(path: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init)
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new Error('Can’t reach the DayMaker server. Is the backend running on port 8000?')
  }
}

async function postJSON<T>(path: string, body: unknown): Promise<T> {
  const res = await call(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok && res.status !== 403) throw new Error(await errorText(res))
  return (await res.json().catch(() => ({}))) as T
}

/** Regions and areas Phase 1 covers, for the area dropdown. */
export const fetchAreas = async (): Promise<AreaGroup[]> => {
  const res = await fetch('/api/areas')
  if (!res.ok) throw new Error(`Request failed (${res.status})`)
  return res.json()
}

/** Phase 1: semantic search over local places. */
export const searchPlaces = (prefs: TripPreferences) => postJSON<SearchResponse>('/api/search', prefs)

/** Reads an NDJSON stream, calling onEvent for every agent event as it arrives. */
async function streamEvents(path: string, body: unknown, onEvent: (e: AgentEvent) => void, signal?: AbortSignal) {
  const res = await call(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) throw new Error(await errorText(res))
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

type OnEvent = (e: AgentEvent) => void

/** Phase 2: start a trip. Streams the agent's steps and ends paused for review. */
export const startTrip = (prefs: TripPreferences, onEvent: OnEvent, signal?: AbortSignal) =>
  streamEvents('/api/trips', prefs, onEvent, signal)

/** HITL #1: approve / revise / cancel the plan. */
export const reviewTrip = (tripId: string, action: 'approve' | 'revise' | 'cancel', feedback: string, onEvent: OnEvent, signal?: AbortSignal) =>
  streamEvents(`/api/trips/${tripId}/review`, { action, feedback }, onEvent, signal)

/** HITL #2: approve / reject each mock hold and the calendar add (same order as the requests). */
export const decideActions = (tripId: string, decisions: Decision[], onEvent: OnEvent, signal?: AbortSignal) =>
  streamEvents(`/api/trips/${tripId}/actions`, { decisions }, onEvent, signal)

/** Something changed: rain, running late, a closed stop, or a free-text request. */
export const replanTrip = (tripId: string, trigger: ReplanTrigger, onEvent: OnEvent, signal?: AbortSignal) =>
  streamEvents(`/api/trips/${tripId}/replan`, trigger, onEvent, signal)

/** Always blocked by the backend guardrail; used to show the guardrail working. */
export const attemptBooking = (plan_id: string, stop_id: string) =>
  postJSON<GuardrailResponse>('/api/book', { plan_id, stop_id })

// ---- Group sharing ----

async function strictJSON<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await call(path, init)
  if (!res.ok) throw new Error(await errorText(res))
  return (await res.json().catch(() => ({}))) as T
}

const jsonPost = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

/** Turn a booked trip into an invite link for the group. */
export const shareTrip = (tripId: string, organizer: string) =>
  strictJSON<ShareView>(`/api/trips/${tripId}/share`, jsonPost({ organizer }))

/** What an invitee sees when they open the link. */
export const fetchShare = (token: string) => strictJSON<ShareView>(`/api/shares/${encodeURIComponent(token)}`)

/** An invitee replies going / maybe / can't make it. */
export const sendRsvp = (token: string, name: string, status: RSVPStatus) =>
  strictJSON<ShareView>(`/api/shares/${encodeURIComponent(token)}/rsvp`, jsonPost({ name, status }))
