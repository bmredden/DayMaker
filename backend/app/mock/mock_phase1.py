"""
MOCK Phase 1: keyword/tag scoring over a small Salt Lake City dataset.

This is a stand-in so the frontend works before the real semantic search
(embeddings + vector similarity) is ready. Phase 1 team: replace the call in
app/phase1.py, not this file.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..schemas import SearchResult, TripPreferences

DATA_PATH = Path(__file__).parent / "slc_places.json"
_PLACES: list[dict] | None = None


def load_places() -> list[dict]:
    global _PLACES
    if _PLACES is None:
        _PLACES = json.loads(DATA_PATH.read_text())
    return _PLACES


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def build_query_text(prefs: TripPreferences) -> str:
    parts = [f"Day trip in {prefs.area}"]
    if prefs.vibes:
        parts.append("vibe: " + ", ".join(prefs.vibes))
    if prefs.food_prefs:
        parts.append("food: " + ", ".join(prefs.food_prefs))
    parts.append(f"budget ${prefs.budget:.0f}/person")
    if prefs.notes:
        parts.append(prefs.notes)
    return ". ".join(parts)


def mock_search(prefs: TripPreferences, limit: int = 40) -> list[SearchResult]:
    vibe_words = {v.lower() for v in prefs.vibes}
    food_words = {f.lower() for f in prefs.food_prefs}
    note_words = _words(prefs.notes) - {"the", "a", "and", "we", "i", "to", "of", "for", "in", "with", "like", "love"}
    per_stop_budget = max(prefs.budget / 3, 10)

    results: list[SearchResult] = []
    for p in load_places():
        score = 0.30
        reasons: list[str] = []

        place_vibes = {v.lower() for v in p.get("vibes", [])}
        hits = vibe_words & place_vibes
        if hits:
            score += 0.18 * len(hits)
            reasons.append("Matches vibe: " + ", ".join(sorted(hits)))

        if p["category"] == "food" and food_words:
            food_terms = {c.lower() for c in p.get("cuisine", []) + p.get("dietary", []) + p.get("tags", [])}
            fhits = food_words & food_terms
            if fhits:
                score += 0.25 * len(fhits)
                reasons.append("Fits food preference: " + ", ".join(sorted(fhits)))
            else:
                score -= 0.10

        text_words = _words(" ".join([p["name"], p["description"], " ".join(p.get("tags", []))]))
        nhits = note_words & text_words
        if nhits:
            score += 0.08 * len(nhits)
            reasons.append("Mentions: " + ", ".join(sorted(nhits)[:3]))

        if p["est_cost"] <= per_stop_budget:
            score += 0.05
            if p["est_cost"] == 0:
                reasons.append("Free")
        else:
            score -= 0.20
            reasons.append(f"Pricier than your budget (~${p['est_cost']:.0f}/person)")

        results.append(SearchResult(**p, score=round(max(0.0, min(score, 0.99)), 2), match_reasons=reasons))

    results.sort(key=lambda r: r.score, reverse=True)
    return results[:limit]
