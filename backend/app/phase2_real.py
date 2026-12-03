"""
========================  PHASE 2 INTEGRATION (REAL)  ========================

Runs the LangGraph planner in "Final Project/phase2/planner.py" for the web
app. Phase 2's graph pauses (interrupts) twice for the traveler:
  1. human_review       -> approve / revise / cancel the plan
  2. booking agent HITL -> approve / reject each mock hold and the calendar add
The app keeps one LangGraph thread per trip, streams each node's progress as
feed events, and resumes the thread when the traveler answers.

Replan triggers (rain / closed / running late) reuse Phase 2's own
check_conditions node: we set state["disruption"] and route the thread there.
=============================================================================
"""
from __future__ import annotations

import asyncio
import csv
import importlib
import math
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote_plus

from .calendar_utils import APPROVED, CAL_KEYS, create_calendar_events
from .schemas import Hours, Itinerary, Place, ReplanTrigger, Stop, Travel, TripPreferences, Weather

PHASE_DIR = Path(__file__).resolve().parents[2] / "Final Project"
PHASE2_DIR = PHASE_DIR / "phase2"

# Phase 2 geocodes its area for weather and the day's starting point. Regions
# and canyon areas don't geocode, so they map to a nearby town.
GEOCODE_FOR = {
    "Anywhere": "Salt Lake City", "Utah County": "Provo", "Salt Lake County": "Salt Lake City",
    "Wasatch Back": "Park City", "Heber Valley": "Heber City", "Provo Canyon": "Provo",
    "American Fork Canyon": "American Fork", "Sundance": "Provo", "Spanish Fork Canyon": "Spanish Fork",
    "Big Cottonwood Canyon": "Cottonwood Heights", "Little Cottonwood Canyon": "Sandy",
    "Millcreek Canyon": "Millcreek", "Emigration Canyon": "Salt Lake City",
}

_lock = threading.Lock()
_planner = None
TRIPS: dict[str, dict] = {}


# ---------------- loading ----------------

def _load():
    """Import planner.py once (it builds the LLM client and graph at import time)."""
    global _planner
    with _lock:
        if _planner is None:
            if str(PHASE2_DIR) not in sys.path:
                sys.path.insert(0, str(PHASE2_DIR))
            _planner = importlib.import_module("planner")
    return _planner


def _check_model(planner) -> None:
    """Fail fast with a clear message if the local model isn't available."""
    name = planner.MODEL_NAME
    if name.startswith("anthropic:") and not os.getenv("ANTHROPIC_API_KEY"):
        raise RuntimeError(f"PLANNER_MODEL is {name} but ANTHROPIC_API_KEY isn't set. Add it to .env, "
                           "or switch back to PLANNER_MODEL=ollama:qwen3:4b.")
    if not name.startswith("ollama:"):
        return
    import requests
    model = name.split(":", 1)[1]
    host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
    if not host.startswith("http"):
        host = "http://" + host
    try:
        tags = requests.get(f"{host}/api/tags", timeout=3).json().get("models", [])
    except Exception:
        raise RuntimeError("Phase 2 needs Ollama running. Start it with `ollama serve`, then try again.")
    if model not in {m.get("name") for m in tags}:
        raise RuntimeError(f"Ollama doesn't have {model} yet. Run `ollama pull {model}`, then try again.")


@lru_cache(maxsize=1)
def _phase1_rows() -> dict[str, dict]:
    with open(PHASE_DIR / "phase1" / "data" / "places.csv", newline="", encoding="utf-8") as f:
        return {r["name"].lower(): r for r in csv.DictReader(f)}


# ---------------- request + itinerary conversion ----------------

def _to_request(p: TripPreferences) -> dict:
    vibe = ", ".join(p.vibes) + (f". {p.notes.strip()}" if p.notes.strip() else "")
    return {
        "area": f"{GEOCODE_FOR.get(p.area, p.area)}, UT",
        "search_area": p.area,
        "date": p.date, "start": p.start_time, "end": p.end_time,
        "budget": p.budget * max(1, p.party_size),   # Phase 2's budget is for the whole party
        "party_size": p.party_size,
        "transport": p.transport,
        "vibe": vibe.strip(". ") or "a fun, varied day out",
        "food": True,
        "food_pref": ", ".join(p.food_prefs) or None,
        "kids": p.kids,
        "indoor_only": p.indoor_only,
    }


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _miles(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(d)) * 1.3


