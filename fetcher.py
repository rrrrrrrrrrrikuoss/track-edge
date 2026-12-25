"""Serialized netkeiba fetch gate (6-8s random sleep), Open-Meteo weather fetcher, and action flows."""
from __future__ import annotations

import base64
import datetime as dt
import json
import random
import re
import threading
import time
import zlib
from typing import Any, Callable, Optional
import requests

try:
    from curl_cffi import requests as cffi_requests  # type: ignore
    HAS_CFFI = True
except Exception:
    cffi_requests = None
    HAS_CFFI = False

import db
import parser

BACKOFF_MS = 20 * 60 * 1000
TIMEOUT_SEC = 30
BULK_BUDGET_SEC = 900
JST = dt.timezone(dt.timedelta(hours=9))

NK_HOST = "race.netkeiba.com"
OM_HOST = "api.open-meteo.com"
JBIS_HOST = "www.jbis.or.jp"

NK_DATE_LIST_URL = f"https://{NK_HOST}/top/race_list_get_date_list.html"
NK_RACE_LIST_SUB_URL = f"https://{NK_HOST}/top/race_list_sub.html"
NK_SHUTUBA_PAST_URL = f"https://{NK_HOST}/race/shutuba_past.html"
NK_ODDS_API_URL = f"https://{NK_HOST}/api/api_get_jra_odds.html"
NK_RESULT_URL = f"https://{NK_HOST}/race/result.html"
JBIS_TEST_URL = f"https://{JBIS_HOST}/race/20261212/106/01/"

JRA_COORDS = [
    ("札幌", 43.0767, 141.3247), ("函館", 41.7819, 140.7689), ("福島", 37.7681, 140.4836),
    ("新潟", 37.9478, 139.1856), ("東京", 35.6631, 139.4847), ("中山", 35.7258, 139.9617),
    ("中京", 35.0669, 136.9922), ("京都", 34.9069, 135.7244), ("阪神", 34.7789, 135.3622),
    ("小倉", 33.8428, 130.8756),
]
WMO_LABELS = {
    0: "快晴", 1: "晴れ", 2: "一部曇り", 3: "曇り", 45: "霧", 48: "霧",
    51: "霧雨", 53: "霧雨", 55: "霧雨", 61: "弱い雨", 63: "雨", 65: "強い雨",
    71: "雪", 73: "雪", 75: "強い雪", 80: "にわか雨", 81: "強いにわか雨", 82: "激しい雨",
    95: "雷雨", 96: "雷雨", 99: "強い雷雨",
}

_GATE_LOCK = threading.Lock()
_CFFI_SESSION = cffi_requests.Session(impersonate="chrome") if HAS_CFFI and cffi_requests is not None else None


def _decode_bytes(content: bytes, content_type: str = "", default_charset: str = "utf-8") -> tuple[str, str]:
    ct = (content_type or "").lower()
    head = content[:1024].decode("ascii", errors="ignore").lower()
    for enc_label, py_enc in (("euc-jp", "euc_jp"), ("utf-8", "utf-8"), ("shift_jis", "cp932"), ("sjis", "cp932")):
        if enc_label in ct or f"charset={enc_label}" in head or f'charset="{enc_label}"' in head:
            return content.decode(py_enc, errors="replace"), enc_label
    try:
        return content.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return content.decode(default_charset, errors="replace"), default_charset


