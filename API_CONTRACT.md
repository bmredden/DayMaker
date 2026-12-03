# DayMaker API Contract

This is the agreement between the web app (frontend) and the Phase 1 / Phase 2 code.
The backend currently serves **mock** responses that follow this contract exactly, so the
app runs and demos today. When your real code returns the same shapes, the frontend
works with no changes.

- Source of truth for the shapes: `backend/app/schemas.py` (Pydantic). The frontend mirrors it in `frontend/src/types.ts`.
- If you need to change a field, change it in **both** files and tell Bentley.
- Mock vs. real is switched with the env var `DAYMAKER_MOCK` (`1` = mock, the default; `0` = real).

| Endpoint | Who implements it | Where |
|---|---|---|
| `POST /api/search` | **Phase 1** (Andrew, Joshua) | `backend/app/phase1.py` → `real_search()` |
| `POST /api/plan` (stream) | **Phase 2** (Teagan, Dallen, Carson) | `backend/app/phase2.py` → `real_plan_day()` |
| `POST /api/replan` (stream) | **Phase 2** | `backend/app/phase2.py` → `real_replan()` |
| `POST /api/approve` | Web app (done). Phase 2 may swap in the real Google Calendar API | `backend/app/calendar_utils.py` |
| `POST /api/book` | Web app (done). Always blocked by guardrail | `backend/app/guardrails.py` |
| `GET /api/guardrails/log` | Web app (done). Evidence for the presentation | `backend/app/main.py` |

---

## Shared input: `TripPreferences`

Sent to `/api/search` and `/api/plan`, and inside `/api/replan`.

```json
{
  "area": "Salt Lake City, UT",
  "date": "2026-12-05",
  "start_time": "09:00",
  "end_time": "21:00",
  "budget": 100,
  "party_size": 2,
  "vibes": ["relaxed", "cultural"],
  "food_prefs": ["vegetarian", "mexican"],
  "transport": "driving",
  "notes": "we love views and want to avoid crowds"
}
```

- `budget` is **per person**, in USD, for the whole day.
- `transport` is one of `driving`, `transit`, `walking`.
- `vibes` and `food_prefs` come from fixed chip lists in the UI (see `PreferencesForm.tsx`), but treat them as free text.

---

## Phase 1: `POST /api/search`

**Returns** `SearchResponse`:

```json
{
  "results": [
    {
      "id": "red-butte",
      "name": "Red Butte Garden",
      "category": "activity",
      "subcategory": "Botanical Garden",
      "description": "Botanical garden and arboretum in the foothills...",
      "address": "300 Wakara Way, Salt Lake City, UT",
      "lat": 40.7666, "lng": -111.8248,
      "price_level": 2,
      "est_cost": 18,
      "duration_min": 90,
      "indoor": false,
      "hours": {"open": "09:00", "close": "19:00"},
      "tags": ["gardens", "flowers"],
      "vibes": ["relaxed", "romantic", "nature"],
      "cuisine": [], "dietary": [], "meals": [],
      "booking_required": false,
      "url": "",
      "score": 0.84,
      "match_reasons": ["Matches vibe: relaxed"]
    }
  ],
  "engine": "semantic",
  "took_ms": 42,
  "query_text": "Day trip in Salt Lake City, UT. vibe: relaxed..."
}
```

Notes:
- `category` must be `"activity"` or `"food"` (the UI colors them differently).
- `lat`/`lng` are required (the map uses them).
- `score` should be 0 to 1. `match_reasons` are short strings shown as chips ("why this matched"). They are optional but help the demo a lot.
- Food places should set `meals` (`breakfast`, `lunch`, `dinner`, `dessert`) and `cuisine` / `dietary` where known.
- The mock dataset is in `backend/app/mock/slc_places.json` (40 SLC places). Feel free to use it as a starting point for your embeddings. Prices, hours, and coordinates are approximate.

---

## Phase 2: `POST /api/plan` and `POST /api/replan` (streamed)

Both return a **stream of newline-delimited JSON** (`application/x-ndjson`): one event per line, sent as the agent works. Write each one as a Python async generator that `yield`s dicts; `main.py` handles the streaming.

### Replan request body

```json
{
  "prefs": { "...TripPreferences..." },
  "itinerary": { "...the current Itinerary..." },
  "trigger": { "type": "weather", "details": { "condition": "rain" } }
}
```

