"""
========================  PHASE 1 INTEGRATION  ========================

Connects the web app to the Phase 1 search in "Final Project/phase1/search.py"
(hybrid ChromaDB + BM25 search with hard filters; no LLM).

This file only TRANSLATES between the app's TripPreferences / SearchResult
and Phase 1's search_places() arguments and output. Phase 1's code is not
modified.

Switch: DAYMAKER_PHASE1_MOCK=1 uses the old keyword mock instead (no ML
packages needed). Default is the real Phase 1 search.
=======================================================================
"""
from __future__ import annotations

import importlib.util
import math
import os
import sys
import time
from functools import lru_cache
from pathlib import Path

from .mock.mock_phase1 import build_query_text, mock_search
from .schemas import AreaGroup, Hours, SearchResponse, SearchResult, TripPreferences

USE_MOCK = os.getenv("DAYMAKER_PHASE1_MOCK", "0") == "1"

PHASE1_DIR = Path(__file__).resolve().parents[2] / "Final Project" / "phase1"


def _use_working_index() -> None:
    """Copy Phase 1's committed ChromaDB index to backend/data/ and point
    search.py (and Phase 2, which imports it too) at the copy. ChromaDB writes
    to its folder every time it opens, which otherwise leaves changed binary
    files in git after every run. A fresh copy each startup picks up rebuilds."""
    import shutil
    src = PHASE1_DIR / "chroma_db"
    if os.getenv("DAYMAKER_CHROMA_DIR") or not src.exists():
        return
    dst = Path(__file__).resolve().parents[1] / "data" / "chroma_db"
    try:
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        os.environ["DAYMAKER_CHROMA_DIR"] = str(dst)
    except OSError as e:  # fall back to the committed index rather than failing
        print(f"[phase1] couldn't copy the index ({e}); searching the committed copy")


_use_working_index()
ANYWHERE = "Anywhere"
MEALS = ("breakfast", "brunch", "lunch", "dinner", "dessert")
DIETARY = ("vegetarian", "vegan", "gluten free")

# The embedding model is cached locally after the first download. Skip the
# Hugging Face network check when it is, so searches don't stall offline.
_HF_CACHE = Path.home() / ".cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2"
if _HF_CACHE.exists():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")


