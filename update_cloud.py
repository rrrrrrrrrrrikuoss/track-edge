"""One-command TRACK EDGE cloud/headless updater.

Usage:
    python update_cloud.py [--date YYYY-MM-DD] [--push]

Steps:
  1. Fetch race list, cards, track conditions (baba), weather, and latest odds via fetcher.py
  2. Compute indices & battle races for all races via compute.py
  3. Export docs/ (and commit & push to GitHub when --push is given) via publish.py
  4. Print concise summary (battle races, track conditions, error count) to stdout
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import compute  # noqa: E402
import db  # noqa: E402
import fetcher  # noqa: E402
import publish  # noqa: E402

JST = dt.timezone(dt.timedelta(hours=9))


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
        "--push",
        action="store_true",
        help="Commit and push updated docs/ to GitHub via publish.py",
    )
    args = ap.parse_args(argv)
    if args.date is None:
        args.date = _jst_today()
    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", args.date):
        ap.error(f"Invalid --date format (expected YYYY-MM-DD): {args.date}")
    return args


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


def run_update(target_date: str, do_push: bool) -> int:
    errors: list[str] = []
    db.init_db()

    print(f"[TRACK EDGE Cloud Update] date={target_date} push={do_push} started={_jst_now_str()}", flush=True)

    # Restore cached race_day for target_date if present so existing cards are preserved
    cached_rd = db.kv_get(f"race_day:{target_date}")
    if isinstance(cached_rd, dict) and cached_rd.get("date") == target_date:
        db.kv_set("race_day", cached_rd)

    # 1a. Weather (Open-Meteo)
    wx_res = fetcher.refresh_weather()
    if not wx_res.get("ok"):
        errors.append(f"weather: {wx_res.get('message')}")
    print(f"  [weather] {wx_res.get('message')}", flush=True)

    # 1b. Race list & baba conditions for target_date
    list_res = fetcher.refresh_race_list_for_date(target_date)
    if not list_res.get("ok"):
        errors.append(f"race_list({target_date}): {list_res.get('message')}")
        print(f"  [race_list] ERROR: {list_res.get('message')}", flush=True)
    else:
        print(f"  [race_list] {list_res.get('message')}", flush=True)

    rd = db.kv_get("race_day")
    if not isinstance(rd, dict) or rd.get("date") != target_date or not rd.get("venues"):
        print("\n=== TRACK EDGE 更新サマリー ===")
        print(f"対象日: {target_date}")
        print("開催データ: 取得失敗（非開催日または通信エラー）")
        print(f"エラー件数: {len(errors)}件")
        for err in errors:
            print(f"  - {err}")
        return 1

    # 1c. Race cards (missing or old parserVersion) & latest odds
    venues = rd.get("venues", [])
    total_races = sum(len(v.get("races", [])) for v in venues)
    cards_fetched = 0
    odds_fetched = 0
    blocked = False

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
        res_bias = fetcher.refresh_results_for_bias(max_races=12)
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

    # 3. Export docs/ (and push if --push)
    pub_res: dict[str, Any]
    try:
        pub_res = publish.publish(push=do_push)
    except Exception as exc:
        errors.append(f"publish: {exc}")
        pub_res = {"ok": False, "message": f"publish failed: {exc}"}

    # 4. Print summary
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

    print(f"\n[Publish] {pub_res.get('message')}")
    print(f"[エラー件数] {len(errors)}件")
    if errors:
        for err in errors:
            print(f"  - {err}")
    print("=" * 52)

    return 0 if not errors else 1


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parse_args(argv)
    return run_update(target_date=args.date, do_push=bool(args.push))


if __name__ == "__main__":
    raise SystemExit(main())
