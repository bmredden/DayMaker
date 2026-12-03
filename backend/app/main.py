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

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

# Load DayMaker/.env (LangSmith tracing, PLANNER_MODEL, ...) before Phase 1/2
# import, so Discover searches are traced too, not only plans.
load_dotenv()

from . import phase1, phase2, shares  # noqa: E402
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


STAGE_TEXT = {"review": "waiting for plan approval", "actions": "waiting for you to confirm actions",
              "booked": "already booked", "cancelled": "cancelled", "failed": "stopped after an error",
              "running": "still being planned"}


def _trip_stream(gen: AsyncIterator[dict], trip_id: str | None = None) -> StreamingResponse:
    """Stream one step of a trip. While it runs the trip is marked busy (so a second
    click or tab can't drive the same trip twice). If the step errors out or the
    connection drops before it pauses, the trip is marked 'failed' so the UI can
    offer a fresh start instead of buttons that no longer work."""
    async def guarded() -> AsyncIterator[dict]:
        tid, failed, finished = trip_id, False, False
        if tid and phase2.has_trip(tid):
            phase2.engine.TRIPS[tid]["busy"] = True
        try:
            async for ev in gen:
                if ev.get("type") == "session":
                    tid = ev["trip_id"]
                elif ev.get("type") == "error":
                    failed = True
                yield ev
            finished = True
        except Exception as e:  # noqa: BLE001 - shown to the traveler
            failed = True
            yield {"type": "error", "message": f"{type(e).__name__}: {e}"}
        finally:
            trip = phase2.engine.TRIPS.get(tid) if tid else None
            if trip is not None:
                trip["busy"] = False
                if failed or not finished or trip.get("stage") == "running":
                    trip["stage"] = "failed"
    return StreamingResponse(_ndjson(guarded()), media_type="application/x-ndjson")


def _require(trip_id: str, *stages: str) -> None:
    if not phase2.has_trip(trip_id):
        raise HTTPException(404, "This trip has expired (the server restarted). Start a new plan.")
    if phase2.engine.TRIPS[trip_id].get("busy"):
        raise HTTPException(409, "The agent is still working on this trip. Wait for it to finish.")
    st = phase2.stage(trip_id)
    if stages and st not in stages:
        if st == "failed":
            raise HTTPException(409, "This trip stopped after an error. Start a new plan.")
        raise HTTPException(409, f"That step isn't available: this trip is {STAGE_TEXT.get(st, st)}.")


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
    itin = phase2.engine.TRIPS[trip_id].get("itinerary")
    if body.action == "approve" and (itin is None or not itin.stops):
        raise HTTPException(409, "No stops fit this plan, so there's nothing to approve. "
                                 "Revise it or start over with a longer day or a bigger budget.")
    _log_guardrail({"name": "hitl_plan_review", "action": body.action,
                    "message": f"Traveler chose '{body.action}' on {trip_id}" + (f": {body.feedback}" if body.feedback else "")})
    return _trip_stream(phase2.engine.review(trip_id, body.action, body.feedback), trip_id)


@app.post("/api/trips/{trip_id}/actions")
async def decide_actions(trip_id: str, body: ActionsRequest):
    """HITL #2: approve / reject each mock hold and the calendar add, in order."""
    _require(trip_id, "actions")
    return _trip_stream(phase2.engine.decide(trip_id, [d.model_dump() for d in body.decisions]), trip_id)


@app.post("/api/trips/{trip_id}/replan")
async def replan_trip(trip_id: str, trigger: ReplanTrigger):
    """Something changed (rain, running late, closed stop, or a free-text request)."""
    _require(trip_id, "review", "booked")
    return _trip_stream(phase2.engine.replan(trip_id, trigger), trip_id)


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
    # Has the organizer changed the trip since this link was made?
    trip = phase2.engine.TRIPS.get(s.get("trip_id", ""))
    current = trip.get("itinerary") if trip else None
    def stops(i: Itinerary) -> list[tuple[str, str, str]]:
        return [(x.place.id, x.start, x.end) for x in i.stops]
    changed = bool(trip) and (trip.get("stage") != "booked" or current is None or stops(current) != stops(itin))
    newer = shares.newer_than(s["token"])
    return ShareView(token=s["token"], organizer=s.get("organizer", ""), created=s["created"],
                     itinerary=itin, calendar_events=create_calendar_events(itin),
                     ics_url=f"/api/shares/{s['token']}/calendar.ics", rsvps=s.get("rsvps", []),
                     plan_changed=changed or bool(newer), newer_token=newer)


@app.post("/api/trips/{trip_id}/share", response_model=ShareView)
def share_trip(trip_id: str, body: ShareRequest):
    """Turn a booked trip into an invite link. Only plans the traveler approved can be shared."""
    _require(trip_id, "booked")
    itin = phase2.engine.TRIPS[trip_id].get("itinerary")
    if itin is None:
        raise HTTPException(409, "This trip has no itinerary to share.")
    return _share_view(shares.create(itin, body.organizer.strip(), trip_id))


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
    return Response(build_ics(itin, s.get("trip_id") or None), media_type="text/calendar",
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
