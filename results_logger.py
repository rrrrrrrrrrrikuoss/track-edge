"""Persistent race-pick & confirmed-result logger for TRACK EDGE (data/results_log.json)."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Any, Optional

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_LOG_REL_PATH = "data/results_log.json"
RESULTS_LOG_PATH = os.path.join(BASE_DIR, "data", "results_log.json")
JST = dt.timezone(dt.timedelta(hours=9))

STRATEGY_PRIORITY = {
    "js_pace": 0,
    "contrarian": 1,
    "long_js_hole": 2,
    "skipped_heavy_contrarian": 3,
}


def _jst_iso_now() -> str:
    return dt.datetime.now(JST).isoformat(timespec="seconds")


def load_results_log(path: str = RESULTS_LOG_PATH) -> dict[str, Any]:
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("days"), dict):
                return data
        except Exception:
            pass
    return {"days": {}}


def save_results_log(data: dict[str, Any], path: str = RESULTS_LOG_PATH) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return os.path.getsize(path)


def _normalize_wide_key(raw: str) -> tuple[str, list[int]] | None:
    nums = [int(x) for x in re.findall(r"\d+", str(raw or ""))]
    if len(nums) != 2 or nums[0] == nums[1]:
        return None
    a, b = sorted(nums)
    return f"{a}-{b}", [a, b]


def _format_pre_wide_odds(pair_odds: Optional[dict[str, Any]], key: str) -> Optional[str]:
    if not isinstance(pair_odds, dict):
        return None
    wide_map = pair_odds.get("wide")
    if not isinstance(wide_map, dict):
        return None
    val = wide_map.get(key)
    if isinstance(val, list) and len(val) >= 2:
        return f"{val[0]}-{val[1]}"
    if isinstance(val, (int, float)):
        return str(val)
    return None


def _build_axis_snapshot(horse: dict[str, Any], field_size: int) -> dict[str, Any]:
    hno = horse.get("number")
    gate_ratio = round(int(hno) / field_size, 4) if (hno is not None and field_size > 0) else None
    return {
        "horse_no": int(hno) if hno is not None else None,
        "horse_name": horse.get("name") or "",
        "jockey": horse.get("jockey") or "",
        "pop": horse.get("popularity"),
        "win_odds": horse.get("odds"),
        "gate_ratio": gate_ratio,
        "ability": horse.get("abilityIndex"),
        "pace": horse.get("paceIndex"),
        "contrarian": horse.get("bounceIndex"),
        "ts_rank": horse.get("tsRank"),
        "ts_val": horse.get("tsVal"),
        "js_rank": horse.get("jsRank"),
        "js_val": horse.get("jsVal"),
        "kill_tags": list(horse.get("killTags") or []),
    }


def _build_wide_bets(
    wide_picks: list[str],
    pair_odds: Optional[dict[str, Any]],
) -> list[dict[str, Any]]:
    bets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for wp in wide_picks or []:
        normed = _normalize_wide_key(wp)
        if not normed:
            continue
        key, horses = normed
        if key in seen:
            continue
        seen.add(key)
        bets.append(
            {
                "type": "wide",
                "key": key,
                "horses": horses,
                "pre_odds": _format_pre_wide_odds(pair_odds, key),
            }
        )
    return bets


def _extract_race_picks(
    race: dict[str, Any],
    going: str,
    pair_odds: Optional[dict[str, Any]],
) -> list[dict[str, Any]]:
    horses = race.get("horses") or []
    field_size = len(horses)
    horse_by_no = {int(h["number"]): h for h in horses if h.get("number") is not None}
    picks: list[dict[str, Any]] = []

    # 1. 🔥芝JS勝負 (js_pace)
    pb = race.get("paceBattle") or {}
    if pb.get("grade") and pb.get("grade") != "NONE":
        p_sorted = sorted(
            [h for h in horses if h.get("paceIndex") is not None],
            key=lambda x: float(x["paceIndex"]),
            reverse=True,
        )
        if p_sorted:
            axis_h = p_sorted[0]
            axis = _build_axis_snapshot(axis_h, field_size)
            tags: list[str] = []
            if pb.get("wet_turf_boost"):
                tags.append("道悪ブースト")
            if going in ("重", "不良") and (axis.get("gate_ratio") or 0.0) > 0.67:
                tags.append("重外枠")
            if pb.get("opp_promoted"):
                tags.append("相手繰り上げ")
            if pb.get("label") and "穴" in str(pb.get("label")):
                tags.append("ハイペース穴")
            picks.append(
                {
                    "strategy": "js_pace",
                    "tags": tags,
                    "axis": axis,
                    "bets": _build_wide_bets(pb.get("wide_picks") or [], pair_odds),
                }
            )

    # 2. 🔄芝・逆張り勝負 (contrarian) or 逆張り見送り注記 (skipped_heavy_contrarian)
    bb = race.get("bounceBattle") or {}
    if bb.get("grade") and bb.get("grade") != "NONE":
        axis_no = bb.get("axis_number")
        axis_h = horse_by_no.get(int(axis_no)) if axis_no is not None else None
        if axis_h:
            axis = _build_axis_snapshot(axis_h, field_size)
            tags = []
            if going in ("重", "不良") and (axis.get("gate_ratio") or 0.0) > 0.67:
                tags.append("重外枠")
            if bb.get("opp_promoted"):
                tags.append("相手繰り上げ")
            picks.append(
                {
                    "strategy": "contrarian",
                    "tags": tags,
                    "axis": axis,
                    "bets": _build_wide_bets(bb.get("wide_picks") or [], pair_odds),
                }
            )
    elif bb.get("heavy_turf_blocked"):
        axis_no = bb.get("axis_number")
        axis_h = horse_by_no.get(int(axis_no)) if axis_no is not None else None
        if axis_h:
            axis = _build_axis_snapshot(axis_h, field_size)
            tags = [bb.get("block_reason") or "重・不良見送り"]
            if going in ("重", "不良") and (axis.get("gate_ratio") or 0.0) > 0.67:
                tags.append("重外枠")
            picks.append(
                {
                    "strategy": "skipped_heavy_contrarian",
                    "tags": tags,
                    "axis": axis,
                    "bets": [],
                }
            )

    # 3. 🎯芝長JS穴 (long_js_hole)
    for h in horses:
        if h.get("jsTurfLongHole"):
            axis = _build_axis_snapshot(h, field_size)
            tags = ["芝1800m超", "JS1位穴"]
            if going in ("重", "不良") and (axis.get("gate_ratio") or 0.0) > 0.67:
                tags.append("重外枠")
            hno = axis["horse_no"]
            picks.append(
                {
                    "strategy": "long_js_hole",
                    "tags": tags,
                    "axis": axis,
                    "bets": [
                        {
                            "type": "win",
                            "key": str(hno),
                            "horses": [hno],
                            "pre_odds": axis.get("win_odds"),
                        }
                    ]
                    if hno is not None
                    else [],
                }
            )

    picks.sort(key=lambda p: STRATEGY_PRIORITY.get(p["strategy"], 99))
    return picks


def _merge_pick_preserving_non_null(old_pick: dict[str, Any], new_pick: dict[str, Any]) -> dict[str, Any]:
    """Merge updated pre-race pick without clobbering existing non-null odds/pop values with None."""
    merged = dict(new_pick)
    old_axis = old_pick.get("axis") or {}
    new_axis = dict(new_pick.get("axis") or {})
    for k, old_v in old_axis.items():
        if new_axis.get(k) is None and old_v is not None:
            new_axis[k] = old_v
    merged["axis"] = new_axis

    old_bet_map = {(b.get("type"), b.get("key")): b for b in (old_pick.get("bets") or [])}
    merged_bets: list[dict[str, Any]] = []
    for b in new_pick.get("bets") or []:
        nb = dict(b)
        ob = old_bet_map.get((nb.get("type"), nb.get("key")))
        if ob and nb.get("pre_odds") is None and ob.get("pre_odds") is not None:
            nb["pre_odds"] = ob["pre_odds"]
        merged_bets.append(nb)
    merged["bets"] = merged_bets
    return merged


def _evaluate_pick_against_result(
    pick: dict[str, Any],
    finish_map: dict[int, dict[str, Any]],
    payouts: dict[str, dict[str, int]],
) -> dict[str, Any]:
    axis_no = (pick.get("axis") or {}).get("horse_no")
    axis_fin = finish_map[int(axis_no)]["finish"] if (axis_no is not None and int(axis_no) in finish_map) else None

    bet_results: list[dict[str, Any]] = []
    win_pay = payouts.get("win") or {}
    place_pay = payouts.get("place") or {}
    wide_pay = payouts.get("wide") or {}

    for b in pick.get("bets") or []:
        btype = b.get("type")
        bkey = str(b.get("key") or "")
        pay = 0
        if btype == "wide":
            pay = int(wide_pay.get(bkey, 0) or 0)
        elif btype == "win":
            pay = int(win_pay.get(bkey, 0) or 0)
        elif btype == "place":
            pay = int(place_pay.get(bkey, 0) or 0)
        bet_results.append(
            {
                "type": btype,
                "key": bkey,
                "hit": pay > 0,
                "payout_100": pay,
            }
        )

    stake_100 = len(bet_results) * 100
    return_100 = sum(br["payout_100"] for br in bet_results)
    return {
        "strategy": pick.get("strategy"),
        "axis_horse_no": axis_no,
        "axis_finish": axis_fin,
        "bet_results": bet_results,
        "stake_100": stake_100,
        "return_100": return_100,
    }


def _build_result_block(
    picks: list[dict[str, Any]],
    res_entry: dict[str, Any],
    horse_name_map: dict[int, str],
) -> dict[str, Any]:
    finishes = res_entry.get("finishes") or []
    finish_map: dict[int, dict[str, Any]] = {}
    for f in finishes:
        if f.get("number") is not None and f.get("finish") is not None:
            finish_map[int(f["number"])] = f

    top3 = [
        {
            "finish": int(f["finish"]),
            "horse_no": int(f["number"]),
            "horse_name": f.get("name") or horse_name_map.get(int(f["number"]), ""),
            "pop": f.get("popularity"),
        }
        for f in sorted(finishes, key=lambda x: int(x.get("finish") or 999))[:3]
        if f.get("number") is not None and f.get("finish") is not None
    ]

    raw_payouts = res_entry.get("payouts") or {}
    payouts = {
        "win": {str(k): int(v) for k, v in (raw_payouts.get("win") or {}).items()},
        "place": {str(k): int(v) for k, v in (raw_payouts.get("place") or {}).items()},
        "wide": {str(k): int(v) for k, v in (raw_payouts.get("wide") or {}).items()},
    }

    pick_results = [_evaluate_pick_against_result(p, finish_map, payouts) for p in picks]
    primary = pick_results[0] if pick_results else {
        "axis_finish": None,
        "bet_results": [],
        "stake_100": 0,
        "return_100": 0,
    }
    return {
        "finished": True,
        "axis_finish": primary["axis_finish"],
        "top3": top3,
        "payouts": payouts,
        "bet_results": primary["bet_results"],
        "stake_100": primary["stake_100"],
        "return_100": primary["return_100"],
        "pick_results": pick_results,
    }


def sync_day_results_log(
    target_date: str,
    computed: dict[str, Any],
    results: list[dict[str, Any]],
    baba: Optional[dict[str, Any]] = None,
    log_path: str = RESULTS_LOG_PATH,
) -> dict[str, Any]:
    """Safely merge target_date's battle picks & confirmed results into data/results_log.json.

    Past dates are never deleted or overwritten. Pre-race pick snapshots are locked once finished.
    """
    log = load_results_log(log_path)
    days = log.setdefault("days", {})
    day_entry = days.get(target_date)
    if not isinstance(day_entry, dict):
        day_entry = {"updated_at": _jst_iso_now(), "baba": {}, "races": {}}
    existing_races = day_entry.get("races")
    if not isinstance(existing_races, dict):
        existing_races = {}

    # Index confirmed results by raceId and by (venue, raceNo)
    res_by_id: dict[str, dict[str, Any]] = {}
    res_by_vr: dict[tuple[str, int], dict[str, Any]] = {}
    for r in results or []:
        if len(r.get("finishes") or []) < 3:
            continue
        if r.get("raceId"):
            res_by_id[str(r["raceId"])] = r
        if r.get("venue") and r.get("raceNo") is not None:
            res_by_vr[(str(r["venue"]), int(r["raceNo"]))] = r

    comp_rd = (computed or {}).get("raceDay") or {}
    recorded = 0
    finished_cnt = 0

    for v in comp_rd.get("venues", []):
        v_name = str(v.get("name") or "")
        for race in v.get("races", []):
            rno = int(race.get("raceNo") or 0)
            rid = str(race.get("raceId") or f"{target_date}_{v_name}_{rno}")
            going = str(race.get("going") or "")
            horses = race.get("horses") or []
            horse_name_map = {
                int(h["number"]): str(h.get("name") or "")
                for h in horses
                if h.get("number") is not None
            }

            pair_odds = db.kv_get(f"pair_odds:{rid}") if re.fullmatch(r"\d{12}", rid) else None
            new_picks = _extract_race_picks(race, going, pair_odds)
            prev_entry = existing_races.get(rid)
            if not new_picks and not prev_entry:
                continue

            res_entry = res_by_id.get(rid) or res_by_vr.get((v_name, rno))
            is_finished = res_entry is not None

            meta = {
                "date": target_date,
                "race_id": rid,
                "venue": v_name,
                "race_no": rno,
                "title": race.get("title") or "",
                "surface": race.get("surface") or "",
                "distance": race.get("distance"),
                "going": going or "-",
                "field_size": len(horses),
                "pace_regime": race.get("paceRegime"),
            }

            # Preserve locked pre-race pick snapshot if already finished or transitioning to finished
            prev_picks: list[dict[str, Any]] = []
            if isinstance(prev_entry, dict):
                if isinstance(prev_entry.get("picks"), list) and prev_entry["picks"]:
                    prev_picks = prev_entry["picks"]
                elif isinstance(prev_entry.get("pick"), dict):
                    prev_picks = [prev_entry["pick"]]

            prev_was_finished = bool(
                isinstance(prev_entry, dict)
                and isinstance(prev_entry.get("result"), dict)
                and prev_entry["result"].get("finished")
            )

            if prev_picks and (prev_was_finished or is_finished):
                final_picks = prev_picks
            elif prev_picks and new_picks:
                prev_by_strat = {
                    (p.get("strategy"), (p.get("axis") or {}).get("horse_no")): p
                    for p in prev_picks
                }
                final_picks = []
                for np in new_picks:
                    old_p = prev_by_strat.get((np.get("strategy"), (np.get("axis") or {}).get("horse_no")))
                    final_picks.append(_merge_pick_preserving_non_null(old_p, np) if old_p else np)
            elif new_picks:
                final_picks = new_picks
            else:
                final_picks = prev_picks

            if not final_picks:
                continue

            entry_obj: dict[str, Any] = {
                "meta": meta,
                "pick": final_picks[0],
                "picks": final_picks,
            }
            if is_finished and res_entry is not None:
                entry_obj["result"] = _build_result_block(final_picks, res_entry, horse_name_map)
                finished_cnt += 1
            elif isinstance(prev_entry, dict) and isinstance(prev_entry.get("result"), dict):
                entry_obj["result"] = prev_entry["result"]
                if prev_entry["result"].get("finished"):
                    finished_cnt += 1

            existing_races[rid] = entry_obj
            recorded += 1

    baba_venues = (baba or {}).get("venues") if isinstance(baba, dict) else None
    day_entry["updated_at"] = _jst_iso_now()
    if baba_venues:
        day_entry["baba"] = baba_venues
    day_entry["races"] = existing_races
    days[target_date] = day_entry

    size_bytes = save_results_log(log, log_path)
    return {
        "ok": True,
        "path": RESULTS_LOG_REL_PATH,
        "bytes": size_bytes,
        "races": recorded,
        "finished": finished_cnt,
    }
