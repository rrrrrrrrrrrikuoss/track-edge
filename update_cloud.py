"""One-command TRACK EDGE cloud/headless updater.

Usage:
    python update_cloud.py [--date YYYY-MM-DD] [--odds-only | --results] [--push]

Steps:
  1. Fetch race list, cards, track conditions (baba), weather, and latest odds via fetcher.py
     - --odds-only: restore day cache if needed, skip weather & cards, refresh baba/results & unfinished race odds
     - --results:   restore day cache if needed, skip weather & odds, fetch confirmed results & payouts only
  2. Compute indices & battle races for all races via compute.py
  3. Write lightweight 1-day cache (data/latest_day_cache.json) & sync persistent results log (data/results_log.json)
  4. Export docs/ (and commit & push docs/ + data caches/logs when --push is given) via publish.py
  5. Print concise summary (battle races, track conditions, elapsed seconds, warning/error counts) to stdout
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import analyze_log  # noqa: E402
import compute  # noqa: E402
import db  # noqa: E402
import fetcher  # noqa: E402
import publish  # noqa: E402
import results_logger  # noqa: E402

JST = dt.timezone(dt.timedelta(hours=9))
CACHE_REL_PATH = "data/latest_day_cache.json"
CACHE_PATH = os.path.join(BASE_DIR, "data", "latest_day_cache.json")


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _jst_today() -> str:
    return dt.datetime.now(JST).strftime("%Y-%m-%d")


def _jst_now_str() -> str:
    return dt.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S JST")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="TRACK EDGE one-command cloud updater")
    ap.add_argument(
        "--date",
        default=None,
        help="Target race date in YYYY-MM-DD (default: today in JST)",
    )
    ap.add_argument(
        "--odds-only",
        action="store_true",
        help="Fast pre-race mode: skip weather & race cards, refresh baba/results & unfinished race odds",
    )
    ap.add_argument(
        "--results",
        action="store_true",
        help="Post-race mode: skip weather & odds, restore day cache, fetch confirmed results & payouts, sync results_log.json",
    )
    ap.add_argument(
        "--push",
        action="store_true",
        help="Commit and push updated docs/, data/latest_day_cache.json, and data/results_log.json to GitHub",
    )
    args = ap.parse_args(argv)
    if args.date is None:
        args.date = _jst_today()
    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", args.date):
        ap.error(f"Invalid --date format (expected YYYY-MM-DD): {args.date}")
    return args


def _has_valid_race_day(rd: Any, target_date: str) -> bool:
    return isinstance(rd, dict) and rd.get("date") == target_date and bool(rd.get("venues"))


def _restore_day_cache_to_db(target_date: str) -> bool:
    """Restore target_date's race_day (and baba/weather/results if present) from data/latest_day_cache.json."""
    if not os.path.isfile(CACHE_PATH):
        return False
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception:
        return False
    if not isinstance(payload, dict) or payload.get("date") != target_date:
        return False
    rd = payload.get("race_day")
    if not _has_valid_race_day(rd, target_date):
        return False

    db.kv_set("race_day", rd)
    db.kv_set(f"race_day:{target_date}", rd)

    baba = payload.get("baba")
    if isinstance(baba, dict) and baba.get("venues"):
        db.kv_set(f"baba:{target_date}", baba)
        db.kv_set("baba", baba)

    weather = payload.get("weather")
    if isinstance(weather, dict) and weather.get("venues") and not db.kv_get("weather"):
        db.kv_set("weather", weather)

    results = payload.get("results")
    if isinstance(results, list) and results and not db.kv_get(f"results:{target_date}"):
        db.kv_set(f"results:{target_date}", results)

    return True


def _save_day_cache_from_db(target_date: str) -> int:
    """Overwrite data/latest_day_cache.json with only target_date's lightweight state."""
    rd = db.kv_get(f"race_day:{target_date}") or db.kv_get("race_day")
    if not _has_valid_race_day(rd, target_date):
        return 0

    payload: dict[str, Any] = {
        "date": target_date,
        "savedAt": db.now_ms(),
        "race_day": rd,
    }
    baba = db.kv_get(f"baba:{target_date}")
    if isinstance(baba, dict) and baba.get("venues"):
        payload["baba"] = baba

    weather = db.kv_get("weather")
    if isinstance(weather, dict) and weather.get("venues"):
        payload["weather"] = weather

    results = db.kv_get(f"results:{target_date}")
    if isinstance(results, list) and results:
        payload["results"] = results

    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    return os.path.getsize(CACHE_PATH)