def _weather(state: dict) -> Weather | None:
    hourly = state.get("weather") or {}
    req = state["request"]
    h0, h1 = int(req["start"][:2]), int(req["end"][:2])
    hrs = [v for k, v in hourly.items() if h0 <= int(k) <= h1]
    temps = [h["temp_f"] for h in hrs if h.get("temp_f") is not None]
    if not hrs or not temps:
        return None
    cond = Counter(h["conditions"] for h in hrs).most_common(1)[0][0]
    return Weather(condition=cond, summary=state.get("weather_summary", ""), high_f=max(temps),
                   low_f=min(temps), precip_chance=max(h["precip_pct"] for h in hrs))


def to_itinerary(state: dict, prefs: TripPreferences, version: int) -> Itinerary:
    it, req = state["itinerary"], state["request"]
    rows = _phase1_rows()
    stops, prev = [], None
    for i, s in enumerate(it["stops"]):
        row = rows.get(s["name"].lower(), {})
        is_food = s["category"] == "food"
        place = Place(
            id=row.get("id") or _slug(s["name"]), name=s["name"],
            category="food" if is_food else "activity",
            subcategory=(row.get("category") or s["category"]).replace("_", " ").title(),
            description=s.get("why", ""), address=s.get("address", ""),
            lat=s["lat"], lng=s["lon"], est_cost=s["cost"],
            duration_min=max(1, int(s["end"][:2]) * 60 + int(s["end"][3:]) - int(s["start"][:2]) * 60 - int(s["start"][3:])),
            indoor=s["indoor"], hours=Hours(open=s["open"], close=s["close"]),
            booking_required=bool(s.get("reservation")), url=s.get("url", ""),
            area=row.get("area", ""), region=row.get("region", ""),
            hotel_partner=bool(s.get("hotel_partner")),
        )
        notes = []
        if s.get("source") == "auto-fill":
            notes.append("Added by code to fill a gap.")
        if s.get("wait_min"):
            notes.append(f"{s['wait_min']} min wait for opening.")
        if s.get("weather") and s["weather"] != "n/a":
            notes.append(f"Weather: {s['weather']}.")
        if s.get("web"):
            notes.append(f"Web check: {s['web'][0]['title'][:80]}")
        travel = None
        if prev is not None:
            travel = Travel(minutes=s["travel_min"], mode=req.get("transport") or "driving",
                            distance_mi=round(_miles(prev, (s["lat"], s["lon"])), 1))
        stops.append(Stop(
            id=f"stop-{i + 1}", place=place, start=s["start"], end=s["end"], travel_from_prev=travel,
            est_cost=s["cost"], notes=" ".join(notes),
            booking_url=s.get("url") or (f"https://www.google.com/search?q={quote_plus(s['name'] + ' reservations')}"
                                         if s.get("reservation") else ""),
        ))
        prev = (s["lat"], s["lon"])

    party = max(1, req["party_size"])
    warnings = list(state.get("issues") or [])
    warnings += [f"'{n}' isn't a real candidate and was dropped." for n in it.get("unknown", [])]
    n_cands = len(state.get("candidates") or [])
    if req.get("transport") == "walking" and n_cands < 6:
        warnings.append(f"Only {n_cands} place{'s are' if n_cands != 1 else ' is'} within walking distance "
                        f"(about 1.5 miles), so this plan is short. Pick Drive for a fuller day.")
    wx = _weather(state)
    if wx is None:
        warnings.append(state.get("weather_summary") or "Forecast unavailable.")
    return Itinerary(
        plan_id=it["id"], version=version, date=it["date"], area=state.get("location", {}).get("name", req["area"]),
        weather=wx, stops=stops, total_cost=round(it["total_cost"] / party, 2), budget=req["budget"] / party,
        party_size=party, warnings=warnings, summary=it.get("rationale", ""), status="draft",
    )


# ---------------- graph runner ----------------

def _ev(type_: str, **kw) -> dict:
    return {"type": type_, "ts": time.time(), **kw}


async def _stream(planner, graph_input: Any, config: dict) -> AsyncIterator[tuple[str, Any, float]]:
    """Run the synchronous graph.stream() in a thread and yield (kind, chunk, seconds) as it goes."""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def worker():
        last = time.time()
        try:
            for chunk in planner.trip_graph.stream(graph_input, config, stream_mode="updates"):
                now = time.time()
                loop.call_soon_threadsafe(q.put_nowait, ("chunk", chunk, now - last))
                last = now
        except Exception as e:  # surfaced as an error event
            loop.call_soon_threadsafe(q.put_nowait, ("error", e, 0.0))
        finally:
            loop.call_soon_threadsafe(q.put_nowait, ("end", None, 0.0))

    threading.Thread(target=worker, daemon=True).start()
    while True:
        item = await q.get()
        if item[0] == "end":
            return
        yield item


