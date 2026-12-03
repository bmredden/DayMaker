"""
MOCK version of the trip session API (same events as app/phase2_real.py), so
the app runs without Ollama. Uses the mock agent in mock_phase2.py for the
planning steps and imitates Phase 2's two approval steps:
  1. review the plan (approve / revise / cancel)
  2. approve or reject each mock hold and the calendar add
"""
from __future__ import annotations

import time
import uuid
from typing import AsyncIterator

from ..calendar_utils import APPROVED, CAL_KEYS, create_calendar_events
from ..schemas import Itinerary, ReplanRequest, ReplanTrigger, TripPreferences
from .mock_phase2 import mock_plan_day, mock_replan

TRIPS: dict[str, dict] = {}


def _ev(type_: str, **kw) -> dict:
    return {"type": type_, "ts": time.time(), **kw}


async def _run(trip_id: str, gen) -> AsyncIterator[dict]:
    trip = TRIPS[trip_id]
    async for e in gen:
        if e["type"] == "itinerary":
            trip["itinerary"] = Itinerary(**e["itinerary"])
        if e["type"] == "guardrail" and e.get("name") == "hitl_calendar_gate":
            continue  # replaced by the review pause below
        yield e
    trip["stage"] = "review"
    yield _ev("guardrail", name="hitl_plan_review", action="paused",
              message="Waiting for the traveler to approve, revise or cancel the plan. Nothing is booked yet.")
    yield _ev("awaiting", trip_id=trip_id, stage="review")


async def start(trip_id: str, prefs: TripPreferences) -> AsyncIterator[dict]:
    TRIPS[trip_id] = {"prefs": prefs, "itinerary": None, "stage": "running"}
    async for e in _run(trip_id, mock_plan_day(prefs)):
        yield e


async def replan(trip_id: str, trigger: ReplanTrigger) -> AsyncIterator[dict]:
    trip = TRIPS[trip_id]
    req = ReplanRequest(prefs=trip["prefs"], itinerary=trip["itinerary"], trigger=trigger)
    async for e in _run(trip_id, mock_replan(req)):
        yield e


async def review(trip_id: str, action: str, feedback: str = "") -> AsyncIterator[dict]:
    trip = TRIPS[trip_id]
    if action == "revise":
        async for e in replan(trip_id, ReplanTrigger(type="custom", details={"message": feedback})):
            yield e
        return
    if action == "cancel":
        trip["stage"] = "cancelled"
        yield _ev("cancelled", message="Plan cancelled. Nothing was booked or added to the calendar.")
        return
    itin: Itinerary = trip["itinerary"]
    yield _ev("status", message="Plan approved. Booking agent is preparing mock holds and the calendar.")
    reqs = [{"id": s.id, "tool": "mock_book",
             "args": {"itinerary_id": itin.plan_id, "stop_name": s.place.name, "party_size": itin.party_size},
             "description": f"Place a MOCK reservation hold at {s.place.name} ({s.start}). No payment is taken.",
             "allowed": ["approve", "reject"]}
            for s in itin.stops if s.place.booking_required]
    reqs.append({"id": "calendar", "tool": "add_itinerary_to_calendar", "args": {"itinerary_id": itin.plan_id},
                 "description": f"Add all {len(itin.stops)} stops to the traveler's calendar.",
                 "allowed": ["approve", "reject"]})
    trip["pending"], trip["stage"] = reqs, "actions"
    yield _ev("guardrail", name="hitl_booking", action="paused",
              message=f"Booking agent paused on {len(reqs)} action(s) until the traveler confirms each one.")
    yield _ev("awaiting", trip_id=trip_id, stage="actions", requests=reqs)


async def decide(trip_id: str, decisions: list[dict]) -> AsyncIterator[dict]:
    trip = TRIPS[trip_id]
    itin: Itinerary = trip["itinerary"]
    holds, events, ics_url = [], [], ""
    for r, d in zip(trip["pending"], decisions):
        ok = d.get("type") == "approve"
        yield _ev("guardrail", name="hitl_booking", action="passed" if ok else "blocked",
                  message=f"Traveler {'approved' if ok else 'rejected'} {r['tool']}" +
                          (f" for {r['args'].get('stop_name')}." if r["tool"] == "mock_book" else "."))
        if not ok:
            continue
        cid = f"call_{uuid.uuid4().hex[:8]}"
        yield _ev("tool_call", id=cid, tool=r["tool"], input=r["args"])
        if r["tool"] == "mock_book":
            code = "MOCK-" + uuid.uuid4().hex[:6].upper()
            stop = next(s for s in itin.stops if s.id == r["id"])
            holds.append({"code": code, "stop": stop.place.name, "time": stop.start, "party_size": itin.party_size})
            yield _ev("tool_result", id=cid, tool=r["tool"], output={"code": code},
                      summary=f"MOCK HOLD {code}: {stop.place.name} at {stop.start}. No payment taken.", latency_ms=120)
        else:
            approved = itin.model_copy(update={"status": "approved"})
            APPROVED[approved.plan_id] = approved
            CAL_KEYS[approved.plan_id] = trip_id
            trip["itinerary"] = approved
            events = [e.model_dump() for e in create_calendar_events(approved)]
            ics_url = f"/api/calendar/{approved.plan_id}.ics"
            yield _ev("tool_result", id=cid, tool=r["tool"], output={"events": len(events)},
                      summary=f"{len(events)} calendar links and an .ics file created", latency_ms=80)
    trip["stage"] = "booked"
    yield _ev("booking", holds=holds, calendar_events=events, ics_url=ics_url,
              report="Mock booking agent finished. Nothing was purchased.", model="mock")
    yield _ev("done", stats={"tool_calls": len(holds) + bool(events)})
