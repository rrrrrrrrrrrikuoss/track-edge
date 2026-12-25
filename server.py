"""Lightweight local HTTP server for TRACK EDGE (0.0.0.0:8765).
Serves the mobile-first index.html UI and bridges to db.py / compute.py / fetcher.py (netkeiba).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional

import compute
import db
import fetcher
import parser

HOST = "0.0.0.0"
PORT = 8765
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_PATH = os.path.join(BASE_DIR, "index.html")
VERSION = "3.0.0-nk"

_PROGRESS_LOCK = threading.Lock()
_PROGRESS: dict[str, Any] = {
    "running": False,
    "done": 0,
    "total": 0,
    "current": "",
    "stopped_reason": "",
}


def _set_progress(
    running: bool = False,
    done: int = 0,
    total: int = 0,
    current: str = "",
    stopped_reason: str = "",
) -> None:
    with _PROGRESS_LOCK:
        _PROGRESS.update(
            {"running": running, "done": done, "total": total, "current": current, "stopped_reason": stopped_reason}
        )


def _get_progress() -> dict[str, Any]:
    with _PROGRESS_LOCK:
        return dict(_PROGRESS)


def _ms_to_iso(ms: Optional[int]) -> Optional[str]:
    return dt.datetime.fromtimestamp(ms / 1000).isoformat() if ms else None


def _convert_race_day(rd: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not rd:
        return None
    venues_out = []
    for v in rd.get("venues", []):
        races_out = []
        for r in v.get("races", []):
            horses_out = []
            for h in r.get("horses", []):
                prs_out = [
                    {
                        "date": pr.get("date"),
                        "venue": pr.get("venue"),
                        "surface": pr.get("surface"),
                        "distance": pr.get("distance"),
                        "finish": pr.get("finish"),
                        "field_size": pr.get("fieldSize"),
                        "popularity": pr.get("popularity"),
                        "margin_sec": pr.get("marginSec"),
                    }
                    for pr in (h.get("pastRuns") or [])
                ]
                course_obj = (
                    {
                        "score": h.get("courseScore"),
                        "grade": h.get("courseGrade"),
                        "evidence": h.get("courseEvidence"),
                    }
                    if h.get("courseGrade")
                    else None
                )
                horses_out.append(
                    {
                        "frame": h.get("frame"),
                        "number": h.get("number"),
                        "name": h.get("name"),
                        "sex_age": h.get("sexAge"),
                        "weight": h.get("weight"),
                        "jockey": h.get("jockey"),
                        "trainer": h.get("trainer"),
                        "odds": h.get("odds"),
                        "popularity": h.get("popularity"),
                        "index": h.get("index"),
                        "prior": h.get("prior"),
                        "opp": h.get("opp"),
                        "bias_value": h.get("biasValue"),
                        "edge_grade": h.get("edgeGrade"),
                        "ai_win_rate": h.get("aiWinRate"),
                        "ev": h.get("ev"),
                        "course": course_obj,
                        "dangerous": bool(h.get("dangerous")),
                        "hole": bool(h.get("hole")),
                        "result_finish": h.get("resultFinish"),
                        "pace_index": h.get("paceIndex"),
                        "pace_tags": h.get("paceTags") or [],
                        "bomb_hole": bool(h.get("bombHole")),
                        "bomb_reason": h.get("bombReason"),
                        "ts_rank": h.get("tsRank"),
                        "ts_val": h.get("tsVal"),
                        "ts_reason": h.get("tsReason"),
                        "js_rank": h.get("jsRank"),
                        "js_val": h.get("jsVal"),
                        "js_reason": h.get("jsReason"),
                        "sign_danger": bool(h.get("signDanger")),
                        "js_turf_s": bool(h.get("jsTurfS")),
                        "js_turf_long_hole": bool(h.get("jsTurfLongHole")),
                        "is_tight_turn": bool(h.get("isTightTurn")),
                        "kill_tags": h.get("killTags") or [],
                        "ability_index": h.get("abilityIndex"),
                        "is_old": bool(h.get("isOld")),
                        "bounce_index": h.get("bounceIndex"),
                        "prev_betray": bool(h.get("prevBetray")),
                        "unlucky_close": bool(h.get("unluckyClose")),
                        "jk_upg": h.get("jkUpg"),
                        "bounce_tags": h.get("bounceTags") or [],
                        "past_runs": prs_out,
                    }
                )
            rid = r.get("raceId")
            pair_odds = db.kv_get(f"pair_odds:{rid}") if rid else None
            races_out.append(
                {
                    "race_id": rid,
                    "race_no": r.get("raceNo"),
                    "start_time": r.get("startTime"),
                    "title": r.get("title"),
                    "surface": r.get("surface"),
                    "distance": r.get("distance"),
                    "going": r.get("going"),
                    "card_fetched_at": _ms_to_iso(r.get("cardFetchedAt")),
                    "odds_fetched_at": _ms_to_iso(r.get("oddsFetchedAt")),
                    "odds_announced": bool(r.get("oddsAnnounced")),
                    "bias_reflected": bool(r.get("biasApplied")),
                    "bias_samples": r.get("biasSamples", 0),
                    "avg_past_runs": r.get("avgPastRuns", 0.0),
                    "reliability": r.get("reliability", "mid"),
                    "pace_regime": r.get("paceRegime"),
                    "pace_battle": r.get("paceBattle") or {"grade": "NONE", "label": None, "wide_picks": [], "opp_numbers": [], "opp_promoted": False, "wet_turf_boost": False},
                    "bounce_battle": r.get("bounceBattle") or {"grade": "NONE", "label": None, "axis_number": None, "axis_name": None, "wide_picks": [], "opp_numbers": [], "opp_promoted": False, "heavy_turf_blocked": False, "block_reason": None},
                    "pair_odds": pair_odds,
                    "horses": horses_out,
                }
            )
        venues_out.append({"code": v.get("code"), "name": v.get("name"), "races": races_out})
    return {"date": rd.get("date"), "discovered_at": _ms_to_iso(rd.get("discoveredAt")), "venues": venues_out}


def build_state_response() -> dict[str, Any]:
    db.init_db()
    rd = db.kv_get("race_day")
    results = db.kv_get(f"results:{rd['date']}", default=[]) if rd and rd.get("date") else []
    t_date = rd.get("date") if rd else None
    baba_dated = db.kv_get(f"baba:{t_date}") if t_date else None
    baba_latest = db.kv_get("baba")
    baba_for_day = baba_dated or (baba_latest if (baba_latest and (not t_date or baba_latest.get("targetDate") == t_date)) else None)
    baba = baba_for_day or baba_latest
    c = compute.compute_day(rd, results, baba=baba_for_day)
    day_out = _convert_race_day(c["raceDay"])

    val_out = [
        {
            "venue": x["venue"],
            "race_no": x["raceNo"],
            "start_time": x.get("startTime"),
            "number": x["number"],
            "name": x["name"],
            "jockey": x.get("jockey"),
            "popularity": x.get("popularity"),
            "odds": x.get("odds"),
            "ai_win_rate": x.get("aiWinRate"),
            "ev": x["ev"],
            "hole": bool(x.get("hole")),
            "index": x.get("index"),
            "edge_grade": x.get("edgeGrade"),
            "result_finish": x.get("resultFinish"),
        }
        for x in (c.get("valueHorses") or [])
    ]

    wx = db.kv_get("weather")
    wx_out = (
        {
            "fetched_at": _ms_to_iso(wx.get("fetchedAt")),
            "venues": {
                vn: {
                    "label": d.get("label"),
                    "temp": d.get("temp"),
                    "temp_max": d.get("tempMax"),
                    "temp_min": d.get("tempMin"),
                    "precip_prob": d.get("precipProb"),
                    "wind": d.get("wind"),
                }
                for vn, d in (wx.get("venues") or {}).items()
            },
        }
        if wx
        else None
    )

    baba_out = (
        {
            "fetched_at": _ms_to_iso(baba.get("fetchedAt")),
            "target_date": baba.get("targetDate"),
            "venues": {
                vn: {
                    "turf": d.get("turf"),
                    "dirt": d.get("dirt"),
                    "turf_moisture": d.get("moistureTurf"),
                    "dirt_moisture": d.get("moistureDirt"),
                    "cushion": d.get("cushion"),
                }
                for vn, d in (baba.get("venues") or {}).items()
            },
        }
        if baba_for_day
        else None
    )

    gate = db.get_gate()
    rem_sec = max(0, int((gate["backoffUntil"] - db.now_ms()) / 1000))
    banner = db.kv_get("banner")
    banner_out = {"text": banner.get("message")} if (isinstance(banner, dict) and banner.get("message")) else None

    diag_sum = {
        k: {"last_try": _ms_to_iso(v["lastAt"]), "last_ok": _ms_to_iso(v["lastSuccessAt"]), "last_status": v["lastStatus"]}
        for k, v in db.get_source_summaries().items()
    }
    diags = [
        {
            "at": _ms_to_iso(d["at"]),
            "source": d["source"],
            "label": d["label"],
            "status": d["status"],
            "count": d["count"],
            "ok": bool(d["ok"]),
            "message": d["message"],
        }
        for d in reversed(db.get_recent_diagnostics(40))
    ]

    summary = c.get("summary") or {}
    return {
        "version": VERSION,
        "race_day": day_out,
        "weather": wx_out,
        "baba": baba_out,
        "diagnostics": diags,
        "diag_summary": diag_sum,
        "gate": {
            "backoff_remaining_sec": rem_sec,
            "backoff_reason": gate.get("reason", ""),
            "last_at_ms": gate.get("lastAt", 0),
        },
        "progress": _get_progress(),
        "banner": banner_out,
        "value_horses": val_out,
        "unannounced_odds_exists": bool(summary.get("unannouncedRaces", 0) > 0),
        "day_finished": False,
        "venues": [{"code": k, "name": v} for k, v in parser.VENUE_CODES.items()],
    }


_publish_lock = threading.Lock()
_publish_running = False
_publish_pending = False


def _auto_publish_worker() -> None:
    global _publish_running, _publish_pending
    while True:
        try:
            import publish
            res = publish.publish(push=True)
            print(f"[auto-publish] {res.get('message', '')}", flush=True)
        except Exception as exc:
            print(f"[auto-publish] error: {exc}", flush=True)
        with _publish_lock:
            if _publish_pending:
                _publish_pending = False
                continue
            _publish_running = False
            break


def trigger_auto_publish() -> None:
    global _publish_running, _publish_pending
    with _publish_lock:
        if _publish_running:
            _publish_pending = True
            return
        _publish_running = True
    threading.Thread(target=_auto_publish_worker, daemon=True).start()


def fetch_all_results_sync() -> dict[str, Any]:
    rd = db.kv_get("race_day")
    if not rd or not rd.get("date"):
        return {"ok": False, "fetched": 0, "skipped": 0, "failed": 0, "message": "開催データが未取得です"}
    date_str = rd["date"]
    now = dt.datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    if date_str > today_str:
        return {"ok": True, "fetched": 0, "skipped": 0, "failed": 0, "message": f"{date_str} は未来日のため未取得です"}

    results = db.kv_get(f"results:{date_str}", default=[])
    done_keys = {(r["venue"], int(r["raceNo"])) for r in results if len(r.get("finishes") or []) >= 3}
    fetched = 0
    skipped = 0
    failed = 0
    blocked_msg = ""

    for v in rd.get("venues", []):
        v_name = v.get("name", "")
        for r in v.get("races", []):
            rno = int(r.get("raceNo") or 0)
            if (v_name, rno) in done_keys:
                skipped += 1
                continue
            rid = r.get("raceId")
            if not rid:
                continue
            st_time = r.get("startTime") or ""
            if date_str == today_str and re.fullmatch(r"\d{2}:\d{2}", st_time):
                r_dt = dt.datetime.strptime(f"{date_str} {st_time}", "%Y-%m-%d %H:%M")
                if (now - r_dt).total_seconds() < 300:
                    continue
            res = fetcher.nk_fetch(
                fetcher.NK_RESULT_URL,
                "nk_result",
                f"{v_name}{rno}R 確定結果",
                params={"race_id": rid},
                default_charset="euc_jp",
                count_fn=lambda h: len(parser.parse_nk_result(h)["finishes"]),
            )
            if res.get("blocked"):
                blocked_msg = res.get("message", "403バックオフのため停止しました")
                break
            if res.get("ok"):
                fins = parser.parse_nk_result(res["text"])["finishes"]
                if len(fins) >= 3:
                    results = [x for x in results if not (x.get("venue") == v_name and int(x.get("raceNo") or 0) == rno)]
                    results.append({"venue": v_name, "raceNo": rno, "surface": r.get("surface"), "finishes": fins})
                    done_keys.add((v_name, rno))
                    db.kv_set(f"results:{date_str}", results)
                    fetched += 1
                else:
                    failed += 1
            else:
                failed += 1
        if blocked_msg:
            break

    if fetched > 0:
        trigger_auto_publish()

    if blocked_msg:
        return {
            "ok": False,
            "blocked": True,
            "fetched": fetched,
            "skipped": skipped,
            "failed": failed,
            "message": f"{blocked_msg}（取得{fetched}件 / 済{skipped}件）",
        }
    msg = f"確定結果を{fetched}件取得しました（済{skipped}件" + (f" / 失敗{failed}件" if failed else "") + "）"
    return {"ok": True, "fetched": fetched, "skipped": skipped, "failed": failed, "message": msg}


def _bg_refresh_all() -> None:
    _set_progress(running=True, done=0, total=1, current="天気・開催情報を確認中...", stopped_reason="")
    try:
        res = fetcher.refresh_all(
            progress_cb=lambda label, done, total: _set_progress(
                running=True, done=done, total=max(1, total), current=label, stopped_reason=""
            )
        )
        _set_progress(running=False, done=0, total=0, current="", stopped_reason=res.get("message", ""))
        if res.get("ok"):
            trigger_auto_publish()
    except Exception as exc:
        _set_progress(running=False, done=0, total=0, current="", stopped_reason=f"エラー: {exc}")


def _bg_refresh_venue(venue_name: str) -> None:
    _set_progress(running=True, done=0, total=12, current=f"{venue_name} 一括取得中...", stopped_reason="")
    try:
        rd = db.kv_get("race_day")
        v = next((x for x in (rd or {}).get("venues", []) if x["name"] == venue_name), None)
        if not v:
            _set_progress(running=False, stopped_reason=f"{venue_name}が見つかりません")
            return
        races = v.get("races", [])[:12]
        total = len(races)
        for i, r in enumerate(races):
            _set_progress(running=True, done=i, total=total, current=f"{venue_name}{r['raceNo']}R 取得中...")
            if not r.get("cardFetchedAt"):
                res = fetcher.refresh_race_card(venue_name, r["raceNo"])
                if res.get("blocked"):
                    _set_progress(running=False, stopped_reason=res["message"])
                    return
            o_res = fetcher.refresh_odds(venue_name, r["raceNo"])
            if o_res.get("blocked"):
                _set_progress(running=False, stopped_reason=o_res["message"])
                return
        _set_progress(running=False, done=total, total=total, stopped_reason=f"{venue_name} 一括更新完了")
        trigger_auto_publish()
    except Exception as exc:
        _set_progress(running=False, stopped_reason=f"エラー: {exc}")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send_json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/" or self.path.startswith("/?"):
            with open(INDEX_PATH, "r", encoding="utf-8") as f:
                self._send_html(f.read())
        elif self.path == "/api/state":
            self._send_json(build_state_response())
        else:
            self._send_json({"ok": False, "message": "Not Found"}, status=404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}

        path = self.path
        if path == "/api/refresh-weather":
            res = fetcher.refresh_weather()
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/refresh-baba":
            res = fetcher.refresh_baba()
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/refresh-race-card":
            res = fetcher.refresh_race_card(body.get("venue", ""), int(body.get("race_no", 0)))
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/refresh-odds":
            res = fetcher.refresh_odds(body.get("venue", ""), int(body.get("race_no", 0)))
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/refresh-results":
            res = fetcher.refresh_results_for_bias(max_races=5)
            msg = res.get("message") or f"確定結果を {res.get('fetched', 0)}R 取得しました"
            if res.get("ok", True):
                trigger_auto_publish()
            self._send_json({"ok": res.get("ok", True), "message": msg})
        elif path == "/api/fetch_all_results":
            self._send_json(fetch_all_results_sync())
        elif path == "/api/pair_odds" or re.fullmatch(r"/api/race/\d{12}/pair_odds", path):
            m_rid = re.fullmatch(r"/api/race/(\d{12})/pair_odds", path)
            rid = m_rid.group(1) if m_rid else str(body.get("race_id") or "")
            label = str(body.get("label") or "")
            res = fetcher.fetch_pair_odds(rid, label_prefix=label)
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/switch-next-day":
            res = fetcher.discover_and_init_race_day(pick_next=True)
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/switch-prev-day":
            res = fetcher.discover_and_init_race_day(pick_prev=True)
            if res.get("ok"):
                trigger_auto_publish()
            self._send_json(res)
        elif path == "/api/test-jbis":
            self._send_json(fetcher.test_jbis())
        elif path == "/api/refresh-all":
            if _get_progress()["running"]:
                self._send_json({"ok": False, "message": "更新中です。しばらくお待ちください。"})
            else:
                threading.Thread(target=_bg_refresh_all, daemon=True).start()
                self._send_json({"ok": True, "message": "全レース全情報更新を開始しました"})
        elif path == "/api/refresh-venue-day":
            if _get_progress()["running"]:
                self._send_json({"ok": False, "message": "更新中です。しばらくお待ちください。"})
            else:
                venue = body.get("venue", "")
                threading.Thread(target=_bg_refresh_venue, args=(venue,), daemon=True).start()
                self._send_json({"ok": True, "message": f"{venue} の1日分取得を開始しました"})
        else:
            self._send_json({"ok": False, "message": "不明なAPIです"}, status=404)


def main() -> None:
    db.init_db()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"TRACK EDGE server v{VERSION} running on http://localhost:{PORT} (LAN: http://0.0.0.0:{PORT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
