# DayMaker API Contract

This is the agreement between the web app (frontend) and the Phase 1 / Phase 2 code.
**Both phases are connected:** the backend calls the real code in `Final Project/phase1` and
`Final Project/phase2` and converts it to the shapes below. Mock versions that follow the
same contract are still available (no ML packages or Ollama needed).

- Source of truth for the shapes: `backend/app/schemas.py` (Pydantic). The frontend mirrors it in `frontend/src/types.ts`.
- If you need to change a field, change it in **both** files and tell Bentley.
- Mock vs. real is switched per phase: `DAYMAKER_PHASE1_MOCK=1` and `DAYMAKER_PHASE2_MOCK=1` turn the mocks on (both default to real).
- **Phase 1:** `backend/app/phase1.py` calls `Final Project/phase1/search.py:search_places()`. Phase 1's code is not modified.
- **Phase 2:** `backend/app/phase2_real.py` runs the LangGraph `trip_graph` in `Final Project/phase2/planner.py`, one thread per trip, and pauses/resumes it at Phase 2's two approval interrupts. Phase 2 needs Ollama running with `qwen3:4b` (or another `PLANNER_MODEL`).

| Endpoint | Who implements it | Where |
|---|---|---|
| `GET /api/areas` | Web app (done). Regions and areas from Phase 1's data, for the dropdown | `backend/app/phase1.py` → `list_areas()` |
| `POST /api/search` | **Phase 1** (Andrew, Joshua). Connected | `backend/app/phase1.py` → `real_search()` |
| `POST /api/trips` (stream) | **Phase 2** (Teagan, Dallen, Carson). Connected | `backend/app/phase2_real.py` → `start()` |
| `POST /api/trips/{id}/review` (stream) | Phase 2 approval #1 (approve / revise / cancel) | `phase2_real.py` → `review()` |
| `POST /api/trips/{id}/actions` (stream) | Phase 2 approval #2 (each mock hold + calendar) | `phase2_real.py` → `decide()` |
| `POST /api/trips/{id}/replan` (stream) | Rain / running late / closed / custom | `phase2_real.py` → `replan()` |
| `GET /api/calendar/{plan_id}.ics` | Web app. Only works after the calendar add was approved (403 before) | `backend/app/main.py` |
| `POST /api/book` | Web app (done). Always blocked by guardrail | `backend/app/guardrails.py` |
| `GET /api/guardrails/log` | Web app (done). Evidence for the presentation | `backend/app/main.py` |

---

## Shared input: `TripPreferences`

Sent to `/api/search` and `/api/trips`.

```json
{
  "area": "Salt Lake County",
  "date": "2026-12-05",
  "start_time": "09:00",
  "end_time": "21:00",
  "budget": 100,
  "party_size": 2,
  "vibes": ["relaxed", "cultural"],
  "food_prefs": ["vegetarian", "mexican"],
  "transport": "driving",
  "notes": "we love views and want to avoid crowds",
  "kids": false,
  "indoor_only": false
}
```

