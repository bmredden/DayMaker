# Day Trip Planner — Phase 2

Phase 1 (`../phase1`) finds candidate activities with hybrid ChromaDB + BM25 search and hard filters.
Phase 2 turns them into a schedule that fits the real day: weather, travel time, hours and budget.
It asks a human before anything is booked or put on the calendar. It **never buys anything**, and it **replans** when conditions change.

![workflow](phase2_workflow.png)

## Run it

From the `Final Project` folder, using the shared virtual environment:

```bash
py -3.14 -m venv .venv                   # already created
.venv\Scripts\activate                  # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r phase1/requirements.txt -r phase2/requirements.txt
python phase1/search.py --rebuild        # builds Phase 1's ChromaDB index once
ollama pull qwen3:4b                     # same local model as the labs

cd phase2

python planner.py --area "Provo, UT" --date 2026-12-05 --budget 80 --party 2 \
                  --vibe "artsy, relaxed, scenic"

# demo the replan action (applied after the plan is booked):
python planner.py --date 2026-12-05 --simulate rain:13
python planner.py --date 2026-12-05 --simulate "closed:Cubby's"

python test_guardrail.py                 # no-purchase guardrail unit tests
```

`--auto` auto-approves every human step. Use it for testing only.
The date must be within about 16 days for a real forecast. Otherwise the weather shows as "unavailable".
Set `PLANNER_MODEL=anthropic:claude-haiku-4-5` (or another `init_chat_model` string) to swap models.
LangSmith tracing works the same way as in the labs: put `LANGSMITH_*` in `.env`.

## Phase 2 requirements → where they live

| Requirement | Implementation |
|---|---|
| **Human in the loop** | Two layers. (1) `human_review` node: `interrupt()` with approve / revise (free-text feedback, goes back to the planner) / cancel. (2) `HumanInTheLoopMiddleware` on the booking agent pauses on every `mock_book` and `add_itinerary_to_calendar` call: approve / edit (e.g. party size) / reject. |
| **Web search** | `research` node checks each stop for current hours/closures and shows the top hit at review time. The booking agent also has a `web_search` tool. Uses Tavily if `TAVILY_API_KEY` is set, otherwise DuckDuckGo. Never blocks the plan. |
| **Calendar w/ link** | `add_itinerary_to_calendar` writes a Google Calendar "add event" link per stop plus an `.ics` file (`output/`). With `GOOGLE_CALENDAR_API=1` and an OAuth `credentials.json`, it also inserts real events through the Google Calendar API and returns their links. |
| **Weather API** | Open-Meteo hourly forecast (no key, one retry). Each stop gets temp, conditions and precip %. Outdoor stops at ≥50% precip are flagged. If ≥60% of the day is wet, Phase 1 is searched with `indoor_only=True`. |
| **Maps / travel time** | OSRM driving routes between consecutive stops (+5 min parking), falling back to a straight-line estimate. Start times include travel and waiting for the venue to open. |
| **Replan action** | Three triggers. (1) **Auto:** `validate` finds hard problems → back to `plan` with the issues listed (max 3). (2) **Human:** "revise" at review. (3) **Conditions change after booking, reported by the traveler:** the app's replan buttons (rain, running late, a stop closed) or `--simulate` in the CLI. If the itinerary breaks, `check_conditions` releases the mock holds, replans, re-asks the human and re-books. An approved plan is **never** changed automatically: there is no background forecast re-check. |
| **Guardrail: don't buy anything** | `NoPurchaseGuardrail` middleware runs at tool-execution time, *after* human approval, so even an approved call can't spend money. It blocks tools that aren't on the allowlist (e.g. a hallucinated `purchase_tickets`), payment-like args (`card`, `payment`, `checkout`…) and card numbers. It also checks that every booking result says "No payment taken". The CLI refuses card numbers typed into feedback. |
| **Mock booking** | `mock_book` creates a `MOCK-XXXXXX` hold with the price clearly marked **not charged**, plus the venue link so the human can pay themselves. It is idempotent, and holds are released on replan. |

## Design choice: the LLM chooses, code checks

Same lesson as the supervisor and middleware labs: soft instructions to a small model aren't reliable, so anything that can be checked is checked in code.

- The **LLM** picks *which* stops and roughly how long (structured output, `Plan` Pydantic model).
- **Code** picks the *order*. It tries every ordering of the chosen stops (≤120 for 5 stops) and keeps the one with the fewest hard violations (after closing time, >60 min waiting, outdoors in rain, past the end time, no meal), then least idle time and travel. Searching uses a fast distance estimate; the final itinerary uses real OSRM drive times. In testing, qwen3:4b put an 18:00 theater show first and repeated that order 8 times.
- **Code fills gaps.** If there's a long wait (e.g. 5 h before an 18:00 show) or the day ends 3+ hours early, it inserts the best-ranked remaining Phase 1 candidates where they help (marked `[auto-fill]`). If food was requested but no meal fits the budget, it swaps a stop for the best meal that does. The model ignored "add another stop" and "add a food stop" every time it was asked.
- Failures become concrete issues fed back to the replanner, and any stop that fails a hard check (closed, rained out, can't fit its hours, priciest stop when over budget) is **removed from the candidate list in code**. In testing, qwen3:4b repeated the same rained-out waterfall plan 4 times when only told to fix it.
- `ToolCallLimitMiddleware` + idempotent tools stop the booking agent from repeating calls (it booked and calendared 3× before the cap).
- If structured output fails to parse, a deterministic fallback plan keeps the run alive.

## Phase 1 connection

`phase1_adapter.get_candidates()` calls `../phase1/search.py:search_places()` and converts its results to Phase 2's field names:

- Phase 2's budget is the total for the party; Phase 1's is per person per stop, so it is divided by party size.
- Phase 1's `area` filter is an exact label ("Provo" excludes "Provo Canyon"), so Phase 2 searches all areas and uses its own area only for geocoding and weather.
- `booking_required` → which stops get a mock hold; `hotel_partner` is shown on the hold.

Phase 1's place data (hours, prices, partner flags) is mock data. Say so in the presentation.

## Files

| File | What |
|---|---|
| `planner.py` | LangGraph workflow, guardrail, booking agent, CLI driver |
| `tools.py` | Weather, geocode, routing, web search, calendar, mock booking |
| `phase1_adapter.py` | Converts Phase 1 results to Phase 2's format |
| `test_guardrail.py` | Deterministic guardrail tests (6/6 passing) |

## Known limitations

- The checkpointer is in-memory, so a reported change (rain, closure, running late) can only be applied while the backend is still running. A real deployment would use a persistent checkpointer (e.g. SQLite).
- The Google Calendar API path is written but untested (it needs OAuth credentials). The links and `.ics` path are tested.
- With qwen3:4b a full run takes 1–3 minutes, mostly LLM replans. Most of the hard work is done by code, so a bigger model mainly saves replans.
- DuckDuckGo search is rate-limited and sometimes returns nothing. Set `TAVILY_API_KEY` for reliable results.
