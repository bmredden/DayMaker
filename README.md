# DayMaker

IS590R Agentic AI Final Project (Team 8)

DayMaker plans a full day trip from a few inputs: area, date and time, budget, vibe, and food.

- **Discover (Phase 1):** semantic search over local places, shown as ranked cards and on a map.
- **Plan my day (Phase 2):** an agent checks the weather, searches places, verifies hours, computes travel times, and streams every step live. The traveler approves the plan before anything goes on their calendar, and the agent never buys anything. Replan buttons cover rain, running late, a closed stop, or a free-text request.

**Discover uses the real Phase 1 engine** (`Final Project/phase1/search.py`, 141 places in Utah County, Salt Lake County and the Wasatch Back). The area you type (e.g. "Provo, UT", "Park City") picks the region. **Plan my day** builds its schedule from the same Phase 1 places, but the agent around it (weather, travel times, hours checks) is still **simulated** until the real Phase 2 planner is plugged in, so the app shows a "Mock data" pill. The first search after starting the backend can take ~30 s while the embedding model loads. See **[API_CONTRACT.md](API_CONTRACT.md)** for exactly what Phase 1 and Phase 2 need to return.

## Run it

You need Python 3.10+ and Node 18+. Use two terminals.

**Backend (FastAPI, port 8000)**

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000
```

**Frontend (React + Vite, port 5173)**

```bash
cd frontend
npm install
npm run dev
```

Then open http://localhost:5173. The frontend forwards `/api/*` to the backend.

Options:
- `DAYMAKER_PHASE1_MOCK=1` switches Discover back to the old mock search.
- `DAYMAKER_MOCK=0` uses the real Phase 2 code instead of the mock (not wired up yet).
- Windows: use `.venv\Scripts\pip` and `.venv\Scripts\uvicorn` instead of `.venv/bin/...`.
- `DAYMAKER_MOCK_DELAY=0.2` changes how fast the mock agent "thinks" (seconds per tool call; default 0.45).

## Project layout

```
backend/
  app/
    main.py            API routes (search, plan, replan, approve, book, guardrail log)
    schemas.py         Request/response models: the contract
    phase1.py          <- Phase 1 team plugs in semantic search here
    phase2.py          <- Phase 2 team plugs in the agent here
    guardrails.py      No-purchase, approval gate, and budget checks
    calendar_utils.py  Google Calendar links and .ics export
    mock/              Mock search, mock agent, SLC places dataset
frontend/
  src/
    App.tsx            Page layout and state
    api.ts             All backend calls (including stream reading)
    types.ts           TypeScript copy of schemas.py
    components/        Form, Discover results, Itinerary, Map, Agent feed, Approval, Replan
```

## Demo script (about 3 minutes)

1. **Discover tab:** pick vibes and food, then press *Find places*. Point out the scores, the "why it matched" chips, and the map. That's Phase 1, with no LLM needed.
2. **Plan my day tab:** press *Plan my day*. Narrate the live agent feed: weather, then search, then hours checks, then travel times.
3. Point to the red **no_purchases** guardrail row: the agent tried to buy tickets and middleware blocked it. Click *Have DayMaker buy tickets* on a ticketed stop to show it again from the UI.
4. Click **Forecast turned to rain**. Outdoor stops get swapped for indoor ones (marked "new"), and the plan goes back to *Draft* for re-approval.
5. Click **Approve and add to calendar**. Calendar links and the .ics file appear only after approval.
6. Optionally open `http://localhost:8000/api/guardrails/log` to show the logged evidence.