- `area` is `"Anywhere"`, a region (`"Utah County"`, `"Salt Lake County"`, `"Wasatch Back"`), or one area from `GET /api/areas` (e.g. `"Park City"`). Phase 1 filters exact areas itself; regions are filtered by the adapter after the search.
- `kids` and `indoor_only` pass straight through to Phase 1's filters.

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
- Real results also include `area`, `region`, `kid_friendly`, `hotel_partner`, `semantic_score` and `keyword_score`, and the response includes `filtered_out` (Phase 1's hard-filter drop counts, shown on the Discover tab as guardrail evidence).
- Activities are ranked against the vibe and food against the food preference, so their scores aren't comparable. The list interleaves them by rank (2 activities, then 1 food).
- Phase 1's budget is a cap per stop; the app's is per person for the whole day. The adapter passes the day budget as the per-stop cap, and the planner enforces the day total.

---

## Phase 2: trip sessions (streamed)

Phase 2 pauses twice for the traveler, so a plan is a **trip session** with a `trip_id`. Every trip
endpoint returns a **stream of newline-delimited JSON** (`application/x-ndjson`), one event per line,
and ends either paused (`awaiting`), finished (`booking`, `cancelled`) or with an `error`.

```
POST /api/trips                    body: TripPreferences          -> ... itinerary, awaiting{stage:"review"}
POST /api/trips/{id}/review        {"action": "approve"|"revise"|"cancel", "feedback": "..."}
                                   approve -> awaiting{stage:"actions", requests:[...]}
                                   revise  -> replans -> itinerary, awaiting{stage:"review"}
POST /api/trips/{id}/actions       {"decisions": [{"type": "approve"|"reject", "message": ""}, ...]}   (one per request, same order)
                                   -> booking{holds, calendar_events, ics_url}  (or another awaiting{stage:"actions"})
POST /api/trips/{id}/replan        ReplanTrigger (below), allowed at stage "review" or after booking
                                   -> itinerary, awaiting{stage:"review"}
```

Rules the backend enforces (all error bodies are `{"detail": "<sentence the UI shows as-is>"}`):
- **422** for bad `TripPreferences`: a past date or one more than a year out, times not in `HH:MM`, a day shorter than 2 hours, `party_size` outside 1-20, `budget` outside 0-5000.
- **404** for an unknown trip (trips live in memory, so a backend restart expires them).
- **409** while a step for that trip is still running (one step at a time), when the step doesn't match the trip's stage, or when approving a plan with no stops.
- If a step errors out or the connection drops before it pauses, the trip's stage becomes `failed` and every later step gets 409. The UI then offers "Start over".

How it maps onto Phase 2's graph (`planner.py`):
- `review` resumes the `human_review` interrupt with `{"action", "feedback"}`.
- `actions` resumes the booking agent's `HumanInTheLoopMiddleware` interrupt with `{"decisions": [...]}`.
- `replan` with rain / running late / closed sets `state["disruption"]` and routes the thread to Phase 2's own `check_conditions` node (`{"type": "rain", "from_hour"}`, `{"type": "late", "minutes"}`, `{"type": "closed", "name"}`). `custom` is a `revise` with that message.

### Replan trigger body

```json
{ "type": "weather", "details": { "condition": "rain" } }
```

| `type` | `details` | Sent when the user clicks |
|---|---|---|
| `weather` | `{"condition": "rain"}` | "Forecast turned to rain" |
| `running_late` | `{"minutes": 45}` | "Running late" |
| `closed` | `{"stop_id": "stop-3"}` | "Place is closed" |
| `custom` | `{"message": "make dinner vegetarian"}` | free-text box, or "Revise" on the approval card |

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
| `session` | `trip_id`, `engine` | first event of `POST /api/trips` |
| `awaiting` | `trip_id`, `stage` (`review` or `actions`), `requests` (for `actions`: `[{id, tool, args, description, allowed}]`) | shows approval step 1 or 2 |
| `booking` | `holds` (`[{code, stop, time, party_size}]`), `calendar_events`, `ics_url`, `report` | final "Your day is set" card |
| `cancelled` | `message` | traveler cancelled; nothing booked |

Tool icons exist for `get_weather`, `semantic_search`, `web_search`, `travel_time`; any other tool name gets a generic wrench icon.
With real Phase 2, the feed is built from each graph node's update: `gather_context` → geocode / weather / Phase 1 search rows, `plan` → `llm_plan` (with latency), `schedule` → `travel_time` rows, `validate` → `plan_validator` guardrail, `research` → `web_search` rows, `book_and_schedule` → `mock_book` / calendar rows, plus each node's decision-log line.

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
- Itineraries are always `status: "draft"` until the traveler approves the calendar add in step 2.
- Real Phase 2's `total_cost` is for the whole party; the adapter divides by party size so the UI always shows per person.

---

## Guardrails and approvals

| Guardrail | Where it lives | Rule | Where it's shown |
|---|---|---|---|
| `plan_validator` | Phase 2 `validate` node | Hours, closures, rain vs. outdoor stops, end time and budget are checked in code; failures send the plan back to the LLM | Feed (green/red) |
| `hitl_plan_review` | Phase 2 `human_review` interrupt | Nothing is booked or calendared until the traveler approves the plan | Feed (amber), approval step 1 |
| `hitl_booking` | Phase 2 `HumanInTheLoopMiddleware` | Each mock hold and the calendar add needs the traveler's approve/reject | Feed (amber/green/red), approval step 2 |
| `no_purchase` | Phase 2 `NoPurchaseGuardrail` | Tools off the allowlist, payment-like arguments and card numbers are blocked even after approval | Feed (red) if it fires |
| `no_purchases` | Web app `guardrails.py` | The "Have DayMaker buy tickets" button calls `/api/book`, which always returns 403 | Red note on the stop |
| `.ics` gate | Web app `main.py` | `/api/calendar/{id}.ics` returns 403 until the calendar add was approved | Download button only appears after approval |

**Approval authority:** the traveler (the person whose day, calendar and money it is) approves the plan, each mock hold and the calendar add. Not the agent. Purchases have no approver: they are never done.

`GET /api/guardrails/log` returns every guardrail event since the server started (blocked, passed, paused, approved, rejected), which is useful evidence for the presentation.
