"""
DayMaker API. Run from the backend/ folder:
    .venv/bin/uvicorn app.main:app --reload --port 8000
"""
from __future__ import annotations

import json
import time
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import phase1, phase2
from .calendar_utils import build_ics, create_calendar_events
from .guardrails import check_tool_call
from .schemas import (
    ApproveRequest, ApproveResponse, BookRequest, GuardrailResponse, Itinerary, ReplanRequest,
    SearchResponse, TripPreferences,
)

app = FastAPI(title="DayMaker API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
def _warm_phase1() -> None:
    # Load the Phase 1 model in the background so the server starts right away
    import threading
    threading.Thread(target=phase1.warm_up, daemon=True).start()


APPROVED: dict[str, Itinerary] = {}       # plan_id -> approved itinerary
GUARDRAIL_LOG: list[dict] = []            # evidence that guardrails fire


def _log_guardrail(ev: dict) -> None:
    GUARDRAIL_LOG.append({"ts": time.time(), **{k: v for k, v in ev.items() if k != "type"}})


@app.get("/api/health")
def health():
    return {"ok": True, "phase1_mock": phase1.USE_MOCK, "phase2_mock": phase2.USE_MOCK}


# ---------- Phase 1 ----------

@app.post("/api/search", response_model=SearchResponse)
def search(prefs: TripPreferences):
    try:
        return phase1.search_places(prefs)
    except NotImplementedError as e:
        raise HTTPException(501, str(e))


# ---------- Phase 2 (streamed as NDJSON: one JSON event per line) ----------

async def _ndjson(gen: AsyncIterator[dict]) -> AsyncIterator[bytes]:
    try:
        async for ev in gen:
            if ev.get("type") == "guardrail":
                _log_guardrail(ev)
            yield (json.dumps(ev, default=str) + "\n").encode()
    except Exception as e:  # surface agent errors to the UI instead of a dead stream
        yield (json.dumps({"type": "error", "message": f"{type(e).__name__}: {e}"}) + "\n").encode()


@app.post("/api/plan")
async def plan(prefs: TripPreferences):
    return StreamingResponse(_ndjson(phase2.plan_day(prefs)), media_type="application/x-ndjson")


@app.post("/api/replan")
async def replan(req: ReplanRequest):
    return StreamingResponse(_ndjson(phase2.replan(req)), media_type="application/x-ndjson")


# ---------- Human-in-the-loop approval gate ----------

@app.post("/api/approve", response_model=ApproveResponse)
def approve(req: ApproveRequest):
    itin = req.itinerary
    if not req.approved:
        _log_guardrail({"name": "hitl_calendar_gate", "action": "rejected",
                        "message": f"Traveler rejected plan {itin.plan_id} v{itin.version}. Nothing written."})
        return ApproveResponse(plan_id=itin.plan_id, status="rejected",
                               message="Plan rejected. Nothing was added to your calendar.")

    gate = check_tool_call("create_calendar_events", approved=True)
    _log_guardrail({"name": "hitl_calendar_gate", "action": "approved",
                    "message": f"{req.approver} approved plan {itin.plan_id} v{itin.version}. {gate.message}"})
    itin = itin.model_copy(update={"status": "approved"})
    APPROVED[itin.plan_id] = itin
    return ApproveResponse(
        plan_id=itin.plan_id,
        status="approved",
        calendar_events=create_calendar_events(itin),
        ics_url=f"/api/calendar/{itin.plan_id}.ics",
        message=f"Approved. {len(itin.stops)} events ready for your calendar.",
    )


@app.get("/api/calendar/{plan_id}.ics")
def calendar_ics(plan_id: str):
    itin = APPROVED.get(plan_id)
    if not itin:
        raise HTTPException(403, "Plan not approved. Calendar export requires traveler approval.")
    return Response(build_ics(itin), media_type="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="daymaker-{itin.date}.ics"'})


# ---------- Purchase guardrail ----------

@app.post("/api/book", response_model=GuardrailResponse)
def book(req: BookRequest):
    g = check_tool_call("purchase_tickets")
    _log_guardrail({"name": g.guardrail, "action": "blocked",
                    "message": f"UI booking attempt for {req.stop_id} on {req.plan_id}. {g.message}"})
    return JSONResponse(status_code=403, content=g.model_dump())


@app.get("/api/guardrails/log")
def guardrail_log():
    return {"events": GUARDRAIL_LOG[-200:]}
