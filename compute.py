"""TRACK EDGE v3 compute engine:
1) Per-run absolute rating (class baseline - signed margin)
2) Surface/distance/going condition weights + robust aggregation (65% weighted avg + 35% best)
3) Passing order & Last-3F recovery bonus (late-closing near-miss & strong finish)
4) Race-internal pace/front-runner density adjustment (works from 1R before any results)
5) Leak-free same-day bias (frame + running-style residuals with sample shrinkage)
6) Benter-style log-odds (geometric) market blend for realistic EV
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
import re
import statistics
from typing import Any, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BACKTEST_RESULTS_CSV = os.path.join(BASE_DIR, "backtest_2026q4", "results_2026q4.csv")
BACKFILL_JSON = os.path.join(BASE_DIR, "data", "backfill_2026.json")
SIGN_JSON_CANDIDATES = [
    os.path.join(BASE_DIR, "track_jockey_sign_2026.json"),
    os.path.join(BASE_DIR, "track_jockey_sign_3y_v2.json"),
]

_LAST3F_CACHE_KEY: Optional[tuple[str, float]] = None
_LAST3F_CACHE_SOURCE: Optional[str] = None
_LAST3F_CACHE_MAP: dict[tuple[str, str], int] = {}
_WEIGHT_CACHE_MAP: dict[tuple[str, str], float] = {}

_SIGN_CACHE_KEY: Optional[tuple[str, float]] = None
_SIGN_CACHE_DATA: Optional[dict[str, Any]] = None

JOCKEY_ALIASES: dict[str, str] = {
    "マーカ": "マーカン", "プーシ": "プーシャ", "ルメー": "ルメール", "シュタ": "シュタル",
    "鮫島駿": "鮫島克駿", "石神道": "石神深道",
    "Ｍデム": "Ｍ．デム", "Ｃデム": "Ｃ．デム", "Ｃ.": "Ｃ．デム", "デム": "Ｍ．デム", "Ｍ.": "Ｍ．デム",
    "木大": "佐々木大", "佐々木": "佐々木大", "佐々木大輔": "佐々木大",
    "吉村": "吉村誠之", "吉村誠之助": "吉村誠之",
    "永島": "永島まな", "永島まなみ": "永島まな",
    "河原田": "河原田菜", "河原田菜々": "河原田菜",
    "石川": "石川裕紀", "石川裕紀人": "石川裕紀",
    "野中": "野中悠太", "野中悠太郎": "野中悠太",
    "柴田裕": "柴田裕一", "柴田裕一郎": "柴田裕一",
    "戸崎圭": "戸崎圭太", "横山武": "横山武史", "横山和": "横山和生", "横山典": "横山典弘", "横山琉": "横山琉人",
    "岩田望": "岩田望来", "岩田康": "岩田康誠", "坂井": "坂井瑠星", "松山": "松山弘平", "川田": "川田将雅",
    "丹内": "丹内祐次", "菅原明": "菅原明良", "三浦": "三浦皇成", "津村": "津村明秀", "田辺": "田辺裕信",
    "浜中": "浜中俊", "池添": "池添謙一", "西村淳": "西村淳也", "北村友": "北村友一", "北村宏": "北村宏司",
    "団野": "団野大成", "藤岡佑": "藤岡佑介", "菱田": "菱田裕二", "吉田隼": "吉田隼人", "大野": "大野拓弥",
    "丸山": "丸山元気", "丸田": "丸田恭介", "菊沢": "菊沢一樹", "木幡巧": "木幡巧也", "木幡初": "木幡初也",
    "木幡育": "木幡育也", "松岡": "松岡正海", "松若": "松若風馬", "幸": "幸英明", "和田竜": "和田竜二",
    "和田陽": "和田陽希", "武藤": "武藤雅", "杉原": "杉原誠人", "原": "原優介", "原田和": "原田和真",
    "内田博": "内田博幸", "嶋田": "嶋田純次", "江田照": "江田照男", "柴田大": "柴田大知", "柴田善": "柴田善臣",
    "小沢": "小沢大仁", "小崎": "小崎綾也", "小林美": "小林美駒", "小林脩": "小林脩斗", "今村": "今村聖奈",
    "古川奈": "古川奈穂", "古川吉": "古川吉洋", "高杉": "高杉吏麒", "田口": "田口貫太", "田山": "田山旺佑",
    "西塚": "西塚洸二", "角田和": "角田大和", "酒井": "酒井学", "富田": "富田暁", "松本": "松本大輝",
    "亀田": "亀田温心", "泉谷": "泉谷楓真", "秋山稔": "秋山稔樹", "長岡": "長岡禎仁", "長浜": "長浜鴻緒",
    "石田": "石田拓郎", "佐藤": "佐藤翔馬", "遠藤": "遠藤汰月", "水沼": "水沼元輝", "川端": "川端海翼",
    "森田": "森田誠也", "藤懸": "藤懸貴志", "国分恭": "国分恭介", "国分優": "国分優作", "太宰": "太宰啓介",
    "中井": "中井裕二", "加藤": "加藤祥太", "城戸": "城戸義政", "川須": "川須栄彦", "高倉": "高倉稜",
    "川又": "川又賢治", "斎藤": "斎藤新", "黛": "黛弘人", "大久保": "大久保友", "上里": "上里直汰",
    "舟山": "舟山瑠泉", "谷原": "谷原柚希", "橋木": "橋木太希", "鷲頭": "鷲頭虎太", "鮫島良": "鮫島良太",
}


def _norm_name(name: Optional[str]) -> str:
    if not name:
        return ""
    s = re.sub(r"[\s\u3000]+", "", str(name).strip())
    return s.replace("-", "ー").replace("ｰ", "ー").replace("－", "ー").replace("―", "ー")


def _load_backtest_csv_maps() -> None:
    """Load (norm_horse_name, YYYY-MM-DD) -> last3f_rank & weight from backtest CSV,
    falling back to lightweight data/backfill_2026.json when CSV is unavailable.
    Reloads automatically when the active source path or mtime changes.
    """
    global _LAST3F_CACHE_KEY, _LAST3F_CACHE_SOURCE, _LAST3F_CACHE_MAP, _WEIGHT_CACHE_MAP
    if os.path.exists(BACKTEST_RESULTS_CSV):
        src_path = BACKTEST_RESULTS_CSV
        src_kind = "csv"
    elif os.path.exists(BACKFILL_JSON):
        src_path = BACKFILL_JSON
        src_kind = "json"
    else:
        _LAST3F_CACHE_KEY = None
        _LAST3F_CACHE_SOURCE = None
        _LAST3F_CACHE_MAP = {}
        _WEIGHT_CACHE_MAP = {}
        return
    try:
        cache_key = (src_path, os.path.getmtime(src_path))
        if _LAST3F_CACHE_KEY == cache_key:
            return
        l3_map: dict[tuple[str, str], int] = {}
        wt_map: dict[tuple[str, str], float] = {}
        if src_kind == "csv":
            with open(src_path, "r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    hname = _norm_name(row.get("horse_name"))
                    d_str = str(row.get("date", "")).strip()
                    if not hname or not d_str:
                        continue
                    key = (hname, d_str)
                    rk_s = str(row.get("last3f_rank", "")).strip()
                    if rk_s.isdigit():
                        l3_map[key] = int(rk_s)
                    wt_s = str(row.get("weight", "")).strip()
                    if wt_s:
                        try:
                            wt_v = float(wt_s)
                            if 45.0 <= wt_v <= 65.0:
                                wt_map[key] = wt_v
                        except ValueError:
                            pass
        else:
            with open(src_path, "r", encoding="utf-8") as f:
                raw_obj = json.load(f)
            if isinstance(raw_obj, dict):
                for k_str, pair in raw_obj.items():
                    if "|" not in k_str or not isinstance(pair, list) or len(pair) < 2:
                        continue
                    hname, d_str = k_str.rsplit("|", 1)
                    if not hname or not d_str:
                        continue
                    key = (hname, d_str)
                    rk_v, wt_v = pair[0], pair[1]
                    if rk_v is not None:
                        try:
                            l3_map[key] = int(rk_v)
                        except (TypeError, ValueError):
                            pass
                    if wt_v is not None:
                        try:
                            wt_f = float(wt_v)
                            if 45.0 <= wt_f <= 65.0:
                                wt_map[key] = wt_f
                        except (TypeError, ValueError):
                            pass
        _LAST3F_CACHE_KEY = cache_key
        _LAST3F_CACHE_SOURCE = src_kind
        _LAST3F_CACHE_MAP = l3_map
        _WEIGHT_CACHE_MAP = wt_map
    except Exception:
        pass


def get_backfill_source() -> Optional[str]:
    """Return active backfill source ('csv', 'json', or None)."""
    _load_backtest_csv_maps()
    return _LAST3F_CACHE_SOURCE


def _get_last3f_rank_map() -> dict[tuple[str, str], int]:
    _load_backtest_csv_maps()
    return _LAST3F_CACHE_MAP


def _get_weight_map() -> dict[tuple[str, str], float]:
    _load_backtest_csv_maps()
    return _WEIGHT_CACHE_MAP


def _get_sign_data() -> Optional[dict[str, Any]]:
    """Load track_jockey_sign_2026.json (fallback: track_jockey_sign_3y_v2.json), reloading on mtime change."""
    global _SIGN_CACHE_KEY, _SIGN_CACHE_DATA
    chosen = next((p for p in SIGN_JSON_CANDIDATES if os.path.exists(p)), None)
    if chosen is None:
        _SIGN_CACHE_KEY = None
        _SIGN_CACHE_DATA = None
        return None
    try:
        key = (chosen, os.path.getmtime(chosen))
        if _SIGN_CACHE_KEY == key and _SIGN_CACHE_DATA is not None:
            return _SIGN_CACHE_DATA
        with open(chosen, "r", encoding="utf-8") as f:
            _SIGN_CACHE_DATA = json.load(f)
        _SIGN_CACHE_KEY = key
    except Exception:
        return _SIGN_CACHE_DATA
    return _SIGN_CACHE_DATA


def _dist_cat(dist: Optional[int]) -> str:
    if dist is None:
        return "M"
    d = int(dist)
    if d <= 1400:
        return "S"
    if d <= 1800:
        return "M"
    return "L"


def _norm_jockey(name: Optional[str], jockey_avg: dict[str, Any]) -> str:
    s = _norm_name(name)
    if not s:
        return ""
    s = JOCKEY_ALIASES.get(s, s)
    if s in jockey_avg:
        return s
    # Prefix match: key starts with s, or s starts with key
    for k in jockey_avg:
        if k.startswith(s):
            return k
    best_k = ""
    for k in jockey_avg:
        if s.startswith(k) and len(k) > len(best_k):
            best_k = k
    return best_k or s

RECENCY_WEIGHTS = [1.0, 0.85, 0.70, 0.55, 0.45]
SOFTMAX_TEMP = 6.0
MODEL_BLEND_ALPHA = 0.55
MIN_VALUE_AI_WIN_RATE = 0.03

JRA_VENUES = {"札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"}
LOCAL_TRACKS = (
    "大井", "川崎", "船橋", "浦和", "門別", "盛岡", "水沢",
    "金沢", "笠松", "名古屋", "園田", "姫路", "高知", "佐賀",
)


def infer_class_level(text: str, venue: str = "") -> tuple[str, float]:
    """Infer race class label and baseline score (1勝クラス = 53.0)."""
    t = f"{text or ''} {venue or ''}"
    if re.search(r"G\s*3|GIII|Ｇ３|ＧⅢ", t):
        return "G3", 62.0
    if re.search(r"G\s*2|GII|Ｇ２|ＧⅡ", t):
        return "G2", 65.0
    if re.search(r"G\s*1|GI\b|Ｇ１|ＧⅠ", t):
        return "G1", 68.0
    if re.search(r"[\(（]L[\)）]|リステッド", t):
        return "L", 60.0
    if re.search(r"OP|オープン|ＯＰ", t):
        return "OP", 59.0
    if re.search(r"3勝|３勝|1600万", t):
        return "3勝", 57.5
    if re.search(r"2勝|２勝|1000万", t):
        return "2勝", 55.0
    if re.search(r"1勝|１勝|500万", t):
        return "1勝", 53.0
    if "新馬" in t:
        return "新馬", 50.0
    if "未勝利" in t:
        return "未勝利", 49.5
    if any(lt in t for lt in LOCAL_TRACKS):
        return "地方", 48.0
    return "", 53.0


def condition_weight(
    run_surface: Optional[str],
    run_distance: Optional[int],
    race_surface: Optional[str],
    race_distance: Optional[int],
    run_going: Optional[str] = None,
    race_going: Optional[str] = None,
) -> float:
    w = 1.0
    if race_surface and run_surface and run_surface != race_surface:
        w *= 0.30
    if race_distance and run_distance:
        diff = abs(int(race_distance) - int(run_distance))
        if diff > 400:
            w *= 0.70
        elif diff > 200:
            w *= 0.85
    if race_going and run_going:
        heavy = {"重", "不良"}
        if (race_going not in heavy) and (run_going in heavy):
            w *= 0.80
    return w


def edge_grade(index: Optional[float]) -> Optional[str]:
    if index is None:
        return None
    if index >= 64:
        return "S"
    if index >= 57:
        return "A"
    if index >= 50:
        return "B"
    if index >= 43:
        return "C"
    return "D"


def se_grade(score: Optional[float]) -> Optional[str]:
    if score is None:
        return None
    if score >= 1.08:
        return "S"
    if score >= 1.03:
        return "A"
    if score >= 0.98:
        return "B"
    if score >= 0.94:
        return "C"
    return "E"


def finish_percentile(finish: Optional[int], field_size: Optional[int]) -> Optional[float]:
    if finish is None or finish < 1:
        return None
    n = field_size if field_size and field_size > 1 else 16
    if n <= 1:
        return 0.5
    return max(0.0, min(1.0, (n - finish) / (n - 1)))


def _last3f_baseline(surface: Optional[str], going: Optional[str]) -> float:
    base = 34.8 if surface == "芝" else 37.5
    if going == "重":
        base += 0.6
    elif going == "不良":
        base += 1.0
    elif going == "稍重":
        base += 0.3
    return base


def _run_recovery_bonus(run: dict[str, Any]) -> float:
    fin = run.get("finish")
    n = int(run.get("fieldSize") or 16)
    if fin is None or n <= 1:
        return 0.0
    margin = float(run.get("marginSec") or 0.0)
    pos_margin = max(0.0, margin)

    c4 = run.get("c4")
    gain = ((int(c4) - int(fin)) / (n - 1)) if (c4 is not None and int(c4) >= 1) else 0.0
    close_bonus = 6.0 * max(0.0, gain) * max(0.0, 1.0 - pos_margin)

    l3f_bonus = 0.0
    l3f_rank = run.get("last3fRank")
    if l3f_rank is not None and pos_margin <= 0.8:
        l3f_bonus = {1: 1.8, 2: 1.1, 3: 0.6}.get(int(l3f_rank), 0.0)
    else:
        l3f = run.get("last3f")
        if l3f is not None and (gain > 0.05 or pos_margin <= 0.5):
            delta = _last3f_baseline(run.get("surface"), run.get("going")) - float(l3f)
            if delta > 0:
                l3f_bonus = min(1.8, delta * 1.0)

    return max(0.0, min(4.5, close_bonus + l3f_bonus))


def _parse_date(text: Optional[str]) -> Optional[dt.date]:
    if not text:
        return None
    m = re.search(r"(\d{2,4})[./-](\d{1,2})[./-](\d{1,2})", str(text))
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def _time_decay_weight(days: Optional[int]) -> float:
    if days is None or days <= 60:
        return 1.0
    if days <= 180:
        return 1.0 - 0.15 * (days - 60) / 120.0
    if days <= 365:
        return 0.85 - 0.15 * (days - 180) / 185.0
    return 0.65


def _interval_adjustment(past_runs: list[dict[str, Any]], race_date: Optional[dt.date]) -> tuple[Optional[int], float]:
    """Return (days_since_last, interval_adj)."""
    if not past_runs or race_date is None:
        return None, 0.0
    d0 = _parse_date(past_runs[0].get("date"))
    if d0 is None:
        return None, 0.0
    days_since_last = (race_date - d0).days
    if days_since_last < 0:
        return None, 0.0

    # 連闘（中0週）
    if days_since_last <= 8:
        return days_since_last, -1.0

    # 叩き2戦目（前走が90日以上の休み明け かつ 今回中2〜6週 かつ 前走大敗していない）
    if 15 <= days_since_last <= 45 and len(past_runs) >= 2:
        d1 = _parse_date(past_runs[1].get("date"))
        if d1 is not None and (d0 - d1).days >= 90:
            raw_m = past_runs[0].get("marginSec")
            last_margin = float(raw_m) if raw_m is not None else 0.6
            if last_margin <= 1.2:
                return days_since_last, 0.8

    return days_since_last, 0.0


def _blend_alpha(n_runs: int, days_since_last: Optional[int] = None) -> float:
    if n_runs <= 1:
        alpha = 0.25
    elif n_runs == 2:
        alpha = 0.33
    elif n_runs == 3:
        alpha = 0.42
    elif n_runs == 4:
        alpha = 0.50
    else:
        alpha = MODEL_BLEND_ALPHA  # 0.55

    if days_since_last is not None:
        if days_since_last >= 180:
            alpha -= 0.15
        elif days_since_last >= 90:
            alpha -= 0.10
        elif days_since_last >= 64:
            alpha -= 0.05

    return max(0.15, round(alpha, 2))


def evaluate_horse_runs(
    past_runs: list[dict[str, Any]],
    race_surface: Optional[str],
    race_distance: Optional[int],
    race_class_score: float,
    race_going: Optional[str] = None,
    race_date: Optional[dt.date] = None,
) -> dict[str, Any]:
    if not past_runs:
        return {
            "base": None,
            "recovery": 0.0,
            "style": None,
            "best": None,
            "validRuns": 0,
            "daysSinceLast": None,
            "intervalAdj": 0.0,
        }

    w_sum = 0.0
    rating_sum = 0.0
    rec_sum = 0.0
    style_w_sum = 0.0
    style_sum = 0.0
    cond_scores: list[tuple[float, float]] = []

    for i, run in enumerate(past_runs[:5]):
        fin = run.get("finish")
        n = int(run.get("fieldSize") or 16)
        pct = finish_percentile(fin, n)
        if pct is None or fin is None:
            continue

        cw = condition_weight(
            run.get("surface"), run.get("distance"), race_surface, race_distance,
            run.get("going"), race_going,
        )
        run_date = _parse_date(run.get("date"))
        elapsed_days = (race_date - run_date).days if (race_date and run_date and race_date >= run_date) else None
        w = RECENCY_WEIGHTS[i] * cw * _time_decay_weight(elapsed_days)

        raw_margin = run.get("marginSec")
        if raw_margin is None:
            margin = 0.0 if int(fin) == 1 else 0.6
        else:
            margin = max(-0.6, min(2.5, float(raw_margin)))

        past_cls = run.get("classScore")
        if past_cls is None:
            _, past_cls = infer_class_level(
                f"{run.get('raceName') or ''} {run.get('classLabel') or ''}",
                str(run.get("venue") or ""),
            )
        cls_rel = float(past_cls) - race_class_score

        pop_bonus = 0.0
        pop = run.get("popularity")
        if pop is not None and n > 1:
            exp_pct = finish_percentile(int(pop), n)
            if exp_pct is not None:
                pop_bonus = max(-3.5, min(3.5, (pct - exp_pct) * 7.0))

        r_score = 55.0 + cls_rel - 10.0 * margin + pop_bonus
        rec = _run_recovery_bonus(run)

        run_venue = (run.get("venue") or "").strip()
        run_rname = str(run.get("raceName") or "")
        is_local_general = (run_venue not in JRA_VENUES) and not re.search(
            r"Jpn|G[123I]|Ｇ[１２３ⅠⅡⅢ]|重賞|交流", run_rname
        )
        if is_local_general:
            r_score *= 0.65
            rec *= 0.65

        w_sum += w
        rating_sum += w * r_score
        rec_sum += w * rec
        cond_scores.append((w, r_score))

        c4 = run.get("c4")
        if c4 is not None and n > 1 and int(c4) >= 1:
            p_c4 = max(0.0, min(1.0, (int(c4) - 1) / (n - 1)))
            style_w_sum += w
            style_sum += w * (-1.0 + 2.0 * p_c4)

    if w_sum <= 1e-6:
        return {
            "base": None,
            "recovery": 0.0,
            "style": None,
            "best": None,
            "validRuns": 0,
            "daysSinceLast": None,
            "intervalAdj": 0.0,
        }

    w_avg = (rating_sum + 1.2 * 50.0) / (w_sum + 1.2)
    relevant = [sc for (wt, sc) in cond_scores if wt >= 0.4] or [sc for (_, sc) in cond_scores]
    best_run = max(relevant)
    base_rating = 0.65 * w_avg + 0.35 * best_run if len(cond_scores) >= 2 else w_avg
    days_since_last, interval_adj = _interval_adjustment(past_runs, race_date)

    return {
        "base": base_rating,
        "recovery": round(rec_sum / w_sum, 2),
        "style": round(style_sum / style_w_sum, 2) if style_w_sum > 1e-6 else None,
        "best": round(best_run, 1),
        "validRuns": len(cond_scores),
        "daysSinceLast": days_since_last,
        "intervalAdj": interval_adj,
    }


def compute_bias_slopes(
    results: list[dict[str, Any]], venue: str, race_no: int, surface: Optional[str]
) -> tuple[float, float, bool, int]:
    f_xs: list[float] = []
    f_ys: list[float] = []
    p_xs: list[float] = []
    p_ys: list[float] = []

    for r in results:
        if r.get("venue") != venue or int(r.get("raceNo") or 0) >= race_no:
            continue
        r_surf = r.get("surface")
        if surface is not None and r_surf is not None and r_surf != surface:
            continue
        finishes = r.get("finishes") or []
        n = len(finishes)
        if n < 2:
            continue
        for item in finishes:
            num, fin = item.get("number"), item.get("finish")
            pct = finish_percentile(int(fin), n) if (num is not None and fin is not None) else None
            if pct is None:
                continue
            target = pct
            pop = item.get("popularity")
            if pop is not None:
                exp_pct = finish_percentile(int(pop), n)
                if exp_pct is not None:
                    target = pct - exp_pct

            f_xs.append(-1.0 + 2.0 * (int(num) - 1) / (n - 1))
            f_ys.append(target)

            c4 = item.get("c4")
            if c4 is not None and int(c4) >= 1:
                p_xs.append(-1.0 + 2.0 * (int(c4) - 1) / (n - 1))
                p_ys.append(target)

    if len(f_xs) < 12:
        return 0.0, 0.0, False, len(f_xs)

    def _shrunk_slope(xs: list[float], ys: list[float]) -> float:
        if len(xs) < 12:
            return 0.0
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        if vx <= 1e-9:
            return 0.0
        raw = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
        return raw * (len(xs) / (len(xs) + 24.0))

    return _shrunk_slope(f_xs, f_ys), _shrunk_slope(p_xs, p_ys), True, len(f_xs)


def _zscores(vals: list[Optional[float]]) -> list[float]:
    valid = [v for v in vals if v is not None]
    if len(valid) < 2:
        return [0.0 for _ in vals]
    mu = sum(valid) / len(valid)
    var = sum((v - mu) ** 2 for v in valid) / len(valid)
    sd = math.sqrt(var)
    if sd <= 1e-9:
        return [0.0 for _ in vals]
    return [((v - mu) / sd) if v is not None else 0.0 for v in vals]


def _apply_pace_index(
    raw_entries: list[dict[str, Any]],
    r_surf: Optional[str],
    reliability: str,
) -> Optional[str]:
    for e in raw_entries:
        dsl = e.get("daysSinceLast")
        e["isTightTurn"] = bool(dsl is not None and int(dsl) <= 14)

    if reliability == "none" or len(raw_entries) < 2:
        for e in raw_entries:
            e["paceIndex"] = None
            e["paceTags"] = []
            e["bombHole"] = False
            e["bombReason"] = None
        return None

    # 3. Running-style average (c4 / fieldSize) over last 3 runs -> race pace_regime
    c4_ms: list[float] = []
    for e in raw_entries:
        prs = e.get("pastRuns") or []
        ratios = [
            int(pr["c4"]) / int(pr["fieldSize"])
            for pr in prs[:3]
            if pr.get("c4") is not None and pr.get("fieldSize") is not None and int(pr["fieldSize"]) > 0
        ]
        c4_ms.append((sum(ratios) / len(ratios)) if ratios else 0.5)

    front_frac = sum(1 for c in c4_ms if c <= 0.33) / len(c4_ms)
    if front_frac < 0.25:
        pace_regime = "スロー"
        pf_vals: list[Optional[float]] = [(0.5 - c) * 2.0 for c in c4_ms]
    elif front_frac > 0.35:
        pace_regime = "ハイ"
        pf_vals = [(c - 0.5) * 1.5 for c in c4_ms]
    else:
        pace_regime = "標準"
        pf_vals = [0.0 for _ in c4_ms]

    fl_vals: list[Optional[float]] = []
    l3_vals: list[Optional[float]] = []
    schg_vals: list[float] = []
    tag_lists: list[list[str]] = []

    l3_pts = {1: 2.0, 2: 1.2, 3: 0.6}
    l3_csv_map = _get_last3f_rank_map()

    for i, e in enumerate(raw_entries):
        prs = e.get("pastRuns") or []
        norm_hname = _norm_name(e.get("name"))

        # 1. Pure floor (fl)
        ms4 = [float(pr["marginSec"]) for pr in prs[:4] if pr.get("marginSec") is not None]
        fl = (-max(ms4) * 0.6 - statistics.median(ms4) * 1.0) if len(ms4) >= 2 else None

        # 2. Relative last3f rank score (same surface, last 3 runs; CSV fallback; never uses raw last3f time)
        l3_list: list[float] = []
        for pr in prs[:3]:
            if r_surf and pr.get("surface") != r_surf:
                continue
            rk = pr.get("last3fRank")
            if rk is None and norm_hname and l3_csv_map:
                d_pr = _parse_date(pr.get("date"))
                if d_pr is not None:
                    rk = l3_csv_map.get((norm_hname, d_pr.isoformat()))
            if rk is not None:
                l3_list.append(l3_pts.get(int(rk), 0.0))
        l3_score = (sum(l3_list) / len(l3_list)) if l3_list else None

        # 4. Surface change penalty (schg)
        last_diff_surf = bool(prs and r_surf and prs[0].get("surface") and prs[0]["surface"] != r_surf)
        schg = 1.0 if last_diff_surf else 0.0

        tags: list[str] = []
        pf = pf_vals[i] or 0.0
        if pf >= 0.35:
            tags.append("展開利")
        if l3_score is not None and l3_score >= 1.0:
            tags.append("上がり上位")
        if schg == 1.0:
            tags.append("芝ダ替")

        # B. Bomb hole (得意条件戻り)
        pop = e.get("popularity")
        odds = e.get("odds")
        is_longshot = (pop is not None and int(pop) >= 7) or (odds is not None and float(odds) >= 15.0)
        has_good_same_surf = bool(
            r_surf
            and any(
                pr.get("surface") == r_surf
                and pr.get("marginSec") is not None
                and float(pr["marginSec"]) <= 0.5
                for pr in prs
            )
        )
        if is_longshot and last_diff_surf and has_good_same_surf:
            e["bombHole"] = True
            e["bombReason"] = "得意条件戻り"
        else:
            e["bombHole"] = False
            e["bombReason"] = None

        fl_vals.append(fl)
        l3_vals.append(l3_score)
        schg_vals.append(schg)
        tag_lists.append(tags)

    z_pf = [max(-1.5, min(1.5, v)) for v in _zscores(pf_vals)]
    z_fl = _zscores(fl_vals)
    z_l3 = _zscores(l3_vals)

    raws: list[Optional[float]] = [
        0.40 * z_pf[i] + 0.35 * z_fl[i] + 0.25 * z_l3[i] - 0.80 * schg_vals[i]
        for i in range(len(raw_entries))
    ]
    z_raw = _zscores(raws)
    for i, e in enumerate(raw_entries):
        e["paceIndex"] = round(50.0 + 10.0 * z_raw[i], 1)
        e["paceTags"] = tag_lists[i]

    return pace_regime


def _apply_ts_js(
    raw_entries: list[dict[str, Any]],
    v_name: str,
    r_surf: Optional[str],
    r_dist: Optional[int],
    reliability: str,
    is_hurdle: bool,
) -> None:
    sign_data = _get_sign_data()
    if (
        sign_data is None
        or reliability == "none"
        or is_hurdle
        or r_surf not in ("芝", "ダ")
        or not raw_entries
    ):
        for e in raw_entries:
            e["tsRank"] = None
            e["tsVal"] = None
            e["tsReason"] = None
            e["jsRank"] = None
            e["jsVal"] = None
            e["jsReason"] = None
            e["signDanger"] = False
            e["jsTurfS"] = False
            e["jsTurfLongHole"] = False
        return

    course_corr: dict[str, float] = sign_data.get("course_corr") or {}
    jockey_avg: dict[str, float] = sign_data.get("jockey_avg") or {}
    jockey_vs: dict[str, float] = sign_data.get("jockey_vs") or {}
    jockey_sd: dict[str, float] = sign_data.get("jockey_sd") or {}
    jockey_sf: dict[str, float] = sign_data.get("jockey_sf") or {}
    jockey_ct: dict[str, float] = sign_data.get("jockey_ct") or {}

    dcat = _dist_cat(r_dist)
    today_ck = f"{v_name}_{r_surf}_{dcat}"

    ts_vals: list[float] = []
    ts_reasons: list[Optional[str]] = []

    for e in raw_entries:
        prs = e.get("pastRuns") or []
        good_srcs: list[str] = []
        seen_srcs: set[str] = set()
        for pr in prs:
            fin = pr.get("finish")
            m_s = pr.get("marginSec")
            is_good = (fin is not None and int(fin) <= 3) or (m_s is not None and float(m_s) <= 0.5)
            if not is_good:
                continue
            pv = pr.get("venue")
            ps = pr.get("surface")
            if not pv or ps not in ("芝", "ダ"):
                continue
            src_ck = f"{pv}_{ps}_{_dist_cat(pr.get('distance'))}"
            if src_ck not in seen_srcs:
                seen_srcs.add(src_ck)
                good_srcs.append(src_ck)

        if good_srcs:
            lifts = [float(course_corr.get(f"{src}->{today_ck}", 1.0)) for src in good_srcs]
            best_idx = max(range(len(lifts)), key=lambda idx: lifts[idx])
            ts_val = round(0.6 * max(lifts) + 0.4 * (sum(lifts) / len(lifts)), 2)
            ts_reason: Optional[str] = "相関:" + good_srcs[best_idx].replace("_", "")
        else:
            ts_val = 0.90
            ts_reason = None

        ts_vals.append(ts_val)
        ts_reasons.append(ts_reason)

    n_h = len(raw_entries)
    for i, e in enumerate(raw_entries):
        ts_val = ts_vals[i]
        higher_cnt = sum(1 for v in ts_vals if v > ts_val)
        pct = higher_cnt / n_h

        if ts_val >= 1.45 and pct <= 0.20:
            ts_rank = "S"
        elif ts_val >= 1.25 and pct <= 0.40:
            ts_rank = "A"
        elif ts_val >= 1.05:
            ts_rank = "B"
        elif ts_val >= 0.92:
            ts_rank = "C"
        else:
            ts_rank = "E"

        # JS (JockeySign)
        prs = e.get("pastRuns") or []
        jk = _norm_jockey(e.get("jockey"), jockey_avg)
        ratios = [
            int(pr["c4"]) / int(pr["fieldSize"])
            for pr in prs[:3]
            if pr.get("c4") is not None and pr.get("fieldSize") is not None and int(pr["fieldSize"]) > 0
        ]
        c4_m = (sum(ratios) / len(ratios)) if ratios else 0.5
        is_front = 1 if c4_m <= 0.35 else 0

        last_jk = _norm_jockey(prs[0].get("jockey"), jockey_avg) if prs else ""
        is_cont = 1 if (jk and last_jk and jk == last_jk) else 0

        d_vs = float(jockey_vs.get(f"{jk}|{v_name}|{r_surf}", 0.0))
        d_sd = float(jockey_sd.get(f"{jk}|{r_surf}|{dcat}", 0.0))
        d_sf = float(jockey_sf.get(f"{jk}|{r_surf}|{is_front}", 0.0))
        d_ct = float(jockey_ct.get(f"{jk}|{is_cont}", 0.0))

        js_val = round(1.0 + (d_vs + d_sd + d_sf + d_ct) * 2.0, 2)
        if js_val >= 1.18:
            js_rank = "S"
        elif js_val >= 1.08:
            js_rank = "A"
        elif js_val >= 0.95:
            js_rank = "B"
        elif js_val >= 0.85:
            js_rank = "C"
        else:
            js_rank = "E"

        comps = [(d_vs, "場適性+"), (d_sd, "距離+"), (d_sf, "脚質+"), (d_ct, "継続+")]
        best_d, best_lbl = max(comps, key=lambda x: x[0])
        js_reason = best_lbl if best_d >= 0.03 else None

        pop = e.get("popularity")
        odds = e.get("odds")
        is_fav = (pop is not None and int(pop) <= 3) or (odds is not None and float(odds) <= 5.0)
        sign_danger = bool(is_fav and (ts_rank == "E" or (r_surf == "芝" and js_rank == "E")))

        e["tsRank"] = ts_rank
        e["tsVal"] = ts_val
        e["tsReason"] = ts_reasons[i]
        e["jsRank"] = js_rank
        e["jsVal"] = js_val
        e["jsReason"] = js_reason
        e["signDanger"] = sign_danger
        e["jsTurfS"] = bool(r_surf == "芝" and js_rank == "S")
        e["jsTurfLongHole"] = False

    if r_surf == "芝" and r_dist is not None and int(r_dist) > 1800:
        valid_js = [
            float(e["jsVal"])
            for e in raw_entries
            if e.get("odds") is not None and float(e["odds"]) > 0 and e.get("jsVal") is not None
        ]
        if valid_js:
            max_js = max(valid_js)
            for e in raw_entries:
                odds = e.get("odds")
                js_v = e.get("jsVal")
                if odds is None or float(odds) <= 0 or js_v is None:
                    continue
                pop = e.get("popularity")
                is_longshot = (int(pop) >= 7) if pop is not None else (float(odds) >= 15.0)
                if float(js_v) == max_js and float(js_v) >= 1.18 and is_longshot:
                    e["jsTurfLongHole"] = True


def _axis_blocked(h: dict[str, Any]) -> bool:
    dsl = h.get("daysSinceLast")
    age = _parse_age(h.get("sexAge"))
    return bool(
        h.get("tsRank") == "E"
        or age >= 7
        or (dsl is not None and int(dsl) <= 14)
    )


def _select_battle_opps(sorted_horses: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Pick 2 wide opponents from rank 2+, promoting past <=14d tight-turn horses if >=2 clean exist."""
    rest = sorted_horses[1:]
    clean = [h for h in rest if h.get("daysSinceLast") is None or int(h["daysSinceLast"]) > 14]
    chosen = clean[:2] if len(clean) >= 2 else rest[:2]
    orig_nums = [h["number"] for h in rest[:2]]
    chosen_nums = [h["number"] for h in chosen]
    return chosen, (chosen_nums != orig_nums)


