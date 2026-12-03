"""
Day Trip Planner -- Phase 2
IS 590R -- AI and Agentic Systems, Final Project

Phase 1 found candidate activities (location data + keyword/semantic search).
Phase 2 turns them into a real, schedulable day and acts on it -- safely:

  gather_context -> plan -> schedule -> validate --(issues?)--> plan  (auto-replan, max 3)
                                           |
                                        research (web search: hours / closures)
                                           |
                                      human_review  <-- interrupt: approve / revise / cancel
                                           |  approve
                                     book_and_schedule  <-- agent w/ HITL middleware on
                                           |                mock_book + add_itinerary_to_calendar,
                                           |                NoPurchaseGuardrail on every tool call
                                     check_conditions  --(rain / closure / forecast change)--> plan
                                           |
                                          END

Design rule carried over from the labs: the LLM only makes the *judgment*
call (which stops, in what order, how long). Everything checkable -- travel
time, opening hours, budget, weather vs. outdoor stops, "did it invent a
place?" -- is computed and enforced in code, and failures are fed back to
the LLM as concrete issues to fix.
"""

from __future__ import annotations

import argparse
import itertools
import json
import operator
import os
import re
import uuid
from datetime import datetime

from dotenv import load_dotenv
from pydantic import BaseModel, Field
from typing_extensions import Annotated, TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import (AgentMiddleware, HumanInTheLoopMiddleware,
                                         ModelCallLimitMiddleware, ToolCallLimitMiddleware)
from langchain.chat_models import init_chat_model
from langchain_core.messages import ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

import tools as T
from phase1_adapter import get_candidates, search_center

load_dotenv()

MODEL_NAME = os.getenv("PLANNER_MODEL", "ollama:qwen3:4b")  # e.g. anthropic:claude-haiku-4-5
_kwargs = {"reasoning": False} if MODEL_NAME.startswith("ollama:qwen3") else {}
model = init_chat_model(MODEL_NAME, temperature=0.2, **_kwargs)

MAX_AUTO_REPLANS = 3
RAIN_THRESHOLD = 50        # % precip probability that makes an outdoor stop a problem
MAX_IDLE_WAIT = 60         # minutes of waiting for a venue to open before we complain
MAX_EARLY_FINISH = 180     # minutes left unused at the end of the day before we complain
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# ==========================================================================
# State
# ==========================================================================

class TripState(TypedDict, total=False):
    request: dict             # area, date, start, end, budget, party_size, vibe, food
    location: dict            # geocoded area center + timezone
    candidates: list[dict]    # from Phase 1
    weather: dict             # {hour: {temp_f, precip_pct, conditions}}
    weather_summary: str
    plan: dict                # raw LLM choice: {stops: [{name, minutes}], rationale}
    itinerary: dict           # scheduled + priced itinerary
    issues: list[str]         # problems found by validate (fed back to plan)
    feedback: str             # human's revision request
    replan_count: int
    banned: list[str]         # stops that failed a hard check -- hidden from the planner
    disruption: dict | None   # simulated change, applied after booking (demo)
    disruption_applied: bool
    rechecked: bool
    booking_report: str
    status: str
    log: Annotated[list[str], operator.add]   # human-readable trace of decisions


# ==========================================================================
# Helpers
# ==========================================================================

def hm_to_min(hm: str) -> int:
    h, m = hm.split(":")
    return int(h) * 60 + int(m)


def min_to_hm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def find_candidate(name: str, candidates: list[dict]) -> dict | None:
    """Case/punctuation-insensitive exact match, then unique-substring match."""
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    target = norm(name)
    for c in candidates:
        if norm(c["name"]) == target:
            return c
    hits = [c for c in candidates if target and (target in norm(c["name"]) or norm(c["name"]) in target)]
    return hits[0] if len(hits) == 1 else None


