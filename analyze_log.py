"""Mobile-friendly daily & cumulative performance analyzer for TRACK EDGE (data/results_log.json).

Usage:
    python analyze_log.py [--date YYYY-MM-DD] [--month YYYY-MM]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import results_logger  # noqa: E402

ACTIVE_STRATEGIES = ("js_pace", "contrarian", "long_js_hole")
STRATEGY_LABELS = {
    "js_pace": "🔥芝JS勝負",
    "contrarian": "🔄芝・逆張り",
    "long_js_hole": "🎯芝長JS穴",
    "skipped_heavy_contrarian": "⏸逆張り見送り",
}
GOING_BUCKETS = ("良", "稍重", "重・不良")
GATE_BUCKETS = ("内(≤33%)", "中(34-67%)", "外(>67%)")


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _going_bucket(going: Optional[str]) -> Optional[str]:
    g = str(going or "").strip()
    if g == "良":
        return "良"
    if g in ("稍重", "稍"):
        return "稍重"
    if g in ("重", "不良", "不"):
        return "重・不良"
    return None


def _gate_bucket(gate_ratio: Optional[float]) -> Optional[str]:
    if gate_ratio is None:
        return None
    r = float(gate_ratio)
    if r <= 0.3334:
        return "内(≤33%)"
    if r <= 0.67:
        return "中(34-67%)"
    return "外(>67%)"


def _iter_pick_records(days_map: dict[str, Any], target_dates: list[str]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for d in sorted(target_dates):
        day_obj = days_map.get(d) or {}
        races = day_obj.get("races") or {}
        sorted_races = sorted(
            races.values(),
            key=lambda x: (
                str((x.get("meta") or {}).get("venue") or ""),
                int((x.get("meta") or {}).get("race_no") or 0),
                str((x.get("meta") or {}).get("race_id") or ""),
            ),
        )
        for entry in sorted_races:
            meta = entry.get("meta") or {}
            picks = entry.get("picks") if isinstance(entry.get("picks"), list) and entry.get("picks") else (
                [entry["pick"]] if isinstance(entry.get("pick"), dict) else []
            )
            res = entry.get("result") if isinstance(entry.get("result"), dict) else None
            finished = bool(res and res.get("finished"))
            pick_results = (res.get("pick_results") or []) if finished else []
            for idx, pick in enumerate(picks):
                pr = None
                if finished:
                    if idx < len(pick_results):
                        pr = pick_results[idx]
                    elif idx == 0:
                        pr = {
                            "axis_finish": res.get("axis_finish"),
                            "bet_results": res.get("bet_results") or [],
                            "stake_100": res.get("stake_100", 0),
                            "return_100": res.get("return_100", 0),
                        }
                records.append(
                    {
                        "date": d,
                        "meta": meta,
                        "pick": pick,
                        "finished": finished,
                        "result": res,
                        "pick_result": pr,
                    }
                )
    return records


def _agg_stats(recs: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(recs)
    fin = [r for r in recs if r["finished"] and r["pick_result"] is not None]
    pending = total - len(fin)
    hits = 0
    axis_top3 = 0
    axis_known = 0
    stake = 0
    ret = 0
    for r in fin:
        pr = r["pick_result"]
        st = int(pr.get("stake_100") or 0)
        rt = int(pr.get("return_100") or 0)
        stake += st
        ret += rt
        if rt > 0 or any(br.get("hit") for br in (pr.get("bet_results") or [])):
            hits += 1
        af = pr.get("axis_finish")
        if af is not None:
            axis_known += 1
            if int(af) <= 3:
                axis_top3 += 1
    hit_rate = (hits / len(fin) * 100.0) if fin else None
    place_rate = (axis_top3 / axis_known * 100.0) if axis_known else None
    roi = (ret / stake * 100.0) if stake > 0 else None
    profit = ret - stake
    return {
        "total": total,
        "finished": len(fin),
        "pending": pending,
        "hits": hits,
        "hit_rate": hit_rate,
        "axis_top3": axis_top3,
        "axis_known": axis_known,
        "place_rate": place_rate,
        "stake": stake,
        "ret": ret,
        "roi": roi,
        "profit": profit,
    }


def _fmt_pct(val: Optional[float]) -> str:
    return f"{val:.1f}%" if val is not None else "-"


def _fmt_yen_signed(val: int) -> str:
    return f"+{val:,}円" if val > 0 else f"{val:,}円"


def _fmt_bet_list(bets: list[dict[str, Any]]) -> str:
    if not bets:
        return "-"
    parts: list[str] = []
    for b in bets:
        btype = b.get("type")
        bkey = b.get("key")
        prefix = "ワイド" if btype == "wide" else ("単勝" if btype == "win" else str(btype or ""))
        pre = b.get("pre_odds")
        pre_s = f"({pre})" if pre is not None else ""
        parts.append(f"{prefix}{bkey}{pre_s}")
    return ", ".join(parts)


def format_analysis(
    log_data: dict[str, Any],
    date_filter: Optional[str] = None,
    month_filter: Optional[str] = None,
) -> str:
    days_map = log_data.get("days") if isinstance(log_data, dict) else {}
    if not isinstance(days_map, dict) or not days_map:
        return "結果ログ (data/results_log.json) にまだデータがありません。"

    all_dates = sorted(days_map.keys())
    if date_filter:
        target_dates = [d for d in all_dates if d == date_filter]
        scope_label = date_filter
    elif month_filter:
        target_dates = [d for d in all_dates if d.startswith(month_filter)]
        scope_label = f"{month_filter} (月間)"
    else:
        target_dates = all_dates
        scope_label = f"通算 ({all_dates[0]}〜{all_dates[-1]} / {len(all_dates)}日)"

    if not target_dates:
        return f"対象期間 ({scope_label}) の記録がありません。"

    records = _iter_pick_records(days_map, target_dates)
    active_recs = [r for r in records if (r["pick"].get("strategy") in ACTIVE_STRATEGIES)]
    skipped_recs = [r for r in records if (r["pick"].get("strategy") == "skipped_heavy_contrarian")]

    ov = _agg_stats(active_recs)
    lines: list[str] = []
    lines.append("=" * 48)
    lines.append(f"TRACK EDGE 結果分析 [{scope_label}]")
    lines.append("=" * 48)

    # 1. Overall summary
    lines.append("\n[1] 全体サマリー（勝負レース / 100円均等）")
    if ov["finished"] == 0:
        lines.append(f"  対象: {ov['total']}R（確定: 0R / 未確定: {ov['pending']}R）")
        lines.append("  ※まだ確定済みのレースはありません")
    else:
        pend_note = f" / 未確定 {ov['pending']}R" if ov["pending"] else ""
        lines.append(f"  対象: {ov['finished']}R確定{pend_note} | 的中: {ov['hits']}/{ov['finished']}R ({_fmt_pct(ov['hit_rate'])})")
        lines.append(f"  軸複勝率: {ov['axis_top3']}/{ov['axis_known']} ({_fmt_pct(ov['place_rate'])})")
        lines.append(
            f"  投資: {ov['stake']:,}円 / 払戻: {ov['ret']:,}円 | 回収率: {_fmt_pct(ov['roi'])} ({_fmt_yen_signed(ov['profit'])})"
        )

    # 2. By strategy
    lines.append("\n[2] 勝負枠別")
    for strat in ACTIVE_STRATEGIES:
        s_recs = [r for r in active_recs if r["pick"].get("strategy") == strat]
        if not s_recs:
            lines.append(f"  - {STRATEGY_LABELS[strat]}: 0R")
            continue
        st = _agg_stats(s_recs)
        if st["finished"] == 0:
            lines.append(f"  - {STRATEGY_LABELS[strat]}: {st['total']}R（未確定 {st['pending']}R）")
        else:
            p_str = f"+未{st['pending']}" if st["pending"] else ""
            lines.append(
                f"  - {STRATEGY_LABELS[strat]}: {st['finished']}R{p_str} | "
                f"的中 {st['hits']}/{st['finished']} ({_fmt_pct(st['hit_rate'])}) | "
                f"回収 {_fmt_pct(st['roi'])} ({_fmt_yen_signed(st['profit'])})"
            )

    if skipped_recs:
        sk_fin = [r for r in skipped_recs if r["finished"] and r["pick_result"] is not None]
        sk_pend = len(skipped_recs) - len(sk_fin)
        if not sk_fin:
            lines.append(f"  - [参考] {STRATEGY_LABELS['skipped_heavy_contrarian']}: {len(skipped_recs)}R（未確定 {sk_pend}R）")
        else:
            avoided_ok = sum(
                1 for r in sk_fin
                if r["pick_result"].get("axis_finish") is not None and int(r["pick_result"]["axis_finish"]) >= 4
            )
            axis_in3 = sum(
                1 for r in sk_fin
                if r["pick_result"].get("axis_finish") is not None and int(r["pick_result"]["axis_finish"]) <= 3
            )
            place_ret = 0
            for r in sk_fin:
                ano = str((r["pick"].get("axis") or {}).get("horse_no") or "")
                place_pay = ((r["result"] or {}).get("payouts") or {}).get("place") or {}
                place_ret += int(place_pay.get(ano, 0) or 0)
            place_roi = place_ret / (len(sk_fin) * 100) * 100.0 if sk_fin else None
            lines.append(
                f"  - [参考] {STRATEGY_LABELS['skipped_heavy_contrarian']}: {len(sk_fin)}R確定 | "
                f"見送り正解(4着以下) {avoided_ok}/{len(sk_fin)} ({_fmt_pct(avoided_ok / len(sk_fin) * 100.0)}) / "
                f"3着内 {axis_in3}R (軸複勝回収 {_fmt_pct(place_roi)})"
            )

    # 3. By going & gate ratio
    lines.append("\n[3] 馬場状態別 / 軸枠帯別（勝負レース）")
    lines.append("  <馬場状態別>")
    for gb in GOING_BUCKETS:
        g_recs = [r for r in active_recs if _going_bucket((r["meta"] or {}).get("going")) == gb]
        if not g_recs:
            continue
        st = _agg_stats(g_recs)
        if st["finished"] == 0:
            lines.append(f"    {gb}: {st['total']}R（未確定）")
        else:
            lines.append(
                f"    {gb}: {st['finished']}R | 的中 {st['hits']}/{st['finished']} ({_fmt_pct(st['hit_rate'])}) | "
                f"回収 {_fmt_pct(st['roi'])} ({_fmt_yen_signed(st['profit'])})"
            )

    lines.append("  <軸枠帯別>")
    for kb in GATE_BUCKETS:
        k_recs = [r for r in active_recs if _gate_bucket(((r["pick"].get("axis") or {}).get("gate_ratio"))) == kb]
        if not k_recs:
            continue
        st = _agg_stats(k_recs)
        if st["finished"] == 0:
            lines.append(f"    {kb}: {st['total']}R（未確定）")
        else:
            lines.append(
                f"    {kb}: {st['finished']}R | 的中 {st['hits']}/{st['finished']} ({_fmt_pct(st['hit_rate'])}) | "
                f"回収 {_fmt_pct(st['roi'])} ({_fmt_yen_signed(st['profit'])})"
            )

    # 4. Race-by-race detail (for specified date or latest date in scope)
    detail_date = date_filter if date_filter else target_dates[-1]
    detail_recs = [r for r in records if r["date"] == detail_date]
    lines.append(f"\n[4] レース別明細 ({detail_date})")
    if not detail_recs:
        lines.append("  対象レースなし")
    else:
        for r in detail_recs:
            meta = r["meta"]
            pick = r["pick"]
            axis = pick.get("axis") or {}
            strat = pick.get("strategy") or ""
            s_lbl = STRATEGY_LABELS.get(strat, strat)
            tags = pick.get("tags") or []
            tag_s = f" [{', '.join(tags)}]" if tags else ""
            v_r = f"{meta.get('venue', '')}{meta.get('race_no', '')}R"
            cond = f"{meta.get('surface', '')}{meta.get('distance', '')}m({meta.get('going', '-')})"
            pop_s = f"{axis['pop']}人気" if axis.get("pop") is not None else "人気-"
            odds_s = f"{axis['win_odds']}倍" if axis.get("win_odds") is not None else "-"
            bet_s = _fmt_bet_list(pick.get("bets") or [])

            if r["finished"] and r["pick_result"] is not None:
                pr = r["pick_result"]
                af = pr.get("axis_finish")
                af_s = f"{af}着" if af is not None else "着外"
                if strat == "skipped_heavy_contrarian":
                    verdict = "✅見送り正解" if (af is not None and int(af) >= 4) else "⚠3着内"
                    lines.append(
                        f"  - {v_r} {meta.get('title', '')} {cond} | {s_lbl}{tag_s}\n"
                        f"      軸候補: {axis.get('horse_no', '?')}番 {axis.get('horse_name', '')} ({pop_s}→{af_s}) | {verdict}"
                    )
                else:
                    hit_strs = [
                        f"{br['key']}={br['payout_100']:,}円"
                        for br in (pr.get("bet_results") or [])
                        if br.get("hit")
                    ]
                    if hit_strs:
                        res_s = f"✅的中 払戻{pr.get('return_100', 0):,}円 ({', '.join(hit_strs)})"
                    else:
                        res_s = f"❌不的中 (投資{pr.get('stake_100', 0):,}円)"
                    lines.append(
                        f"  - {v_r} {meta.get('title', '')} {cond} | {s_lbl}{tag_s}\n"
                        f"      軸: {axis.get('horse_no', '?')}番 {axis.get('horse_name', '')} ({pop_s}→{af_s}) | 買目: {bet_s}\n"
                        f"      結果: {res_s}"
                    )
            else:
                lines.append(
                    f"  - {v_r} {meta.get('title', '')} {cond} | {s_lbl}{tag_s}\n"
                    f"      軸: {axis.get('horse_no', '?')}番 {axis.get('horse_name', '')} ({pop_s}/{odds_s}) | 買目: {bet_s} | ⏳未確定"
                )

    lines.append("=" * 48)
    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="TRACK EDGE results_log.json analyzer")
    ap.add_argument("--date", default=None, help="Filter by date (YYYY-MM-DD)")
    ap.add_argument("--month", default=None, help="Filter by month (YYYY-MM)")
    ap.add_argument("--log", default=results_logger.RESULTS_LOG_PATH, help="Path to results_log.json")
    args = ap.parse_args(argv)
    if args.date and not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", args.date):
        ap.error(f"Invalid --date format (expected YYYY-MM-DD): {args.date}")
    if args.month and not re.fullmatch(r"20\d{2}-\d{2}", args.month):
        ap.error(f"Invalid --month format (expected YYYY-MM): {args.month}")
    return args


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parse_args(argv)
    log_data = results_logger.load_results_log(args.log)
    print(format_analysis(log_data, date_filter=args.date, month_filter=args.month))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