def _compute_pace_battle(
    raw_entries: list[dict[str, Any]],
    r_surf: Optional[str],
    pace_regime: Optional[str],
    reliability: str,
    is_hurdle: bool,
    going: Optional[str] = None,
) -> dict[str, Any]:
    none_obj: dict[str, Any] = {
        "grade": "NONE",
        "label": None,
        "wide_picks": [],
        "opp_numbers": [],
        "opp_promoted": False,
        "wet_turf_boost": False,
    }
    if reliability == "none" or is_hurdle or r_surf != "芝" or len(raw_entries) < 6:
        return none_obj
    p_sorted = sorted(
        [e for e in raw_entries if e.get("paceIndex") is not None],
        key=lambda x: float(x["paceIndex"]),
        reverse=True,
    )
    if len(p_sorted) < 3:
        return none_obj
    t1 = p_sorted[0]
    if (t1.get("jsVal") or 0.0) < 1.08 or _axis_blocked(t1):
        return none_obj
    opps, opp_promoted = _select_battle_opps(p_sorted)
    wide_picks = [f"{t1['number']}-{o['number']}" for o in opps]
    opp_numbers = [o["number"] for o in opps]
    label = "🔥芝JS勝負(穴)" if pace_regime == "ハイ" else "🔥芝JS勝負"
    wet_turf_boost = bool(r_surf == "芝" and going in ("稍重", "重", "不良"))
    return {
        "grade": "S",
        "label": label,
        "wide_picks": wide_picks,
        "opp_numbers": opp_numbers,
        "opp_promoted": opp_promoted,
        "wet_turf_boost": wet_turf_boost,
    }


