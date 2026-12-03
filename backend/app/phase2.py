"""
========================  PHASE 2 INTEGRATION  ========================

Picks the real Phase 2 planner (Final Project/phase2, via phase2_real.py)
or the mock agent (mock/mock_trips.py). Both expose the same trip session
API and stream the same events (see API_CONTRACT.md):

  start(trip_id, prefs)              -> plan, then pause for review
  review(trip_id, action, feedback)  -> approve / revise / cancel
  decide(trip_id, decisions)         -> approve / reject each pending action
  replan(trip_id, trigger)           -> rain / running late / closed / custom

Switch: DAYMAKER_PHASE2_MOCK=1 uses the mock (no Ollama needed).
Default is the real planner.
=======================================================================
"""
from __future__ import annotations

import os

from . import phase2_real
from .mock import mock_trips

USE_MOCK = os.getenv("DAYMAKER_PHASE2_MOCK", "0") == "1"

engine = mock_trips if USE_MOCK else phase2_real


def has_trip(trip_id: str) -> bool:
    return trip_id in engine.TRIPS


def stage(trip_id: str) -> str:
    return engine.TRIPS[trip_id].get("stage", "")
