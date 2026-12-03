// Mirrors backend/app/schemas.py. Keep the two in sync (see API_CONTRACT.md).

export type Transport = 'driving' | 'transit' | 'walking'

export interface TripPreferences {
  area: string
  date: string // YYYY-MM-DD
  start_time: string // HH:MM
  end_time: string
  budget: number // per person, USD
  party_size: number
  vibes: string[]
  food_prefs: string[]
  transport: Transport
  notes: string
}

export interface Place {
  id: string
  name: string
  category: 'activity' | 'food'
  subcategory: string
  description: string
  address: string
  lat: number
  lng: number
  price_level: number
  est_cost: number
  duration_min: number
  indoor: boolean
  hours?: { open: string; close: string } | null
  tags: string[]
  vibes: string[]
  cuisine: string[]
  dietary: string[]
  meals: string[]
  booking_required: boolean
  url: string
}

export interface SearchResult extends Place {
  score: number
  match_reasons: string[]
}

export interface SearchResponse {
  results: SearchResult[]
  engine: string
  took_ms: number
  query_text: string
}

export interface Weather {
  condition: string
  summary: string
  high_f: number
  low_f: number
  precip_chance: number
}

export interface Travel {
  minutes: number
  mode: string
  distance_mi: number
}

export interface Stop {
  id: string
  place: Place
  start: string
  end: string
  travel_from_prev?: Travel | null
  est_cost: number
  notes: string
  booking_url: string
}

export interface Itinerary {
  plan_id: string
  version: number
  date: string
  area: string
  weather?: Weather | null
  stops: Stop[]
  total_cost: number
  budget: number
  party_size: number
  warnings: string[]
  summary: string
  status: 'draft' | 'approved' | 'rejected'
}

export type ReplanTrigger =
  | { type: 'weather'; details: { condition: string } }
  | { type: 'running_late'; details: { minutes: number } }
  | { type: 'closed'; details: { stop_id: string } }
  | { type: 'custom'; details: { message: string } }

export interface CalendarEvent {
  stop_id: string
  title: string
  start: string
  end: string
  location: string
  google_calendar_url: string
}

export interface ApproveResponse {
  plan_id: string
  status: 'approved' | 'rejected'
  calendar_events: CalendarEvent[]
  ics_url: string
  message: string
}

export interface GuardrailResponse {
  blocked: boolean
  guardrail: string
  message: string
  safe_alternative: string
}

// ---- Streamed agent events (NDJSON from /api/plan and /api/replan) ----
export type AgentEvent =
  | { type: 'status'; message: string; ts?: number }
  | { type: 'thought'; message: string; ts?: number }
  | { type: 'tool_call'; id: string; tool: string; input: Record<string, unknown>; ts?: number }
  | { type: 'tool_result'; id: string; tool: string; output: unknown; summary: string; latency_ms?: number; ts?: number }
  | { type: 'guardrail'; id?: string; name: string; action: 'blocked' | 'passed' | 'paused'; message: string; safe_alternative?: string; ts?: number }
  | { type: 'itinerary'; itinerary: Itinerary; ts?: number }
  | { type: 'done'; stats?: Record<string, number>; trace_url?: string; ts?: number }
  | { type: 'error'; message: string; ts?: number }
