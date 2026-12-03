"""
Phase 1 evaluation. Run:  python eval.py

Two kinds of checks:
  1. Constraint checks (right or wrong): every result must be open that day
     and season, fit the time window, fit the budget, and match indoor/kids/area.
     Target: 100%.
  2. Relevance checks: for each test scenario we list the places a local would
     expect. hit@3 = at least one expected place in the top 3.
     precision@5 = share of the top 5 that are expected places.

Results print to the screen and save to eval_results.csv for the slides.
"""

import csv
import time
from datetime import date as Date

from search import _to_time, check_place, load_places, search_places

# (name, search kwargs, which list to grade, expected place ids or None)
SCENARIOS = [
    ("Waterfalls, easy nature walk (July)",
     dict(vibe="waterfalls and an easy nature walk", trip_date="2027-07-14", food=False),
     "activities", {"P01", "P02", "P09", "P12", "P52", "P93"}),
    ("Rainy day with kids, under $30 (Dec)",
     dict(vibe="rainy day activities for kids", trip_date="2026-12-08",
          indoor_only=True, kids=True, budget=30, food=False),
     "activities", {"P19", "P20", "P21", "P22", "P26", "P27",
                    "P35", "P40", "P41", "P51", "P65", "P66", "P70", "P86"}),
    ("Date night evening (Dec)",
     dict(vibe="romantic date night show", trip_date="2026-12-04",
          start_time="17:00", end_time="22:00", food=False),
     "activities", {"P13", "P23", "P24", "P25", "P49", "P64", "P89"}),
    ("Date night dinner (Dec)",
     dict(vibe="romantic date night", trip_date="2026-12-04", start_time="17:00",
          end_time="22:00", food_pref="romantic upscale dinner"),
     "food", {"F07", "F08", "F11", "F17", "F18", "F23", "F29", "F33", "F40", "F47"}),
    ("Adventure and thrills (July)",
     dict(vibe="adventure and thrill seeking", trip_date="2027-07-10", food=False),
     "activities", {"P06", "P07", "P14", "P28", "P30", "P77", "P80", "P88"}),
    ("Winter snow activities (Jan)",
     dict(vibe="snow and winter activities", trip_date="2027-01-16", food=False),
     "activities", {"P08", "P26", "P33", "P55", "P56", "P57", "P59", "P65", "P81",
                    "P82", "P88", "P91"}),
    ("Free things in downtown Provo, $0 budget (Mar)",
     dict(vibe="free things to do downtown", trip_date="2027-03-10", budget=0,
          area="Provo", food=False),
     "activities", {"P04", "P17", "P18", "P19", "P20"}),
    ("Dinosaurs and science (Mar)",
     dict(vibe="dinosaurs and science museums", trip_date="2027-03-10", food=False),
     "activities", {"P20", "P21", "P22", "P35", "P40", "P41"}),
    ("Fall colors drive (Oct)",
     dict(vibe="scenic drive to see fall colors", trip_date="2027-10-06", food=False),
     "activities", {"P31", "P32", "P67", "P72", "P92"}),
    ("Warm water to relax in winter (Dec)",
     dict(vibe="hot springs warm water to relax", trip_date="2026-12-08", food=False),
     "activities", {"P16"}),
    ("Lake sunset and paddleboarding (July)",
     dict(vibe="lake sunset paddleboard", trip_date="2027-07-14",
          start_time="12:00", end_time="21:00", food=False),
     "activities", {"P05", "P30", "P46", "P73", "P75", "P90"}),
    ("Hard hike to a summit (Aug)",
     dict(vibe="strenuous hike to a summit workout", trip_date="2027-08-04",
          start_time="05:00", end_time="20:00", food=False),
     "activities", {"P02", "P03", "P11", "P53"}),
    ("Quick Mexican lunch",
     dict(vibe="day in Orem", trip_date="2027-03-10", food_pref="quick mexican lunch"),
     "food", {"F04", "F15"}),
    ("Breakfast before a hike",
     dict(vibe="morning hike", trip_date="2027-07-14", start_time="07:00",
          end_time="12:00", food_pref="quick breakfast before a hike"),
     "food", {"F05", "F07", "F09", "F10", "F16", "F21", "F24", "F27", "F31",
              "F34", "F41", "F44"}),
    ("Sunday museums in Provo (BYU museums are closed Sundays, must not appear)",
     dict(vibe="museums", trip_date="2026-12-06", area="Provo", indoor_only=True,
          food=False),
     "activities", None),
    # Area filter in the newer regions
    ("Rainy day in Salt Lake City (Dec)",
     dict(vibe="rainy day museums and indoor sights", trip_date="2026-12-09",
          area="Salt Lake City", indoor_only=True, food=False),
     "activities", {"P35", "P39", "P40", "P41", "P42", "P66"}),
    ("Winter fun in Park City (Jan)",
     dict(vibe="snow and winter fun", trip_date="2027-01-16", area="Park City",
          food=False),
     "activities", {"P79", "P81", "P82", "P88"}),
    ("Easy family hike to a lake, Big Cottonwood (July)",
     dict(vibe="easy family hike to a lake", trip_date="2027-07-14",
          area="Big Cottonwood Canyon", food=False),
     "activities", {"P52", "P54"}),
]


