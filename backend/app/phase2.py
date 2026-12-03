"""
========================  PHASE 2 INTEGRATION POINT  ========================

Phase 2 team (agent): implement `real_plan_day` and `real_replan` as async
generators that YIELD event dicts. The frontend renders them live in the
"Agent activity" feed. Set DAYMAKER_MOCK=0 when ready.

Event types (all are dicts with a "type" key; see API_CONTRACT.md):
  {"type": "status",      "message": str}
  {"type": "thought",     "message": str}                      # reasoning step
  {"type": "tool_call",   "id": str, "tool": str, "input": dict}
  {"type": "tool_result", "id": str, "tool": str, "output": any,
                          "summary": str, "latency_ms": int}
  {"type": "guardrail",   "name": str, "action": "blocked"|"passed"|"paused",
                          "message": str}
  {"type": "itinerary",   "itinerary": Itinerary.model_dump()}  # REQUIRED once
  {"type": "done",        "stats": {...}, "trace_url": str (optional LangSmith link)}
  {"type": "error",       "message": str}

LangGraph sketch:
    async for ev in graph.astream_events({"prefs": prefs.model_dump()}, version="v2"):
        if ev["event"] == "on_tool_start":
            yield {"type": "tool_call", "id": ev["run_id"], "tool": ev["name"],
                   "input": ev["data"].get("input", {})}
        elif ev["event"] == "on_tool_end":
            yield {"type": "tool_result", "id": ev["run_id"], "tool": ev["name"],
                   "output": str(ev["data"].get("output"))[:500],
                   "summary": str(ev["data"].get("output"))[:120]}
    yield {"type": "itinerary", "itinerary": final_itinerary.model_dump()}
    yield {"type": "done", "stats": {...}}

Remember: route every tool call through guardrails.check_tool_call() and
never give the agent a tool that writes to the calendar before approval.
=============================================================================
"""
from __future__ import annotations

import os
from typing import AsyncIterator

from .mock.mock_phase2 import mock_plan_day, mock_replan
from .schemas import ReplanRequest, TripPreferences

USE_MOCK = os.getenv("DAYMAKER_MOCK", "1") == "1"


async def real_plan_day(prefs: TripPreferences) -> AsyncIterator[dict]:
    # TODO(Phase 2): run the agent and yield events.
    raise NotImplementedError("Phase 2 agent not wired up yet")
    yield {}  # pragma: no cover  (makes this an async generator)


async def real_replan(req: ReplanRequest) -> AsyncIterator[dict]:
    # TODO(Phase 2): re-run the agent with req.trigger + req.itinerary as context.
    raise NotImplementedError("Phase 2 replan not wired up yet")
    yield {}  # pragma: no cover


def plan_day(prefs: TripPreferences) -> AsyncIterator[dict]:
    return mock_plan_day(prefs) if USE_MOCK else real_plan_day(prefs)


def replan(req: ReplanRequest) -> AsyncIterator[dict]:
    return mock_replan(req) if USE_MOCK else real_replan(req)