def weather_during(weather: dict, start_min: int, end_min: int) -> list[tuple[int, dict]]:
    return [(h, weather[h]) for h in range(start_min // 60, (end_min - 1) // 60 + 1) if h in weather]


# ==========================================================================
# Nodes
# ==========================================================================

def mostly_wet(weather: dict, req: dict) -> bool:
    hours = [weather[h] for h in range(hm_to_min(req["start"]) // 60, hm_to_min(req["end"]) // 60) if h in weather]
    return bool(hours) and sum(h["precip_pct"] >= RAIN_THRESHOLD for h in hours) / len(hours) >= 0.6


def gather_context(state: TripState) -> dict:
    req = state["request"]
    loc = T.geocode(req["area"])
    weather = T.get_hourly_weather(loc["lat"], loc["lon"], req["date"])
    # Phase 1 suggests "replan on rain = search again with indoor_only=True".
    # We do that up front when most of the day is wet, so the pool isn't all outdoors.
    wet = mostly_wet(weather, req)
    geo = (loc["lat"], loc["lon"])
    raw = get_candidates(req, indoor_only=wet, center=geo)
    if req.get("transport") == "walking":
        # A walking day starts where the walkable places are (the picked town's
        # center), not wherever the geocoder put the town or region.
        lat, lon = search_center(req, geo)
        loc = {**loc, "lat": lat, "lon": lon}
    # Deterministic pre-filter: drop anything closed that weekday or whose hours
    # can't fit a visit inside the trip window. The LLM never sees them.
    weekday = datetime.strptime(req["date"], "%Y-%m-%d").weekday()
    t0, t1 = hm_to_min(req["start"]), hm_to_min(req["end"])
    cands = [c for c in raw if weekday not in c.get("closed_days", [])
             and max(t0, hm_to_min(c["open"])) + min(c["duration_min"], 60) <= min(t1, hm_to_min(c["close"]))]
    summary = T.summarize_weather(weather, hm_to_min(req["start"]) // 60, hm_to_min(req["end"]) // 60)
    return {
        "location": loc, "candidates": cands, "weather": weather,
        "weather_summary": summary, "replan_count": 0, "issues": [], "banned": [],
        "log": [f"Context: {loc['name']} ({req.get('transport', 'driving')}), Phase 1 returned {len(raw)} candidates"
                + (" (indoor only -- wet day)" if wet else "") + f", {len(cands)} fit the day. Weather: {summary}"],
    }


class PlannedStop(BaseModel):
    name: str = Field(description="Exact activity name copied from the candidate list")
    minutes: int = Field(description="How long to spend there, in minutes")


class Plan(BaseModel):
    stops: list[PlannedStop] = Field(description="Stops in visiting order")
    rationale: str = Field(description="One or two sentences on why this plan fits")


def _candidate_table(cands: list[dict], weekday: int) -> str:
    rows = []
    for c in cands:
        closed = " CLOSED TODAY" if weekday in c.get("closed_days", []) else ""
        rows.append(
            f"- {c['name']} | {c['category']} | ${c['cost']:.0f}/person | ~{c['duration_min']} min | "
            f"{'indoor' if c['indoor'] else 'OUTDOOR'} | open {c['open']}-{c['close']}{closed} | {c['description']}"
        )
    return "\n".join(rows)


def _fallback_plan(state: TripState) -> Plan:
    """Deterministic plan if the LLM output can't be parsed -- keeps the demo alive."""
    req, weekday = state["request"], datetime.strptime(state["request"]["date"], "%Y-%m-%d").weekday()
    wet = any(w["precip_pct"] >= RAIN_THRESHOLD for w in state["weather"].values())
    pool = [c for c in state["candidates"] if weekday not in c.get("closed_days", [])
            and not (wet and not c["indoor"])]
    acts = [c for c in pool if c["category"] != "food"][:3]
    food = [c for c in pool if c["category"] == "food"][:1] if req["food"] else []
    stops = acts[:2] + food + acts[2:]
    return Plan(stops=[PlannedStop(name=c["name"], minutes=c["duration_min"]) for c in stops],
                rationale="Fallback plan (LLM output could not be parsed).")


def plan(state: TripState) -> dict:
    req = state["request"]
    weekday = datetime.strptime(req["date"], "%Y-%m-%d").weekday()
    visible = [c for c in state["candidates"] if c["name"] not in state.get("banned", [])]
    budget_pp = req["budget"] / max(1, req["party_size"])
    most = max(1, min(5, len(visible)))
    how_many = f"{min(3, most)}-{most}" if most > 1 else "1"
    prompt = f"""You are planning a one-day trip. Choose {how_many} stops ONLY from the candidate list
and put them in a sensible order (minimize backtracking, meals at meal times).

Trip: {req['area']} on {DAY_NAMES[weekday]} {req['date']}, {req['start']}-{req['end']}.
Getting around: {req.get('transport', 'driving')}. Party size: {req['party_size']}. Total budget: ${req['budget']:.0f} (about ${budget_pp:.0f}/person).
Vibe: {req['vibe']}. Include a food stop: {'yes' if req['food'] else 'no'}.
Weather: {state['weather_summary']}

Rules:
- Use names EXACTLY as written in the candidate list. Never invent places.
- Don't pick places marked CLOSED TODAY.
- Prefer indoor stops during wet hours; schedule outdoor stops in dry hours.
- Visits must fit inside each place's opening hours. Travel time is added for you.

Candidates:
{_candidate_table(visible, weekday)}
"""
    if state.get("issues"):
        prompt += "\nYOUR PREVIOUS PLAN HAD THESE PROBLEMS -- FIX ALL OF THEM:\n" + \
                  "\n".join(f"- {i}" for i in state["issues"])
        if state.get("itinerary"):
            prompt += "\nPrevious plan: " + " -> ".join(s["name"] for s in state["itinerary"]["stops"])
    if state.get("feedback"):
        prompt += f"\n\nThe traveler reviewed the last plan and asked for: {state['feedback']}"

    try:
        choice = model.with_structured_output(Plan).invoke(prompt)
        if choice is None or not choice.stops:
            raise ValueError("empty plan")
        note = "LLM plan"
    except Exception as ex:
        choice, note = _fallback_plan(state), f"fallback plan ({type(ex).__name__})"

    return {"plan": choice.model_dump(), "feedback": "",
            "log": [f"Plan #{state.get('replan_count', 0) + 1} ({note}): "
                    + " -> ".join(s.name for s in choice.stops)]}


def schedule(state: TripState) -> dict:
    """Pure code: resolve names, add real travel times, wait for opening, price it."""
    req, loc = state["request"], state["location"]
    banned = set(state.get("banned", []))
    cands = [c for c in state["candidates"] if c["name"] not in banned]
    unknown, seen = [], set()

    mode = req.get("transport") or "driving"

    def visit(c: dict, minutes: int, cur: int, prev: tuple, fast: bool = False) -> dict:
        if fast:
            travel, src = T.estimate_minutes(prev, (c["lat"], c["lon"]), mode), "estimate"
        else:
            travel, src = T.travel_minutes(prev, (c["lat"], c["lon"]), mode)
        arrive = cur + travel
        start = max(arrive, hm_to_min(c["open"]))
        end = start + max(20, min(int(minutes or c["duration_min"]), 240))
        wx = weather_during(state["weather"], start, end)
        return {
            "name": c["name"], "category": c["category"], "address": c["address"],
            "indoor": c["indoor"], "reservation": c.get("reservation", False),
            "hotel_partner": c.get("hotel_partner", False),
            "url": c.get("url", ""), "why": c["description"],
            "cost": c["cost"], "open": c["open"], "close": c["close"],
            "closed_days": c.get("closed_days", []), "lat": c["lat"], "lon": c["lon"],
            "travel_min": travel, "travel_src": src, "wait_min": start - arrive,
            "start": min_to_hm(start), "end": min_to_hm(end),
            "weather": ((f"{wx[0][1]['temp_f']}°F, " if wx[0][1].get("temp_f") is not None else "")
                        + f"{wx[0][1]['conditions']}, "
                        f"{max(w['precip_pct'] for _, w in wx)}% precip") if wx else "n/a",
            "max_precip": max((w["precip_pct"] for _, w in wx), default=0),
            "source": "llm",
        }

    chosen = []
    for p in state["plan"]["stops"]:
        c = find_candidate(p["name"], cands)
        if c is None:
            unknown.append(p["name"])
        elif c["name"] not in seen:
            seen.add(c["name"])
            chosen.append((c, p["minutes"], "llm"))

    end_of_day = hm_to_min(req["end"])
    day_start = hm_to_min(req["start"])

    def simulate(seq, fast=False):
        cur, prev, out = day_start, (loc["lat"], loc["lon"]), []
        for c, minutes, src in seq:
            stop = {**visit(c, minutes, cur, prev, fast), "source": src}
            out.append(stop)
            cur, prev = hm_to_min(stop["end"]), (c["lat"], c["lon"])
        return out, cur

    def cost(seq):
        """(hard violations, idle minutes, travel+meal-time penalty) -- lower is better."""
        out, cur = simulate(seq, fast=True)
        viol = sum((hm_to_min(x["end"]) > hm_to_min(x["close"]))
                   + (x["wait_min"] > MAX_IDLE_WAIT)
                   + (not x["indoor"] and x["max_precip"] >= RAIN_THRESHOLD) for x in out)
        viol += cur > end_of_day
        viol += req["food"] and not any(x["category"] == "food" for x in out)  # model often forgets the meal
        idle = sum(x["wait_min"] for x in out) + max(0, end_of_day - cur - MAX_EARLY_FINISH)
        meal_off = sum(1 for x in out if x["category"] == "food" and x["cost"] > 10 and not (
            11 * 60 <= hm_to_min(x["start"]) <= 14 * 60 or 17 * 60 <= hm_to_min(x["start"]) <= 20 * 60 + 30))
        return viol, idle, sum(x["travel_min"] for x in out) + 60 * meal_off

    # 1) Ordering is done in code. The LLM picks WHAT; we try every order of its
    #    picks (<=120 for 5 stops; travel times are cached) and keep the one with the
    #    fewest hard violations, then least idle time, then least travel. This also
    #    moves outdoor stops into dry hours when possible.
    fixed = state.get("fixed_order", False)  # recheck of a booked plan: test it as-is
    def best_order(seq):
        if fixed or len(seq) > 6:
            return seq
        rank = {c["name"]: i for i, (c, _, _) in enumerate(seq)}
        return list(min(itertools.permutations(seq), key=lambda o: (
            cost(list(o)), sum(abs(i - rank[c["name"]]) for i, (c, _, _) in enumerate(o)))))

    chosen = best_order(chosen)

    # 2) Gap filling. Small models are bad at "add another stop", so if the day has
    #    a long wait (e.g. 5h before an 18:00 show) or ends early, insert the best
    #    remaining Phase 1 candidates (relevance order) wherever they reduce
    #    violations/idle time without breaking the budget.
    def spend(seq):
        return sum(c["cost"] for c, _, _ in seq) * req["party_size"]

    while not fixed and len(chosen) < 6:
        base = cost(chosen)
        if base[:2] == (0, 0):
            break
        used = {c["name"] for c, _, _ in chosen}
        has_meal = any(c["category"] == "food" and c["cost"] > 10 for c, _, _ in chosen)
        best = None
        for c in cands:
            if c["name"] in used or (c["category"] == "food" and c["cost"] > 10 and has_meal):
                continue
            if c["cost"] and spend(chosen) + c["cost"] * req["party_size"] > req["budget"]:
                continue  # free places can always fill a gap
            for i in range(len(chosen) + 1):
                trial = chosen[:i] + [(c, c["duration_min"], "auto-fill")] + chosen[i:]
                tc = cost(trial)
                if tc[:2] < base[:2] and (best is None or tc < best[0]):
                    best = (tc, trial)
            if best:  # take the highest-ranked candidate that helps
                break
        if not best:
            break
        chosen = best[1]

    # 3) Meal swap. If food was requested but no meal fits the budget as an
    #    extra stop, swap out a non-food stop for the best-ranked meal that does.
    if not fixed and req["food"] and not any(c["category"] == "food" for c, _, _ in chosen):
        best = None
        for f in (c for c in cands if c["category"] == "food"):
            for i, (c, _, _) in enumerate(chosen):
                trial = chosen[:i] + [(f, f["duration_min"], "auto-fill")] + chosen[i + 1:]
                if spend(trial) <= req["budget"] and (best is None or cost(trial) < best[0]):
                    best = (cost(trial), trial)
            if best:
                break
        if best:
            chosen = best[1]

    if any(src == "auto-fill" for _, _, src in chosen):
        chosen = best_order(chosen)  # re-sequence with the new stops included
    stops, cur = simulate(chosen)

    itin = {
        "id": uuid.uuid4().hex[:8], "date": req["date"], "area": loc["name"],
        "timezone": loc["timezone"], "stops": stops, "unknown": unknown,
        "total_cost": sum(s["cost"] for s in stops) * req["party_size"],
        "ends_at": min_to_hm(cur), "rationale": state["plan"]["rationale"],
    }
    return {"itinerary": itin}


def validate(state: TripState) -> dict:
    """Hard checks. Every problem becomes a concrete instruction for the replanner."""
    req, itin = state["request"], state["itinerary"]
    weekday = datetime.strptime(req["date"], "%Y-%m-%d").weekday()
    issues, banned = [], set(state.get("banned", []))

    for name in itin["unknown"]:
        if find_candidate(name, [{"name": b} for b in banned]):
            issues.append(f"'{name}' is unavailable today (closed or rained out). Pick a different stop.")
        else:
            issues.append(f"'{name}' is not in the candidate list. Only use listed names.")
    # Only ask for more stops / a meal if the candidate list actually has them.
    # A walking day in a small town may have just 1-2 places nearby, and the
    # plan is meant to stay short then (re-asking only makes the model invent names).
    pool = [c for c in state["candidates"] if c["name"] not in banned]
    if len(itin["stops"]) < 2 and len(pool) >= 2:
        issues.append("Plan has fewer than 2 valid stops. Pick 3-5 stops.")
    for s in itin["stops"]:
        if weekday in s["closed_days"]:
            issues.append(f"{s['name']} is closed on {DAY_NAMES[weekday]}s. Replace it.")
            banned.add(s["name"])
        if hm_to_min(s["end"]) > hm_to_min(s["close"]):
            issues.append(f"{s['name']} closes at {s['close']} and can't fit in this plan "
                          f"(best slot found: {s['start']}-{s['end']}). Replace it.")
            banned.add(s["name"])
        if s["wait_min"] > MAX_IDLE_WAIT:
            issues.append(f"{s['wait_min']} min of waiting before {s['name']} opens at "
                          f"{s['open']}, even in the best order. Replace it.")
            banned.add(s["name"])
        if not s["indoor"] and s["max_precip"] >= RAIN_THRESHOLD:
            issues.append(f"{s['name']} is OUTDOORS but rain is likely ({s['max_precip']}%) "
                          f"during {s['start']}-{s['end']}. Swap for an indoor stop or move it to a dry hour.")
            banned.add(s["name"])
    if hm_to_min(itin["ends_at"]) > hm_to_min(req["end"]):
        issues.append(f"Day ends at {itin['ends_at']}, past the {req['end']} end time. "
                      "Drop a stop or shorten visits.")
    if itin["total_cost"] > req["budget"]:
        priciest = max(itin["stops"], key=lambda x: x["cost"])
        issues.append(f"Total cost ${itin['total_cost']:.0f} exceeds budget ${req['budget']:.0f}. "
                      f"{priciest['name']} (${priciest['cost']:.0f}/person) was removed; use cheaper or free stops.")
        banned.add(priciest["name"])
    if req["food"] and not any(s["category"] == "food" for s in itin["stops"])             and any(c["category"] == "food" for c in pool):
        issues.append("Traveler wants food but no food stop is included. Add one at a meal time.")

    # Small models often ignore "please replace X". So anything that failed a hard
    # check (closed, rained out, can't fit its hours, over budget) is removed from the candidate list
    # in code -- the replanner literally cannot pick it again.
    return {"issues": issues, "banned": sorted(banned),
            "log": [f"Validate: {len(issues)} issue(s)" + (": " + " | ".join(issues) if issues else "")]}


def route_after_validate(state: TripState) -> str:
    if state["issues"] and state.get("replan_count", 0) < MAX_AUTO_REPLANS:
        return "bump_replan"
    return "research"


def bump_replan(state: TripState) -> dict:
    return {"replan_count": state.get("replan_count", 0) + 1}


def research(state: TripState) -> dict:
    """Web search each stop for current hours / closures. Advisory only, never blocking."""
    itin = dict(state["itinerary"])
    stops = []
    for s in itin["stops"]:
        hits = T.search_web(f"{s['name']} {state['location']['name']} hours closures {state['request']['date'][:4]}", 2)
        s = {**s, "web": [{"title": h["title"], "url": h["url"], "snippet": h["snippet"][:160]} for h in hits]}
        stops.append(s)
    itin["stops"] = stops
    found = sum(bool(s["web"]) for s in stops)
    return {"itinerary": itin, "log": [f"Research: web results for {found}/{len(stops)} stops"]}


def human_review(state: TripState) -> dict:
    """HITL #1: nothing is booked or calendared until the traveler approves the plan."""
    decision = interrupt({
        "type": "review_itinerary",
        "itinerary": state["itinerary"],
        "unresolved_issues": state["issues"],
        "weather_summary": state["weather_summary"],
        "options": ["approve", "revise", "cancel"],
    })
    action = decision.get("action", "cancel")
    if action == "revise":
        fb = decision.get("feedback", "")
        unbanned = [b for b in state.get("banned", []) if b.lower() in fb.lower()]
        return {"feedback": fb, "replan_count": 0, "status": "revising",
                "banned": [b for b in state.get("banned", []) if b not in unbanned],
                "log": [f"Human: revise -> {decision.get('feedback', '')!r}"]}
    return {"status": "approved" if action == "approve" else "cancelled",
            "log": [f"Human: {action}"]}


def route_after_review(state: TripState) -> str:
    return {"approved": "book_and_schedule", "revising": "plan"}.get(state["status"], END)


# ---------------- booking agent + guardrail ----------------

class NoPurchaseGuardrail(AgentMiddleware):
    """
    Hard 'don't buy anything' guardrail. Runs at tool-execution time, i.e. AFTER
    the human approval step -- so even an approved (or edited) call can't spend
    money. Blocks:
      * any tool not on the allowlist (e.g. a hallucinated `purchase_tickets`)
      * any arguments that look like payment details or a purchase intent
    and verifies mock_book's output really says no payment was taken.
    """
    ALLOWED = {"web_search", "mock_book", "add_itinerary_to_calendar"}
    PAYMENT_KEYS = re.compile(r"card|cvv|cvc|payment|billing|purchase|checkout|pay\b|buy", re.I)
    CARD_NUMBER = re.compile(r"\b(?:\d[ -]?){13,19}\b")

    def __init__(self):
        super().__init__()
        self.blocked: list[str] = []

    def _block(self, request, reason: str) -> ToolMessage:
        self.blocked.append(f"{request.tool_call['name']}: {reason}")
        return ToolMessage(
            content=f"BLOCKED by no-purchase guardrail: {reason}. Purchases are never allowed; "
                    "the traveler completes any payment themselves.",
            tool_call_id=request.tool_call["id"], name=request.tool_call["name"], status="error",
        )

    def wrap_tool_call(self, request, handler):
        name, args = request.tool_call["name"], request.tool_call.get("args", {}) or {}
        if name not in self.ALLOWED:
            return self._block(request, f"tool '{name}' is not on the allowlist")
        for k, v in args.items():
            if self.PAYMENT_KEYS.search(str(k)):
                return self._block(request, f"payment-like argument '{k}'")
            if name != "web_search" and isinstance(v, str) and self.CARD_NUMBER.search(v):
                return self._block(request, "argument contains what looks like a card number")
        result = handler(request)
        if name == "mock_book" and isinstance(result, ToolMessage) and "MOCK HOLD" in str(result.content) \
                and "No payment taken" not in str(result.content):
            return self._block(request, "booking result did not confirm 'No payment taken'")
        return result


def build_booking_agent(guardrail: NoPurchaseGuardrail, n_bookings: int):
    # No checkpointer here: the outer graph's checkpointer catches the
    # interrupts (same pattern as lab 6).
    return create_agent(
        model,
        tools=[T.web_search, T.mock_book, T.add_itinerary_to_calendar],
        system_prompt=(
            "You finalize an approved day-trip itinerary. You may place MOCK reservation "
            "holds and add the itinerary to the calendar. You must NEVER purchase anything, "
            "ask for payment details, or claim something was paid for. Call exactly the "
            "tools you are told to, then reply with a short summary for the traveler. "
            "Only report what the tool results say: holds are MOCK holds, and the calendar "
            "tool produces add-to-calendar links and an .ics file -- don't say events are "
            "already in their calendar unless the result says 'Created in Google Calendar'."
        ),
        middleware=[
            HumanInTheLoopMiddleware(
                interrupt_on={
                    "mock_book": {"allowed_decisions": ["approve", "edit", "reject"]},
                    "add_itinerary_to_calendar": {"allowed_decisions": ["approve", "reject"]},
                    "web_search": False,
                },
                description_prefix="Confirm before this happens",
            ),
            guardrail,
            # Small models like to repeat tool calls; cap them to what the plan needs.
            ToolCallLimitMiddleware(tool_name="mock_book", run_limit=max(1, n_bookings)),
            ToolCallLimitMiddleware(tool_name="add_itinerary_to_calendar", run_limit=1),
            ModelCallLimitMiddleware(run_limit=n_bookings + 4),
        ],
    )


def book_and_schedule(state: TripState) -> dict:
    itin, party = state["itinerary"], state["request"]["party_size"]
    T.ITINERARY_REGISTRY[itin["id"]] = itin
    # Which stops need a hold is decided in code, not by the model.
    to_book = [s["name"] for s in itin["stops"] if s["reservation"]]
    instructions = [f"Itinerary id: {itin['id']} (party of {party})."]
    for n in to_book:
        instructions.append(f"Call mock_book(itinerary_id='{itin['id']}', stop_name='{n}', party_size={party}).")
    instructions.append(f"Then call add_itinerary_to_calendar(itinerary_id='{itin['id']}') once.")

    guardrail = NoPurchaseGuardrail()
    result = build_booking_agent(guardrail, len(to_book)).invoke(
        {"messages": [{"role": "user", "content": "\n".join(instructions)}]})

    tool_out = [m.content for m in result["messages"] if isinstance(m, ToolMessage)
                and "limit exceeded" not in str(m.content)]
    summary = result["messages"][-1].text.split("</think>")[-1].strip()  # drop leaked reasoning
    report = "\n\n".join(tool_out + [summary])
    if guardrail.blocked:
        report += "\n\nGuardrail blocked: " + "; ".join(guardrail.blocked)
    held = sum(1 for b in T.BOOKINGS.values() if b["itinerary_id"] == itin["id"] and b.get("status") != "released")
    calendared = bool(T.ITINERARY_REGISTRY.get(itin["id"], {}).get("calendared"))
    return {"booking_report": report, "status": "booked",
            "log": [f"Booked: {held} of {len(to_book)} hold(s) placed; "
                    f"calendar {'added' if calendared else 'not added'}; "
                    f"{len(guardrail.blocked)} guardrail block(s)"]}


def check_conditions(state: TripState) -> dict:
    """
    Replan trigger, ONLY when the traveler asks for one. After the plan is
    approved and booked, nothing changes it on its own: there is no automatic
    forecast re-check. A disruption (rain / closed / running late) is set only
    when the traveler reports it (the app's replan buttons, or --simulate in
    the CLI). If the itinerary no longer works under that disruption, release
    the mock holds and send it back to the planner (and to human review again).
    """
    updates: dict = {"rechecked": True}
    weather, cands = dict(state["weather"]), list(state["candidates"])
    what = None

    d = state.get("disruption")
    if d and not state.get("disruption_applied"):
        updates["disruption_applied"] = True
        if d["type"] == "rain":
            for h in range(d["from_hour"], 24):
                weather[h] = {**weather.get(h, {"temp_f": None}), "precip_pct": 85, "conditions": "rain"}
            what = f"Forecast update: rain from {d['from_hour']}:00"
            # Top up the pool with Phase 1's indoor results so the replanner has options.
            have = {c["name"] for c in cands}
            cands += [c for c in get_candidates(state["request"], indoor_only=True,
                                                 center=(state["location"]["lat"], state["location"]["lon"])) if c["name"] not in have]
        elif d["type"] == "closed":
            updates["banned"] = sorted(set(state.get("banned", [])) | {d["name"]})
            what = f"{d['name']} closed unexpectedly"
        elif d["type"] == "late":
            # Running late: the day now starts N minutes after the first stop was
            # supposed to. Re-time the same stops; if that breaks anything
            # (past closing / past the end time), replan from the new start.
            first = state["itinerary"]["stops"][0]["start"] if state["itinerary"]["stops"] else state["request"]["start"]
            new_start = min_to_hm(min(hm_to_min(first) + int(d["minutes"]), 23 * 60 + 59))
            updates["request"] = {**state["request"], "start": new_start}
            what = f"Running {d['minutes']} min late (day now starts {new_start})"
    # No disruption reported -> the approved plan stands as-is, even if the
    # live forecast has changed since planning.

    if what is None:
        return updates

    itin = state["itinerary"]
    probe = {**state, "weather": weather, "candidates": cands,
             "request": updates.get("request", state["request"]),
             "banned": updates.get("banned", state.get("banned", []))}
    rescheduled = schedule({**probe, "fixed_order": True, "plan": {"stops": [{"name": s["name"], "minutes":
                    hm_to_min(s["end"]) - hm_to_min(s["start"])} for s in itin["stops"]],
                    "rationale": itin["rationale"]}})
    v = validate({**probe, **rescheduled})
    issues = v["issues"]
    # Only NEW problems trigger a replan. Issues the traveler already saw at
    # review and approved anyway (e.g. "no food stop") must not undo the booking.
    accepted = set(state.get("issues", []))
    new_issues = [i for i in issues if i not in accepted]
    req = probe["request"]
    summary = T.summarize_weather(weather, hm_to_min(req["start"]) // 60, hm_to_min(req["end"]) // 60)

    if new_issues:
        released = 0
        for code, b in T.BOOKINGS.items():
            if b["itinerary_id"] == itin["id"] and b.get("status") != "released":
                b["status"] = "released"
                released += 1
        held_note = f"{released} mock hold(s) released, " if released else ""
        return {**updates, "weather": weather, "candidates": cands, "weather_summary": summary,
                "issues": issues, "banned": v["banned"], "replan_count": 0, "status": "replanning",
                "log": [f"{what} -> itinerary broken, {held_note}replanning: " + " | ".join(new_issues)]}
    if d and d["type"] == "late":  # still works, but every time moved -- keep the re-timed version
        shifted = {**rescheduled["itinerary"], "id": itin["id"]}
        T.ITINERARY_REGISTRY[itin["id"]] = shifted
        return {**updates, "itinerary": shifted, "weather_summary": summary, "issues": issues,
                "log": [f"{what} -> same stops still fit, times shifted"]}
    return {**updates, "weather": weather, "weather_summary": summary, "issues": issues,
            "log": [f"{what} -> itinerary still OK" + (" (no new issues)" if issues else "")]}


def route_after_check(state: TripState) -> str:
    return "plan" if state.get("status") == "replanning" else END


# ==========================================================================
# Graph
# ==========================================================================

g = StateGraph(TripState)
for name, fn in [("gather_context", gather_context), ("plan", plan), ("schedule", schedule),
                 ("validate", validate), ("bump_replan", bump_replan), ("research", research),
                 ("human_review", human_review), ("book_and_schedule", book_and_schedule),
                 ("check_conditions", check_conditions)]:
    g.add_node(name, fn)
g.add_edge(START, "gather_context")
g.add_edge("gather_context", "plan")
g.add_edge("plan", "schedule")
g.add_edge("schedule", "validate")
g.add_conditional_edges("validate", route_after_validate, ["bump_replan", "research"])
g.add_edge("bump_replan", "plan")
g.add_edge("research", "human_review")
g.add_conditional_edges("human_review", route_after_review, ["book_and_schedule", "plan", END])
g.add_edge("book_and_schedule", "check_conditions")
g.add_conditional_edges("check_conditions", route_after_check, ["plan", END])
trip_graph = g.compile(checkpointer=InMemorySaver())


# ==========================================================================
# CLI driver (invoke -> handle interrupt -> resume, like lab 6)
# ==========================================================================

def print_itinerary(itin: dict, issues: list[str], weather_summary: str):
    print(f"\n{'=' * 72}\n{itin['area']} -- {itin['date']}   (itinerary {itin['id']})")
    print(f"Weather: {weather_summary}\n{'-' * 72}")
    for s in itin["stops"]:
        res = ("  [reservation]" if s["reservation"] else "") + ("  [auto-fill]" if s.get("source") == "auto-fill" else "")
        print(f"  ({s['travel_min']} min {s['travel_src']})" + (f", wait {s['wait_min']} min" if s["wait_min"] else ""))
        print(f"{s['start']}-{s['end']}  {s['name']}  ${s['cost']:.0f}/pp  "
              f"{'indoor' if s['indoor'] else 'outdoor'}  {s['weather']}{res}")
        for w in s.get("web", [])[:1]:
            print(f"      web: {w['title'][:70]} -- {w['url']}")
    print(f"{'-' * 72}\nTotal ${itin['total_cost']:.0f}  |  done by {itin['ends_at']}  |  {itin['rationale']}")
    if issues:
        print("Unresolved issues (planner could not fix automatically):")
        for i in issues:
            print(f"  ! {i}")


def ask_review(payload: dict, auto: bool) -> dict:
    print_itinerary(payload["itinerary"], payload["unresolved_issues"], payload["weather_summary"])
    if auto:
        print("[auto] approve")
        return {"action": "approve"}
    while True:
        a = input("\napprove / revise / cancel? ").strip().lower()
        if a in ("approve", "cancel"):
            return {"action": a}
        if a == "revise":
            fb = input("What should change? ").strip()
            if NoPurchaseGuardrail.CARD_NUMBER.search(fb):
                print("Please don't enter payment details -- this planner never buys anything.")
                continue
            return {"action": "revise", "feedback": fb}


def ask_tool_approval(payload, auto: bool) -> dict:
    decisions = []
    for req in payload["action_requests"]:
        print(f"\n--- Confirm: {req['name']}({json.dumps(req['args'])})")
        if auto:
            print("[auto] approve")
            decisions.append({"type": "approve"})
            continue
        a = ""
        while a not in ("approve", "reject", "edit"):
            a = input("approve / edit / reject? ").strip().lower()
        if a == "approve":
            decisions.append({"type": "approve"})
        elif a == "reject":
            decisions.append({"type": "reject", "message": input("Reason: ") or "Declined by traveler"})
        else:
            args = dict(req["args"])
            if "party_size" in args:
                args["party_size"] = int(input(f"Party size [{args['party_size']}]: ") or args["party_size"])
            decisions.append({"type": "edit", "edited_action": {"name": req["name"], "args": args}})
    return {"decisions": decisions}


def run_trip(request: dict, disruption: dict | None = None, auto: bool = False,
             thread_id: str | None = None) -> dict:
    thread_id = thread_id or f"trip-{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread_id}, "run_name": f"trip_graph:{thread_id}",
              "tags": ["final-project", "phase2"], "recursion_limit": 60}
    result = trip_graph.invoke({"request": request, "disruption": disruption}, config=config)
    while "__interrupt__" in result:
        payload = result["__interrupt__"][0].value
        if isinstance(payload, dict) and payload.get("type") == "review_itinerary":
            resume = ask_review(payload, auto)
        else:
            resume = ask_tool_approval(payload, auto)
        result = trip_graph.invoke(Command(resume=resume), config=config)
    return result


def parse_args():
    p = argparse.ArgumentParser(description="Day trip planner -- Phase 2")
    p.add_argument("--area", default="Provo, UT")
    p.add_argument("--date", default=datetime.now().strftime("%Y-%m-%d"), help="YYYY-MM-DD")
    p.add_argument("--start", default="10:00")
    p.add_argument("--end", default="20:00")
    p.add_argument("--budget", type=float, default=80, help="total for the whole party, USD")
    p.add_argument("--party", type=int, default=2)
    p.add_argument("--vibe", default="artsy, relaxed, scenic")
    p.add_argument("--no-food", action="store_true")
    p.add_argument("--simulate", help="disruption after booking: 'rain:13', 'closed:Black Sheep Cafe' or 'late:45'")
    p.add_argument("--auto", action="store_true", help="auto-approve every HITL step (testing only)")
    return p.parse_args()


if __name__ == "__main__":
    a = parse_args()
    disruption = None
    if a.simulate:
        kind, _, val = a.simulate.partition(":")
        disruption = ({"type": "rain", "from_hour": int(val)} if kind == "rain"
                      else {"type": "late", "minutes": int(val)} if kind == "late"
                      else {"type": "closed", "name": val})
    final = run_trip(
        {"area": a.area, "date": a.date, "start": a.start, "end": a.end, "budget": a.budget,
         "party_size": a.party, "vibe": a.vibe, "food": not a.no_food},
        disruption=disruption, auto=a.auto,
    )
    print(f"\n{'=' * 72}\nDecision log:")
    for line in final.get("log", []):
        print(f"  * {line}")
    print(f"\nStatus: {final.get('status')}")
    if final.get("booking_report"):
        print(f"\n--- Bookings & calendar ---\n{final['booking_report']}")