def _parse_age(sex_age: Optional[str]) -> int:
    if not sex_age:
        return 4
    m = re.search(r"(\d+)", str(sex_age))
    return int(m.group(1)) if m else 4


def _ab_class_level(title: Optional[str]) -> int:
    t = str(title or "")
    if "新馬" in t:
        return 0
    if "未勝利" in t:
        return 1
    if "1勝" in t or "１勝" in t:
        return 2
    if "2勝" in t or "２勝" in t:
        return 3
    if "3勝" in t or "３勝" in t:
        return 4
    if re.search(r"G3|GIII|Ｇ３|ＧⅢ", t):
        return 5
    if re.search(r"G2|GII|Ｇ２|ＧⅡ", t):
        return 6
    if re.search(r"G1|GI\b|Ｇ１|ＧⅠ", t):
        return 7
    if "2歳" in t or "3歳" in t or "２歳" in t or "３歳" in t:
        return 2
    return 5


def _apply_ability_and_bounce(
    raw_entries: list[dict[str, Any]],
    r_title: str,
    r_surf: Optional[str],
    reliability: str,
    is_hurdle: bool,
    going: Optional[str] = None,
) -> dict[str, Any]:
    none_battle: dict[str, Any] = {
        "grade": "NONE",
        "label": None,
        "axis_number": None,
        "axis_name": None,
        "wide_picks": [],
        "opp_numbers": [],
        "opp_promoted": False,
        "heavy_turf_blocked": False,
        "block_reason": None,
    }
    wt_csv_map = _get_weight_map()
    is_mixed_sex = any(
        ("牡" in str(e.get("sexAge") or "")) or ("セ" in str(e.get("sexAge") or ""))
        for e in raw_entries
    )
    for e in raw_entries:
        age = _parse_age(e.get("sexAge"))
        e["isOld"] = bool(age >= 7)
        prs = e.get("pastRuns") or []
        dsl = e.get("daysSinceLast")
        norm_hname = _norm_name(e.get("name"))
        prev_wt: Optional[float] = None
        if prs:
            if prs[0].get("weight") is not None:
                prev_wt = float(prs[0]["weight"])
            elif norm_hname and wt_csv_map:
                d0 = _parse_date(prs[0].get("date"))
                if d0 is not None:
                    prev_wt = wt_csv_map.get((norm_hname, d0.isoformat()))
        e["prevWeight"] = prev_wt

        ktags: list[str] = []
        if age >= 7:
            ktags.append("7歳+")
        if dsl is not None:
            if r_surf == "芝":
                if int(dsl) <= 9:
                    ktags.append("連闘")
                elif 10 <= int(dsl) <= 14:
                    ktags.append("中1週")
            elif r_surf == "ダ":
                if int(dsl) <= 9:
                    ktags.append("連闘")
        if r_surf == "ダ" and is_mixed_sex and ("牝" in str(e.get("sexAge") or "")):
            ktags.append("ダ混合牝")
        if prs and r_surf and prs[0].get("surface") and prs[0]["surface"] != r_surf:
            ktags.append("芝⇄ダ")
        cur_wt = e.get("weight")
        if cur_wt is not None and prev_wt is not None and (float(cur_wt) - float(prev_wt)) >= 3.0:
            ktags.append("斤増+3")
        if (
            r_surf == "芝"
            and going in ("重", "不良")
            and len(raw_entries) > 0
            and e.get("number") is not None
            and (int(e["number"]) / len(raw_entries)) > 0.67
        ):
            ktags.append("重外枠")
        e["killTags"] = ktags

    if reliability == "none" or is_hurdle or r_surf not in ("芝", "ダ") or len(raw_entries) < 2:
        for e in raw_entries:
            e["abilityIndex"] = None
            e["bounceIndex"] = None
            e["prevBetray"] = False
            e["unluckyClose"] = False
            e["jkUpg"] = 0.0
            e["bounceTags"] = []
        return none_battle

    sign_data = _get_sign_data() or {}
    jockey_avg: dict[str, float] = sign_data.get("jockey_avg") or {}
    l3_csv_map = _get_last3f_rank_map()
    l3_pts = {1: 2.0, 2: 1.2, 3: 0.6}
    today_cl = _ab_class_level(r_title)

    fl_vals: list[Optional[float]] = []
    neg_c4_vals: list[Optional[float]] = []
    jk_base_vals: list[Optional[float]] = []
    l3_vals: list[Optional[float]] = []
    ts_vals: list[Optional[float]] = []
    neg_age_vals: list[Optional[float]] = []
    same_cl_vals: list[float] = []
    schg_vals: list[float] = []
    tight_vals: list[float] = []
    old_vals: list[float] = []

    jku_vals: list[Optional[float]] = []
    js_vals: list[Optional[float]] = []
    prev_betray_list: list[bool] = []
    unlucky_close_list: list[bool] = []
    prev_fluke_list: list[bool] = []
    bounce_tag_lists: list[list[str]] = []

    for e in raw_entries:
        prs = e.get("pastRuns") or []
        norm_hname = _norm_name(e.get("name"))
        age = _parse_age(e.get("sexAge"))
        is_old = age >= 7

        # Pure floor with 1-run fallback
        ms4 = [float(pr["marginSec"]) for pr in prs[:4] if pr.get("marginSec") is not None]
        if len(ms4) >= 2:
            fl: Optional[float] = -max(ms4) * 0.6 - statistics.median(ms4) * 1.0
        elif len(ms4) == 1:
            fl = -ms4[0] * 1.4
        else:
            fl = None

        # neg_c4
        ratios = [
            int(pr["c4"]) / int(pr["fieldSize"])
            for pr in prs[:3]
            if pr.get("c4") is not None and pr.get("fieldSize") is not None and int(pr["fieldSize"]) > 0
        ]
        c4_m = (sum(ratios) / len(ratios)) if ratios else 0.5
        neg_c4 = -c4_m

        # jk_base & jk_upg
        jk_key = _norm_jockey(e.get("jockey"), jockey_avg)
        jk_base = float(jockey_avg.get(jk_key, 0.218))
        if prs and prs[0].get("jockey"):
            prev_jk_key = _norm_jockey(prs[0].get("jockey"), jockey_avg)
            prev_jk_base = float(jockey_avg.get(prev_jk_key, jk_base))
            jk_upg = jk_base - prev_jk_base
        else:
            jk_upg = 0.0

        # l3_score (same surface, last 3 runs, CSV fallback)
        l3_list: list[float] = []
        for pr in prs[:3]:
            if r_surf and pr.get("surface") != r_surf:
                continue
            rk = pr.get("last3fRank")
            if rk is None and norm_hname and l3_csv_map:
                d_pr = _parse_date(pr.get("date"))
                if d_pr is not None:
                    rk = l3_csv_map.get((norm_hname, d_pr.isoformat()))
            if rk is not None:
                l3_list.append(l3_pts.get(int(rk), 0.0))
        l3_score: Optional[float] = (sum(l3_list) / len(l3_list)) if l3_list else None

        has_same_cl_good = 1.0 if any(
            _ab_class_level(pr.get("raceName")) >= today_cl
            and pr.get("marginSec") is not None
            and float(pr["marginSec"]) <= 0.5
            for pr in prs
        ) else 0.0

        schg = 1.0 if (prs and r_surf and prs[0].get("surface") and prs[0]["surface"] != r_surf) else 0.0
        tight = 1.0 if e.get("isTightTurn") else 0.0

        # Last-run bounce flags
        prev_betray = False
        unlucky_close = False
        prev_fluke = False
        if prs:
            p0 = prs[0]
            pop0 = p0.get("popularity")
            fin0 = p0.get("finish")
            c4_0 = p0.get("c4")
            fsz_0 = p0.get("fieldSize")
            l3r_0 = p0.get("last3fRank")
            if l3r_0 is None and norm_hname and l3_csv_map:
                d0 = _parse_date(p0.get("date"))
                if d0 is not None:
                    l3r_0 = l3_csv_map.get((norm_hname, d0.isoformat()))
            if pop0 is not None and int(pop0) <= 5 and fin0 is not None and int(fin0) >= 6:
                prev_betray = True
            if (
                c4_0 is not None
                and fsz_0 is not None
                and int(fsz_0) > 0
                and (int(c4_0) / int(fsz_0)) >= 0.55
                and l3r_0 is not None
                and int(l3r_0) <= 3
                and fin0 is not None
                and int(fin0) >= 4
            ):
                unlucky_close = True
            if pop0 is not None and int(pop0) >= 7 and fin0 is not None and int(fin0) <= 3:
                prev_fluke = True

        b_tags: list[str] = []
        if prev_betray:
            b_tags.append("人気裏切り")
        if unlucky_close:
            b_tags.append("前走不利")
        if jk_upg >= 0.08:
            b_tags.append("騎手強化")

        fl_vals.append(fl)
        neg_c4_vals.append(neg_c4)
        jk_base_vals.append(jk_base)
        l3_vals.append(l3_score)
        ts_vals.append(e.get("tsVal"))
        neg_age_vals.append(-float(age))
        same_cl_vals.append(has_same_cl_good)
        schg_vals.append(schg)
        tight_vals.append(tight)
        old_vals.append(1.0 if is_old else 0.0)

        jku_vals.append(jk_upg)
        js_vals.append(e.get("jsVal"))
        prev_betray_list.append(prev_betray)
        unlucky_close_list.append(unlucky_close)
        prev_fluke_list.append(prev_fluke)
        bounce_tag_lists.append(b_tags)

    z_fl = _zscores(fl_vals)
    z_neg_c4 = _zscores(neg_c4_vals)
    z_jk_base = _zscores(jk_base_vals)
    z_l3 = _zscores(l3_vals)
    z_ts = _zscores(ts_vals)
    z_neg_age = _zscores(neg_age_vals)

    raw_ab: list[Optional[float]] = [
        0.28 * z_fl[i]
        + 0.24 * z_neg_c4[i]
        + 0.24 * z_jk_base[i]
        + 0.18 * z_l3[i]
        + 0.16 * z_ts[i]
        + 0.10 * z_neg_age[i]
        + 0.35 * same_cl_vals[i]
        - 0.55 * schg_vals[i]
        - 0.35 * tight_vals[i]
        - 0.45 * old_vals[i]
        for i in range(len(raw_entries))
    ]
    z_raw_ab = _zscores(raw_ab)

    for i, e in enumerate(raw_entries):
        ab_idx = round(50.0 + 10.0 * z_raw_ab[i], 1)
        e["abilityIndex"] = ab_idx
        e["index"] = ab_idx
        e["prevBetray"] = prev_betray_list[i]
        e["unluckyClose"] = unlucky_close_list[i]
        e["jkUpg"] = round(float(jku_vals[i] or 0.0), 3)
        e["bounceTags"] = bounce_tag_lists[i]

    if len(raw_entries) < 6:
        for e in raw_entries:
            e["bounceIndex"] = None
        return none_battle

    z_jku = _zscores(jku_vals)
    z_js = _zscores(js_vals)
    raw_bn: list[Optional[float]] = [
        0.35 * z_fl[i]
        + 0.25 * z_jku[i]
        + 0.20 * z_js[i]
        + 0.60 * (1.0 if prev_betray_list[i] else 0.0)
        + 0.35 * (1.0 if unlucky_close_list[i] else 0.0)
        - 0.50 * (1.0 if prev_fluke_list[i] else 0.0)
        - 0.50 * tight_vals[i]
        - 0.60 * old_vals[i]
        - 0.50 * schg_vals[i]
        for i in range(len(raw_entries))
    ]
    z_raw_bn = _zscores(raw_bn)
    for i, e in enumerate(raw_entries):
        e["bounceIndex"] = round(50.0 + 10.0 * z_raw_bn[i], 1)

    b_sorted = sorted(
        [e for e in raw_entries if e.get("bounceIndex") is not None],
        key=lambda x: float(x["bounceIndex"]),
        reverse=True,
    )
    if r_surf == "芝" and len(b_sorted) >= 12:
        b1 = b_sorted[0]
        pop1 = b1.get("popularity")
        if (
            b1.get("prevBetray")
            and pop1 is not None
            and 2 <= int(pop1) <= 9
            and not _axis_blocked(b1)
        ):
            if going in ("重", "不良"):
                return {
                    "grade": "NONE",
                    "label": None,
                    "axis_number": b1["number"],
                    "axis_name": b1["name"],
                    "wide_picks": [],
                    "opp_numbers": [],
                    "opp_promoted": False,
                    "heavy_turf_blocked": True,
                    "block_reason": f"芝{going}のため見送り（重・不良は逆張り不向き）",
                }
            opps, opp_promoted = _select_battle_opps(b_sorted)
            return {
                "grade": "S",
                "label": "🔄芝・逆張り勝負",
                "axis_number": b1["number"],
                "axis_name": b1["name"],
                "wide_picks": [f"{b1['number']}-{o['number']}" for o in opps],
                "opp_numbers": [o["number"] for o in opps],
                "opp_promoted": opp_promoted,
                "heavy_turf_blocked": False,
                "block_reason": None,
            }
    return none_battle


