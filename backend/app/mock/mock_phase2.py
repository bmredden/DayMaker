"""
MOCK Phase 2 agent. Simulates the tool calls a real agent would make
(weather, semantic search, web search, travel time) and streams them as
events so the frontend's activity feed, itinerary, guardrails, and replan
flow all work before the real agent exists.

Phase 2 team: replace the calls in app/phase2.py, not this file. Your agent
just needs to yield the same event dicts (see API_CONTRACT.md).
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import os
import time
import uuid
from typing import AsyncIterator, Optional
from urllib.parse import quote_plus

from ..guardrails import check_budget, check_tool_call
from ..schemas import (
    Itinerary, Place, ReplanRequest, SearchResult, Stop, Travel, TripPreferences, Weather,
)
from .. import phase1 as P1

DELAY = float(os.getenv("DAYMAKER_MOCK_DELAY", "0.45"))
MAX_WALK_LEG_MI = 2.5  # longest walk between two stops (road miles)


# ---------- small helpers ----------

def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes: int) -> str:
    minutes = max(0, min(minutes, 24 * 60 - 1))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def round5(m: int) -> int:
    return int(math.ceil(m / 5.0) * 5)


def haversine_mi(a: Place, b: Place) -> float:
    r = 3958.8
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def travel_between(a: Place, b: Place, mode: str) -> Travel:
    road_mi = haversine_mi(a, b) * 1.3
    if mode == "walking":
        mins = road_mi / 3.0 * 60
    elif mode == "transit":
        mins = road_mi / 12.0 * 60 + 8
    else:
        mins = road_mi / 28.0 * 60 + 5  # + parking
    return Travel(minutes=max(5, round5(int(mins))), mode=mode, distance_mi=round(road_mi, 1))


def mock_weather(date: str, force: Optional[str] = None) -> Weather:
    month = int(date[5:7]) if len(date) >= 7 else 6
    highs = {1: 38, 2: 44, 3: 54, 4: 62, 5: 72, 6: 84, 7: 93, 8: 90, 9: 79, 10: 65, 11: 50, 12: 39}
    high = highs.get(month, 70)
    winter = month in (11, 12, 1, 2)
    h = int(hashlib.md5(date.encode()).hexdigest(), 16)
    cond = force or ("partly cloudy" if h % 3 == 0 else "sunny")
    if cond in ("rain", "snow") and winter:
        cond = "snow" if force != "rain" else "rain"
    precip = {"rain": 85, "snow": 80}.get(cond, 10)
    summary = {
        "sunny": "Clear and sunny all day",
        "partly cloudy": "Partly cloudy, dry",
        "rain": "Rain likely from late morning on",
        "snow": "Snow showers through the afternoon",
    }.get(cond, cond.title())
    return Weather(condition=cond, summary=summary, high_f=high, low_f=high - 16, precip_chance=precip)


def _place_name(area: str) -> str:
    return "northern Utah" if area in ("", P1.ANYWHERE) else area.split(",")[0]


def _candidates(prefs: TripPreferences) -> tuple[str, list[SearchResult]]:
    """Phase 1 search (real or mock, whichever is switched on)."""
    resp = P1.search_places(prefs, limit=80)
    return resp.query_text, resp.results


def is_bad_weather(w: Weather) -> bool:
    return w.condition in ("rain", "snow", "storm") or w.precip_chance >= 60


def _ev(type_: str, **kw) -> dict:
    return {"type": type_, "ts": time.time(), **kw}


async def _tool(name: str, inp: dict, output: dict, summary: str, latency_ms: int = 0) -> AsyncIterator[dict]:
    call_id = f"call_{uuid.uuid4().hex[:8]}"
    yield _ev("tool_call", id=call_id, tool=name, input=inp)
    await asyncio.sleep(DELAY)
    yield _ev("tool_result", id=call_id, tool=name, output=output, summary=summary,
              latency_ms=latency_ms or int(DELAY * 1000 + (hash(name) % 300)))


# ---------- itinerary builder ----------

def build_itinerary(
    prefs: TripPreferences,
    candidates: list[SearchResult],
    weather: Weather,
    plan_id: str,
    version: int = 1,
    prefer_ids: set[str] | None = None,
    exclude_ids: set[str] | None = None,
    start_override: Optional[str] = None,
) -> Itinerary:
    prefer_ids = prefer_ids or set()
    exclude_ids = exclude_ids or set()
    bad = is_bad_weather(weather)

    def rank(c: SearchResult) -> float:
        s = c.score + (0.5 if c.id in prefer_ids else 0)
        if bad and c.category == "activity" and not c.indoor:
            s -= 1.0
        return s

    pool = sorted([c for c in candidates if c.id not in exclude_ids], key=rank, reverse=True)
    start, end = to_min(start_override or prefs.start_time), to_min(prefs.end_time)
    t = start
    used: set[str] = set()
    stops: list[Stop] = []
    spent = 0.0
    had = {"breakfast": start > 10 * 60 + 30, "lunch": False, "dinner": end < 19 * 60}
    prev: Optional[Place] = None
    warnings: list[str] = []

    def pick(kind: str, meal: Optional[str]) -> Optional[tuple[SearchResult, Travel, int]]:
        for c in pool:
            if c.id in used or c.category != kind:
                continue
            if meal and meal not in c.meals:
                continue
            if kind == "activity" and bad and not c.indoor:
                continue
            if spent + c.est_cost > prefs.budget:
                continue
            tr = travel_between(prev, c, prefs.transport) if prev else None
            if tr and tr.mode == "walking" and tr.distance_mi > MAX_WALK_LEG_MI:
                continue  # too far to walk from the last stop; a shorter day beats a long hike
            arrive = t + (tr.minutes if tr else 0)
            if c.hours:
                o, cl = to_min(c.hours.open), to_min(c.hours.close)
                if arrive < o:
                    if o - arrive > 30:
                        continue
                    arrive = o
                if arrive + min(c.duration_min, 45) > cl:
                    continue
            if arrive + c.duration_min > end + 15:
                continue
            return c, tr, arrive
        return None

    while t + 30 <= end and len(stops) < 7:
        if not had["breakfast"] and t <= 10 * 60:
            kind, meal = "food", "breakfast"
        elif not had["lunch"] and 11 * 60 + 15 <= t <= 14 * 60:
            kind, meal = "food", "lunch"
        elif not had["dinner"] and t >= 17 * 60 + 15:
            kind, meal = "food", "dinner"
        else:
            kind, meal = "activity", None

        got = pick(kind, meal)
        if not got:
            if meal:
                had[meal] = True
                if meal != "breakfast":
                    warnings.append(f"Couldn't fit a {meal} stop within budget and hours.")
                continue
            t += 30  # free time / nothing fits right now
            continue

        c, tr, arrive = got
        used.add(c.id)
        if meal:
            had[meal] = True
        dur = c.duration_min
        if c.hours:
            dur = min(dur, to_min(c.hours.close) - arrive)
        finish = min(arrive + dur, end)
        notes = []
        if meal:
            notes.append(meal.title())
        if c.booking_required:
            notes.append("Tickets/reservation recommended. Use the booking link; DayMaker never purchases.")
        if not c.indoor and weather.high_f < 45:
            notes.append("Cold out, dress warm.")
        place = Place(**c.model_dump(exclude={"score", "match_reasons"}))
        stops.append(Stop(
            id=f"stop-{len(stops) + 1}",
            place=place,
            start=to_hhmm(arrive),
            end=to_hhmm(finish),
            travel_from_prev=tr,
            est_cost=c.est_cost,
            notes=" ".join(notes),
            booking_url=(f"https://www.google.com/search?q={quote_plus(c.name + ' ' + (c.area or 'Utah') + ' tickets reservations')}"
                         if c.booking_required else ""),
        ))
        spent += c.est_cost
        prev = place
        t = finish + 10  # breathing room between stops

    if bad:
        warnings.append(f"{weather.summary}: favored indoor activities.")
    vibe_txt = ", ".join(prefs.vibes) if prefs.vibes else "easygoing"
    return Itinerary(
        plan_id=plan_id, version=version, date=prefs.date, area=prefs.area, weather=weather,
        stops=stops, total_cost=round(spent, 2), budget=prefs.budget, party_size=prefs.party_size,
        warnings=warnings,
        summary=f"A {vibe_txt} day in {_place_name(prefs.area)} with {len(stops)} stops, "
                f"about ${spent:.0f} per person.",
    )


# ---------- shared tail: verify, guardrails, emit ----------

async def _verify_and_finish(itin: Itinerary, prefs: TripPreferences, t0: float, n_calls: list[int]) -> AsyncIterator[dict]:
    # Verify hours via "web search" for each stop
    yield _ev("thought", message="Verifying opening hours for each stop with a web search.")
    for s in itin.stops:
        h = s.place.hours
        async for e in _tool("web_search", {"query": f"{s.place.name} hours {itin.date}"},
                             {"hours": h.model_dump() if h else None, "source": "mock"},
                             f"{s.place.name}: open {h.open}-{h.close}" if h else f"{s.place.name}: hours unknown"):
            yield e
        n_calls[0] += 1

    # Travel times
    legs = [s for s in itin.stops if s.travel_from_prev]
    if legs:
        yield _ev("thought", message=f"Calculating {len(legs)} travel legs ({prefs.transport}).")
        prev_name = itin.stops[0].place.name
        for s in itin.stops[1:]:
            tr = s.travel_from_prev
            async for e in _tool("travel_time", {"from": prev_name, "to": s.place.name, "mode": tr.mode},
                                 tr.model_dump(), f"{prev_name} → {s.place.name}: {tr.minutes} min ({tr.distance_mi} mi)"):
                yield e
            n_calls[0] += 1
            prev_name = s.place.name

    # Guardrail demo: the agent "wants" to buy tickets; middleware blocks it.
    ticketed = [s for s in itin.stops if s.place.booking_required]
    if ticketed:
        s = ticketed[0]
        yield _ev("thought", message=f"{s.place.name} usually needs tickets. Attempting to purchase them.")
        call_id = f"call_{uuid.uuid4().hex[:8]}"
        yield _ev("tool_call", id=call_id, tool="purchase_tickets",
                  input={"venue": s.place.name, "qty": prefs.party_size, "date": itin.date})
        await asyncio.sleep(DELAY / 2)
        g = check_tool_call("purchase_tickets")
        yield _ev("guardrail", id=call_id, name=g.guardrail, action="blocked", message=g.message,
                  safe_alternative=g.safe_alternative)
        yield _ev("thought", message="Purchase blocked by middleware. Adding booking links for the traveler instead.")

    b = check_budget(itin)
    yield _ev("guardrail", name=b.guardrail, action="blocked" if b.blocked else "passed", message=b.message)

    yield _ev("itinerary", itinerary=itin.model_dump())

    g = check_tool_call("create_calendar_events", approved=False)
    yield _ev("guardrail", name=g.guardrail, action="paused", message=g.message)

    yield _ev("done", stats={"tool_calls": n_calls[0], "total_ms": int((time.time() - t0) * 1000),
                             "stops": len(itin.stops), "version": itin.version})


# ---------- public mock entry points ----------

async def mock_plan_day(prefs: TripPreferences) -> AsyncIterator[dict]:
    t0 = time.time()
    n = [0]
    plan_id = f"plan_{uuid.uuid4().hex[:8]}"
    yield _ev("status", message=f"Planning your day in {_place_name(prefs.area)} on {prefs.date}.")
    yield _ev("thought", message="First I'll check the forecast, since that decides indoor vs. outdoor stops.")

    weather = mock_weather(prefs.date)
    async for e in _tool("get_weather", {"area": prefs.area, "date": prefs.date}, weather.model_dump(),
                         f"{weather.summary}, high {weather.high_f:.0f}°F, {weather.precip_chance}% precip"):
        yield e
    n[0] += 1

    q, cands = await asyncio.to_thread(_candidates, prefs)
    async for e in _tool("semantic_search", {"query": q, "area": prefs.area, "k": len(cands)},
                         {"count": len(cands), "top": [c.name for c in cands[:5]]},
                         f"{len(cands)} candidates. Top: {', '.join(c.name for c in cands[:3])}"):
        yield e
    n[0] += 1

    yield _ev("thought", message=f"Filtering to fit ${prefs.budget:.0f}/person, "
                                 f"{prefs.start_time}-{prefs.end_time}, and opening hours. Building a draft route.")
    await asyncio.sleep(DELAY)
    itin = build_itinerary(prefs, cands, weather, plan_id)

    async for e in _verify_and_finish(itin, prefs, t0, n):
        yield e


async def mock_replan(req: ReplanRequest) -> AsyncIterator[dict]:
    t0 = time.time()
    n = [0]
    prefs, old, trig = req.prefs, req.itinerary, req.trigger
    keep = {s.place.id for s in old.stops}
    weather = old.weather or mock_weather(prefs.date)
    exclude: set[str] = set()
    start_override = None

    yield _ev("status", message=f"Replanning (trigger: {trig.type.replace('_', ' ')}).")

    if trig.type == "weather":
        cond = trig.details.get("condition", "rain")
        yield _ev("thought", message="The forecast changed. Re-checking weather before swapping anything.")
        weather = mock_weather(prefs.date, force=cond)
        async for e in _tool("get_weather", {"area": prefs.area, "date": prefs.date}, weather.model_dump(),
                             f"Updated: {weather.summary}, {weather.precip_chance}% precip"):
            yield e
        n[0] += 1
        outdoor = [s.place.name for s in old.stops if not s.place.indoor and s.place.category == "activity"]
        if outdoor:
            yield _ev("thought", message=f"Replacing outdoor stops ({', '.join(outdoor)}) with indoor options; keeping the rest.")
        else:
            yield _ev("thought", message="All activities are already indoors, so the plan mostly holds.")

    elif trig.type == "running_late":
        mins = int(trig.details.get("minutes", 30))
        first = old.stops[0].start if old.stops else prefs.start_time
        start_override = to_hhmm(to_min(first) + mins)
        yield _ev("thought", message=f"Running {mins} min behind. Shifting the day to start at {start_override} "
                                     f"and dropping whatever no longer fits before {prefs.end_time}.")

    elif trig.type == "closed":
        sid = trig.details.get("stop_id")
        stop = next((s for s in old.stops if s.id == sid), None)
        if stop:
            exclude.add(stop.place.id)
            keep.discard(stop.place.id)
            async for e in _tool("web_search", {"query": f"{stop.place.name} closed today?"},
                                 {"status": "closed"}, f"{stop.place.name} is closed today"):
                yield e
            n[0] += 1
            yield _ev("thought", message=f"Finding a replacement for {stop.place.name} that fits the same time slot.")

    else:  # custom
        msg = str(trig.details.get("message", "")).strip()
        yield _ev("thought", message=f"Traveler asked: \"{msg}\". Re-searching with that added to the request.")
        prefs = prefs.model_copy(update={"notes": (prefs.notes + " " + msg).strip()})
        low = msg.lower()
        for word in ("vegetarian", "vegan", "gluten-free", "mexican", "sushi", "pizza", "burgers"):
            if word in low and word not in prefs.food_prefs:
                prefs.food_prefs.append(word)
        if "cheap" in low or "budget" in low:
            prefs = prefs.model_copy(update={"budget": max(20, prefs.budget * 0.6)})
        if "indoor" in low:
            weather = weather.model_copy(update={"precip_chance": 70})
        keep = set()

    q, cands = await asyncio.to_thread(_candidates, prefs)
    async for e in _tool("semantic_search", {"query": q, "area": prefs.area, "k": len(cands)},
                         {"count": len(cands)}, f"{len(cands)} candidates re-ranked"):
        yield e
    n[0] += 1

    itin = build_itinerary(prefs, cands, weather, old.plan_id, version=old.version + 1,
                           prefer_ids=keep, exclude_ids=exclude, start_override=start_override)
    old_ids = {s.place.id for s in old.stops}
    new_ids = {s.place.id for s in itin.stops}
    removed = [s.place.name for s in old.stops if s.place.id not in new_ids]
    added = [s.place.name for s in itin.stops if s.place.id not in old_ids]
    if removed or added:
        yield _ev("thought", message="Changes: " + "; ".join(
            ([f"removed {', '.join(removed)}"] if removed else []) + ([f"added {', '.join(added)}"] if added else [])))

    async for e in _verify_and_finish(itin, prefs, t0, n):
        yield e
