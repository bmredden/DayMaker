"""
Bridge between Phase 1 (../phase1/search.py) and Phase 2.

Phase 1's search_places() already enforces the hard filters (closed that day
or season, budget, time window) and ranks with ChromaDB + BM25. This adapter
only translates between the two phases' field names and units:

  * Phase 2's budget is the TOTAL for the party; Phase 1's is per person per stop.
  * Phase 2's area is a free-text place for geocoding/weather ("Provo, UT").
    Phase 1's area is an exact area label ("Provo", "Sundance", ...), so we
    only pass it through when it matches one; otherwise search everything
    (Provo Canyon / Sundance are part of a normal Provo day trip).
  * Phase 1 results are already open on the trip date, so closed_days = [].
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

PHASE1_DIR = Path(__file__).resolve().parent.parent / "phase1"

# Load ../phase1/search.py under a unique module name so it can't collide
# with any other module called "search".
_spec = importlib.util.spec_from_file_location("phase1_search", PHASE1_DIR / "search.py")
phase1 = importlib.util.module_from_spec(_spec)
sys.modules["phase1_search"] = phase1
_spec.loader.exec_module(phase1)


def _to_phase2(r: dict) -> dict:
    return {
        "name": r["name"],
        "category": "food" if r.get("is_food_list") else r["category"],
        "address": f"{r['area']}, UT",
        "lat": r["lat"], "lon": r["lon"],
        "cost": r["price_per_person"],
        "duration_min": r["duration_min"],
        "indoor": r["indoor"],
        "open": r["open"], "close": r["close"],
        "closed_days": [],
        "reservation": r["booking_required"],
        "hotel_partner": r["hotel_partner"],
        "url": "",
        "description": r["description"],
        "phase1_score": r["score"],
    }


def get_candidates(request: dict, indoor_only: bool = False, k: int = 10) -> list[dict]:
    """Phase 1 search for a Phase 2 trip request. Activities first, then food."""
    party = max(1, request.get("party_size", 1))
    out = phase1.search_places(
        vibe=request["vibe"],
        trip_date=request["date"],
        start_time=request["start"],
        end_time=request["end"],
        budget=request["budget"] / party,
        area=None,  # see note at top: Phase 1 areas are exact labels, Phase 2's is free text
        food=request["food"],
        indoor_only=indoor_only,
        top_k=k,
        food_pref=request.get("food_pref"),
    )
    acts = [_to_phase2(r) for r in out["activities"]]
    food = [_to_phase2({**r, "is_food_list": True}) for r in out["food"]][:5]
    return acts + food
