"""Standalone, rate-limited JRA 2026 Q4 (Oct-Dec) race result & payout scraper.

All caches and CSV outputs are isolated under ./backtest_2026q4/.
Never modifies server.py, track_edge.db, or any existing TRACK EDGE files.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

from bs4 import BeautifulSoup

try:
    from curl_cffi import requests as cffi_requests

    HAS_CFFI = True
except Exception:
    cffi_requests = None  # type: ignore
    HAS_CFFI = False

import requests as std_requests

BASE_DIR = Path(__file__).resolve().parent
OUT_DIR = BASE_DIR / "backtest_2026q4"
LIST_CACHE_DIR = OUT_DIR / "cache" / "list"
RACE_CACHE_DIR = OUT_DIR / "cache" / "race"
RESULTS_CSV = OUT_DIR / "results_2026q4.csv"
PAYOUTS_CSV = OUT_DIR / "payouts_2026q4.csv"

MIN_SLEEP_SEC = 5.0
MAX_SLEEP_SEC = 7.5
REQUEST_TIMEOUT_SEC = 25

FALLBACK_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

JRA_VENUES: dict[str, str] = {
    "01": "札幌",
    "02": "函館",
    "03": "福島",
    "04": "新潟",
    "05": "東京",
    "06": "中山",
    "07": "中京",
    "08": "京都",
    "09": "阪神",
    "10": "小倉",
}

RESULT_COLUMNS = [
    "race_id",
    "date",
    "venue",
    "race_no",
    "race_name",
    "surface",
    "distance",
    "going",
    "field_size",
    "frame",
    "horse_no",
    "horse_id",
    "horse_name",
    "sex_age",
    "weight",
    "jockey",
    "trainer",
    "finish",
    "margin_sec",
    "popularity",
    "win_odds",
    "c4",
    "last3f",
    "last3f_rank",
    "body_weight",
]

PAYOUT_COLUMNS = [
    "race_id",
    "date",
    "venue",
    "race_no",
    "win_payout",
    "wide_json",
]


class RateLimitStopError(Exception):
    """Raised immediately on HTTP 403 or 429 to halt all scraping safely."""

    def __init__(self, status_code: int, url: str) -> None:
        self.status_code = status_code
        self.url = url
        super().__init__(f"HTTP {status_code} received for {url}")


class SafeFetcher:
    """Serial HTTP fetcher with 5.0-7.5s random interval and 403/429 immediate stop."""

    def __init__(self) -> None:
        self._last_req_ts: Optional[float] = None
        if HAS_CFFI and cffi_requests is not None:
            self._session = cffi_requests.Session(impersonate="chrome")
            self._use_cffi = True
        else:
            self._session = std_requests.Session()
            self._use_cffi = False

    def _wait_interval(self) -> None:
        if self._last_req_ts is None:
            return
        wait_target = random.uniform(MIN_SLEEP_SEC, MAX_SLEEP_SEC)
        elapsed = time.monotonic() - self._last_req_ts
        remain = wait_target - elapsed
        if remain > 0:
            time.sleep(remain)

    def fetch_bytes(self, url: str, referer: Optional[str] = None) -> bytes:
        self._wait_interval()
        headers = {
            "Accept-Language": "ja,en-US;q=0.9,ja-JP;q=0.8",
        }
        if not self._use_cffi:
            headers["User-Agent"] = FALLBACK_UA
        if referer:
            headers["Referer"] = referer

        self._last_req_ts = time.monotonic()
        resp = self._session.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SEC)
        status = getattr(resp, "status_code", 0)
        if status in (403, 429):
            raise RateLimitStopError(status, url)
        if status != 200:
            raise RuntimeError(f"HTTP {status} for {url}")
        return bytes(resp.content)


def decode_html(raw: bytes) -> str:
    """Auto-detect UTF-8 / EUC-JP (with cp932 fallback) from meta charset and bytes."""
    head = raw[:4096]
    m = re.search(rb"charset\s*=\s*[\"']?([A-Za-z0-9_-]+)", head, re.IGNORECASE)
    hint = m.group(1).decode("ascii", errors="ignore").lower() if m else ""

    candidates: list[str] = []
    if "utf" in hint:
        candidates.extend(["utf-8", "euc-jp", "cp932"])
    elif "euc" in hint:
        candidates.extend(["euc-jp", "utf-8", "cp932"])
    elif "shift" in hint or "sjis" in hint or "932" in hint:
        candidates.extend(["cp932", "utf-8", "euc-jp"])
    else:
        candidates.extend(["utf-8", "euc-jp", "cp932"])

    for enc in candidates:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode(candidates[0], errors="replace")


def fetch_or_load(
    fetcher: SafeFetcher,
    url: str,
    cache_path: Path,
    referer: Optional[str] = None,
) -> tuple[bytes, bool]:
    """Return (raw_bytes, was_fetched_from_network). Never re-fetches if cached."""
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return cache_path.read_bytes(), False
    raw = fetcher.fetch_bytes(url, referer=referer)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_suffix(cache_path.suffix + ".tmp")
    tmp_path.write_bytes(raw)
    tmp_path.replace(cache_path)
    return raw, True


def get_month_dates(fetcher: SafeFetcher, year: int, month: int) -> list[str]:
    """Get JRA race dates (YYYYMMDD) for the given month via netkeiba calendar."""
    ym_str = f"{year:04d}-{month:02d}"
    ym_compact = f"{year:04d}{month:02d}"
    cache_path = LIST_CACHE_DIR / f"calendar_{ym_str}.html"
    url = f"https://race.netkeiba.com/top/calendar.html?year={year}&month={month}"
    raw, fetched = fetch_or_load(fetcher, url, cache_path)
    tag = "FETCH" if fetched else "CACHE"
    html = decode_html(raw)
    dates = sorted(set(re.findall(rf"kaisai_date=({ym_compact}\d{{2}})", html)))
    print(f"[{tag}] calendar {ym_str}: {len(dates)} dates -> {dates}")
    return dates


def get_jra_race_ids_for_date(fetcher: SafeFetcher, ymd: str) -> list[str]:
    """Get JRA 12-digit race_ids for a single date from db.netkeiba.com."""
    cache_path = LIST_CACHE_DIR / f"list_{ymd}.html"
    url = f"https://db.netkeiba.com/race/list/{ymd}/"
    raw, fetched = fetch_or_load(fetcher, url, cache_path, referer="https://db.netkeiba.com/")
    tag = "FETCH" if fetched else "CACHE"
    html = decode_html(raw)
    soup = BeautifulSoup(html, "lxml")

    year_prefix = ymd[:4]
    container = soup.select_one(".race_list") or soup
    rids: list[str] = []
    seen: set[str] = set()
    for a in container.find_all("a", href=True):
        m = re.search(rf"/race/({year_prefix}\d{{8}})/", a["href"])
        if not m:
            continue
        rid = m.group(1)
        if rid[4:6] not in JRA_VENUES:
            continue
        if rid not in seen:
            seen.add(rid)
            rids.append(rid)

    rids.sort()
    print(f"[{tag}] list {ymd}: {len(rids)} JRA races")
    return rids


def _parse_time_sec(text: str) -> Optional[float]:
    t = text.strip()
    if not t:
        return None
    m = re.match(r"^(\d+):(\d+(?:\.\d+)?)$", t)
    if m:
        return int(m.group(1)) * 60.0 + float(m.group(2))
    m2 = re.match(r"^(\d+(?:\.\d+)?)$", t)
    if m2:
        return float(m2.group(1))
    return None


def _parse_int(text: str) -> Optional[int]:
    m = re.search(r"\d+", text.replace(",", ""))
    return int(m.group(0)) if m else None


def _parse_float(text: str) -> Optional[float]:
    m = re.search(r"\d+(?:\.\d+)?", text.replace(",", ""))
    return float(m.group(0)) if m else None


def _normalize_going(text: str) -> str:
    if "不良" in text or "不" == text:
        return "不良"
    if "稍重" in text or "稍" in text:
        return "稍重"
    if "重" in text:
        return "重"
    if "良" in text:
        return "良"
    return ""


def _split_br_lines(td: Any) -> list[str]:
    """Split a table cell by <br> tags into clean non-empty text lines."""
    if td is None:
        return []
    parts: list[str] = []
    buf: list[str] = []
    for child in td.descendants:
        if getattr(child, "name", None) == "br":
            line = "".join(buf).strip()
            if line:
                parts.append(line)
            buf = []
        elif isinstance(child, str):
            buf.append(child)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_race_html(race_id: str, raw: bytes) -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
    """Parse a single db.netkeiba.com race result HTML into result rows and payout row."""
    html = decode_html(raw)
    soup = BeautifulSoup(html, "lxml")

    venue = JRA_VENUES.get(race_id[4:6], "")
    race_no = int(race_id[10:12])

    dbox = soup.select_one(".data_intro")
    intro_text = dbox.get_text(" ", strip=True) if dbox else ""

    # Date
    date_str = ""
    dm = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", intro_text)
    if dm:
        date_str = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"

    # Race name
    h1 = soup.select_one(".data_intro h1") or soup.select_one(".racedata h1")
    race_name = h1.get_text(" ", strip=True) if h1 else ""

    # Surface & distance
    surface = ""
    distance: Optional[int] = None
    sm = re.search(r"(障|芝|ダ)[^\d]{0,6}(\d{3,4})m", intro_text)
    if sm:
        surface = sm.group(1)
        distance = int(sm.group(2))

    # Going
    going = ""
    gm = re.search(r"(?:芝|ダート|障害)\s*[:：]\s*(良|稍重|重|不良|稍|不)", intro_text)
    if gm:
        going = _normalize_going(gm.group(1))

    # Result table
    tbl = soup.select_one("table.race_table_01")
    if tbl is None:
        return [], None

    trs = tbl.find_all("tr")
    if len(trs) < 2:
        return [], None

    headers = [th.get_text(" ", strip=True) for th in trs[0].find_all(["th", "td"])]

    def find_col(keywords: list[str], default_idx: int) -> int:
        for i, h in enumerate(headers):
            for kw in keywords:
                if kw in h:
                    return i
        return default_idx

    idx_finish = find_col(["着順"], 0)
    idx_frame = find_col(["枠番"], 1)
    idx_horse_no = find_col(["馬番"], 2)
    idx_horse_name = find_col(["馬名"], 3)
    idx_sex_age = find_col(["性齢"], 4)
    idx_weight = find_col(["斤量"], 5)
    idx_jockey = find_col(["騎手"], 6)
    idx_time = find_col(["タイム"], 7)
    idx_passing = find_col(["通過"], 14)
    idx_last3f = find_col(["上り"], 15)
    idx_odds = find_col(["単勝"], 16)
    idx_pop = find_col(["人気"], 17)
    idx_bweight = find_col(["馬体重"], 18)
    idx_trainer = find_col(["調教師"], 22)

    raw_rows: list[dict[str, Any]] = []
    for tr in trs[1:]:
        tds = tr.find_all("td")
        if len(tds) < 10:
            continue

        def cell(idx: int) -> str:
            return tds[idx].get_text(" ", strip=True) if 0 <= idx < len(tds) else ""

        fin_text = cell(idx_finish)
        finish_val = _parse_int(fin_text) if re.match(r"^\d+$", fin_text) else None

        frame_val = _parse_int(cell(idx_frame))
        horse_no_val = _parse_int(cell(idx_horse_no))
        if horse_no_val is None:
            continue

        horse_td = tds[idx_horse_name] if idx_horse_name < len(tds) else None
        horse_name = horse_td.get_text(" ", strip=True) if horse_td else ""
        horse_id = ""
        if horse_td is not None:
            a_horse = horse_td.find("a", href=re.compile(r"/horse/(\w+)/"))
            if a_horse:
                hm = re.search(r"/horse/(\w+)/", a_horse["href"])
                if hm:
                    horse_id = hm.group(1)

        sex_age = cell(idx_sex_age)
        weight_val = _parse_float(cell(idx_weight))
        jockey = cell(idx_jockey)
        trainer = re.sub(r"\s+", " ", cell(idx_trainer)).strip()
        time_sec = _parse_time_sec(cell(idx_time))

        passing_text = cell(idx_passing)
        pass_nums = re.findall(r"\d+", passing_text)
        c4_val = int(pass_nums[-1]) if pass_nums else None

        last3f_val = _parse_float(cell(idx_last3f))
        if last3f_val is not None and not (25.0 <= last3f_val <= 60.0):
            last3f_val = None

        win_odds_val = _parse_float(cell(idx_odds))
        pop_val = _parse_int(cell(idx_pop))
        body_weight = cell(idx_bweight)

        raw_rows.append(
            {
                "fin_text": fin_text,
                "finish": finish_val,
                "frame": frame_val,
                "horse_no": horse_no_val,
                "horse_id": horse_id,
                "horse_name": horse_name,
                "sex_age": sex_age,
                "weight": weight_val,
                "jockey": jockey,
                "trainer": trainer,
                "time_sec": time_sec,
                "popularity": pop_val,
                "win_odds": win_odds_val,
                "c4": c4_val,
                "last3f": last3f_val,
                "body_weight": body_weight,
            }
        )

    if not raw_rows:
        return [], None

    # Field size = starters (exclude 取消 / 除外)
    scratched_words = ("取消", "除外")
    starters = [r for r in raw_rows if not any(w in r["fin_text"] for w in scratched_words)]
    field_size = len(starters) if starters else len(raw_rows)

    # Winner time for margin_sec
    winner_times = [r["time_sec"] for r in raw_rows if r["finish"] == 1 and r["time_sec"] is not None]
    winner_time = min(winner_times) if winner_times else None

    # Compute last3f_rank (standard competition ranking: 1, 1, 3...)
    valid_l3f = sorted(r["last3f"] for r in raw_rows if r["last3f"] is not None)
    l3f_rank_map: dict[float, int] = {}
    for pos, val in enumerate(valid_l3f, start=1):
        if val not in l3f_rank_map:
            l3f_rank_map[val] = pos

    result_rows: list[dict[str, Any]] = []
    for r in raw_rows:
        margin_sec: Any = ""
        if winner_time is not None and r["time_sec"] is not None:
            margin_sec = round(r["time_sec"] - winner_time, 1)

        l3f_rank: Any = l3f_rank_map.get(r["last3f"], "") if r["last3f"] is not None else ""

        result_rows.append(
            {
                "race_id": race_id,
                "date": date_str,
                "venue": venue,
                "race_no": race_no,
                "race_name": race_name,
                "surface": surface,
                "distance": distance if distance is not None else "",
                "going": going,
                "field_size": field_size,
                "frame": r["frame"] if r["frame"] is not None else "",
                "horse_no": r["horse_no"],
                "horse_id": r["horse_id"],
                "horse_name": r["horse_name"],
                "sex_age": r["sex_age"],
                "weight": r["weight"] if r["weight"] is not None else "",
                "jockey": r["jockey"],
                "trainer": r["trainer"],
                "finish": r["finish"] if r["finish"] is not None else r["fin_text"],
                "margin_sec": margin_sec,
                "popularity": r["popularity"] if r["popularity"] is not None else "",
                "win_odds": r["win_odds"] if r["win_odds"] is not None else "",
                "c4": r["c4"] if r["c4"] is not None else "",
                "last3f": r["last3f"] if r["last3f"] is not None else "",
                "last3f_rank": l3f_rank,
                "body_weight": r["body_weight"],
            }
        )

    # Payouts
    win_payout: Any = ""
    wide_dict: dict[str, int] = {}
    for pt in soup.select("table.pay_table_01"):
        for tr in pt.find_all("tr"):
            th = tr.find("th")
            tds = tr.find_all("td")
            if th is None or len(tds) < 2:
                continue
            label = th.get_text(" ", strip=True)
            if "単勝" in label:
                pays = _split_br_lines(tds[1])
                if pays:
                    val = _parse_int(pays[0])
                    if val is not None:
                        win_payout = val
            elif "ワイド" in label:
                combos = _split_br_lines(tds[0])
                pays = _split_br_lines(tds[1])
                for c_str, p_str in zip(combos, pays):
                    nums = [int(x) for x in re.findall(r"\d+", c_str)]
                    p_val = _parse_int(p_str)
                    if len(nums) == 2 and p_val is not None:
                        a, b = sorted(nums)
                        wide_dict[f"{a}-{b}"] = p_val

    payout_row = {
        "race_id": race_id,
        "date": date_str,
        "venue": venue,
        "race_no": race_no,
        "win_payout": win_payout,
        "wide_json": json.dumps(wide_dict, ensure_ascii=False),
    }
    return result_rows, payout_row


def export_csvs() -> tuple[int, int]:
    """Parse all cached race HTMLs, merge/deduplicate with existing CSVs, and write UTF-8-SIG."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Load existing CSVs first (for merging if any rows came from outside current cache)
    results_map: dict[tuple[str, str], dict[str, Any]] = {}
    if RESULTS_CSV.exists():
        with RESULTS_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                key = (str(row.get("race_id", "")), str(row.get("horse_no", "")))
                if key[0] and key[1]:
                    results_map[key] = row

    payouts_map: dict[str, dict[str, Any]] = {}
    if PAYOUTS_CSV.exists():
        with PAYOUTS_CSV.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                rid = str(row.get("race_id", ""))
                if rid:
                    payouts_map[rid] = row

    # Parse all cached HTML files (overrides existing rows for the same key)
    if RACE_CACHE_DIR.exists():
        html_files = sorted(RACE_CACHE_DIR.glob("*.html"))
        for fp in html_files:
            race_id = fp.stem
            if not re.match(r"^\d{12}$", race_id):
                continue
            raw = fp.read_bytes()
            r_rows, p_row = parse_race_html(race_id, raw)
            for row in r_rows:
                results_map[(str(row["race_id"]), str(row["horse_no"]))] = row
            if p_row is not None:
                payouts_map[race_id] = p_row

    # Sort and write results_2026q4.csv
    sorted_results = sorted(
        results_map.values(),
        key=lambda r: (
            str(r.get("date", "")),
            str(r.get("race_id", "")),
            int(r["horse_no"]) if str(r.get("horse_no", "")).isdigit() else 999,
        ),
    )
    with RESULTS_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted_results)

    # Sort and write payouts_2026q4.csv
    sorted_payouts = sorted(
        payouts_map.values(),
        key=lambda r: (str(r.get("date", "")), str(r.get("race_id", ""))),
    )
    with PAYOUTS_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=PAYOUT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted_payouts)

    print(
        f"[EXPORT] results={len(sorted_results)} rows -> {RESULTS_CSV.name} | "
        f"payouts={len(sorted_payouts)} races -> {PAYOUTS_CSV.name}"
    )
    return len(sorted_results), len(sorted_payouts)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Safely scrape JRA 2026 Q4 confirmed results & payouts into backtest_2026q4/."
    )
    p.add_argument(
        "--month",
        type=str,
        default=None,
        help="Target month in YYYY-MM format (e.g. 2026-10, 2026-11, 2026-12)",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of races to process in this run (for testing)",
    )
    p.add_argument(
        "--export-only",
        action="store_true",
        help="Do not access the network; re-export CSVs from cached HTML only",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()

    if args.export_only:
        export_csvs()
        return 0

    if not args.month or not re.match(r"^\d{4}-\d{2}$", args.month):
        print("Error: --month YYYY-MM is required unless --export-only is set.", file=sys.stderr)
        return 1

    year, month = map(int, args.month.split("-"))
    fetcher = SafeFetcher()

    fetched_races = 0
    cached_races = 0
    processed_races = 0

    try:
        dates = get_month_dates(fetcher, year, month)
        if not dates:
            print(f"[WARN] No race dates found for {args.month}")
            export_csvs()
            return 0

        stop_for_limit = False
        for ymd in dates:
            if stop_for_limit:
                break
            rids = get_jra_race_ids_for_date(fetcher, ymd)
            for rid in rids:
                if args.limit is not None and processed_races >= args.limit:
                    stop_for_limit = True
                    break
                cache_path = RACE_CACHE_DIR / f"{rid}.html"
                url = f"https://db.netkeiba.com/race/{rid}/"
                _, was_fetched = fetch_or_load(
                    fetcher,
                    url,
                    cache_path,
                    referer=f"https://db.netkeiba.com/race/list/{ymd}/",
                )
                processed_races += 1
                if was_fetched:
                    fetched_races += 1
                    print(f"[FETCH] ({processed_races}) {rid} saved")
                else:
                    cached_races += 1
                    print(f"[CACHE] ({processed_races}) {rid} skipped")

    except RateLimitStopError as e:
        print(f"\n[STOP] {e}", file=sys.stderr)
        print(
            f"[STOP] 取得済み(今回新規): {fetched_races}件 / キャッシュ済: {cached_races}件",
            file=sys.stderr,
        )
        print(
            f"[STOP] 時間を置いて以下で再開してください:\n"
            f"  .venv\\Scripts\\python.exe scrape_2026q4.py --month {args.month}",
            file=sys.stderr,
        )
        export_csvs()
        return 2
    except KeyboardInterrupt:
        print("\n[STOP] Interrupted by user. Exporting cached HTML...", file=sys.stderr)
        export_csvs()
        return 130

    print(
        f"\n[DONE] month={args.month} processed={processed_races} "
        f"(fetched={fetched_races}, cached={cached_races})"
    )
    export_csvs()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
