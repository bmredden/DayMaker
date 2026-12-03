"""
DayMaker Phase 1: place search (non-agentic).

Given the traveler's area, date, time window, budget, vibe and whether they want food,
returns ranked activities and food stops from DayMaker's places list.

How it works:
  1. Hard filters remove anything that can't work: closed that day or season,
     over budget, wrong area, or not enough time in the window.
  2. Hybrid ranking scores what is left:
       semantic score (ChromaDB + all-MiniLM-L6-v2, same as Lab 1)  x 0.7
     + keyword score  (BM25 on name, tags and description)          x 0.3
  3. Returns the top results plus a count of what was filtered out and why.

No LLM is used. Phase 2 calls search_places() as a tool.
"""

import csv
import math
import os
from datetime import date as Date, datetime, time as Time
from pathlib import Path

import chromadb
from rank_bm25 import BM25Okapi

HERE = Path(__file__).parent
DATA_PATH = HERE / "data" / "places.csv"
# The web app points this at a working copy so searches never modify the
# committed index (ChromaDB writes to its folder whenever it opens).
DB_PATH = Path(os.getenv("DAYMAKER_CHROMA_DIR") or HERE / "chroma_db")
COLLECTION = "places"
MODEL_NAME = "all-MiniLM-L6-v2"

# Default starting point for straight-line distances (downtown Provo).
START_POINT = {"name": "Downtown Provo (default start)", "lat": 40.2338, "lon": -111.6585}

SEMANTIC_WEIGHT = 0.7
KEYWORD_WEIGHT = 0.3
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Optional LangSmith tracing. Works without langsmith installed.
try:
    from langsmith import traceable
except ImportError:
    def traceable(*args, **kwargs):
        def wrap(fn):
            return fn
        return wrap(args[0]) if args and callable(args[0]) else wrap


# ---------------------------------------------------------------- data

def load_places(path=DATA_PATH):
    places = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            places.append({
                "id": row["id"],
                "name": row["name"],
                "category": row["category"],
                "area": row["area"],
                "description": row["description"],
                "tags": [t.strip() for t in row["tags"].split(";") if t.strip()],
                "price_per_person": float(row["price_per_person"]),
                "indoor": row["indoor"] == "1",
                "kid_friendly": row["kid_friendly"] == "1",
                "duration_min": int(row["duration_min"]),
                "open": row["open"],
                "close": row["close"],
                "closed_days": [d for d in row["closed_days"].split(";") if d],
                "closed_months": [int(m) for m in row["closed_months"].split(";") if m],
                "is_food": row["is_food"] == "1",
                "partner": row["partner"] == "1",
                "booking_required": row["booking_required"] == "1",
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
            })
    return places


def place_text(p):
    """The text that gets embedded and keyword-searched for each place."""
    setting = "indoor" if p["indoor"] else "outdoor"
    return (f"{p['name']}. {p['category']} in {p['area']}. {p['description']} "
            f"Tags: {', '.join(p['tags'])}. {setting}.")


# ---------------------------------------------------------------- embeddings

class Embedder:
    """all-MiniLM-L6-v2 if it can be loaded. Falls back to a simple hashed
    bag-of-words model so the code still runs offline (lower quality)."""

    def __init__(self):
        try:
            from sentence_transformers import SentenceTransformer
            self.model = SentenceTransformer(MODEL_NAME)
            self.backend = MODEL_NAME
        except Exception as e:  # no internet, model not cached, etc.
            from sklearn.feature_extraction.text import HashingVectorizer
            print(f"[warn] Could not load {MODEL_NAME} ({type(e).__name__}). "
                  "Using offline keyword-hash embeddings instead.")
            self.model = HashingVectorizer(n_features=2048, ngram_range=(1, 2),
                                           alternate_sign=False, norm="l2",
                                           stop_words="english")
            self.backend = "hashing-fallback"

    def encode(self, texts):
        if self.backend == MODEL_NAME:
            return self.model.encode(texts, normalize_embeddings=True).tolist()
        return self.model.transform(texts).toarray().tolist()


