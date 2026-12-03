# DayMaker

IS590R Agentic AI Final Project (Team 8)

DayMaker plans a full day trip from a few inputs: area, date and time, budget, vibe, and food.

- **Discover (Phase 1):** semantic search over local places, shown as ranked cards and on a map.
- **Plan my day (Phase 2):** an agent checks the weather, searches places, verifies hours, computes travel times, and streams every step live. The traveler approves the plan before anything goes on their calendar, and the agent never buys anything. Replan buttons cover rain, running late, a closed stop, or a free-text request.
- **Share with your group:** once a day is booked, the traveler can create an invite link. Anyone with it sees a read-only copy of the plan and map, adds the day to their calendar (.ics or Google Calendar), and replies Going / Maybe / Can't make it. Links are saved in `backend/data/shares.json`, so they survive restarts. Links use the address you opened the app on: to open one on another device on the same Wi-Fi, start the frontend with `npm run dev -- --host` and open the app from the Network address Vite prints.

Both phases are live:
- **Discover** calls the real Phase 1 search in `Final Project/phase1` (141 places across Utah County, Salt Lake County and the Wasatch Back).
- **Plan my day** runs the real Phase 2 LangGraph planner in `Final Project/phase2`, streams its steps, and pauses for the traveler twice: approve the plan, then approve each mock hold and the calendar add.

See **[API_CONTRACT.md](API_CONTRACT.md)** for the exact formats.

## Run it

You need Python 3.10+ and Node 18+. Use two terminals.

**Backend (FastAPI, port 8000)**

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt      # includes Phase 1's packages (PyTorch is a large download)
.venv/bin/uvicorn app.main:app --reload --port 8000
```

**Ollama (for Phase 2)**

```bash
ollama serve
```

```bash
ollama pull qwen3:4b
```

A full plan with qwen3:4b takes 1–3 minutes. Set `PLANNER_MODEL` in a `.env` file to use another model (see the Phase 2 README).

**Frontend (React + Vite, port 5173)**

```bash
cd frontend
npm install
npm run dev
```

Then open http://localhost:5173. The frontend forwards `/api/*` to the backend.

Options:
- `DAYMAKER_PHASE1_MOCK=1` uses the old keyword mock instead of the real Phase 1 search (default `0`, real).
- `DAYMAKER_PHASE2_MOCK=1` uses the fast mock agent instead of the real Phase 2 planner (no Ollama needed). Default is real.
- **Area and transport:** a region keeps that region's places. A single town also includes places within 15 mi (driving) or 10 mi (transit), because many towns have only 1–2 places of their own. **Walk** keeps only places within 1.5 mi of the town's center and times legs at about 3 mph. If few places are walkable, the plan stays short and says so. The same rules are in `backend/app/phase1.py` (Discover) and `Final Project/phase2/phase1_adapter.py` (Plan my day).
- Phase 1's search index must exist: run `python search.py --rebuild` in `Final Project/phase1` after changing `places.csv`.
- Windows: use `.venv\Scripts\pip` and `.venv\Scripts\uvicorn` instead of `.venv/bin/...`.
- `DAYMAKER_MOCK_DELAY=0.2` changes how fast the mock agent "thinks" (seconds per tool call; default 0.45).

## Project layout

```
backend/
  app/
    main.py            API routes (areas, search, trips, calendar, book, guardrail log)
    schemas.py         Request/response models: the contract
    phase1.py          Connects to Final Project/phase1/search.py (real search)
    phase2.py          Picks the real or mock Phase 2 engine
    phase2_real.py     Runs Final Project/phase2/planner.py: trip sessions, pause/resume, feed events
    guardrails.py      No-purchase, approval gate, and budget checks
    calendar_utils.py  Google Calendar links and .ics export
    mock/              Mock agent and mock trip sessions (use real Phase 1 results), old keyword mock
frontend/
  src/
    App.tsx            Page layout and state
    api.ts             All backend calls (including stream reading)
    types.ts           TypeScript copy of schemas.py
    components/        Form, Discover results, Itinerary, Map, Agent feed, Approval, Replan
```

## Demo script (about 4 minutes)

Start Ollama before the demo, and run one plan beforehand so the model is loaded.

1. **Discover tab:** pick an area (say *Salt Lake County*), vibes and food, then press *Find places*. Point out the "Filtered out first" counts (closed that day, over budget, outside area), the meaning and keyword scores, and the map. That's Phase 1, with no LLM.
2. **Plan my day tab:** press *Plan my day*. Narrate the live feed: geocode and weather, Phase 1 search, the LLM's pick (with its latency), drive times, the `plan_validator` guardrail, and the web checks.
3. **Approval step 1:** the plan pauses for the traveler. Try *Revise* with a request, or a replan button (*Running late*, *Forecast turned to rain*, *Place is closed*), and show the changed stops marked "new".
4. **Approval step 2:** approve the plan, then approve or reject each mock hold and the calendar add. Reject one to show it's skipped.
5. **Result:** mock hold codes ("no payment taken"), calendar links, and the .ics download. Click *Have DayMaker buy tickets* on a ticketed stop to show the no-purchase guardrail block it.
6. Optionally open `http://localhost:8000/api/guardrails/log` and the LangSmith trace for evidence.
