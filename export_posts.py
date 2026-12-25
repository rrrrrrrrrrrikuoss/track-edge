"""Generate note.com article (Markdown) and X (Twitter) posts from docs/state.json."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from typing import Any, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_INPUT = os.path.join(BASE_DIR, "docs", "state.json")
DEFAULT_OUTDIR = os.path.join(BASE_DIR, "exports")
MARKS = ["◎", "○", "▲", "△", "☆"]
DISCLAIMER = (
    "※本記事の指数・AI勝率・EVは独自算出の参考指標であり、的中や利益を保証するものではありません。"
    "馬券の購入は自己責任でお願いいたします。"
)


def _parse_start_min(t: Optional[str]) -> int:
    if not t:
        return 9999
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(t).strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else 9999


def _fmt_md(date_str: str) -> str:
    try:
        d = dt.datetime.strptime(date_str, "%Y-%m-%d")
        return f"{d.month}/{d.day}"
    except Exception:
        return date_str


def _fmt_fin(fin: Optional[int]) -> str:
    return f"【{fin}着】" if fin in (1, 2, 3) else ""


def _tags_for_horse(h: dict[str, Any]) -> str:
    tags: list[str] = []
    if h.get("hole"):
        tags.append("🔥穴サイン")
    if h.get("dangerous"):
        tags.append("👀人気先行（要確認）")
    course = h.get("course")
    if isinstance(course, dict) and course.get("grade") in ("S", "A"):
        tags.append(f"適性{course['grade']}")
    return " ".join(tags) if tags else "—"


def _trim_140(text: str, limit: int = 140) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def collect_races(day: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    all_items: list[dict[str, Any]] = []
    for vi, v in enumerate(day.get("venues") or []):
        vname = v.get("name", "")
        for r in v.get("races") or []:
            horses = r.get("horses") or []
            if not horses:
                continue
            indexed = sorted(
                [h for h in horses if h.get("index") is not None],
                key=lambda x: float(x["index"]),
                reverse=True,
            )
            top1 = indexed[0] if indexed else None
            holes = sorted(
                [h for h in horses if h.get("hole")],
                key=lambda x: float(x.get("ev") or 0.0),
                reverse=True,
            )
            dangers = sorted(
                [h for h in horses if h.get("dangerous")],
                key=lambda x: int(x.get("popularity") or 99),
            )
            all_items.append(
                {
                    "venue": vname,
                    "vi": vi,
                    "race": r,
                    "indexed": indexed,
                    "top1": top1,
                    "holes": holes,
                    "dangers": dangers,
                    "start_min": _parse_start_min(r.get("start_time")),
                    "rank": None,
                }
            )

    all_items.sort(key=lambda it: (it["start_min"], it["vi"], int(it["race"].get("race_no") or 0)))

    rank_s: list[dict[str, Any]] = []
    rank_a: list[dict[str, Any]] = []
    prov_s: list[dict[str, Any]] = []
    prov_a: list[dict[str, Any]] = []
    mains: list[dict[str, Any]] = []

    for it in all_items:
        r = it["race"]
        rel = r.get("reliability")
        rno = int(r.get("race_no") or 0)
        if rno == 11:
            mains.append(it)
        if rel in ("none", "low"):
            continue
        top1 = it["top1"]
        if rel == "high" and top1 and top1.get("hole"):
            it["rank"] = "S"
            rank_s.append(it)
        elif rel == "high" and (it["holes"] or (top1 and top1.get("ev") is not None and float(top1["ev"]) >= 1.0)):
            it["rank"] = "A"
            rank_a.append(it)
        elif (not r.get("bias_reflected")) and float(r.get("avg_past_runs") or 0.0) >= 3.5:
            if top1 and top1.get("hole"):
                it["rank"] = "PS"
                prov_s.append(it)
            elif it["holes"] or (top1 and top1.get("ev") is not None and float(top1["ev"]) >= 1.0):
                it["rank"] = "PA"
                prov_a.append(it)

    picks = sorted(rank_s + rank_a, key=lambda it: (it["start_min"], it["vi"], int(it["race"].get("race_no") or 0)))
    prov_picks = sorted(prov_s + prov_a, key=lambda it: (it["start_min"], it["vi"], int(it["race"].get("race_no") or 0)))
    return {
        "all": all_items,
        "rank_s": rank_s,
        "rank_a": rank_a,
        "picks": picks,
        "prov_s": prov_s,
        "prov_a": prov_a,
        "prov_picks": prov_picks,
        "mains": mains,
    }


def _race_table_md(it: dict[str, Any]) -> list[str]:
    r = it["race"]
    lines = [
        "| 印 | 馬番 | 馬名 | 指数 | AI勝率 | オッズ(人気) | EV | タグ |",
        "| :---: | :---: | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for i, h in enumerate(it["indexed"][:5]):
        mark = MARKS[i] if i < len(MARKS) else ""
        nm = f"{h.get('name', '')}{_fmt_fin(h.get('result_finish'))}"
        idx_s = f"{float(h['index']):.1f}" if h.get("index") is not None else "—"
        ai_s = f"{float(h['ai_win_rate']) * 100:.1f}%" if h.get("ai_win_rate") is not None else "—"
        if r.get("odds_announced") and h.get("odds") is not None:
            odds_s = f"{h['odds']}({h.get('popularity') or '-'}人)"
        else:
            odds_s = "未発表"
        ev_s = f"{float(h['ev']):.2f}" if h.get("ev") is not None else "—"
        lines.append(f"| {mark} | {h.get('number')} | {nm} | {idx_s} | {ai_s} | {odds_s} | {ev_s} | {_tags_for_horse(h)} |")
    return lines


def compute_bet_guide(race: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not race or race.get("reliability") == "none":
        return None
    horses = race.get("horses") or []
    if len(horses) < 2:
        return None
    indexed = sorted(
        [h for h in horses if h.get("index") is not None],
        key=lambda x: float(x["index"]),
        reverse=True,
    )
    if len(indexed) < 2:
        return None

    axis = indexed[0]
    pop = axis.get("popularity")
    odds = axis.get("odds")
    is_wide = (pop is not None and int(pop) >= 5) or (odds is not None and float(odds) >= 10.0)
    bet_type = "ワイド" if is_wide else "馬連"
    max_opp = 2 if len(horses) <= 8 else 3

    top5_nums = {h["number"] for h in indexed[:5]}
    others = [h for h in horses if h["number"] != axis["number"]]
    picked: list[dict[str, Any]] = []
    used: set[int] = set()

    def _add(cands: list[dict[str, Any]]) -> None:
        for h in cands:
            if len(picked) >= max_opp:
                break
            if h["number"] not in used:
                used.add(h["number"])
                picked.append(h)

    _add(sorted([h for h in others if h.get("hole")], key=lambda x: float(x.get("ev") or 0.0), reverse=True))
    _add(
        sorted(
            [h for h in others if h["number"] in top5_nums and h.get("ev") is not None and float(h["ev"]) >= 0.85 and not h.get("dangerous")],
            key=lambda x: float(x.get("ev") or 0.0),
            reverse=True,
        )
    )
    _add(
        sorted(
            [h for h in others if h["number"] in top5_nums and not h.get("dangerous")],
            key=lambda x: float(x.get("index") or 0.0),
            reverse=True,
        )
    )
    _add(sorted(others, key=lambda x: float(x.get("ai_win_rate") or 0.0), reverse=True))
    if not picked:
        return None

    raw_ps = [max(float(h.get("ai_win_rate") or 0.0), 1e-6) for h in horses]
    sum_p = sum(raw_ps) or 1.0
    p_map = {h["number"]: p / sum_p for h, p in zip(horses, raw_ps)}

    pa = p_map.get(axis["number"], 1e-6)
    pairs: list[dict[str, Any]] = []
    for opp in picked:
        pb = p_map.get(opp["number"], 1e-6)
        pq = (pa * (pb / (1.0 - pa)) if 1.0 - pa > 1e-9 else 0.0) + (
            pb * (pa / (1.0 - pb)) if 1.0 - pb > 1e-9 else 0.0
        )
        prob = pq
        if is_wide:
            third_sum = 0.0
            for k in horses:
                if k["number"] in (axis["number"], opp["number"]):
                    continue
                pk = p_map.get(k["number"], 1e-6)
                if 1.0 - pa > 1e-9 and 1.0 - pa - pk > 1e-9:
                    third_sum += pa * (pk / (1.0 - pa)) * (pb / (1.0 - pa - pk))
                if 1.0 - pb > 1e-9 and 1.0 - pb - pk > 1e-9:
                    third_sum += pb * (pk / (1.0 - pb)) * (pa / (1.0 - pb - pk))
                if 1.0 - pk > 1e-9 and 1.0 - pk - pa > 1e-9:
                    third_sum += pk * (pa / (1.0 - pk)) * (pb / (1.0 - pk - pa))
                if 1.0 - pk > 1e-9 and 1.0 - pk - pb > 1e-9:
                    third_sum += pk * (pb / (1.0 - pk)) * (pa / (1.0 - pk - pb))
            prob = pq + third_sum
        prob = max(1e-6, min(1.0, prob))
        pairs.append({"opp": opp, "prob": prob, "border_odds": 1.0 / prob})

    return {"bet_type": bet_type, "is_wide": is_wide, "axis": axis, "pairs": pairs}


def _bet_guide_note_line(race: dict[str, Any]) -> Optional[str]:
    bg = compute_bet_guide(race)
    if not bg:
        return None
    opps_s = ", ".join(f"{p['opp']['number']}({p['border_odds']:.1f}倍〜)" for p in bg["pairs"])
    return f"- **🎯 {bg['bet_type']}目安**: ◎{bg['axis']['number']} - {opps_s}"


def _one_line_summary(it: dict[str, Any]) -> str:
    top1 = it["top1"]
    top_s = (
        f"{top1['number']}.{top1['name']}{_fmt_fin(top1.get('result_finish'))} (指数{float(top1['index']):.1f})"
        if top1
        else "—"
    )
    hole_s = (
        " / ".join(
            f"{h['number']}.{h['name']}{_fmt_fin(h.get('result_finish'))}(EV{float(h['ev']):.2f})"
            for h in it["holes"][:2]
        )
        if it["holes"]
        else "—"
    )
    pop_s = (
        " / ".join(
            f"{h['number']}.{h['name']}{_fmt_fin(h.get('result_finish'))}({h.get('popularity') or '-'}人気)"
            for h in it["dangers"][:2]
        )
        if it["dangers"]
        else "—"
    )
    return f"- **◎ 指数1位**: {top_s} ｜ **🔥 穴サイン**: {hole_s} ｜ **👀 人気先行（要確認）**: {pop_s}"


def build_note_md(state: dict[str, Any], collected: dict[str, list[dict[str, Any]]]) -> str:
    day = state["race_day"]
    date_str = day["date"]
    md = _fmt_md(date_str)
    venues_txt = "・".join(v["name"] for v in day.get("venues") or [])
    rank_s, rank_a, picks, mains = collected["rank_s"], collected["rank_a"], collected["picks"], collected["mains"]
    prov_s, prov_a, prov_picks = collected["prov_s"], collected["prov_a"], collected["prov_picks"]
    ev_plus = sum(
        1
        for it in collected["all"]
        for h in (it["race"].get("horses") or [])
        if h.get("ev") is not None and float(h["ev"]) >= 1.0
    )

    lines: list[str] = [
        f"# 【{md} JRA】TRACK EDGE 厳選勝負レース＆メイン指数",
        "",
        f"- **開催日**: {date_str}（{venues_txt}）",
        f"- **厳選勝負レース**: 計 {len(picks)}R（🔥 穴本命 ランクS: {len(rank_s)}R / ⚡ 妙味あり ランクA: {len(rank_a)}R）",
    ]
    if prov_picks:
        lines.append(
            f"- **⏳ 暫定勝負レース（バイアス未反映）**: 計 {len(prov_picks)}R（暫定S: {len(prov_s)}R / 暫定A: {len(prov_a)}R）"
        )
    lines.extend(
        [
            f"- **EV 1.00以上**: {ev_plus}頭",
            "",
            "## 🏆 本日のメインレース（各場11R・無料公開）",
            "",
        ]
    )

    if not mains:
        lines.append("メインレースのデータがありません。")
        lines.append("")
    else:
        for it in mains:
            r = it["race"]
            surf_dist = f"{r.get('surface') or ''}{r.get('distance') or ''}m" if r.get("surface") else ""
            lines.append(f"### {it['venue']}11R {r.get('start_time', '')} {r.get('title', '')}（{surf_dist}）")
            lines.append(_one_line_summary(it))
            bg_line = _bet_guide_note_line(r)
            if bg_line:
                lines.append(bg_line)
            lines.append("")
            lines.extend(_race_table_md(it))
            lines.append("")

    lines.append("--- ここから有料エリア（厳選勝負レース） ---")
    lines.append("")

    if not picks and not prov_picks:
        lines.append("本日の条件を満たす厳選勝負レースはありません。")
        lines.append("")
    else:
        for it in picks:
            r = it["race"]
            badge = "🔥 穴本命（ランクS）" if it["rank"] == "S" else "⚡ 妙味あり（ランクA）"
            surf_dist = f"{r.get('surface') or ''}{r.get('distance') or ''}m" if r.get("surface") else ""
            lines.append(f"### [{badge}] {it['venue']}{r['race_no']}R {r.get('start_time', '')} {r.get('title', '')}（{surf_dist}）")
            lines.append(_one_line_summary(it))
            bg_line = _bet_guide_note_line(r)
            if bg_line:
                lines.append(bg_line)
            lines.append("")
            lines.extend(_race_table_md(it))
            lines.append("")
        for it in prov_picks:
            r = it["race"]
            badge = "⏳ 暫定S（バイアス未反映）" if it["rank"] == "PS" else "⏳ 暫定A（バイアス未反映）"
            surf_dist = f"{r.get('surface') or ''}{r.get('distance') or ''}m" if r.get("surface") else ""
            lines.append(f"### [{badge}] {it['venue']}{r['race_no']}R {r.get('start_time', '')} {r.get('title', '')}（{surf_dist}）")
            lines.append(_one_line_summary(it))
            bg_line = _bet_guide_note_line(r)
            if bg_line:
                lines.append(bg_line)
            lines.append("")
            lines.extend(_race_table_md(it))
            lines.append("")

    lines.append("---")
    lines.append(DISCLAIMER)
    lines.append("")
    return "\n".join(lines)


def _summarize_top1_results(items: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    rows = []
    for it in items:
        r = it["race"]
        if r.get("reliability") == "none":
            continue
        top1 = it["top1"]
        if not top1:
            continue
        # Only count races where results are available (at least 1 horse has result_finish)
        if not any(h.get("result_finish") in (1, 2, 3) for h in (r.get("horses") or [])):
            continue
        rows.append((top1.get("result_finish"), float(top1.get("odds") or 0.0)))
    if not rows:
        return None
    n = len(rows)
    wins = sum(1 for fin, _ in rows if fin == 1)
    places = sum(1 for fin, _ in rows if fin in (1, 2, 3))
    roi = sum(od for fin, od in rows if fin == 1) / n * 100.0
    return {
        "n": n,
        "wins": wins,
        "places": places,
        "win_rate": round(wins / n * 100, 1),
        "place_rate": round(places / n * 100, 1),
        "roi": round(roi, 1),
    }


def build_x_posts(state: dict[str, Any], collected: dict[str, list[dict[str, Any]]]) -> str:
    day = state["race_day"]
    date_str = day["date"]
    md = _fmt_md(date_str)
    venues_txt = "・".join(v["name"] for v in day.get("venues") or [])
    rank_s, rank_a, picks, mains = collected["rank_s"], collected["rank_a"], collected["picks"], collected["mains"]
    prov_s, prov_a, prov_picks = collected["prov_s"], collected["prov_a"], collected["prov_picks"]

    posts: list[str] = []

    # 1. Pre-race announcement / note promo
    if picks:
        s_list = "・".join(f"{it['venue']}{it['race']['race_no']}R" for it in rank_s[:4]) or "なし"
        promo = (
            f"【{md} JRA】TRACK EDGE 指数公開🏇\n"
            f"{venues_txt}の厳選勝負レース計{len(picks)}R抽出！\n"
            f"🔥穴本命S({len(rank_s)}R): {s_list}\n"
            f"⚡妙味ありA: {len(rank_a)}R\n"
            f"各場11Rメインの指数上位5頭は無料公開中👇\n"
            f"#競馬予想 #JRA"
        )
    else:
        ps_list = "・".join(f"{it['venue']}{it['race']['race_no']}R" for it in prov_s[:4]) or "なし"
        promo = (
            f"【{md} JRA】TRACK EDGE 暫定指数公開🏇\n"
            f"{venues_txt}の暫定勝負レース計{len(prov_picks)}R抽出（バイアス未反映）\n"
            f"⏳暫定S({len(prov_s)}R): {ps_list}\n"
            f"⏳暫定A: {len(prov_a)}R\n"
            f"各場11Rメインの指数上位5頭は無料公開中👇\n"
            f"#競馬予想 #JRA"
        )
    posts.append(_trim_140(promo))

    # 2. Individual posts for rank S, rank A, provisional S/A, and 11R mains (deduplicated, sorted by start time)
    seen_keys: set[tuple[str, int]] = set()
    indiv: list[dict[str, Any]] = []
    for it in picks + prov_picks + mains:
        key = (it["venue"], int(it["race"]["race_no"]))
        if key not in seen_keys:
            seen_keys.add(key)
            indiv.append(it)
    indiv.sort(key=lambda it: (it["start_min"], it["vi"], int(it["race"]["race_no"])))

    for it in indiv:
        r = it["race"]
        top1 = it["top1"]
        if not top1:
            continue
        tag_map = {
            "S": "🔥穴本命S",
            "A": "⚡妙味A",
            "PS": "⏳暫定S（バイアス未反映）",
            "PA": "⏳暫定A（バイアス未反映）",
        }
        tag = tag_map.get(it["rank"], "🏆メイン")
        lines = [
            f"【{tag}】{it['venue']}{r['race_no']}R {r.get('start_time', '')} {r.get('title', '')}",
            f"◎{top1['number']}.{top1['name']}{_fmt_fin(top1.get('result_finish'))} 指数{float(top1['index']):.1f} EV{float(top1['ev']):.2f}"
            if top1.get("ev") is not None
            else f"◎{top1['number']}.{top1['name']}{_fmt_fin(top1.get('result_finish'))} 指数{float(top1['index']):.1f}",
        ]
        if it["holes"]:
            h0 = it["holes"][0]
            lines.append(f"🔥穴:{h0['number']}.{h0['name']}{_fmt_fin(h0.get('result_finish'))}({h0.get('odds')}倍 EV{float(h0['ev']):.2f})")
        if it["dangers"]:
            d0 = it["dangers"][0]
            lines.append(f"👀人気先行(要確認):{d0['number']}.{d0['name']}({d0.get('popularity')}人気)")
        bg = compute_bet_guide(r)
        if bg:
            opp_nums = ",".join(str(p["opp"]["number"]) for p in bg["pairs"])
            bg_x = f"🎯{bg['bet_type']}:◎{bg['axis']['number']}-{opp_nums}"
            if len("\n".join(lines + [bg_x, "#競馬 #JRA"])) <= 140:
                lines.append(bg_x)
        lines.append("#競馬 #JRA")
        posts.append(_trim_140("\n".join(lines)))

    # 3. Evening result summary (only if results exist)
    pick_res = _summarize_top1_results(picks)
    all_res = _summarize_top1_results(collected["all"])
    if all_res:
        res_lines = [f"【{md} JRA 結果報告】TRACK EDGE ◎指数1位成績📊"]
        if pick_res:
            res_lines.append(
                f"🔥勝負R({pick_res['n']}R): 勝率{pick_res['win_rate']}% / 複勝率{pick_res['place_rate']}% / 単回収{pick_res['roi']}%"
            )
        res_lines.append(
            f"全対象({all_res['n']}R): 勝率{all_res['win_rate']}% / 複勝率{all_res['place_rate']}% / 単回収{all_res['roi']}%"
        )
        res_lines.append("#競馬 #JRA")
        posts.append(_trim_140("\n".join(res_lines)))

    return "\n================\n".join(posts) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="Export note Markdown and X posts from TRACK EDGE state.json")
    ap.add_argument("--input", default=DEFAULT_INPUT, help="Path to state.json")
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR, help="Output directory (default: exports/)")
    args = ap.parse_args()

    with open(args.input, "r", encoding="utf-8") as f:
        state = json.load(f)

    day = state.get("race_day")
    if not day or not day.get("date"):
        raise SystemExit("Error: race_day not found in state.json")

    date_str = day["date"]
    collected = collect_races(day)
    os.makedirs(args.outdir, exist_ok=True)

    note_path = os.path.join(args.outdir, f"{date_str}_note.md")
    x_path = os.path.join(args.outdir, f"{date_str}_x.txt")

    note_text = build_note_md(state, collected)
    x_text = build_x_posts(state, collected)

    with open(note_path, "w", encoding="utf-8") as f:
        f.write(note_text)
    with open(x_path, "w", encoding="utf-8") as f:
        f.write(x_text)

    post_blocks = [p.strip() for p in x_text.split("================") if p.strip()]
    max_len = max((len(p) for p in post_blocks), default=0)
    print(f"Generated: {note_path} ({os.path.getsize(note_path):,} bytes)")
    print(f"Generated: {x_path} ({os.path.getsize(x_path):,} bytes, {len(post_blocks)} posts, max_len={max_len})")


if __name__ == "__main__":
    main()