_embedder = None


def get_embedder():
    global _embedder
    if _embedder is None:
        _embedder = Embedder()
    return _embedder


# ---------------------------------------------------------------- index

def build_index(places=None, db_path=DB_PATH):
    """Embed every place and store it in a persistent ChromaDB collection."""
    places = places or load_places()
    emb = get_embedder()
    client = chromadb.PersistentClient(path=str(db_path))
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    col = client.create_collection(
        COLLECTION, metadata={"hnsw:space": "cosine", "embedder": emb.backend})
    docs = [place_text(p) for p in places]
    col.add(
        ids=[p["id"] for p in places],
        documents=docs,
        embeddings=emb.encode(docs),
        metadatas=[{
            "is_food": p["is_food"],
            "indoor": p["indoor"],
            "kid_friendly": p["kid_friendly"],
            "price_per_person": p["price_per_person"],
            "area": p["area"],
        } for p in places],
    )
    print(f"Indexed {len(places)} places with {emb.backend} into {db_path}")
    return col


def get_collection(db_path=DB_PATH):
    """Open the collection, rebuilding it if it is missing or was built
    with a different embedding model."""
    client = chromadb.PersistentClient(path=str(db_path))
    emb = get_embedder()
    try:
        col = client.get_collection(COLLECTION)
        if col.metadata.get("embedder") == emb.backend and col.count() > 0:
            return col
    except Exception:
        pass
    return build_index(db_path=db_path)


# ---------------------------------------------------------------- filters

def _to_time(s):
    return datetime.strptime(s, "%H:%M").time()


def _minutes(t):
    return t.hour * 60 + t.minute


def miles_from_start(p):
    """Straight-line distance. Phase 2 gets real drive times from a maps tool."""
    r = 3958.8
    la1, lo1, la2, lo2 = map(math.radians,
                             [START_POINT["lat"], START_POINT["lon"], p["lat"], p["lon"]])
    a = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def check_place(p, trip_date, start, end, budget, area, max_miles,
                indoor_only, kids):
    """Return None if the place works, or the reason it was dropped."""
    if trip_date.month in p["closed_months"]:
        return "closed for season"
    if WEEKDAYS[trip_date.weekday()] in p["closed_days"]:
        return "closed that day"
    if budget is not None and p["price_per_person"] > budget:
        return "over budget"
    if area and area.lower() not in ("any", "") and p["area"].lower() != area.lower():
        return "outside area"
    if max_miles is not None and miles_from_start(p) > max_miles:
        return "too far"
    if indoor_only and not p["indoor"]:
        return "not indoor"
    if kids and not p["kid_friendly"]:
        return "not kid friendly"
    # Is there enough time inside both the traveler's window and opening hours?
    window_start = max(_minutes(start), _minutes(_to_time(p["open"])))
    window_end = min(_minutes(end), _minutes(_to_time(p["close"])))
    if window_end - window_start < p["duration_min"]:
        return "not enough time while open"
    return None


# ---------------------------------------------------------------- search

STOPWORDS = {"a", "an", "and", "the", "with", "for", "of", "in", "on", "to",
             "at", "or", "is", "it", "we", "i", "our", "my", "some", "want",
             "like", "something", "day", "trip", "good", "nice", "place"}


def _stem(w):
    """Tiny stemmer so 'waterfalls' matches 'waterfall' and 'hiking' matches 'hike'."""
    for suffix, repl in (("ies", "y"), ("ing", "e"), ("es", "e"), ("s", "")):
        if w.endswith(suffix) and len(w) > len(suffix) + 2:
            return w[: -len(suffix)] + repl
    return w


def _tokenize(s):
    words = [w.strip(".,;:!?()\"'").lower() for w in s.replace("-", " ").split()]
    return [_stem(w) for w in words if w and w not in STOPWORDS]


