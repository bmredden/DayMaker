# DayMaker Phase 1: Place Search

Phase 1 is the non-agentic part of DayMaker. A traveler enters an area, date, time window, budget, vibe and food preference, and gets back ranked activities and food stops that are actually open and affordable. No LLM is used. Phase 2 calls this as a tool.

## Setup

```
pip install -r requirements.txt
python search.py --rebuild      # builds the ChromaDB index (first run downloads all-MiniLM-L6-v2)
```

## Try it

```
python demo.py --vibe "relaxing outdoors with waterfalls" --date 2026-12-12
python demo.py --vibe "rainy day with kids" --date 2026-12-12 --indoor --kids --budget 20
python demo.py --vibe "date night" --date 2026-12-11 --start 17:00 --end 22:00 --food-pref "romantic dinner"
python demo.py --vibe "adventure" --date 2027-07-10 --json     # raw output Phase 2 sees
```

## Evaluate

```
python eval.py
```

Runs 18 test scenarios across Utah County, Salt Lake County and the Wasatch Back and saves `eval_results.csv`. Use the numbers on the success metrics slide. Three scenarios use the area filter (Salt Lake City, Park City, Big Cottonwood Canyon); one checks that closed places never appear (Provo museums on a Sunday).

| Metric | What it checks | Target |
|---|---|---|
| Constraint pass | Every result is open that day and season, fits the time window and budget, and matches indoor/kids | 100% |
| Hit@3 | At least one place a local would expect is in the top 3 | 90%+ |
| Precision@5 | Share of the top 5 that are expected places | 0.75+ |
| Latency | Time per search | Under 1 second |

**Latest results** (real all-MiniLM-L6-v2 model, 141 places): 18/18 constraint pass, 17/17 hit@3, 0.95 average precision@5, about 200 ms per search (the first search is slower while the model loads). The remaining misses are real ones: "free things in downtown Provo" also returns The Shops at Riverwoods and Rock Canyon Park, which are not downtown, and "breakfast before a hike" includes Gateway Grill, which doesn't serve breakfast.

The expected-place lists were updated when the dataset grew from 47 to 141 places, so new places that fit a scenario (for example Donut Falls for an easy waterfall walk) count as correct instead of as misses.

## How it works

1. **Hard filters** drop anything that can't work: closed that weekday, closed for the season (e.g. Timpanogos Cave in winter), over budget, outside the area, or not enough time between opening hours and the traveler's window. The output counts what was dropped and why, which is good for the demo.
2. **Hybrid ranking** on what's left:
   - Semantic score from ChromaDB using all-MiniLM-L6-v2, the same setup as Lab 1 (70%)
   - Keyword score from BM25 on the name, tags and description (30%)
3. Activities and food are ranked separately. Food is ranked against `food_pref` if it's given, otherwise against the vibe.

**Why this design (for the architecture slide)**
- **No LLM in Phase 1.** Filtering by hours and budget is right-or-wrong logic, so code handles it reliably and fast. An LLM could recommend a place that's closed.
- **Hybrid over pure semantic.** Semantic search handles "something chill" while keywords catch exact asks like "mexican" or "zipline." This was the hybrid search idea from Lab 1.
- **Filters before ranking.** A great match that's closed is useless, so constraints are enforced first, like the metadata filtering in Lab 2.

## Data

`data/places.csv` has 141 places (94 activities, 47 food) across three regions:

| Region | Areas | Places |
|---|---|---|
| Utah County | Provo, Orem, Lehi, Pleasant Grove, Springville, Spanish Fork, Payson, Provo Canyon, American Fork Canyon, Sundance | 55 |
| Salt Lake County | Salt Lake City, Big and Little Cottonwood Canyons, Millcreek and Emigration Canyons, Draper, Murray, Kearns, West Jordan, Magna | 57 |
| Wasatch Back | Park City, Heber Valley (Heber and Midway), Kamas and the Mirror Lake Highway | 29 |

The places are real, but **hours, prices, coordinates and partner flags are approximate mock values** for the proof of concept. Say so in the presentation.

Columns: tags, price per person, indoor, kid friendly, typical duration, open/close times, closed weekdays, closed months, partner, booking required, lat/lon, and `region`. The `area` filter in `search_places` still matches one exact area; `region` is there for filtering by county or region. **After changing this file, run `python search.py --rebuild`** so the ChromaDB index includes the new places.

`partner` marks mock partner venues that DayMaker has a booking deal with. Phase 2 uses it for mock bookings. It does not affect ranking, so partners are never pushed over better fits. That's worth mentioning under guardrails.

## For Phase 2 (Teagan, Dallen, Carson)

Wrap `search_places` as a tool:

```python
from langchain_core.tools import tool
from search import search_places

@tool
def find_places(vibe: str, trip_date: str, start_time: str = "09:00",
                end_time: str = "18:00", budget: float | None = None,
                area: str | None = None, indoor_only: bool = False,
                kids: bool = False, food_pref: str | None = None) -> dict:
    """Find activities and restaurants that are open on trip_date (YYYY-MM-DD),
    fit the time window and per-person budget, and match the traveler's vibe.
    Set indoor_only=True when the weather tool shows rain or extreme cold."""
    return search_places(vibe, trip_date, start_time, end_time, budget, area,
                         food=True, indoor_only=indoor_only, kids=kids,
                         food_pref=food_pref)
```

Each result includes `lat`/`lon`, `duration_min`, `open`/`close`, `booking_required` and `partner`, which the itinerary, travel time and booking tools need. **Replan on rain** = call it again with `indoor_only=True`.

`miles_from_start` is the straight-line distance from downtown Provo (the default starting point) only. Use the maps tool for real drive times.

## For the web app (Bentley)

`search_places(...)` returns a plain dict (see `--json` output), so it can go straight into a FastAPI endpoint or a Streamlit page.

## LangSmith

`search_places` is decorated with `@traceable`, so Phase 1 searches show up in LangSmith once these are set:

```
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=...
LANGSMITH_PROJECT=daymaker
```

## Known limits (for next steps)

- Mock data. Production would pull from Google Places or Yelp, plus a real partner list.
- Distance is straight-line, not drive time.
- No live availability. Phase 2 handles that with booking checks.
- Ratings and reviews aren't used in ranking yet.