@lru_cache(maxsize=1)
def _engine():
    """Load ../Final Project/phase1/search.py once, under a unique module name."""
    spec = importlib.util.spec_from_file_location("daymaker_phase1_search", PHASE1_DIR / "search.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["daymaker_phase1_search"] = mod
    spec.loader.exec_module(mod)
    return mod


@lru_cache(maxsize=1)
def _places_by_id() -> dict[str, dict]:
    """Phase 1's raw rows, for fields search_places() doesn't return (region, kid_friendly)."""
    import csv
    with open(PHASE1_DIR / "data" / "places.csv", newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


# Same scoping rules as Phase 2's planner (Final Project/phase2/phase1_adapter.py),
# so Discover and Plan my day agree on which places are "in the area".
RADIUS_MI = {"walking": 1.5, "transit": 10.0, "driving": 15.0}
MAIN_TOWN = {"Utah County": "Provo", "Salt Lake County": "Salt Lake City", "Wasatch Back": "Park City"}


def _miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


@lru_cache(maxsize=64)
def _centroid(area: str | None) -> tuple[float, float] | None:
    pts = [(float(r["lat"]), float(r["lon"])) for r in _places_by_id().values() if area and r["area"] == area]
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def list_areas() -> list[AreaGroup]:
    """Regions and their areas, straight from Phase 1's data (for the area dropdown)."""
    groups: dict[str, set[str]] = {}
    for r in _places_by_id().values():
        groups.setdefault(r.get("region") or "Other", set()).add(r["area"])
    order = ["Utah County", "Salt Lake County", "Wasatch Back"]
    regions = sorted(groups, key=lambda g: (order.index(g) if g in order else 99, g))
    return [AreaGroup(region=g, areas=sorted(groups[g])) for g in regions]


def warm_up() -> None:
    """Load the embedding model and open the index so the first real search is fast."""
    if not USE_MOCK:
        eng = _engine()
        eng.get_embedder()
        eng.get_collection()


# ---------------- translation ----------------

def _vibe_text(prefs: TripPreferences) -> str:
    parts = [", ".join(prefs.vibes)] if prefs.vibes else []
    if prefs.notes.strip():
        parts.append(prefs.notes.strip())
    return ". ".join(parts) or "a fun, varied day out"


def _price_level(price: float) -> int:
    return 0 if price <= 0 else 1 if price < 15 else 2 if price < 35 else 3


def _to_result(r: dict, is_food: bool) -> SearchResult:
    raw = _places_by_id().get(r["id"], {})
    tags = [t.lower() for t in r.get("tags", [])]
    meals = [m for m in MEALS if m in tags]
    if "brunch" in meals and "breakfast" not in meals:
        meals.append("breakfast")
    if is_food and not meals:
        meals = ["dessert"] if r["category"] in ("dessert", "drinks") else ["lunch", "dinner"]
    price = float(r["price_per_person"])
    reasons = [f"Meaning match {r['semantic_score']:.2f}", f"Keyword match {r['keyword_score']:.2f}"]
    if price == 0:
        reasons.append("Free")
    if r.get("hotel_partner"):
        reasons.append("Hotel partner")
    return SearchResult(
        id=r["id"],
        name=r["name"],
        category="food" if is_food else "activity",
        subcategory=r["category"].replace("_", " ").title(),
        description=r["description"],
        address=f"{r['area']}, UT",
        lat=r["lat"],
        lng=r["lon"],
        price_level=_price_level(price),
        est_cost=price,
        duration_min=r["duration_min"],
        indoor=r["indoor"],
        hours=Hours(open=r["open"], close=r["close"]),
        tags=r.get("tags", []),
        cuisine=[t for t in tags if t not in MEALS and t not in DIETARY] if is_food else [],
        dietary=[d for d in DIETARY if d in tags],
        meals=meals if is_food else [],
        booking_required=r["booking_required"],
        area=r["area"],
        region=raw.get("region", ""),
        kid_friendly=raw.get("kid_friendly", "1") == "1",
        hotel_partner=r.get("hotel_partner", False),
        score=r["score"],
        semantic_score=r["semantic_score"],
        keyword_score=r["keyword_score"],
        match_reasons=reasons,
    )


def real_search(prefs: TripPreferences, limit: int = 40) -> SearchResponse:
    eng = _engine()
    groups = {g.region: set(g.areas) for g in list_areas()}
    all_areas = set().union(*groups.values()) if groups else set()

    # Phase 1 can only filter on ONE exact area, and many towns have just 1-2
    # places. So search everything and scope it here (see _in_scope).
    town = prefs.area if prefs.area in all_areas else None
    region = prefs.area if prefs.area in groups else None
    center = _centroid(MAIN_TOWN.get(region, "")) if region else _centroid(town) if town else None

    vibe = _vibe_text(prefs)
    food_pref = ", ".join(prefs.food_prefs) or None
    out = eng.search_places(
        vibe=vibe,
        trip_date=prefs.date,
        start_time=prefs.start_time,
        end_time=prefs.end_time,
        budget=prefs.budget,          # app: per person for the day; Phase 1: per person per stop (a looser cap)
        area=None,
        food=True,
        indoor_only=prefs.indoor_only,
        kids=prefs.kids,
        top_k=200,                    # get everything that passes the filters; trimmed below
        food_pref=food_pref,
    )

    acts = [_to_result(r, False) for r in out["activities"]]
    food = [_to_result(r, True) for r in out["food"]]
    dropped = dict(out["filtered_out"])
    before = len(acts) + len(food)

    def in_scope(r: SearchResult) -> bool:
        if prefs.transport == "walking" and center:
            return _miles(center, (r.lat, r.lng)) <= RADIUS_MI["walking"]
        if region:
            return r.region == region
        if town and center:
            return r.area == town or _miles(center, (r.lat, r.lng)) <= RADIUS_MI.get(prefs.transport, RADIUS_MI["driving"])
        return True

    # The picked town's own places rank a little above its neighbors.
    def rank(r: SearchResult) -> float:
        return r.score + (0.1 if town and r.area == town else 0.0)

    acts = sorted((r for r in acts if in_scope(r)), key=rank, reverse=True)
    food = sorted((r for r in food if in_scope(r)), key=rank, reverse=True)
    if before - len(acts) - len(food):
        why = "too far to walk" if prefs.transport == "walking" and center else "outside area"
        dropped[why] = dropped.get(why, 0) + before - len(acts) - len(food)

    # Activities are ranked against the vibe and food against the food preference,
    # so their scores aren't comparable. Interleave by rank: 2 activities, then 1 food.
    results = []
    while acts or food:
        results += acts[:2] + food[:1]
        acts, food = acts[2:], food[1:]

    return SearchResponse(
        results=results[:limit],
        engine=f"hybrid: {out['embedder']} + BM25",
        query_text=f"{vibe}" + (f" | food: {food_pref}" if food_pref else ""),
        filtered_out=dropped,
    )


def search_places(prefs: TripPreferences, limit: int = 40) -> SearchResponse:
    t0 = time.time()
    if USE_MOCK:
        resp = SearchResponse(results=mock_search(prefs, limit), engine="mock-keyword",
                              query_text=build_query_text(prefs))
    else:
        resp = real_search(prefs, limit)
    resp.took_ms = int((time.time() - t0) * 1000)
    return resp
