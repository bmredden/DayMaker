"""
========================  PHASE 1 INTEGRATION POINT  ========================

`real_search` calls the Phase 1 engine in `../Final Project/phase1/search.py`
(hard filters + ChromaDB/all-MiniLM-L6-v2 semantic score + BM25 keywords) and
converts its results to the SearchResult shape the frontend expects.

Phase 1 is used by default. Set DAYMAKER_PHASE1_MOCK=1 to go back to the mock
keyword search over the old Salt Lake City sample data.
=============================================================================
"""
from __future__ import annotations

import csv
import importlib.util
import os
import sys
import time
from functools import lru_cache
from pathlib import Path

from .mock.mock_phase1 import build_query_text, mock_search
from .schemas import Hours, SearchResponse, SearchResult, TripPreferences

USE_MOCK = os.getenv("DAYMAKER_PHASE1_MOCK", "0") == "1"

PHASE1_DIR = Path(__file__).resolve().parents[2] / "Final Project" / "phase1"


@lru_cache(maxsize=1)
def _engine():
    """Import Phase 1's search.py under a unique module name (it's just 'search')."""
    path = PHASE1_DIR / "search.py"
    if not path.exists():
        raise NotImplementedError(f"Phase 1 code not found at {path}")
    spec = importlib.util.spec_from_file_location("daymaker_phase1_search", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except ImportError as e:
        sys.modules.pop(spec.name, None)
        raise NotImplementedError(
            f"Phase 1 dependencies missing ({e}). Run: "
            ".venv\\Scripts\\pip install -r requirements.txt in backend/") from e
    return mod


@lru_cache(maxsize=1)
def _place_info() -> dict[str, dict]:
    """Extra CSV columns search.py doesn't return (region, kid_friendly...)."""
    with open(PHASE1_DIR / "data" / "places.csv", newline="", encoding="utf-8") as f:
        return {row["id"]: row for row in csv.DictReader(f)}


def _region_for(area_text: str) -> str | None:
    """Map free text like 'Provo, UT' or 'Park City' to a Phase 1 region.
    Returns None (search everywhere) if nothing matches."""
    text = area_text.lower().split(",")[0].strip()
    if not text:
        return None
    rows = _place_info().values()
    regions = {r["region"] for r in rows}
    for reg in regions:
        if text == reg.lower() or text in reg.lower():
            return reg
    # Exact area label first, then partial ("provo" -> Provo before Provo Canyon)
    for r in rows:
        if r["area"].lower() == text:
            return r["region"]
    for r in rows:
        if text in r["area"].lower() or r["area"].lower() in text:
            return r["region"]
    return None


def _price_level(price: float) -> int:
    if price <= 0:
        return 0
    if price <= 15:
        return 1
    if price <= 40:
        return 2
    return 3


def _meals(tags: list[str]) -> list[str]:
    """Which meals a food stop can fill, from its Phase 1 tags. Dessert/drink
    spots get none, so Plan my day won't use them as a meal."""
    t = {x.lower() for x in tags}
    meals = [m for m in ("breakfast", "lunch", "dinner") if m in t]
    if "brunch" in t and "breakfast" not in meals:
        meals.insert(0, "breakfast")
    return meals


def _reasons(hit: dict, query_words: set[str]) -> list[str]:
    reasons = []
    tag_hits = [t for t in hit["tags"] if set(t.lower().split()) & query_words]
    if tag_hits:
        reasons.append("Matches: " + ", ".join(tag_hits[:3]))
    if hit["semantic_score"] >= 0.35:
        reasons.append(f"Strong vibe match ({hit['semantic_score']:.2f})")
    if hit["price_per_person"] == 0:
        reasons.append("Free")
    if hit["hotel_partner"]:
        reasons.append("Hotel partner")
    reasons.append(f"Open {hit['open']}–{hit['close']} that day")
    return reasons


def real_search(prefs: TripPreferences, limit: int = 40) -> tuple[list[SearchResult], str, str]:
    eng = _engine()
    info = _place_info()

    vibe = ", ".join(prefs.vibes) or "fun day out"
    if prefs.notes:
        vibe += ". " + prefs.notes
    food_pref = ", ".join(prefs.food_prefs) or None

    # Phase 1's budget is a per-person cap for any single stop; the UI's is the
    # whole day per person, so no single stop may cost more than that.
    # Phase 1's `area` filter is an exact label, so search everything and
    # filter by region here instead.
    raw = eng.search_places(
        vibe, prefs.date, prefs.start_time, prefs.end_time,
        budget=prefs.budget, area=None, food=True, top_k=10_000,
        food_pref=food_pref,
    )

    region = _region_for(prefs.area)
    query_words = {w.strip(".,").lower() for w in f"{vibe} {food_pref or ''}".split()}

    results: list[SearchResult] = []
    for kind, hits in (("activity", raw["activities"]), ("food", raw["food"])):
        for h in hits:
            row = info.get(h["id"], {})
            if region and row.get("region") != region:
                continue
            results.append(SearchResult(
                id=h["id"],
                name=h["name"],
                category=kind,
                subcategory=h["category"].replace("_", " ").title(),
                description=h["description"],
                address=f"{h['area']}, UT",
                lat=h["lat"],
                lng=h["lon"],
                price_level=_price_level(h["price_per_person"]),
                est_cost=h["price_per_person"],
                duration_min=h["duration_min"],
                indoor=h["indoor"],
                hours=Hours(open=h["open"], close=h["close"]),
                tags=h["tags"],
                vibes=[],
                cuisine=h["tags"] if kind == "food" else [],
                meals=_meals(h["tags"]) if kind == "food" else [],
                booking_required=h["booking_required"],
                score=max(0.0, min(1.0, h["score"])),
                match_reasons=_reasons(h, query_words),
            ))

    results.sort(key=lambda r: r.score, reverse=True)
    # Keep a mix: don't let activities crowd food out of the list (or vice versa)
    acts = [r for r in results if r.category == "activity"]
    food = [r for r in results if r.category == "food"]
    n_food = min(len(food), max(limit // 3, limit - len(acts)))
    picked = acts[: limit - n_food] + food[:n_food]
    picked.sort(key=lambda r: r.score, reverse=True)

    dropped = ", ".join(f"{n} {why}" for why, n in raw["filtered_out"].items())
    where = region or "all regions"
    query_text = f"{vibe}" + (f" | food: {food_pref}" if food_pref else "") + f" | {where}"
    if dropped:
        query_text += f" | filtered out: {dropped}"
    return picked, f"phase1-hybrid ({raw['embedder']} + BM25)", query_text


def warm_up() -> None:
    """Load the embedding model and Chroma index so the first search is fast."""
    if USE_MOCK:
        return
    try:
        eng = _engine()
        eng.get_collection()
        eng.get_embedder()
        print("[phase1] search engine ready")
    except Exception as e:  # don't stop the API from starting
        print(f"[phase1] warm-up failed: {e}")


def search_places(prefs: TripPreferences, limit: int = 40) -> SearchResponse:
    t0 = time.time()
    if USE_MOCK:
        results, engine, query_text = mock_search(prefs, limit), "mock-keyword", build_query_text(prefs)
    else:
        results, engine, query_text = real_search(prefs, limit)
    return SearchResponse(
        results=results,
        engine=engine,
        took_ms=int((time.time() - t0) * 1000),
        query_text=query_text,
    )