def _http_get(url: str, params: Optional[dict[str, Any]] = None, headers: Optional[dict[str, str]] = None) -> tuple[int, bytes, str]:
    hdrs = {"Accept-Language": "ja,en-US;q=0.9", "Referer": f"https://{NK_HOST}/top/"}
    if headers:
        hdrs.update(headers)
    if _CFFI_SESSION is not None:
        resp = _CFFI_SESSION.get(url, params=params, headers=hdrs, timeout=TIMEOUT_SEC)
        return resp.status_code, resp.content, resp.headers.get("content-type", "")
    hdrs["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    resp = requests.get(url, params=params, headers=hdrs, timeout=TIMEOUT_SEC)
    return resp.status_code, resp.content, resp.headers.get("content-type", "")


def nk_fetch(
    url: str,
    source: str,
    label: str,
    params: Optional[dict[str, Any]] = None,
    default_charset: str = "utf-8",
    count_fn: Optional[Callable[[str], int]] = None,
) -> dict[str, Any]:
    """Single serialized gate for ALL netkeiba requests (6-8s random sleep, 403 -> 20min backoff)."""
    with _GATE_LOCK:
        gate = db.get_gate()
        now = db.now_ms()
        if gate["backoffUntil"] > now:
            end_str = dt.datetime.fromtimestamp(gate["backoffUntil"] / 1000).strftime("%H:%M:%S")
            msg = f"バックオフ中のためスキップ（終了予定 {end_str}）"
            db.add_diagnostic(source, label, status=None, ok=False, message=msg)
            return {"ok": False, "blocked": True, "status": 403, "text": "", "message": msg}

        if gate["lastAt"] > 0:
            elapsed = (now - gate["lastAt"]) / 1000.0
            wait_sec = random.uniform(6, 8) - elapsed
            if wait_sec > 0:
                time.sleep(wait_sec)
        else:
            time.sleep(random.uniform(6, 8))

        gate["lastAt"] = db.now_ms()
        db.save_gate(gate)

        try:
            status, content, ctype = _http_get(url, params=params)
        except Exception as exc:
            msg = f"通信エラー: {exc}"
            db.add_diagnostic(source, label, status=None, ok=False, message=msg)
            return {"ok": False, "blocked": False, "status": None, "text": "", "message": msg}

        if status == 403:
            gate["backoffUntil"] = db.now_ms() + BACKOFF_MS
            gate["reason"] = f"HTTP 403 ({source}: {label})"
            db.save_gate(gate)
            msg = "403のため即時停止し、20分間のバックオフに入りました"
            db.add_diagnostic(source, label, status=403, count=0, ok=False, message=msg)
            return {"ok": False, "blocked": True, "status": 403, "text": "", "message": msg}

        if status != 200:
            msg = f"HTTP {status}"
            db.add_diagnostic(source, label, status=status, count=0, ok=False, message=msg)
            return {"ok": False, "blocked": False, "status": status, "text": "", "message": msg}

        text, enc = _decode_bytes(content, ctype, default_charset=default_charset)
        cnt = count_fn(text) if count_fn else None
        ok = (cnt is None) or (cnt > 0)
        msg = "OK" if ok else "抽出0件（HTML構造要確認）"
        db.add_diagnostic(source, label, status=200, charset=enc, count=cnt, ok=ok, message=msg)
        return {"ok": True, "blocked": False, "status": 200, "text": text, "count": cnt, "message": msg}


def refresh_weather() -> dict[str, Any]:
    lats = ",".join(str(c[1]) for c in JRA_COORDS)
    lons = ",".join(str(c[2]) for c in JRA_COORDS)
    url = f"https://{OM_HOST}/v1/forecast"
    params = {
        "latitude": lats, "longitude": lons,
        "current": "temperature_2m,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": 1, "timezone": "Asia/Tokyo",
    }
    has_cache = bool(db.kv_get("weather"))
    cache_note = "（既存キャッシュ維持）" if has_cache else "（キャッシュなし・続行）"
    try:
        resp = requests.get(url, params=params, timeout=TIMEOUT_SEC)
        if resp.status_code != 200:
            suffix = "（日次上限）" if resp.status_code == 429 else ""
            msg = f"Open-Meteo HTTP {resp.status_code}{suffix}{cache_note}"
            db.add_diagnostic("open_meteo", "全10場天気", status=resp.status_code, charset="utf-8", count=0, ok=False, message=msg)
            return {"ok": False, "warning": True, "cached": has_cache, "status": resp.status_code, "message": msg}
        data = resp.json()
        items = data if isinstance(data, list) else [data]
        venues = {}
        for (name, _, _), item in zip(JRA_COORDS, items):
            cur, daily = item.get("current") or {}, item.get("daily") or {}
            code = int(cur.get("weather_code") or 0)
            venues[name] = {
                "label": WMO_LABELS.get(code, f"コード{code}"), "temp": cur.get("temperature_2m"),
                "wind": cur.get("wind_speed_10m"),
                "tempMax": (daily.get("temperature_2m_max") or [None])[0],
                "tempMin": (daily.get("temperature_2m_min") or [None])[0],
                "precipProb": (daily.get("precipitation_probability_max") or [None])[0],
            }
        db.kv_set("weather", {"fetchedAt": db.now_ms(), "venues": venues})
        db.add_diagnostic("open_meteo", "全10場天気", status=200, charset="utf-8", count=len(venues), ok=True, message="OK")
        return {"ok": True, "warning": False, "cached": False, "status": 200, "message": f"天気更新完了（{len(venues)}場）"}
    except Exception as exc:
        msg = f"天気取得エラー: {exc}{cache_note}"
        try:
            db.add_diagnostic("open_meteo", "全10場天気", status=None, ok=False, message=msg)
        except Exception:
            pass
        return {"ok": False, "warning": True, "cached": has_cache, "status": None, "message": msg}


def fetch_available_dates(anchor_ymd: str = "") -> dict[str, Any]:
    params = {"kaisai_date": anchor_ymd, "encoding": "UTF-8"}
    res = nk_fetch(
        NK_DATE_LIST_URL, "nk_date_list", "開催日一覧", params=params,
        default_charset="utf-8", count_fn=lambda h: len(parser.parse_nk_date_list(h)),
    )
    if not res["ok"]:
        return {"ok": False, "blocked": res.get("blocked", False), "dates": [], "message": res["message"]}
    return {"ok": True, "dates": parser.parse_nk_date_list(res["text"]), "message": res["message"]}


def _save_baba(target_date: str, baba_venues: dict[str, Any], rd: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Fill missing turf/dirt from race-level going if available, then persist to kv['baba'] and kv['baba:{date}']."""
    merged: dict[str, dict[str, Any]] = {
        vn: dict(vdata) for vn, vdata in (baba_venues or {}).items()
    }
    if rd is None and target_date:
        rd = db.kv_get(f"race_day:{target_date}") or db.kv_get("race_day")
    if isinstance(rd, dict) and rd.get("date") == target_date:
        for v in rd.get("venues", []):
            vn = v.get("name")
            if not vn:
                continue
            entry = merged.setdefault(
                vn,
                {"turf": None, "dirt": None, "cushion": None, "moistureTurf": None, "moistureDirt": None},
            )
            for r in v.get("races", []):
                g = r.get("going")
                s = r.get("surface")
                if not g or s not in ("芝", "ダ"):
                    continue
                key = "turf" if s == "芝" else "dirt"
                if not entry.get(key):
                    entry[key] = g
    # Keep only venues that have at least one of turf/dirt
    clean = {vn: d for vn, d in merged.items() if d.get("turf") or d.get("dirt")}
    payload = {"fetchedAt": db.now_ms(), "targetDate": target_date, "venues": clean}
    if clean:
        db.kv_set("baba", payload)
        if target_date:
            db.kv_set(f"baba:{target_date}", payload)
    return payload


def _save_race_day(rd: dict[str, Any]) -> None:
    db.kv_set("race_day", rd)
    if isinstance(rd, dict) and rd.get("date"):
        db.kv_set(f"race_day:{rd['date']}", rd)


def _get_cached_race_dates() -> list[str]:
    db.init_db()
    with db.get_conn() as conn:
        rows = conn.execute("SELECT key FROM kv WHERE key LIKE 'race_day:%'").fetchall()
    dates: list[str] = []
    for row in rows:
        d = str(row["key"])[len("race_day:"):]
        if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", d):
            dates.append(d)
    return sorted(set(dates))


def discover_and_init_race_day(pick_next: bool = False, pick_prev: bool = False) -> dict[str, Any]:
    cur_rd = db.kv_get("race_day")
    if cur_rd and isinstance(cur_rd, dict) and cur_rd.get("date"):
        _save_race_day(cur_rd)

    anchor = (cur_rd["date"].replace("-", "") if cur_rd and cur_rd.get("date") else "")
    cached_dates = _get_cached_race_dates()
    d_res = fetch_available_dates(anchor)
    if not d_res["ok"]:
        if d_res.get("blocked") or not cached_dates:
            return {"ok": False, "blocked": d_res.get("blocked", False), "message": d_res["message"]}
    dates = sorted(set((d_res.get("dates") or []) + cached_dates))
    if not dates:
        return {"ok": False, "message": "開催日が見つかりませんでした"}

    cur_date = cur_rd.get("date", "") if cur_rd else ""
    if pick_prev and cur_rd:
        earlier = [d for d in dates if d < cur_date]
        if not earlier:
            return {"ok": False, "message": "前の開催日が見つかりませんでした"}
        target_date = earlier[-1]
    elif pick_next and cur_rd:
        later = [d for d in dates if d > cur_date]
        if not later:
            msg = "次の開催日はまだ発表されていません（現在日を保持）"
            db.kv_set("banner", {"type": "info", "message": msg, "at": db.now_ms()})
            return {"ok": False, "message": msg}
        target_date = later[0]
    else:
        today = dt.datetime.now().strftime("%Y-%m-%d")
        target_date = next((d for d in dates if d >= today), dates[-1])

    cached = db.kv_get(f"race_day:{target_date}")
    if cached and isinstance(cached, dict) and cached.get("venues"):
        db.kv_set("race_day", cached)
        if pick_next or pick_prev:
            db.kv_set("banner", {"type": "info", "message": f"{target_date} の保存済みデータに切り替えました", "at": db.now_ms()})
        return {"ok": True, "message": f"{target_date} の保存済みデータに切り替えました"}

    ymd = target_date.replace("-", "")
    r_res = nk_fetch(
        NK_RACE_LIST_SUB_URL, "nk_race_list", f"{target_date} レース一覧",
        params={"kaisai_date": ymd}, default_charset="utf-8",
        count_fn=lambda h: sum(len(v["races"]) for v in parser.parse_nk_race_list_sub(h, target_date)["venues"]),
    )
    if not r_res["ok"]:
        return {"ok": False, "blocked": r_res.get("blocked", False), "message": r_res["message"]}

    parsed = parser.parse_nk_race_list_sub(r_res["text"], target_date)
    if not parsed["venues"]:
        return {"ok": False, "message": f"{target_date} のレース一覧抽出0件"}

    if cur_rd and cur_rd.get("date") == target_date:
        old_map = {
            (ov["name"], r["raceNo"]): r
            for ov in cur_rd.get("venues", [])
            for r in ov.get("races", [])
            if r.get("cardFetchedAt")
        }
        for v in parsed["venues"]:
            for i, r in enumerate(v["races"]):
                if (v["name"], r["raceNo"]) in old_map:
                    v["races"][i] = old_map[(v["name"], r["raceNo"])]

    _save_race_day({"date": target_date, "discoveredAt": db.now_ms(), "venues": parsed["venues"]})
    if parsed["babaVenues"]:
        _save_baba(target_date, parsed["babaVenues"])
    if pick_next or pick_prev:
        db.kv_set("banner", {"type": "info", "message": f"{target_date} の開催に切り替えました", "at": db.now_ms()})
    return {"ok": True, "message": f"{target_date} の開催一覧を取得しました（{len(parsed['venues'])}場）"}


def refresh_baba(target_date: Optional[str] = None) -> dict[str, Any]:
    if not target_date:
        rd = db.kv_get("race_day")
        target_date = rd.get("date") if rd else dt.datetime.now().strftime("%Y-%m-%d")
    ymd = target_date.replace("-", "")
    res = nk_fetch(NK_RACE_LIST_SUB_URL, "nk_race_list", f"{target_date} 馬場状態", params={"kaisai_date": ymd}, default_charset="utf-8")
    if not res["ok"]:
        return {"ok": False, "blocked": res.get("blocked", False), "message": res["message"]}
    parsed = parser.parse_nk_race_list_sub(res["text"], target_date)
    saved = _save_baba(target_date, parsed["babaVenues"])
    if not saved["venues"]:
        return {"ok": False, "message": "馬場状態は未発表です（当日朝の発表後に取得）"}
    return {"ok": True, "message": f"馬場状態更新完了（{len(saved['venues'])}場）"}


def refresh_race_card(venue_name: str, race_no: int) -> dict[str, Any]:
    rd = db.kv_get("race_day")
    if not rd:
        return {"ok": False, "message": "開催データが未取得です"}
    target = next((r for v in rd.get("venues", []) if v["name"] == venue_name for r in v.get("races", []) if r["raceNo"] == race_no), None)
    if not target or not target.get("raceId"):
        return {"ok": False, "message": f"{venue_name}{race_no}Rが見つかりません"}

    rid = target["raceId"]
    res = nk_fetch(
        NK_SHUTUBA_PAST_URL, "nk_shutuba_past", f"{venue_name}{race_no}R 出馬表+過去走",
        params={"race_id": rid}, default_charset="euc_jp",
        count_fn=lambda h: len(parser.parse_nk_shutuba_past(h)["horses"]),
    )
    if not res["ok"]:
        return {"ok": False, "blocked": res.get("blocked", False), "message": res["message"]}

    parsed = parser.parse_nk_shutuba_past(res["text"])
    if not parsed["horses"]:
        return {"ok": False, "message": f"{venue_name}{race_no}R 出馬表抽出0頭"}

    if parsed["surface"]: target["surface"] = parsed["surface"]
    if parsed["distance"]: target["distance"] = parsed["distance"]
    if parsed.get("raceClass"): target["raceClass"] = parsed["raceClass"]
    if parsed.get("going"): target["going"] = parsed["going"]
    target["horses"] = parsed["horses"]
    target["cardFetchedAt"] = db.now_ms()
    target["parserVersion"] = 3
    if any(h.get("odds") is not None for h in parsed["horses"]):
        target["oddsAnnounced"] = True
        target["oddsFetchedAt"] = db.now_ms()
    _save_race_day(rd)
    return {"ok": True, "message": f"{venue_name}{race_no}R 出馬表取得（{len(parsed['horses'])}頭）"}


def refresh_odds(venue_name: str, race_no: int) -> dict[str, Any]:
    rd = db.kv_get("race_day")
    if not rd:
        return {"ok": False, "message": "開催データが未取得です"}
    target = next((r for v in rd.get("venues", []) if v["name"] == venue_name for r in v.get("races", []) if r["raceNo"] == race_no), None)
    if not target or not target.get("raceId"):
        return {"ok": False, "message": f"{venue_name}{race_no}Rが見つかりません"}

    rid = target["raceId"]
    res = nk_fetch(
        NK_ODDS_API_URL, "nk_odds", f"{venue_name}{race_no}R 単勝オッズ",
        params={"pid": "api_get_jra_odds", "input": "UTF-8", "output": "json", "race_id": rid, "type": "1", "action": "init", "sort": "odds"},
        default_charset="utf-8",
        count_fn=lambda t: len(parser.parse_nk_odds_api(t)["oddsMap"]),
    )
    if not res["ok"]:
        return {"ok": False, "blocked": res.get("blocked", False), "message": res["message"]}

    parsed = parser.parse_nk_odds_api(res["text"])
    target["oddsFetchedAt"] = db.now_ms()
    target["oddsAnnounced"] = parsed["announced"]
    if parsed["announced"]:
        for h in target.get("horses", []):
            om = parsed["oddsMap"].get(h["number"])
            if om:
                h["odds"] = om["odds"]
                h["popularity"] = om["popularity"]
    _save_race_day(rd)
    return {"ok": True, "message": f"{venue_name}{race_no}R オッズ更新" + ("完了" if parsed["announced"] else "（未発表）")}


def _decode_nk_odds_json(raw_text: str) -> Optional[dict[str, Any]]:
    text = (raw_text or "").strip()
    if not text:
        return None
    m_jsonp = re.match(r"^[A-Za-z0-9_$.]+\((.*)\)\s*;?\s*$", text, re.DOTALL)
    if m_jsonp:
        text = m_jsonp.group(1)
    try:
        obj = json.loads(text)
    except Exception:
        return None
    data = obj.get("data")
    if isinstance(data, str) and data:
        try:
            raw_bytes = base64.b64decode(data)
            decompressed = None
            for wbits in (zlib.MAX_WBITS, 16 + zlib.MAX_WBITS, -zlib.MAX_WBITS):
                try:
                    decompressed = zlib.decompress(raw_bytes, wbits)
                    break
                except Exception:
                    continue
            if decompressed:
                data = json.loads(decompressed.decode("utf-8", errors="replace"))
        except Exception:
            return None
    return data if isinstance(data, dict) else None


def _parse_pair_odds_payload(raw_text: str, odds_type: str) -> dict[str, Any]:
    data = _decode_nk_odds_json(raw_text)
    if not data:
        return {}
    odds_root = data.get("odds")
    if not isinstance(odds_root, dict):
        return {}
    table = odds_root.get(str(odds_type)) or odds_root.get(int(odds_type)) or {}
    if not isinstance(table, dict):
        return {}

    out: dict[str, Any] = {}
    for k, v in table.items():
        ks = str(k).strip()
        if re.fullmatch(r"\d{4}", ks):
            a, b = int(ks[:2]), int(ks[2:4])
        elif "-" in ks:
            parts = ks.split("-")
            if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
                continue
            a, b = int(parts[0]), int(parts[1])
        else:
            continue
        if a <= 0 or b <= 0 or a == b:
            continue
        if a > b:
            a, b = b, a
        pkey = f"{a}-{b}"
        if not isinstance(v, list) or not v:
            continue

        if str(odds_type) == "4":
            try:
                val = float(str(v[0]).replace(",", "").strip())
                if val > 0:
                    out[pkey] = round(val, 1)
            except Exception:
                continue
        elif str(odds_type) == "5":
            try:
                lo = float(str(v[0]).replace(",", "").strip())
                hi_s = str(v[1]).replace(",", "").strip() if len(v) >= 2 else ""
                hi = float(hi_s) if hi_s else lo
                if lo > 0 and hi > 0:
                    if lo > hi:
                        lo, hi = hi, lo
                    out[pkey] = [round(lo, 1), round(hi, 1)]
            except Exception:
                continue
    return out


def fetch_pair_odds(race_id: str, label_prefix: str = "") -> dict[str, Any]:
    """Fetch quinella (type=4) and wide (type=5) odds serially for a single race_id."""
    rid = str(race_id or "").strip()
    if not re.fullmatch(r"\d{12}", rid):
        return {"ok": False, "message": "無効なrace_idです"}

    pfx = f"{label_prefix} " if label_prefix else f"{rid} "
    q_res = nk_fetch(
        NK_ODDS_API_URL,
        "nk_odds",
        f"{pfx}馬連オッズ",
        params={"pid": "api_get_jra_odds", "input": "UTF-8", "output": "json", "race_id": rid, "type": "4", "action": "init", "sort": "odds"},
        default_charset="utf-8",
        count_fn=lambda t: len(_parse_pair_odds_payload(t, "4")),
    )
    if not q_res["ok"]:
        return {"ok": False, "blocked": q_res.get("blocked", False), "message": q_res["message"]}
    quinella = _parse_pair_odds_payload(q_res["text"], "4")

    w_res = nk_fetch(
        NK_ODDS_API_URL,
        "nk_odds",
        f"{pfx}ワイドオッズ",
        params={"pid": "api_get_jra_odds", "input": "UTF-8", "output": "json", "race_id": rid, "type": "5", "action": "init", "sort": "odds"},
        default_charset="utf-8",
        count_fn=lambda t: len(_parse_pair_odds_payload(t, "5")),
    )
    if not w_res["ok"]:
        return {"ok": False, "blocked": w_res.get("blocked", False), "message": w_res["message"]}
    wide = _parse_pair_odds_payload(w_res["text"], "5")

    if not quinella and not wide:
        return {"ok": False, "message": f"{pfx}馬連・ワイドオッズ未発売または抽出0件"}

    pair_obj = {
        "fetched_at": dt.datetime.fromtimestamp(db.now_ms() / 1000).isoformat(),
        "quinella": quinella,
        "wide": wide,
    }
    db.kv_set(f"pair_odds:{rid}", pair_obj)
    return {
        "ok": True,
        "pair_odds": pair_obj,
        "message": f"{pfx}連系オッズ取得完了（馬連{len(quinella)}組 / ワイド{len(wide)}組）",
    }


def refresh_results_for_bias(max_races: int = 5, require_payouts: bool = False) -> dict[str, Any]:
    rd = db.kv_get("race_day")
    if not rd or not rd.get("date"):
        return {"ok": True, "fetched": 0}
    date_str = rd["date"]
    now = dt.datetime.now(JST).replace(tzinfo=None)
    if date_str > now.strftime("%Y-%m-%d"):
        return {"ok": True, "fetched": 0}

    results = db.kv_get(f"results:{date_str}", default=[])
    done_keys: set[tuple[str, int]] = set()
    for r in results:
        if len(r.get("finishes") or []) < 3:
            continue
        if require_payouts:
            p = r.get("payouts")
            if not (isinstance(p, dict) and (p.get("win") or p.get("place") or p.get("wide"))):
                continue
        done_keys.add((r["venue"], int(r["raceNo"])))
    fetched = 0

    for v in rd.get("venues", []):
        for r in v.get("races", []):
            if fetched >= max_races:
                break
            rno = int(r["raceNo"])
            if (v["name"], rno) in done_keys or not r.get("raceId"):
                continue
            st_time = r.get("startTime") or ""
            if date_str == now.strftime("%Y-%m-%d") and re.fullmatch(r"\d{2}:\d{2}", st_time):
                r_dt = dt.datetime.strptime(f"{date_str} {st_time}", "%Y-%m-%d %H:%M")
                if (now - r_dt).total_seconds() < 600:
                    continue
            res = nk_fetch(
                NK_RESULT_URL, "nk_result", f"{v['name']}{rno}R 確定結果",
                params={"race_id": r["raceId"]}, default_charset="euc_jp",
                count_fn=lambda h: len(parser.parse_nk_result(h)["finishes"]),
            )
            if res.get("blocked"):
                return {"ok": False, "blocked": True, "fetched": fetched, "message": res["message"]}
            if res["ok"]:
                parsed_res = parser.parse_nk_result(res["text"])
                fins = parsed_res["finishes"]
                payouts = parsed_res.get("payouts") or {"win": {}, "place": {}, "wide": {}}
                if len(fins) >= 3:
                    results = [x for x in results if not (x.get("venue") == v["name"] and int(x.get("raceNo") or 0) == rno)]
                    results.append(
                        {
                            "venue": v["name"],
                            "raceNo": rno,
                            "raceId": r.get("raceId"),
                            "surface": r.get("surface"),
                            "finishes": fins,
                            "payouts": payouts,
                        }
                    )
                    done_keys.add((v["name"], rno))
                    fetched += 1
    if fetched > 0:
        db.kv_set(f"results:{date_str}", results)
    return {"ok": True, "fetched": fetched}


def refresh_venue_day(venue_name: str) -> dict[str, Any]:
    rd = db.kv_get("race_day")
    v = next((x for x in (rd or {}).get("venues", []) if x["name"] == venue_name), None)
    if not v:
        return {"ok": False, "message": f"{venue_name}が見つかりません"}
    cnt = 0
    for r in v.get("races", [])[:12]:
        if not r.get("cardFetchedAt"):
            res = refresh_race_card(venue_name, r["raceNo"])
            if res.get("blocked"):
                return {"ok": False, "blocked": True, "message": res["message"]}
            if res["ok"]:
                cnt += 1
        o_res = refresh_odds(venue_name, r["raceNo"])
        if o_res.get("blocked"):
            return {"ok": False, "blocked": True, "message": o_res["message"]}
    return {"ok": True, "message": f"{venue_name}一括更新完了（新規出馬表{cnt}R）"}


def refresh_race_list_for_date(target_date: str) -> dict[str, Any]:
    """Re-fetch race list for target_date and merge any newly published venues/races while preserving cached cards."""
    ymd = target_date.replace("-", "")
    r_res = nk_fetch(
        NK_RACE_LIST_SUB_URL,
        "nk_race_list",
        f"{target_date} レース一覧再確認",
        params={"kaisai_date": ymd},
        default_charset="utf-8",
        count_fn=lambda h: sum(len(v["races"]) for v in parser.parse_nk_race_list_sub(h, target_date)["venues"]),
    )
    if not r_res["ok"]:
        return {"ok": False, "blocked": r_res.get("blocked", False), "message": r_res["message"]}

    parsed = parser.parse_nk_race_list_sub(r_res["text"], target_date)
    if not parsed["venues"]:
        return {"ok": False, "blocked": False, "message": f"{target_date} のレース一覧抽出0件"}

    cur_rd = db.kv_get("race_day")
    if cur_rd and cur_rd.get("date") == target_date:
        old_map = {
            (ov["name"], int(r["raceNo"])): r
            for ov in cur_rd.get("venues", [])
            for r in ov.get("races", [])
            if r.get("cardFetchedAt")
        }
        for v in parsed["venues"]:
            for i, r in enumerate(v["races"]):
                key = (v["name"], int(r["raceNo"]))
                if key in old_map:
                    merged = dict(old_map[key])
                    if r.get("raceId") and not merged.get("raceId"):
                        merged["raceId"] = r["raceId"]
                    if r.get("startTime") and not merged.get("startTime"):
                        merged["startTime"] = r["startTime"]
                    v["races"][i] = merged

    _save_race_day({"date": target_date, "discoveredAt": db.now_ms(), "venues": parsed["venues"]})
    if parsed["babaVenues"]:
        _save_baba(target_date, parsed["babaVenues"])
    total_races = sum(len(v["races"]) for v in parsed["venues"])
    return {"ok": True, "blocked": False, "message": f"{target_date} のレース一覧を更新しました（{len(parsed['venues'])}場 {total_races}R）"}


def refresh_all(progress_cb: Optional[Callable[[str, int, int], None]] = None) -> dict[str, Any]:
    started = time.time()
    refresh_weather()
    rd = db.kv_get("race_day")
    if not rd or not rd.get("date"):
        disc = discover_and_init_race_day(pick_next=False)
        if not disc["ok"]:
            return {"ok": False, "done": True, "message": disc["message"]}
        rd = db.kv_get("race_day")
        baba_res = refresh_baba(rd.get("date") if rd else None)
        if baba_res.get("blocked"):
            return {"ok": False, "done": True, "message": baba_res["message"]}
    else:
        redisc = refresh_race_list_for_date(rd["date"])
        if redisc.get("blocked"):
            return {"ok": False, "done": True, "message": redisc["message"]}
        rd = db.kv_get("race_day")

    card_tasks: list[tuple[str, int, str]] = []
    odds_tasks: list[tuple[str, int, str]] = []
    for v in (rd or {}).get("venues", []):
        for r in v.get("races", []):
            if (not r.get("cardFetchedAt")) or r.get("parserVersion") != 3:
                card_tasks.append((v["name"], r["raceNo"], "card"))
            odds_tasks.append((v["name"], r["raceNo"], "odds"))
    tasks = card_tasks + odds_tasks

    done = 0
    for v_name, rno, kind in tasks:
        if time.time() - started >= BULK_BUDGET_SEC:
            return {"ok": True, "done": False, "message": f"15分上限で一時停止（{done}/{len(tasks)}完了）。もう一度押すと続きを取得します。"}
        if progress_cb:
            progress_cb(f"{v_name}{rno}R {'出馬表' if kind == 'card' else 'オッズ'}", done, len(tasks))
        res = refresh_race_card(v_name, rno) if kind == "card" else refresh_odds(v_name, rno)
        if res.get("blocked"):
            return {"ok": False, "done": True, "message": res["message"]}
        done += 1

    if time.time() - started < BULK_BUDGET_SEC:
        b_res = refresh_results_for_bias(max_races=5)
        if b_res.get("blocked"):
            return {"ok": False, "done": True, "message": b_res.get("message", "403バックオフ")}

    return {"ok": True, "done": True, "message": f"一括更新完了（{done}件処理）"}


def test_jbis() -> dict[str, Any]:
    try:
        status, _, _ = _http_get(JBIS_TEST_URL, headers={"Referer": f"https://{JBIS_HOST}/"})
        msg = f"HTTP {status}"
        db.add_diagnostic("jbis", "疎通テスト", status=status, charset="utf-8", count=0, ok=(status == 200), message=msg)
        return {"ok": status == 200, "status": status, "message": msg}
    except Exception as exc:
        msg = f"通信エラー: {exc}"
        db.add_diagnostic("jbis", "疎通テスト", status=None, count=0, ok=False, message=msg)
        return {"ok": False, "status": None, "message": msg}
