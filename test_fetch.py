"""Single-endpoint CLI tester for netkeiba + Open-Meteo & compact HTML inspector."""
from __future__ import annotations

import json
import sys
import db, fetcher, parser


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python test_fetch.py [weather|dates|list|card|odds|result]")
        sys.exit(1)
    t = sys.argv[1]
    if t == "weather":
        print(json.dumps(fetcher.refresh_weather(), ensure_ascii=False, indent=2))
    elif t == "dates":
        print(json.dumps(fetcher.fetch_available_dates(), ensure_ascii=False, indent=2))
    elif t == "list":
        res = fetcher.discover_and_init_race_day(pick_next=False)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        rd = db.kv_get("race_day")
        if rd:
            summary = {v["name"]: len(v["races"]) for v in rd.get("venues", [])}
            print("Loaded venues/races:", json.dumps(summary, ensure_ascii=False))
    elif t == "card":
        rd = db.kv_get("race_day")
        if not rd or not rd.get("venues"):
            print("Run `python test_fetch.py list` first.")
            sys.exit(1)
        v = rd["venues"][0]
        r = v["races"][0]
        res = fetcher.refresh_race_card(v["name"], r["raceNo"])
        print(json.dumps(res, ensure_ascii=False, indent=2))
        rd2 = db.kv_get("race_day")
        horses = rd2["venues"][0]["races"][0]["horses"]
        print(f"Horses={len(horses)}, sample=", json.dumps(horses[:2], ensure_ascii=False, indent=2))
        if not horses:
            raw = fetcher.nk_fetch(fetcher.NK_SHUTUBA_PAST_URL, "nk_shutuba_past", "debug", params={"race_id": r["raceId"]}, default_charset="euc_jp")
            if raw.get("text"):
                print("--- COMPACT HTML ---\n" + parser.inspect_html_compact(raw["text"]))
    elif t == "odds":
        rd = db.kv_get("race_day")
        if not rd or not rd.get("venues"):
            print("Run `python test_fetch.py list` first.")
            sys.exit(1)
        v = rd["venues"][0]
        r = v["races"][0]
        res = fetcher.refresh_odds(v["name"], r["raceNo"])
        print(json.dumps(res, ensure_ascii=False, indent=2))
        rd2 = db.kv_get("race_day")
        hs = rd2["venues"][0]["races"][0]["horses"]
        print("Odds sample=", [(h["number"], h["name"], h.get("odds"), h.get("popularity")) for h in hs[:5]])
    elif t == "result":
        print(json.dumps(fetcher.refresh_results_for_bias(max_races=1), ensure_ascii=False, indent=2))
    else:
        print(f"Unknown target: {t}")
        sys.exit(1)


if __name__ == "__main__":
    main()
