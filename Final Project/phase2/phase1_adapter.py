"""
Bridge between Phase 1 (../phase1/search.py) and Phase 2.

Phase 1's search_places() already enforces the hard filters (closed that day
or season, budget, time window) and ranks with ChromaDB + BM25. This adapter
only translates between the two phases' field names and units:

  * Phase 2's budget is the TOTAL for the party; Phase 1's is per person per stop.
  * Phase 2's area is a free-text place for geocoding/weather ("Provo, UT").
    Phase 1's area is an exact area label ("Provo", "Sundance", ...).
    The optional request["search_area"] limits candidates: an exact Phase 1
    area is passed to Phase 1, a region ("Utah County", "Salt Lake County",
    "Wasatch Back") is filtered here, and "Anywhere"/missing searches all.
  * Phase 1 results are already open on the trip date, so closed_days = [].
"""

from __future__ import annotations

import csv
import functools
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


@functools.lru_cache(maxsize=1)
def _regions() -> dict[str, str]:
    """place id -> region, from Phase 1's places.csv."""
    with open(PHASE1_DIR / "data" / "places.csv", newline="", encoding="utf-8") as f:
        return {r["id"]: r.get("region", "") for r in csv.DictReader(f)}


def get_candidates(request: dict, indoor_only: bool = False, k: int = 10) -> list[dict]:
    """Phase 1 search for a Phase 2 trip request. Activities first, then food."""
    party = max(1, request.get("party_size", 1))
    where = request.get("search_area") or "Anywhere"
    regions = _regions()
    region = where if where in set(regions.values()) else None
    exact_area = None if region or where == "Anywhere" else where
    out = phase1.search_places(
        vibe=request["vibe"],
        trip_date=request["date"],
        start_time=request["start"],
        end_time=request["end"],
        budget=request["budget"] / party,
        area=exact_area,
        food=request["food"],
        indoor_only=indoor_only or request.get("indoor_only", False),
        kids=request.get("kids", False),
        top_k=200 if region else k,  # region is filtered below, so fetch everything first
        food_pref=request.get("food_pref"),
    )
    in_scope = (lambda r: regions.get(r["id"]) == region) if region else (lambda r: True)
    acts = [_to_phase2(r) for r in out["activities"] if in_scope(r)][:k]
    food = [_to_phase2({**r, "is_food_list": True}) for r in out["food"] if in_scope(r)][:5]
    return acts + food