def _stage_data_files() -> None:
    to_add: list[str] = []
    if os.path.isfile(CACHE_PATH):
        to_add.append(CACHE_REL_PATH)
    if os.path.isfile(results_logger.RESULTS_LOG_PATH):
        to_add.append(results_logger.RESULTS_LOG_REL_PATH)
    if to_add:
        subprocess.run([publish._git_bin(), "add", *to_add], cwd=BASE_DIR, check=True)


def _collect_battle_races(computed_rd: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    battles: list[dict[str, Any]] = []
    blocked_notes: list[dict[str, Any]] = []
    for v in computed_rd.get("venues", []):
        v_name = v.get("name", "")
        for r in v.get("races", []):
            rno = r.get("raceNo")
            title = r.get("title") or ""
            surf = r.get("surface") or ""
            dist = r.get("distance") or ""
            going = r.get("going") or "-"
            horses = r.get("horses") or []

            pb = r.get("paceBattle") or {}
            if pb.get("grade") and pb.get("grade") != "NONE":
                p_sorted = sorted(
                    [h for h in horses if h.get("paceIndex") is not None],
                    key=lambda x: float(x["paceIndex"]),
                    reverse=True,
                )
                axis = p_sorted[0] if p_sorted else {}
                battles.append(
                    {
                        "venue": v_name,
                        "raceNo": rno,
                        "title": title,
                        "cond": f"{surf}{dist}m({going})",
                        "label": pb.get("label") or "芝JS勝負",
                        "axis": f"{axis.get('number', '?')}番 {axis.get('name', '')}".strip(),
                        "wide_picks": pb.get("wide_picks") or [],
                        "wet_boost": bool(pb.get("wet_turf_boost")),
                    }
                )

            bb = r.get("bounceBattle") or {}
            if bb.get("grade") and bb.get("grade") != "NONE":
                battles.append(
                    {
                        "venue": v_name,
                        "raceNo": rno,
                        "title": title,
                        "cond": f"{surf}{dist}m({going})",
                        "label": bb.get("label") or "芝・逆張り勝負",
                        "axis": f"{bb.get('axis_number', '?')}番 {bb.get('axis_name', '')}".strip(),
                        "wide_picks": bb.get("wide_picks") or [],
                        "wet_boost": False,
                    }
                )
            elif bb.get("heavy_turf_blocked"):
                blocked_notes.append(
                    {
                        "venue": v_name,
                        "raceNo": rno,
                        "title": title,
                        "axis": f"{bb.get('axis_number', '?')}番 {bb.get('axis_name', '')}".strip(),
                        "reason": bb.get("block_reason") or "重・不良のため見送り",
                    }
                )
    return battles, blocked_notes


def run_update(
    target_date: str,
    do_push: bool,
    odds_only: bool = False,
    results_only: bool = False,
) -> int:
    started_mono = time.monotonic()
    errors: list[str] = []
    warnings: list[str] = []
    db.init_db()

    if results_only:
        mode = "results"
    elif odds_only:
        mode = "odds-only"
    else:
        mode = "full"

    print(
        f"[TRACK EDGE Cloud Update] date={target_date} mode={mode} push={do_push} started={_jst_now_str()}",
        flush=True,
    )

    # Restore cached race_day for target_date from DB, or from data/latest_day_cache.json
    cached_rd = db.kv_get(f"race_day:{target_date}")
    if _has_valid_race_day(cached_rd, target_date):
        db.kv_set("race_day", cached_rd)
    elif mode in ("odds-only", "results"):
        if _restore_day_cache_to_db(target_date):
            print(f"  [cache] {CACHE_REL_PATH} から {target_date} の開催データを復元しました", flush=True)
        elif mode == "odds-only":
            print(f"  [cache] {target_date} の有効なキャッシュが無いため通常モードへフォールバックします", flush=True)
            mode = "full"
        else:
            elapsed_sec = time.monotonic() - started_mono
            print("\n=== TRACK EDGE 結果更新サマリー ===")
            print(f"対象日: {target_date} (所要時間: {elapsed_sec:.1f}秒)")
            print(f"開催データ: {target_date} のキャッシュが見つかりません（先に通常実行してください）")
            return 1

    blocked = False
    total_races = 0

    if mode == "results":
        print("  [weather] --results のためスキップ（既存キャッシュ維持）", flush=True)
        print("  [odds] --results のためスキップ", flush=True)

        res_bias = fetcher.refresh_results_for_bias(max_races=36, require_payouts=True)
        if res_bias.get("blocked"):
            errors.append(f"results_bias: {res_bias.get('message')}")
            print(f"  [results] ERROR: {res_bias.get('message')}", flush=True)
            blocked = True
        elif not res_bias.get("ok"):
            errors.append(f"results_bias: {res_bias.get('message')}")
            print(f"  [results] ERROR: {res_bias.get('message')}", flush=True)
        else:
            print(f"  [results] 確定結果・払戻新規={res_bias.get('fetched', 0)}R", flush=True)

        rd = db.kv_get("race_day")
        venues = (rd or {}).get("venues", [])
        total_races = sum(len(v.get("races", [])) for v in venues)

    elif mode == "odds-only":
        # 1a. Weather skipped in --odds-only mode (keep existing cache)
        print("  [weather] --odds-only のためスキップ（既存キャッシュ維持）", flush=True)

        # 1b. Refresh baba conditions
        baba_res = fetcher.refresh_baba(target_date)
        if baba_res.get("blocked"):
            errors.append(f"baba({target_date}): {baba_res.get('message')}")
            print(f"  [baba] ERROR: {baba_res.get('message')}", flush=True)
            blocked = True
        elif not baba_res.get("ok"):
            baba_msg = str(baba_res.get("message") or "")
            if "未発表" in baba_msg:
                warnings.append(f"baba({target_date}): {baba_msg}")
                print(f"  [baba] WARNING: {baba_msg}", flush=True)
            else:
                errors.append(f"baba({target_date}): {baba_msg}")
                print(f"  [baba] ERROR: {baba_msg}", flush=True)
        else:
            print(f"  [baba] {baba_res.get('message')}", flush=True)

        # 1c. Refresh finished race results BEFORE odds so finished races can be skipped
        if not blocked:
            res_bias = fetcher.refresh_results_for_bias(max_races=36, require_payouts=True)
            if res_bias.get("blocked"):
                errors.append(f"results_bias: {res_bias.get('message')}")
                print(f"  [results] ERROR: {res_bias.get('message')}", flush=True)
                blocked = True
            elif not res_bias.get("ok"):
                errors.append(f"results_bias: {res_bias.get('message')}")
                print(f"  [results] ERROR: {res_bias.get('message')}", flush=True)
            else:
                print(f"  [results] 確定結果新規={res_bias.get('fetched', 0)}R", flush=True)

        # 1d. Refresh odds only for unfinished (pre-race) races
        rd = db.kv_get("race_day")
        venues = (rd or {}).get("venues", [])
        total_races = sum(len(v.get("races", [])) for v in venues)
        results_now = db.kv_get(f"results:{target_date}", default=[])
        finished_keys = {
            (str(x.get("venue") or ""), int(x.get("raceNo") or 0))
            for x in results_now
            if len(x.get("finishes") or []) >= 3
        }
        odds_fetched = 0
        odds_skipped = 0

        if not blocked:
            for v in venues:
                v_name = v.get("name", "")
                for r in v.get("races", []):
                    rno = int(r["raceNo"])
                    if (v_name, rno) in finished_keys:
                        odds_skipped += 1
                        continue
                    o_res = fetcher.refresh_odds(v_name, rno)
                    if o_res.get("blocked"):
                        errors.append(f"odds {v_name}{rno}R: {o_res.get('message')}")
                        blocked = True
                        break
                    if not o_res.get("ok"):
                        errors.append(f"odds {v_name}{rno}R: {o_res.get('message')}")
                    else:
                        odds_fetched += 1
                if blocked:
                    break

        pending_races = total_races - odds_skipped
        print(
            f"  [fetch] 出馬表=スキップ / オッズ更新={odds_fetched}/{pending_races}R（終了済スキップ={odds_skipped}R）",
            flush=True,
        )
    else:
        # 1a. Weather (Open-Meteo) - non-fatal warning only
        wx_res = fetcher.refresh_weather()
        if not wx_res.get("ok"):
            warnings.append(f"weather: {wx_res.get('message')}")
            print(f"  [weather] WARNING: {wx_res.get('message')}", flush=True)
        else:
            print(f"  [weather] {wx_res.get('message')}", flush=True)

        # 1b. Race list & baba conditions for target_date
        list_res = fetcher.refresh_race_list_for_date(target_date)
        if not list_res.get("ok"):
            errors.append(f"race_list({target_date}): {list_res.get('message')}")
            print(f"  [race_list] ERROR: {list_res.get('message')}", flush=True)
        else:
            print(f"  [race_list] {list_res.get('message')}", flush=True)

        rd = db.kv_get("race_day")
        if not _has_valid_race_day(rd, target_date):
            elapsed_sec = time.monotonic() - started_mono
            print("\n=== TRACK EDGE 更新サマリー ===")
            print(f"対象日: {target_date} (所要時間: {elapsed_sec:.1f}秒)")
            print("開催データ: 取得失敗（非開催日または通信エラー）")
            if warnings:
                print(f"警告件数: {len(warnings)}件")
                for w in warnings:
                    print(f"  - {w}")
            print(f"エラー件数: {len(errors)}件")
            for err in errors:
                print(f"  - {err}")
            return 1

        # 1c. Race cards (missing or old parserVersion) & latest odds
        venues = rd.get("venues", [])
        total_races = sum(len(v.get("races", [])) for v in venues)
        cards_fetched = 0
        odds_fetched = 0

        for v in venues:
            v_name = v.get("name", "")
            for r in v.get("races", []):
                rno = int(r["raceNo"])
                if (not r.get("cardFetchedAt")) or r.get("parserVersion") != 3:
                    c_res = fetcher.refresh_race_card(v_name, rno)
                    if c_res.get("blocked"):
                        errors.append(f"card {v_name}{rno}R: {c_res.get('message')}")
                        blocked = True
                        break
                    if not c_res.get("ok"):
                        errors.append(f"card {v_name}{rno}R: {c_res.get('message')}")
                    else:
                        cards_fetched += 1
                        print(f"  [card] {c_res.get('message')}", flush=True)

                o_res = fetcher.refresh_odds(v_name, rno)
                if o_res.get("blocked"):
                    errors.append(f"odds {v_name}{rno}R: {o_res.get('message')}")
                    blocked = True
                    break
                if not o_res.get("ok"):
                    errors.append(f"odds {v_name}{rno}R: {o_res.get('message')}")
                else:
                    odds_fetched += 1
            if blocked:
                break

        print(f"  [fetch] 出馬表新規={cards_fetched}R / オッズ更新={odds_fetched}/{total_races}R", flush=True)

        # Refresh baba fallback from race-level going if still empty
        baba_dated = db.kv_get(f"baba:{target_date}")
        if not (isinstance(baba_dated, dict) and baba_dated.get("venues")):
            fetcher._save_baba(target_date, {}, rd=db.kv_get("race_day"))

        # 1d. Same-day finished race results for bias (only fetches races started >=10min ago)
        if not blocked:
            res_bias = fetcher.refresh_results_for_bias(max_races=12, require_payouts=True)
            if not res_bias.get("ok"):
                errors.append(f"results_bias: {res_bias.get('message')}")
            elif res_bias.get("fetched", 0) > 0:
                print(f"  [results] 確定結果 {res_bias['fetched']}R 取得", flush=True)

    # 2. Compute all races
    rd_latest = db.kv_get("race_day")
    results = db.kv_get(f"results:{target_date}", default=[])
    baba_dated = db.kv_get(f"baba:{target_date}")
    baba_latest = db.kv_get("baba")
    baba_for_day = baba_dated or (
        baba_latest if (baba_latest and baba_latest.get("targetDate") == target_date) else None
    )
    computed = compute.compute_day(rd_latest, results, baba=baba_for_day)
    backfill_src = compute.get_backfill_source() or "none"

    # 3a. Write lightweight 1-day cache (always overwrites latest day only)
    cache_bytes = 0
    try:
        cache_bytes = _save_day_cache_from_db(target_date)
        print(f"  [cache] {CACHE_REL_PATH} 保存完了 ({cache_bytes:,}B)", flush=True)
    except Exception as exc:
        errors.append(f"day_cache: {exc}")
        print(f"  [cache] ERROR: {exc}", flush=True)

    # 3b. Sync persistent results log (data/results_log.json) without touching past days
    log_res: dict[str, Any] = {"ok": False, "bytes": 0, "races": 0, "finished": 0}
    try:
        log_res = results_logger.sync_day_results_log(
            target_date=target_date,
            computed=computed,
            results=results,
            baba=baba_for_day,
        )
        print(
            f"  [log] {results_logger.RESULTS_LOG_REL_PATH} 同期完了 "
            f"(対象={log_res['races']}R / 確定={log_res['finished']}R / {log_res['bytes']:,}B)",
            flush=True,
        )
    except Exception as exc:
        errors.append(f"results_log: {exc}")
        print(f"  [log] ERROR: {exc}", flush=True)

    # 4. Export docs/ (and commit & push docs/ + data caches/logs if --push)
    pub_res: dict[str, Any]
    try:
        if do_push:
            _stage_data_files()
        pub_res = publish.publish(push=do_push)
        if not pub_res.get("ok"):
            errors.append(f"publish: {pub_res.get('message')}")
    except Exception as exc:
        errors.append(f"publish: {exc}")
        pub_res = {"ok": False, "message": f"publish failed: {exc}"}

    # 5. Print summary
    elapsed_sec = time.monotonic() - started_mono
    comp_rd = computed.get("raceDay") or {}
    battles, blocked_notes = _collect_battle_races(comp_rd)
    announced_cnt = sum(
        1
        for v in comp_rd.get("venues", [])
        for r in v.get("races", [])
        if r.get("oddsAnnounced")
    )

    print("\n" + "=" * 52)
    print(f"TRACK EDGE 更新サマリー ({target_date} / {_jst_now_str()})")
    print("=" * 52)
    print(f"モード: {mode} / 所要時間: {elapsed_sec:.1f}秒")
    print(f"開催: {len(comp_rd.get('venues', []))}場 {total_races}R (オッズ発表済: {announced_cnt}/{total_races}R)")
    print(f"過去走補完ソース: {backfill_src}")

    # Track conditions
    print("\n[馬場状態]")
    baba_venues = (baba_for_day or {}).get("venues") or {}
    if baba_venues:
        for vn, bd in baba_venues.items():
            turf = bd.get("turf") or "-"
            dirt = bd.get("dirt") or "-"
            extras: list[str] = []
            if bd.get("cushion") is not None:
                extras.append(f"クッション値={bd['cushion']}")
            if bd.get("moistureTurf") is not None:
                extras.append(f"含水率(芝)={bd['moistureTurf']}%")
            if bd.get("moistureDirt") is not None:
                extras.append(f"含水率(ダ)={bd['moistureDirt']}%")
            ext_str = f" ({', '.join(extras)})" if extras else ""
            print(f"  - {vn}: 芝={turf} / ダ={dirt}{ext_str}")
    else:
        print("  - 未発表または取得なし")

    # Battle races
    print(f"\n[勝負レース一覧] ({len(battles)}件)")
    if battles:
        for b in battles:
            picks = ", ".join(b["wide_picks"]) if b["wide_picks"] else "-"
            boost = " [道悪ブースト]" if b["wet_boost"] else ""
            print(
                f"  - {b['venue']}{b['raceNo']}R {b['title']} {b['cond']} | "
                f"{b['label']}{boost} | 軸: {b['axis']} | ワイド: {picks}"
            )
    else:
        print("  - 該当なし")

    if blocked_notes:
        print(f"\n[逆張り見送り注記] ({len(blocked_notes)}件)")
        for n in blocked_notes:
            print(f"  - {n['venue']}{n['raceNo']}R {n['title']} | 軸候補: {n['axis']} | {n['reason']}")

    print(f"\n[Cache] {CACHE_REL_PATH} ({cache_bytes:,}B)")
    print(
        f"[ResultsLog] {results_logger.RESULTS_LOG_REL_PATH} "
        f"(対象={log_res.get('races', 0)}R / 確定={log_res.get('finished', 0)}R / {log_res.get('bytes', 0):,}B)"
    )
    print(f"[Publish] {pub_res.get('message')}")
    if warnings:
        print(f"[警告件数] {len(warnings)}件")
        for w in warnings:
            print(f"  - {w}")
    print(f"[エラー件数] {len(errors)}件")
    if errors:
        for err in errors:
            print(f"  - {err}")
    print("=" * 52)

    if mode == "results":
        print()
        print(analyze_log.format_analysis(results_logger.load_results_log(), date_filter=target_date))

    return 0 if not errors else 1


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parse_args(argv)
    return run_update(
        target_date=args.date,
        do_push=bool(args.push),
        odds_only=bool(args.odds_only),
        results_only=bool(args.results),
    )


if __name__ == "__main__":
    raise SystemExit(main())
