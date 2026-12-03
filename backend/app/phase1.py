"""
========================  PHASE 1 INTEGRATION POINT  ========================

Phase 1 team (semantic search): implement `real_search` below and set
DAYMAKER_MOCK=0 (or flip USE_MOCK). The frontend only cares that you return
a list of SearchResult objects (see schemas.py / API_CONTRACT.md).

Suggested approach:
  1. Embed every place's description + tags once, store in a vector index
     (Chroma, FAISS, pgvector...).
  2. Embed `build_query_text(prefs)` (or your own query builder).
  3. Return the top-k by cosine similarity, after filtering by budget/area.
  4. Put the similarity in `score` (0-1) and a short "why" in `match_reasons`.
=============================================================================
"""
from __future__ import annotations

import os
import time

from .mock.mock_phase1 import build_query_text, mock_search
from .schemas import SearchResponse, SearchResult, TripPreferences

USE_MOCK = os.getenv("DAYMAKER_MOCK", "1") == "1"


def real_search(prefs: TripPreferences, limit: int = 40) -> list[SearchResult]:
    # TODO(Phase 1): replace with embeddings + similarity search.
    # Example:
    #   from phase1.search import semantic_search
    #   hits = semantic_search(build_query_text(prefs), k=limit)
    #   return [SearchResult(**h) for h in hits]
    raise NotImplementedError("Phase 1 semantic search not wired up yet")


def search_places(prefs: TripPreferences, limit: int = 40) -> SearchResponse:
    t0 = time.time()
    if USE_MOCK:
        results, engine = mock_search(prefs, limit), "mock-keyword"
    else:
        results, engine = real_search(prefs, limit), "semantic"
    return SearchResponse(
        results=results,
        engine=engine,
        took_ms=int((time.time() - t0) * 1000),
        query_text=build_query_text(prefs),
    )