def constraints_ok(result_rows, kw):
    """Re-check every returned place against the hard filters."""
    by_id = {p["id"]: p for p in load_places()}
    d = Date.fromisoformat(kw["trip_date"])
    start = _to_time(kw.get("start_time", "09:00"))
    end = _to_time(kw.get("end_time", "18:00"))
    bad = []
    for r in result_rows:
        reason = check_place(by_id[r["id"]], d, start, end, kw.get("budget"),
                             kw.get("area"), kw.get("max_miles"),
                             kw.get("indoor_only", False), kw.get("kids", False))
        if reason:
            bad.append(f"{r['name']} ({reason})")
    return bad


def main():
    rows = []
    hits, precisions, constraint_pass, latencies = [], [], 0, []
    for name, kw, which, expected in SCENARIOS:
        t0 = time.perf_counter()
        out = search_places(top_k=5, **kw)
        ms = (time.perf_counter() - t0) * 1000
        latencies.append(ms)
        results = out[which]
        bad = constraints_ok(out["activities"] + out["food"], kw)
        constraint_pass += not bad
        top_ids = [r["id"] for r in results]

        if expected is None:
            hit, prec = "n/a", "n/a"
        else:
            hit = any(i in expected for i in top_ids[:3])
            prec = (sum(i in expected for i in top_ids[:5]) / min(5, len(expected))
                    if top_ids else 0.0)
            hits.append(hit)
            precisions.append(prec)

        rows.append({
            "scenario": name,
            "top_results": "; ".join(r["name"] for r in results[:5]) or "(none)",
            "constraints_ok": "yes" if not bad else "NO: " + ", ".join(bad),
            "hit@3": hit,
            "precision@5": prec if isinstance(prec, str) else round(prec, 2),
            "latency_ms": round(ms),
        })
        print(f"\n{name}")
        print(f"  top: {rows[-1]['top_results']}")
        print(f"  constraints ok: {rows[-1]['constraints_ok']}  hit@3: {hit}  "
              f"precision@5: {rows[-1]['precision@5']}  {round(ms)} ms")

    n = len(SCENARIOS)
    print("\n" + "=" * 60)
    print(f"Embedder:            {out['embedder']}")
    print(f"Constraint pass:     {constraint_pass}/{n}")
    print(f"Hit@3:               {sum(hits)}/{len(hits)}")
    print(f"Avg precision@5:     {sum(precisions) / len(precisions):.2f}")
    print(f"Avg latency:         {sum(latencies) / n:.0f} ms")
    print("Saved eval_results.csv")

    with open("eval_results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