def _node_events(node: str, upd: dict, secs: float, trip: dict) -> list[dict]:
    """Translate one node's state update into feed events."""
    evs: list[dict] = []
    took = f" ({secs:.1f} s)"
    trip.setdefault("n", 0)

    def tool(name, inp, summary, output=None, latency=None):
        trip["n"] += 1
        cid = f"{node}-{trip['n']}"
        evs.append(_ev("tool_call", id=cid, tool=name, input=inp))
        evs.append(_ev("tool_result", id=cid, tool=name, output=output, summary=summary,
                       **({"latency_ms": latency} if latency is not None else {})))

    upd = upd or {}
    if node == "gather_context":
        loc = upd.get("location", {})
        tool("geocode", {"area": trip["request"]["area"]}, loc.get("name", "?"), loc)
        tool("get_weather", {"lat": loc.get("lat"), "lon": loc.get("lon"), "date": trip["request"]["date"]},
             upd.get("weather_summary", ""))
        tool("semantic_search", {"vibe": trip["request"]["vibe"], "area": trip["request"]["search_area"]},
             f"Phase 1 returned candidates; {len(upd.get('candidates', []))} fit the day",
             [c["name"] for c in upd.get("candidates", [])][:15])
        for line in upd.get("log", []):
            evs.append(_ev("thought", message=line + took))
    elif node == "plan":
        line = (upd.get("log") or [""])[0]
        tool("llm_plan", {"model": trip["model"]}, line.split(": ", 1)[-1], upd.get("plan"), int(secs * 1000))
        if "fallback" in line:
            evs.append(_ev("thought", message=line))
    elif node == "schedule":
        stops = (upd.get("itinerary") or {}).get("stops", [])
        prev = "start"
        for s in stops:
            tool("travel_time", {"from": prev, "to": s["name"]}, f"{prev} → {s['name']}: {s['travel_min']} min ({s['travel_src']})")
            prev = s["name"]
        evs.append(_ev("thought", message=f"Scheduled {len(stops)} stops in the best order found by code{took}."))
    elif node == "validate":
        issues = upd.get("issues", [])
        evs.append(_ev("guardrail", name="plan_validator", action="blocked" if issues else "passed",
                       message=(" | ".join(issues) if issues else "Hours, weather, budget and timing all check out.")))
    elif node == "bump_replan":
        evs.append(_ev("status", message=f"Auto-replan #{upd.get('replan_count', '?')}: sending the problems back to the planner."))
    elif node == "research":
        for s in (upd.get("itinerary") or {}).get("stops", []):
            hits = s.get("web", [])
            tool("web_search", {"query": f"{s['name']} hours closures"},
                 hits[0]["title"][:90] if hits else "no results", hits[:1])
        for line in upd.get("log", []):
            evs.append(_ev("thought", message=line + took))
    elif node == "book_and_schedule":
        report = upd.get("booking_report", "")
        for line in report.splitlines():
            if line.startswith("MOCK HOLD") or line.startswith("Already held"):
                tool("mock_book", {}, line[:140])
        if "Calendar file:" in report:
            tool("add_itinerary_to_calendar", {}, "Calendar links and .ics file created")
        m = re.search(r"Guardrail blocked: (.*)", report)
        if m:
            for b in m.group(1).split("; "):
                evs.append(_ev("guardrail", name="no_purchase", action="blocked", message=b))
        for line in upd.get("log", []):
            evs.append(_ev("thought", message=line + took))
    else:  # human_review, check_conditions, ...
        for line in upd.get("log", []):
            evs.append(_ev("thought", message=line))
        if upd.get("status") == "replanning":
            evs.append(_ev("status", message="Conditions changed. Replanning."))
    return evs


