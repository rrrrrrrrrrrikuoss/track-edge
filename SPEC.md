# TRACK EDGE (Local Python / SQLite / Streamlit - netkeiba edition)

- `db.py`: SQLite (`kv`, `diagnostics`) state store.
- `compute.py`: Ability index (`0.55*prior + 0.30*opp + 0.15*bias`), leak-free same-day bias, softmax AI win rate, EV, Course Aptitude, Jockey Rating, Dangerous Favorite / Hole Sign.
- `parser.py`: netkeiba HTML/JSON parsers (`race_list_get_date_list`, `race_list_sub`, `shutuba_past`, `api_get_jra_odds`, `result`) + compact HTML inspector.
- `fetcher.py`: Serialized netkeiba fetch gate (6-8s random interval via `time.sleep(random.uniform(6, 8))`, HTTP 403 -> 20min backoff, `curl_cffi` Chrome session + cookie persistence) + Open-Meteo 10-venue weather fetch.
- `app.py`: Dark/gold mobile-first 3-tab Streamlit UI. Manual fetch only.
- `test_fetch.py`: Single-endpoint CLI tester (`weather|dates|list|card|odds|result`).

Rules:
1. Never auto-fetch on page load.
2. All netkeiba requests pass through `nk_fetch()` serially with 6-8s random sleep (`random.uniform(6, 8)`).
3. On HTTP 403, stop immediately and persist 20min backoff.
4. Never overwrite saved snapshots on fetch failure.
5. Never read full raw HTML into context; use `test_fetch.py` COMPACT HTML output only.
