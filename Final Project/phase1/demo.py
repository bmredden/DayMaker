"""
Run a Phase 1 search from the command line.

Examples:
  python demo.py --vibe "relaxing outdoors with waterfalls" --date 2026-12-05
  python demo.py --vibe "rainy day with kids" --date 2026-12-05 --indoor --kids --budget 20
  python demo.py --vibe "date night" --date 2026-12-04 --start 17:00 --end 22:00 --area Sundance
"""

import argparse
import json

from search import search_places


def show(title, rows):
    print(f"\n{title}")
    if not rows:
        print("  (nothing fits)")
        return
    for i, r in enumerate(rows, 1):
        price = "free" if r["price_per_person"] == 0 else f"${r['price_per_person']:.0f}"
        partner = "  [hotel partner]" if r["hotel_partner"] else ""
        print(f"  {i}. {r['name']} ({r['area']}, {r['miles_from_hotel']} mi) "
              f"{price}, ~{r['duration_min']} min, open {r['open']}-{r['close']}{partner}")
        print(f"     score {r['score']}  (semantic {r['semantic_score']}, "
              f"keyword {r['keyword_score']})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vibe", required=True)
    ap.add_argument("--date", required=True, help="YYYY-MM-DD")
    ap.add_argument("--start", default="09:00")
    ap.add_argument("--end", default="18:00")
    ap.add_argument("--budget", type=float)
    ap.add_argument("--area")
    ap.add_argument("--no-food", action="store_true")
    ap.add_argument("--food-pref", help='e.g. "mexican" or "nice dinner"')
    ap.add_argument("--max-miles", type=float)
    ap.add_argument("--indoor", action="store_true")
    ap.add_argument("--kids", action="store_true")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--json", action="store_true", help="print raw output")
    a = ap.parse_args()

    out = search_places(a.vibe, a.date, a.start, a.end, a.budget, a.area,
                        not a.no_food, a.max_miles, a.indoor, a.kids, a.top,
                        a.food_pref)
    if a.json:
        print(json.dumps(out, indent=2))
        return
    q = out["query"]
    print(f"Vibe: {q['vibe']}  |  {q['weekday']} {q['date']} {q['start_time']}-{q['end_time']}"
          f"  |  budget {q['budget'] or 'any'}  |  area {q['area'] or 'any'}")
    show("Activities", out["activities"])
    if q["food"]:
        show("Food", out["food"])
    print(f"\nFiltered out: {out['filtered_out']}")


if __name__ == "__main__":
    main()