def _keyword_scores(query, places):
    tokenize = _tokenize
    bm25 = BM25Okapi([tokenize(place_text(p)) for p in places])
    raw = bm25.get_scores(tokenize(query))
    top = max(raw) if len(raw) and max(raw) > 0 else 1.0
    return {p["id"]: s / top for p, s in zip(places, raw)}


def _rank(query, candidates, col, top_k):
    if not candidates:
        return []
    emb = get_embedder()
    # Each list is all food or all activities, so filter Chroma the same way
    is_food = candidates[0]["is_food"]
    res = col.query(query_embeddings=emb.encode([query]),
                    n_results=col.count(), where={"is_food": is_food},
                    include=["distances"])
    sem = {pid: 1 - d for pid, d in zip(res["ids"][0], res["distances"][0])}
    kw = _keyword_scores(query, candidates)
    scored = []
    for p in candidates:
        # float(): BM25 returns numpy floats, which break JSON/msgpack serialization
        s = float(sem.get(p["id"], 0.0))
        k = float(kw.get(p["id"], 0.0))
        scored.append({
            **{key: p[key] for key in (
                "id", "name", "category", "area", "description", "tags",
                "price_per_person", "indoor", "duration_min", "open", "close",
                "partner", "booking_required", "lat", "lon")},
            "miles_from_start": round(miles_from_start(p), 1),
            "semantic_score": round(s, 3),
            "keyword_score": round(k, 3),
            "score": round(SEMANTIC_WEIGHT * s + KEYWORD_WEIGHT * k, 3),
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]


@traceable(name="phase1_search_places", run_type="retriever")
def search_places(vibe, trip_date, start_time="09:00", end_time="18:00",
                  budget=None, area=None, food=True, max_miles=None,
                  indoor_only=False, kids=False, top_k=5, food_pref=None):
    """
    Phase 1 entry point. Phase 2 can call this directly as a tool.

    vibe        free text, e.g. "relaxing outdoors with good views"
    trip_date   "YYYY-MM-DD" or a date
    start_time  "HH:MM", when the traveler wants to start
    end_time    "HH:MM", when they need to be back
    budget      max dollars per person for any single stop (None = no limit)
    area        e.g. "Provo", "Sundance", or None / "any"
    food        True also returns restaurants that fit the window
    max_miles   optional straight-line distance limit from downtown Provo
    indoor_only True for rainy or very cold days
    kids        True keeps only kid-friendly places
    top_k       results per list
    food_pref   optional food request, e.g. "mexican" or "nice dinner".
                If not given, food is ranked against the vibe.
    """
    if isinstance(trip_date, str):
        trip_date = Date.fromisoformat(trip_date)
    start, end = _to_time(start_time), _to_time(end_time)
    if _minutes(end) <= _minutes(start):
        raise ValueError("end_time must be after start_time")

    col = get_collection()
    places = load_places()
    keep, dropped = [], {}
    for p in places:
        reason = check_place(p, trip_date, start, end, budget, area,
                             max_miles, indoor_only, kids)
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
        else:
            keep.append(p)

    activities = [p for p in keep if not p["is_food"]]
    food_spots = [p for p in keep if p["is_food"]]

    return {
        "query": {
            "vibe": vibe, "date": trip_date.isoformat(),
            "weekday": WEEKDAYS[trip_date.weekday()],
            "start_time": start_time, "end_time": end_time, "budget": budget,
            "area": area, "food": food, "max_miles": max_miles,
            "indoor_only": indoor_only, "kids": kids, "food_pref": food_pref,
        },
        "activities": _rank(vibe, activities, col, top_k),
        "food": _rank(food_pref or vibe, food_spots, col, top_k) if food else [],
        "filtered_out": dropped,
        "embedder": get_embedder().backend,
    }


if __name__ == "__main__":
    import sys
    if "--rebuild" in sys.argv:
        build_index()
    else:
        print("Run demo.py to search, or: python search.py --rebuild")