async def _drive(trip_id: str, graph_input: Any) -> AsyncIterator[dict]:
    """Run the trip's thread until it pauses for the traveler or finishes."""
    trip = TRIPS[trip_id]
    planner = _load()
    t0 = time.time()
    tool_calls = 0
    async for kind, chunk, secs in _stream(planner, graph_input, trip["config"]):
        if kind == "error":
            yield _ev("error", message=f"{type(chunk).__name__}: {chunk}")
            return
        for node, upd in chunk.items():
            if node == "__interrupt__":
                payload = upd[0].value
                async for e in _pause(trip_id, payload):
                    yield e
                yield _ev("done", stats={"tool_calls": tool_calls, "total_ms": int((time.time() - t0) * 1000)})
                return
            for e in _node_events(node, upd, secs, trip):
                tool_calls += e["type"] == "tool_call"
                yield e

    # Finished without pausing.
    state = planner.trip_graph.get_state(trip["config"]).values
    status = state.get("status")
    if status == "booked":
        trip["version"] += 1
        trip["itinerary"] = to_itinerary(state, trip["prefs"], trip["version"])
        yield _ev("itinerary", itinerary=trip["itinerary"].model_dump())
        yield _booking_event(trip_id, trip, state)
        trip["stage"] = "booked"
    elif status == "cancelled":
        trip["stage"] = "cancelled"
        yield _ev("cancelled", message="Plan cancelled. Nothing was booked or added to the calendar.")
    else:
        # A replan trigger before approval found nothing broken: show the plan for review again.
        planner.trip_graph.update_state(trip["config"], {}, as_node="research")
        async for e in _drive(trip_id, None):
            yield e
        return
    yield _ev("done", stats={"tool_calls": tool_calls, "total_ms": int((time.time() - t0) * 1000)})


async def _pause(trip_id: str, payload: dict) -> AsyncIterator[dict]:
    trip = TRIPS[trip_id]
    if isinstance(payload, dict) and payload.get("type") == "review_itinerary":
        state = _load().trip_graph.get_state(trip["config"]).values
        trip["version"] += 1
        itin = to_itinerary(state, trip["prefs"], trip["version"])
        trip["itinerary"] = itin
        trip["stage"] = "review"
        yield _ev("itinerary", itinerary=itin.model_dump())
        yield _ev("guardrail", name="hitl_plan_review", action="paused",
                  message="Waiting for the traveler to approve, revise or cancel the plan. Nothing is booked yet.")
        yield _ev("awaiting", trip_id=trip_id, stage="review")
    else:
        reqs = payload.get("action_requests", [])
        # Small models sometimes request the same call twice. Show each distinct
        # action once; the traveler's choice is applied to every copy of it.
        groups: dict[str, list[int]] = {}
        for i, r in enumerate(reqs):
            a = r.get("args", {}) or {}
            if r["name"] == "add_itinerary_to_calendar":  # only the itinerary matters
                key = f"cal|{a.get('itinerary_id')}"
            elif r["name"] == "mock_book":
                key = f"book|{str(a.get('stop_name', '')).lower()}|{a.get('party_size')}"
            else:
                key = r["name"] + json.dumps(a, sort_keys=True, default=str)
            groups.setdefault(key, []).append(i)
        trip["stage"] = "actions"
        trip["pending"] = reqs
        trip["groups"] = list(groups.values())
        yield _ev("guardrail", name="hitl_booking", action="paused",
                  message=f"Booking agent paused on {len(groups)} action(s) until the traveler confirms each one.")
        yield _ev("awaiting", trip_id=trip_id, stage="actions", requests=[
            {"id": str(n), "tool": reqs[idx[0]]["name"], "args": reqs[idx[0]].get("args", {}),
             "description": _describe(reqs[idx[0]], trip), "allowed": ["approve", "reject"]}
            for n, idx in enumerate(trip["groups"])])


def _describe(req: dict, trip: dict) -> str:
    """Plain-language text for an action the booking agent wants to take."""
    args = req.get("args", {}) or {}
    itin = trip.get("itinerary")
    if req["name"] == "mock_book":
        stop = next((s for s in (itin.stops if itin else []) if s.place.name.lower() == str(args.get("stop_name", "")).lower()), None)
        when = f" at {stop.start}" if stop else ""
        cost = f" Estimated ${stop.est_cost * int(args.get('party_size', 1)):.0f} is NOT charged; you pay at the venue." if stop and stop.est_cost else ""
        return f"Place a MOCK reservation hold{when} for {args.get('party_size', 1)}. No payment is taken.{cost}"
    if req["name"] == "add_itinerary_to_calendar":
        n = len(itin.stops) if itin else 0
        return f"Create Google Calendar links and an .ics file for all {n} stops."
    return f"{req['name']}({', '.join(f'{k}={v}' for k, v in args.items())})"


def _booking_event(trip_id: str, trip: dict, state: dict) -> dict:
    planner = _load()
    T = sys.modules["tools"]
    raw = state["itinerary"]
    holds = [{"code": c, "stop": b["stop"], "time": b["time"], "party_size": b["party_size"]}
             for c, b in T.BOOKINGS.items() if b["itinerary_id"] == raw["id"] and b.get("status") != "released"]
    itin = trip["itinerary"]
    calendared = T.ITINERARY_REGISTRY.get(raw["id"], {}).get("calendared", False)
    events, ics_url = [], ""
    if calendared and itin is not None:
        approved = itin.model_copy(update={"status": "approved"})
        APPROVED[approved.plan_id] = approved
        CAL_KEYS[approved.plan_id] = trip_id
        trip["itinerary"] = approved
        events = [e.model_dump() for e in create_calendar_events(approved)]
        ics_url = f"/api/calendar/{approved.plan_id}.ics"
    return _ev("booking", holds=holds, calendar_events=events, ics_url=ics_url,
               report=state.get("booking_report", ""), model=planner.MODEL_NAME)