| `trigger.type` | `details` | Sent when the user clicks |
|---|---|---|
| `weather` | `{"condition": "rain"}` | "Forecast turned to rain" |
| `running_late` | `{"minutes": 45}` | "Running late" |
| `closed` | `{"stop_id": "stop-3"}` | "Place is closed" |
| `custom` | `{"message": "make dinner vegetarian"}` | free-text box, or "Not quite" on the approval card |

### Event types

| type | fields | shown in UI as |
|---|---|---|
| `status` | `message` | bold status line |
| `thought` | `message` | italic reasoning step |
| `tool_call` | `id`, `tool`, `input` | tool row ("running…") |
| `tool_result` | `id` (same as the call), `tool`, `output`, `summary`, `latency_ms` | fills in that tool row with summary and latency; click it to see input/output JSON |
| `guardrail` | `name`, `action` (`blocked`, `passed`, `paused`), `message`, optional `id` (of the blocked tool call), optional `safe_alternative` | red / green / amber row |
| `itinerary` | `itinerary` (see below) | **required once**. Renders the plan, map, approval, and replan panels |
| `done` | `stats` (e.g. `tool_calls`, `total_ms`), optional `trace_url` | "Done in X s". `trace_url` becomes a **LangSmith trace** link |
| `error` | `message` | red error row and banner |

Tool icons exist for `get_weather`, `semantic_search`, `web_search`, `travel_time`; any other tool name gets a generic wrench icon.

### `Itinerary`

```json
{
  "plan_id": "plan_ab12cd34",
  "version": 1,
  "date": "2026-12-05",
  "area": "Salt Lake City, UT",
  "weather": {"condition": "sunny", "summary": "Clear and sunny all day", "high_f": 39, "low_f": 23, "precip_chance": 10},
  "stops": [
    {
      "id": "stop-1",
      "place": { "...Place (same as a search result, minus score/match_reasons)..." },
      "start": "09:00",
      "end": "09:40",
      "travel_from_prev": null,
      "est_cost": 10,
      "notes": "Breakfast",
      "booking_url": ""
    },
    {
      "id": "stop-2",
      "place": { "..." },
      "start": "09:50",
      "end": "10:50",
      "travel_from_prev": {"minutes": 10, "mode": "driving", "distance_mi": 2.0},
      "est_cost": 0,
      "notes": "",
      "booking_url": ""
    }
  ],
  "total_cost": 88,
  "budget": 100,
  "party_size": 2,
  "warnings": ["Rain likely: favored indoor activities."],
  "summary": "A relaxed, cultural day in Salt Lake City with 7 stops, about $88 per person.",
  "status": "draft"
}
```

- On replan, keep the same `plan_id` and increase `version`. The UI highlights stops whose `place.id` is new.
- `booking_url` is a link the **traveler** uses to book. The agent never books.
- Always return `status: "draft"`. Only `/api/approve` moves it to `approved`.

---

## Guardrails (already wired in)

`backend/app/guardrails.py` is deterministic middleware. Phase 2: run **every** tool call your agent chooses through `check_tool_call(tool_name)` before executing it, and emit a `guardrail` event when it blocks.

| Guardrail | Rule | Where it's shown |
|---|---|---|
| `no_purchases` | Any tool in `PURCHASE_TOOLS` (`purchase_tickets`, `checkout`, ...) is always blocked | Agent feed (red), and the "Have DayMaker buy tickets" button on ticketed stops, which calls `/api/book` and gets a 403 |
| `hitl_calendar_gate` | `create_calendar_events` is blocked until the traveler approves | Agent feed (amber "paused"), approval card, and `/api/calendar/{id}.ics` returns 403 for unapproved plans |
| `budget_cap` | Plan total must be at or under the budget | Agent feed (green/red) |

**Approval authority:** the traveler (the person whose calendar and money it is) approves the plan. No one else, and not the agent, can approve calendar writes. Purchases have no approver: they are never done.

`GET /api/guardrails/log` returns every guardrail event since the server started (blocked, passed, approved, rejected), which is useful evidence for the presentation.

---

## Approve: `POST /api/approve`

```json
{ "itinerary": { "..." }, "approved": true, "approver": "traveler", "feedback": "" }
```

Returns Google Calendar "add event" links for each stop and an `.ics` download URL. If `approved` is false, nothing is written, and the UI sends `feedback` to `/api/replan` as a `custom` trigger.