def compute_day(
    race_day: Optional[dict[str, Any]],
    results: Optional[list[dict[str, Any]]] = None,
    baba: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    if not race_day:
        return {"raceDay": None, "summary": None, "valueHorses": []}

    results = results or []
    result_map: dict[tuple[str, int], dict[int, int]] = {}
    for r in results:
        rv = r.get("venue")
        rno = int(r.get("raceNo") or 0)
        if not rv or rno <= 0:
            continue
        fm: dict[int, int] = {}
        for item in r.get("finishes") or []:
            it_num, it_fin = item.get("number"), item.get("finish")
            if it_num is not None and it_fin is not None:
                fm[int(it_num)] = int(it_fin)
        if fm:
            result_map[(rv, rno)] = fm

    race_date = _parse_date(race_day.get("date"))
    summary = {"courseS": 0, "courseA": 0, "evPlus": 0, "dangerousList": [], "unannouncedRaces": 0}
    value_horses: list[dict[str, Any]] = []
    computed_venues: list[dict[str, Any]] = []

    for v in race_day.get("venues", []):
        v_name = v.get("name", "")
        computed_races: list[dict[str, Any]] = []
        for race in v.get("races", []):
            r_no = int(race.get("raceNo") or 0)
            r_surf = race.get("surface")
            r_dist = race.get("distance")
            r_going = race.get("going")
            r_title = race.get("title") or ""
            r_cls = race.get("raceClass") or ""
            is_hurdle = (r_surf is None) or ("障害" in r_title) or ("障害" in r_cls)
            race_class_label, race_class_score = infer_class_level(f"{r_title} {r_cls}", v_name)
            is_cond_race = race_class_label in ("1勝", "2勝", "3勝", "未勝利")
            horses = race.get("horses") or []
            n_h = len(horses)
            avg_past_runs = round(sum(len(h.get("pastRuns") or []) for h in horses) / n_h, 1) if n_h > 0 else 0.0
            if horses and not race.get("oddsAnnounced"):
                summary["unannouncedRaces"] += 1

            frame_slope, pace_slope, bias_applied, bias_samples = compute_bias_slopes(
                results, v_name, r_no, r_surf
            )

            evals = [
                evaluate_horse_runs(
                    h.get("pastRuns") or [], r_surf, r_dist, race_class_score, r_going, race_date=race_date
                )
                for h in horses
            ]
            styles = [ev["style"] for ev in evals if ev["style"] is not None]
            front_ratio = (
                sum(1 for s in styles if s <= -0.45) / len(styles)
                if len(styles) >= 4
                else None
            )

            race_fin_map = result_map.get((v_name, r_no), {})
            raw_entries: list[dict[str, Any]] = []
            for idx_h, (h, ev) in enumerate(zip(horses, evals)):
                prs = h.get("pastRuns") or []
                num = int(h.get("number") or (idx_h + 1))
                style = ev["style"]

                pace_adj = 0.0
                if front_ratio is not None and style is not None:
                    if front_ratio < 0.15:
                        pace_adj = max(-1.5, min(2.5, -style * 2.5))
                    elif front_ratio > 0.40:
                        pace_adj = max(-1.5, min(2.5, style * 2.5))

                bias_adj = 0.0
                if bias_applied and n_h > 1:
                    pos = -1.0 + 2.0 * (num - 1) / (n_h - 1)
                    f_part = 15.0 * frame_slope * pos
                    p_part = (15.0 * pace_slope * style) if style is not None else 0.0
                    bias_adj = max(-6.0, min(6.0, f_part + p_part))

                dsl = ev["daysSinceLast"]
                blank_pen = 0.0
                if dsl is not None:
                    if dsl >= 365:
                        blank_pen = -5.0
                    elif dsl >= 180:
                        blank_pen = -2.5

                idx_val = (
                    None
                    if (is_hurdle or ev["base"] is None)
                    else round(
                        max(20.0, min(85.0, ev["base"] + ev["recovery"] + pace_adj + bias_adj + ev["intervalAdj"] + blank_pen)),
                        1,
                    )
                )

                all_hp: list[float] = []
                same_hp: list[float] = []
                for pr in prs[:5]:
                    pct = finish_percentile(pr.get("finish"), pr.get("fieldSize"))
                    if pct is None:
                        continue
                    all_hp.append(pct)
                    if pr.get("venue") == v_name and r_surf and pr.get("surface") == r_surf:
                        same_hp.append(pct)

                c_score, c_grade, c_evid = None, None, None
                if len(same_hp) >= 2 and len(all_hp) >= 3:
                    avg_all = sum(all_hp) / len(all_hp)
                    avg_same = sum(same_hp) / len(same_hp)
                    if avg_all > 1e-6:
                        c_score = round(avg_same / avg_all, 2)
                        c_grade = se_grade(c_score)
                        c_evid = f"同コース {len(same_hp)}走 平均{avg_same:.2f} / 全体 {avg_all:.2f}"

                r_fin = race_fin_map.get(num)
                raw_entries.append(
                    {
                        **h,
                        "prior": round(ev["base"], 1) if ev["base"] is not None else None,
                        "opp": round(ev["recovery"] + pace_adj, 1),
                        "biasValue": round(50.0 + bias_adj, 1),
                        "recoveryBonus": ev["recovery"],
                        "paceAdj": round(pace_adj, 1),
                        "style": style,
                        "validRuns": ev["validRuns"],
                        "daysSinceLast": ev["daysSinceLast"],
                        "intervalAdj": ev["intervalAdj"],
                        "index": idx_val,
                        "edgeGrade": edge_grade(idx_val),
                        "courseScore": c_score,
                        "courseGrade": c_grade,
                        "courseEvidence": c_evid,
                        "resultFinish": r_fin if r_fin in (1, 2, 3) else None,
                    }
                )

            if raw_entries:
                has_mkt = bool(race.get("oddsAnnounced")) and any(
                    (e.get("odds") or 0) > 0 for e in raw_entries
                )
                inv_sum = (
                    sum(1.0 / float(e["odds"]) for e in raw_entries if (e.get("odds") or 0) > 0)
                    if has_mkt
                    else 0.0
                )
                for e in raw_entries:
                    e["marketProb"] = (
                        (1.0 / float(e["odds"])) / inv_sum
                        if (has_mkt and (e.get("odds") or 0) > 0 and inv_sum > 0)
                        else None
                    )

                indexed = [e for e in raw_entries if e["index"] is not None]
                unindexed = [e for e in raw_entries if e["index"] is None]

                sorted_idx = sorted(indexed, key=lambda x: x["index"], reverse=True)
                for pos_i, item in enumerate(sorted_idx):
                    if pos_i > 0 and item["index"] == sorted_idx[pos_i - 1]["index"]:
                        item["indexRank"] = sorted_idx[pos_i - 1]["indexRank"]
                    else:
                        item["indexRank"] = pos_i + 1
                for e in unindexed:
                    e["indexRank"] = None

                if indexed:
                    idx_vals = [float(e["index"]) for e in indexed]
                    mean_idx = sum(idx_vals) / len(idx_vals)
                    var_idx = sum((x - mean_idx) ** 2 for x in idx_vals) / len(idx_vals)
                    std_idx = max(math.sqrt(var_idx), 1.0)

                    if unindexed:
                        un_share = (
                            min(0.6, sum(e["marketProb"] or (1.0 / len(raw_entries)) for e in unindexed))
                            if has_mkt
                            else len(unindexed) / len(raw_entries)
                        )
                    else:
                        un_share = 0.0
                    idx_share = max(0.1, 1.0 - un_share)

                    scores: list[float] = []
                    for e in indexed:
                        z_i = max(-2.5, min(2.5, (float(e["index"]) - mean_idx) / std_idx))
                        if has_mkt and e["marketProb"] is not None and e["marketProb"] > 0:
                            scores.append(math.log(max(float(e["marketProb"]), 1e-6)) + 0.35 * z_i)
                        else:
                            scores.append(0.35 * z_i)
                    max_s = max(scores)
                    exps = [math.exp(s - max_s) for s in scores]
                    s_exp = sum(exps) or 1.0
                    for e, ex in zip(indexed, exps):
                        ai_w = idx_share * (ex / s_exp)
                        e["aiWinRate"] = round(ai_w, 4)
                        odds = e.get("odds")
                        e["ev"] = round(ai_w * float(odds), 2) if (has_mkt and odds is not None) else None

                for e in unindexed:
                    e["aiWinRate"] = round(e["marketProb"], 4) if e["marketProb"] is not None else round(1.0 / len(raw_entries), 4)
                    e["ev"] = None

                for e in raw_entries:
                    ev_val = e.get("ev")
                    pop = e.get("popularity")
                    odds = e.get("odds")
                    ai_w = e.get("aiWinRate") or 0.0
                    idx_rank = e.get("indexRank")
                    dsl_e = e.get("daysSinceLast")
                    e_prs = e.get("pastRuns") or []
                    last_rname = str(e_prs[0].get("raceName") or "") if e_prs else ""
                    from_higher_class = bool(
                        is_cond_race
                        and re.search(
                            r"GIII|GII|GI\b|G1|G2|G3|Ｇ１|Ｇ２|Ｇ３|ＧⅠ|ＧⅡ|ＧⅢ|OP|ＯＰ|オープン|[\(（]L[\)）]|\bL\b|リステッド",
                            last_rname,
                        )
                    )
                    danger_rank_th = 5 if n_h <= 10 else 6

                    e["dangerous"] = bool(
                        not is_hurdle
                        and not from_higher_class
                        and pop is not None
                        and 1 <= pop <= 3
                        and idx_rank is not None
                        and idx_rank >= danger_rank_th
                        and ev_val is not None
                        and ev_val < 0.65
                    )
                    e["hole"] = bool(
                        not is_hurdle
                        and (dsl_e is None or dsl_e < 365)
                        and ((pop is not None and pop >= 5) or (odds is not None and float(odds) >= 10.0))
                        and idx_rank is not None
                        and idx_rank <= 3
                        and ev_val is not None
                        and ev_val >= 1.0
                    )

                    if e["courseGrade"] == "S":
                        summary["courseS"] += 1
                    elif e["courseGrade"] == "A":
                        summary["courseA"] += 1
                    if ev_val is not None and ev_val >= 1.0:
                        summary["evPlus"] += 1
                    if e["dangerous"]:
                        summary["dangerousList"].append(
                            {"venue": v_name, "raceNo": r_no, "number": e.get("number"), "name": e.get("name"), "popularity": pop}
                        )
                    if ev_val is not None:
                        value_horses.append(
                            {
                                "venue": v_name,
                                "raceNo": r_no,
                                "startTime": race.get("startTime", ""),
                                "number": e.get("number"),
                                "name": e.get("name"),
                                "jockey": e.get("jockey", ""),
                                "popularity": pop,
                                "aiWinRate": ai_w,
                                "ev": ev_val,
                                "odds": odds,
                                "hole": e["hole"],
                                "index": e["index"],
                                "edgeGrade": e["edgeGrade"],
                                "resultFinish": e.get("resultFinish"),
                            }
                        )

            is_newcomer = ("新馬" in r_title) or ("新馬" in r_cls) or (n_h > 0 and not any(e.get("index") is not None for e in raw_entries))
            if is_hurdle or is_newcomer:
                reliability = "none"
            elif avg_past_runs < 2.5:
                reliability = "low"
            elif avg_past_runs >= 3.5 and bias_applied:
                reliability = "high"
            else:
                reliability = "mid"

            baba_v = ((baba or {}).get("venues") or {}).get(v_name) if isinstance(baba, dict) else None
            resolved_going = r_going
            if not resolved_going and isinstance(baba_v, dict) and r_surf in ("芝", "ダ"):
                resolved_going = baba_v.get("turf" if r_surf == "芝" else "dirt")
            if resolved_going in ("稍", "不"):
                resolved_going = {"稍": "稍重", "不": "不良"}[resolved_going]

            pace_regime = _apply_pace_index(raw_entries, r_surf, reliability)
            _apply_ts_js(raw_entries, v_name, r_surf, r_dist, reliability, is_hurdle)
            pace_battle = _compute_pace_battle(raw_entries, r_surf, pace_regime, reliability, is_hurdle, going=resolved_going)
            bounce_battle = _apply_ability_and_bounce(raw_entries, r_title, r_surf, reliability, is_hurdle, going=resolved_going)

            computed_races.append(
                {
                    **race,
                    "going": resolved_going,
                    "biasApplied": bias_applied,
                    "biasSamples": bias_samples,
                    "avgPastRuns": avg_past_runs,
                    "reliability": reliability,
                    "paceRegime": pace_regime,
                    "paceBattle": pace_battle,
                    "bounceBattle": bounce_battle,
                    "horses": raw_entries,
                }
            )
        computed_venues.append({**v, "races": computed_races})

    value_horses.sort(key=lambda x: (x["ev"] if x["ev"] is not None else -1.0), reverse=True)
    return {"raceDay": {**race_day, "venues": computed_venues}, "summary": summary, "valueHorses": value_horses}
