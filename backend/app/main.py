"""
DayMaker API. Run from the backend/ folder:
    .venv/bin/uvicorn app.main:app --reload --port 8000
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import phase1, phase2, shares
from .calendar_utils import APPROVED, build_ics, create_calendar_events
from .guardrails import check_tool_call
from .schemas import (
    ActionsRequest, AreaGroup, BookRequest, GuardrailResponse, Itinerary, ReplanTrigger, ReviewRequest,
    RSVPRequest, SearchResponse, ShareRequest, ShareView, TripPreferences,
)

app = FastAPI(title="DayMaker API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

GUARDRAIL_LOG: list[dict] = []            # evidence that guardrails fire


def _log_guardrail(ev: dict) -> None:
    GUARDRAIL_LOG.append({"ts": time.time(), **{k: v for k, v in ev.items() if k != "type"}})


_WARM = {"ready": phase1.USE_MOCK, "error": None}


def _warm_up() -> None:
    try:
        phase1.warm_up()
        _WARM["ready"] = True
    except Exception as e:  # report it on /api/health instead of crashing the server
        _WARM["error"] = f"{type(e).__name__}: {e}"


@app.on_event("startup")
def _start_warm_up() -> None:
    # Loading the embedding model takes a few seconds; do it in the background
    # so the server starts right away and the first search is still fast.
    threading.Thread(target=_warm_up, daemon=True).start()


@app.get("/api/health")
def health():
    return {"ok": True, "phase1_mock": phase1.USE_MOCK, "phase2_mock": phase2.USE_MOCK,
            "phase1_ready": _WARM["ready"], "phase1_error": _WARM["error"]}


# ---------- Phase 1 ----------

@app.get("/api/areas", response_model=list[AreaGroup])
def areas():
    """Regions and areas the search covers (for the area dropdown)."""
    return phase1.list_areas()


@app.post("/api/search", response_model=SearchResponse)
def search(prefs: TripPreferences):
    try:
        return phase1.search_places(prefs)
    except ValueError as e:  # e.g. end time before start time
        raise HTTPException(422, str(e))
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


def _trip_stream(gen: AsyncIterator[dict]) -> StreamingResponse:
    return StreamingResponse(_ndjson(gen), media_type="application/x-ndjson")


def _require(trip_id: str, *stages: str) -> None:
    if not phase2.has_trip(trip_id):
        raise HTTPException(404, "Unknown trip. Start a new plan.")
    if stages and phase2.stage(trip_id) not in stages:
        raise HTTPException(409, f"Trip is '{phase2.stage(trip_id)}', expected one of: {', '.join(stages)}.")


@app.post("/api/trips")
async def start_trip(prefs: TripPreferences):
    """Plan a day. Streams events and ends paused at stage 'review' (the first approval)."""
    trip_id = f"trip_{uuid.uuid4().hex[:8]}"

    async def gen():
        yield {"type": "session", "trip_id": trip_id, "engine": "mock" if phase2.USE_MOCK else "phase2"}
        async for e in phase2.engine.start(trip_id, prefs):
            yield e
    return _trip_stream(gen())


@app.post("/api/trips/{trip_id}/review")
async def review_trip(trip_id: str, body: ReviewRequest):
    """HITL #1: approve / revise / cancel the plan."""
    _require(trip_id, "review")
    _log_guardrail({"name": "hitl_plan_review", "action": body.action,
                    "message": f"Traveler chose '{body.action}' on {trip_id}" + (f": {body.feedback}" if body.feedback else "")})
    return _trip_stream(phase2.engine.review(trip_id, body.action, body.feedback))


@app.post("/api/trips/{trip_id}/actions")
async def decide_actions(trip_id: str, body: ActionsRequest):
    """HITL #2: approve / reject each mock hold and the calendar add, in order."""
    _require(trip_id, "actions")
    return _trip_stream(phase2.engine.decide(trip_id, [d.model_dump() for d in body.decisions]))


@app.post("/api/trips/{trip_id}/replan")
async def replan_trip(trip_id: str, trigger: ReplanTrigger):
    """Something changed (rain, running late, closed stop, or a free-text request)."""
    _require(trip_id, "review", "booked")
    return _trip_stream(phase2.engine.replan(trip_id, trigger))


@app.get("/api/calendar/{plan_id}.ics")
def calendar_ics(plan_id: str):
    itin = APPROVED.get(plan_id)
    if not itin:
        raise HTTPException(403, "Plan not approved. Calendar export requires traveler approval.")
    return Response(build_ics(itin), media_type="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="daymaker-{itin.date}.ics"'})


# ---------- Group sharing ----------

def _share_view(s: dict) -> ShareView:
    itin = Itinerary.model_validate(s["itinerary"])
    return ShareView(token=s["token"], organizer=s.get("organizer", ""), created=s["created"],
                     itinerary=itin, calendar_events=create_calendar_events(itin),
                     ics_url=f"/api/shares/{s['token']}/calendar.ics", rsvps=s.get("rsvps", []))


@app.post("/api/trips/{trip_id}/share", response_model=ShareView)
def share_trip(trip_id: str, body: ShareRequest):
    """Turn a booked trip into an invite link. Only plans the traveler approved can be shared."""
    _require(trip_id, "booked")
    itin = phase2.engine.TRIPS[trip_id].get("itinerary")
    if itin is None:
        raise HTTPException(409, "This trip has no itinerary to share.")
    return _share_view(shares.create(itin, body.organizer.strip()))


@app.get("/api/shares/{token}", response_model=ShareView)
def get_share(token: str):
    s = shares.get(token)
    if not s:
        raise HTTPException(404, "This invite link doesn't exist or has expired.")
    return _share_view(s)


@app.post("/api/shares/{token}/rsvp", response_model=ShareView)
def rsvp_share(token: str, body: RSVPRequest):
    s = shares.rsvp(token, body.name, body.status)
    if not s:
        raise HTTPException(404, "This invite link doesn't exist or has expired.")
    return _share_view(s)


@app.get("/api/shares/{token}/calendar.ics")
def share_ics(token: str):
    """Invitees add the day to their own calendar. The organizer already approved this plan."""
    s = shares.get(token)
    if not s:
        raise HTTPException(404, "This invite link doesn't exist or has expired.")
    itin = Itinerary.model_validate(s["itinerary"])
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