# ---------------- public API (used by main.py) ----------------

async def start(trip_id: str, prefs: TripPreferences) -> AsyncIterator[dict]:
    try:
        planner = await asyncio.to_thread(_load)
        _check_model(planner)
    except Exception as e:
        yield _ev("error", message=str(e))
        return
    req = _to_request(prefs)
    TRIPS[trip_id] = {"prefs": prefs, "request": req, "version": 0, "stage": "running", "itinerary": None,
                      "model": planner.MODEL_NAME,
                      "config": {"configurable": {"thread_id": trip_id}, "run_name": f"daymaker:{trip_id}",
                                 "tags": ["daymaker-web", "phase2"], "recursion_limit": 60}}
    yield _ev("status", message=f"Planning with Phase 2 ({planner.MODEL_NAME}). A full plan usually takes 1-3 minutes.")
    async for e in _drive(trip_id, {"request": req, "disruption": None}):
        yield e


async def review(trip_id: str, action: str, feedback: str = "") -> AsyncIterator[dict]:
    from langgraph.types import Command
    yield _ev("status", message={"approve": "Plan approved. Booking agent is preparing mock holds and the calendar.",
                                  "revise": f"Revising: \"{feedback}\"",
                                  "cancel": "Cancelling."}.get(action, action))
    async for e in _drive(trip_id, Command(resume={"action": action, "feedback": feedback})):
        yield e


async def decide(trip_id: str, decisions: list[dict]) -> AsyncIterator[dict]:
    from langgraph.types import Command
    trip = TRIPS[trip_id]
    pending = trip.get("pending", [])
    groups = trip.get("groups") or [[i] for i in range(len(pending))]
    if len(decisions) != len(groups):
        yield _ev("error", message=f"Expected {len(groups)} decision(s), got {len(decisions)}.")
        return
    out: list[dict] = [{}] * len(pending)
    for d, idx in zip(decisions, groups):
        ok = d.get("type") == "approve"
        for i in idx:  # same choice for every duplicate copy
            out[i] = {"type": "approve"} if ok else {"type": "reject", "message": d.get("message") or "Declined by traveler"}
        yield _ev("guardrail", name="hitl_booking", action="passed" if ok else "blocked",
                  message=f"Traveler {'approved' if ok else 'rejected'} {pending[idx[0]]['name']}.")
    async for e in _drive(trip_id, Command(resume={"decisions": out})):
        yield e


async def replan(trip_id: str, trigger: ReplanTrigger) -> AsyncIterator[dict]:
    from langgraph.types import Command
    trip = TRIPS[trip_id]
    planner = _load()
    graph, cfg = planner.trip_graph, trip["config"]
    t = trigger.type
    if t == "custom":
        msg = str(trigger.details.get("message", "")).strip()
        yield _ev("status", message=f"Revising: \"{msg}\"")
        if trip["stage"] == "review":
            graph_input: Any = Command(resume={"action": "revise", "feedback": msg})
        else:
            graph.update_state(cfg, {"feedback": msg, "status": "revising", "replan_count": 0}, as_node="human_review")
            graph_input = None
    else:
        itin = trip["itinerary"]
        if t == "weather":
            first = itin.stops[0].start if itin and itin.stops else trip["request"]["start"]
            d = {"type": "rain", "from_hour": int(first[:2])}
        elif t == "running_late":
            d = {"type": "late", "minutes": int(trigger.details.get("minutes", 30))}
        else:  # closed
            stop = next((s for s in (itin.stops if itin else []) if s.id == trigger.details.get("stop_id")), None)
            if stop is None:
                yield _ev("error", message="Unknown stop.")
                return
            d = {"type": "closed", "name": stop.place.name}
        yield _ev("status", message="Replanning: " + {"rain": "rain is now forecast",
                                                     "late": f"running {d.get('minutes')} min late",
                                                     "closed": f"{d.get('name')} is closed"}[d["type"]] + ".")
        graph.update_state(cfg, {"disruption": d, "disruption_applied": False}, as_node="book_and_schedule")
        graph_input = None
    async for e in _drive(trip_id, graph_input):
        yield e
