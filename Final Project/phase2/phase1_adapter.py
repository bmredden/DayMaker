"""
Bridge between Phase 1 (../phase1/search.py) and Phase 2.

Phase 1's search_places() already enforces the hard filters (closed that day
or season, budget, time window) and ranks with ChromaDB + BM25. This adapter
only translates between the two phases' field names and units:

  * Phase 2's budget is the TOTAL for the party; Phase 1's is per person per stop.
  * Phase 2's area is a free-text place for geocoding/weather ("Provo, UT").
    Phase 1's area is an exact area label ("Provo", "Sundance", ...).
    The optional request["search_area"] limits candidates: a region ("Utah
    County", "Salt Lake County", "Wasatch Back") keeps that region, a single
    town also keeps nearby places (many towns have only 1-2 of their own), and
    "Anywhere"/missing searches all. request["transport"] == "walking" keeps
    only places within walking distance (see get_candidates).
  * Phase 1 results are already open on the trip date, so closed_days = [].
"""

from __future__ import annotations

import csv
import functools
import importlib.util
import math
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


# How far from the starting point a place can be, by transport mode (miles,
# straight line). A single town is widened to its neighbors by this radius,
# because many towns have only 1-2 places of their own.
RADIUS_MI = {"walking": 1.5, "transit": 10.0, "driving": 15.0}
# Where a region's day starts (its main town), for walking.
MAIN_TOWN = {"Utah County": "Provo", "Salt Lake County": "Salt Lake City", "Wasatch Back": "Park City"}


@functools.lru_cache(maxsize=1)
def _rows() -> dict[str, dict]:
    """place id -> raw places.csv row (area, region, lat, lon)."""
    with open(PHASE1_DIR / "data" / "places.csv", newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def _miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def _centroid(area: str) -> tuple[float, float] | None:
    pts = [(float(r["lat"]), float(r["lon"])) for r in _rows().values() if r["area"] == area]
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def search_center(request: dict, fallback: tuple[float, float] | None = None) -> tuple[float, float] | None:
    """Where the day is centered: the picked town's places, a region's main town,
    or (for "Anywhere") the geocoded fallback."""
    where = request.get("search_area") or "Anywhere"
    if where in MAIN_TOWN:
        return _centroid(MAIN_TOWN[where]) or fallback
    return _centroid(where) or fallback


def get_candidates(request: dict, indoor_only: bool = False, k: int = 10,
                   center: tuple[float, float] | None = None) -> list[dict]:
    """Phase 1 search for a Phase 2 trip request. Activities first, then food.

    Which places are in scope:
      * walking: only places within RADIUS_MI["walking"] of the day's center,
        even if that leaves just a few (the plan is then short).
      * a region (driving/transit): everything in that region.
      * a single town (driving/transit): the town plus anything within the
        mode's radius, with the town's own places ranked a little higher.
    """
    party = max(1, request.get("party_size", 1))
    transport = request.get("transport") or "driving"
    where = request.get("search_area") or "Anywhere"
    rows = _rows()
    is_region = where in MAIN_TOWN
    center = search_center(request, center)
    out = phase1.search_places(
        vibe=request["vibe"],
        trip_date=request["date"],
        start_time=request["start"],
        end_time=request["end"],
        budget=request["budget"] / party,
        area=None,              # scope is decided below, so get everything that passes the filters
        food=request["food"],
        indoor_only=indoor_only or request.get("indoor_only", False),
        kids=request.get("kids", False),
        top_k=200,
        food_pref=request.get("food_pref"),
    )

    def dist(r: dict) -> float:
        return _miles(center, (r["lat"], r["lon"])) if center else 0.0

    def in_scope(r: dict) -> bool:
        row = rows.get(r["id"], {})
        if transport == "walking" and center:
            return dist(r) <= RADIUS_MI["walking"]
        if is_region:
            return row.get("region") == where
        if where != "Anywhere" and center:
            return row.get("area") == where or dist(r) <= RADIUS_MI.get(transport, RADIUS_MI["driving"])
        return True

    def rank(r: dict) -> float:
        return r["score"] + (0.1 if rows.get(r["id"], {}).get("area") == where else 0.0)

    acts = sorted((r for r in out["activities"] if in_scope(r)), key=rank, reverse=True)[:k]
    food = sorted((r for r in out["food"] if in_scope(r)), key=rank, reverse=True)[:5]
    return [_to_phase2(r) for r in acts] + [_to_phase2({**r, "is_food_list": True}) for r in food]
