"""Generate lightweight past-run backfill dictionary data/backfill_2026.json
from backtest_2026q4/results_2026q4.csv.

Output schema:
  { "<norm_horse_name>|<YYYY-MM-DD>": [last3f_rank_or_null, weight_or_null], ... }
"""
from __future__ import annotations

import csv
import json
import os
import sys
from typing import Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import compute  # noqa: E402

SRC_CSV = os.path.join(BASE_DIR, "backtest_2026q4", "results_2026q4.csv")
OUT_JSON = os.path.join(BASE_DIR, "data", "backfill_2026.json")


def build_backfill(src_csv: str = SRC_CSV, out_json: str = OUT_JSON) -> dict[str, int]:
    if not os.path.exists(src_csv):
        raise FileNotFoundError(f"Source CSV not found: {src_csv}")

    data: dict[str, list[Optional[int | float]]] = {}
    rows_read = 0
    l3_count = 0
    wt_count = 0

    with open(src_csv, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            rows_read += 1
            hname = compute._norm_name(row.get("horse_name"))
            d_str = str(row.get("date", "")).strip()
            if not hname or not d_str:
                continue

            rk: Optional[int] = None
            rk_s = str(row.get("last3f_rank", "")).strip()
            if rk_s.isdigit():
                rk = int(rk_s)

            wt: Optional[float] = None
            wt_s = str(row.get("weight", "")).strip()
            if wt_s:
                try:
                    wt_v = float(wt_s)
                    if 45.0 <= wt_v <= 65.0:
                        wt = wt_v
                except ValueError:
                    pass

            if rk is None and wt is None:
                continue

            key = f"{hname}|{d_str}"
            prev = data.get(key)
            if prev is not None:
                # Preserve non-null values if duplicate rows exist (same last-write-wins as compute.py)
                rk = rk if rk is not None else prev[0]  # type: ignore[assignment]
                wt = wt if wt is not None else prev[1]  # type: ignore[assignment]
            data[key] = [rk, wt]

    for v in data.values():
        if v[0] is not None:
            l3_count += 1
        if v[1] is not None:
            wt_count += 1

    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))

    size_bytes = os.path.getsize(out_json)
    return {
        "rows_read": rows_read,
        "entries": len(data),
        "last3f_entries": l3_count,
        "weight_entries": wt_count,
        "size_bytes": size_bytes,
    }


def main() -> None:
    stats = build_backfill()
    mib = stats["size_bytes"] / (1024 * 1024)
    print(
        f"Generated {OUT_JSON}: {stats['entries']:,} entries "
        f"(last3f={stats['last3f_entries']:,}, weight={stats['weight_entries']:,}) "
        f"from {stats['rows_read']:,} CSV rows -> {stats['size_bytes']:,} B ({mib:.2f} MiB)"
    )


if __name__ == "__main__":
    main()
