"""Parsers for netkeiba (race_list_get_date_list, race_list_sub, shutuba_past, api_get_jra_odds, result)."""
from __future__ import annotations

import base64
import json
import re
import zlib
from typing import Any, Optional
from bs4 import BeautifulSoup

VENUE_CODES = {
    "01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
    "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉",
}
VENUE_NAME_TO_CODE = {v: k for k, v in VENUE_CODES.items()}
ALL_VENUES = list(VENUE_CODES.values())
ZEN2HAN = str.maketrans("０１２３４５６７８９．／－ー： ", "0123456789./--: ")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(ZEN2HAN)).strip() if text else ""


def parse_margin_sec(text: str) -> Optional[float]:
    t = norm(text)
    if not t or t in ("-", "--", "—"):
        return None
    m_p = re.search(r"\(([+-]?\d+\.\d+)\)", t)
    if m_p:
        return round(float(m_p.group(1)), 2)
    m_sec = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)", t)
    if m_sec:
        v = float(m_sec.group(1))
        return round(v, 2) if "." in t else round(abs(v) * 0.17, 2)
    for k, val in (("大差", 3.0), ("同着", 0.0), ("クビ", 0.05), ("アタマ", 0.03), ("ハナ", 0.02)):
        if k in t:
            return val
    tc = t.replace("馬身", "").replace("+", " ").strip()
    m_mix = re.search(r"(\d+)\s*[ .]?\s*(\d+)/(\d+)", tc)
    if m_mix:
        return round((float(m_mix.group(1)) + float(m_mix.group(2)) / float(m_mix.group(3))) * 0.17, 2)
    m_fr = re.search(r"(\d+)/(\d+)", tc)
    if m_fr:
        return round((float(m_fr.group(1)) / float(m_fr.group(2))) * 0.17, 2)
    m_num = re.search(r"(\d+(?:\.\d+)?)", tc)
    return round(float(m_num.group(1)) * 0.17, 2) if m_num else None


def parse_nk_date_list(html: str) -> list[str]:
    """Extract sorted YYYY-MM-DD race dates from netkeiba race_list_get_date_list.html."""
    found = set(re.findall(r"kaisai_date=(20\d{6})", html))
    return sorted(f"{d[:4]}-{d[4:6]}-{d[6:8]}" for d in found)


def parse_nk_race_list_sub(html: str, date_str: str) -> dict[str, Any]:
    """Parse netkeiba race_list_sub.html into venues (with 1R-12R raceIds) and baba conditions."""
    soup = BeautifulSoup(html, "lxml")
    venues_map: dict[str, dict[str, Any]] = {}
    baba_venues: dict[str, dict[str, Any]] = {}

    def ensure_venue(code: str) -> dict[str, Any]:
        name = VENUE_CODES.get(code, f"場{code}")
        if code not in venues_map:
            venues_map[code] = {"code": code, "name": name, "races": []}
        return venues_map[code]

    for dl in soup.find_all("dl", class_=re.compile(r"RaceList_DataList")):
        dl_text = norm(dl.get_text(" ", strip=True))
        v_name_hint = next((v for v in ALL_VENUES if v in dl_text), None)
        if v_name_hint:
            m_t = re.search(r"芝(?:\s*[\(（][A-Za-zＡ-Ｚ][\)）])?\s*[:：]\s*(良|稍重|稍|重|不良|不)", dl_text)
            m_d = re.search(r"ダ(?:ート)?(?:\s*[\(（][A-Za-zＡ-Ｚ][\)）])?\s*[:：]\s*(良|稍重|稍|重|不良|不)", dl_text)
            conv = {"良": "良", "稍重": "稍重", "稍": "稍重", "重": "重", "不良": "不良", "不": "不良"}
            turf = conv.get(m_t.group(1)) if m_t else None
            dirt = conv.get(m_d.group(1)) if m_d else None
            if turf or dirt:
                baba_venues[v_name_hint] = {
                    "turf": turf, "dirt": dirt,
                    "cushion": None, "moistureTurf": None, "moistureDirt": None,
                }

        for li in dl.find_all("li", class_=re.compile(r"RaceList_DataItem")):
            a = li.find("a", href=re.compile(r"race_id=\d{12}"))
            if not a:
                continue
            m_id = re.search(r"race_id=(\d{12})", str(a.get("href", "")))
            if not m_id:
                continue
            rid = m_id.group(1)
            code = rid[4:6]
            if code not in VENUE_CODES:
                continue
            rno = int(rid[10:12])
            txt = norm(li.get_text(" ", strip=True))
            m_time = re.search(r"(\d{1,2}:\d{2})", txt)
            st_time = m_time.group(1) if m_time else ""
            if len(st_time) == 4:
                st_time = "0" + st_time
            m_sd = re.search(r"(芝|ダ|障)\s*(\d{3,4})\s*m?", txt)
            surf = "芝" if (m_sd and m_sd.group(1) == "芝") else ("ダ" if (m_sd and m_sd.group(1) == "ダ") else None)
            dist = int(m_sd.group(2)) if m_sd else None
            title_el = li.find(class_=re.compile(r"ItemTitle"))
            title = norm(title_el.get_text(" ", strip=True)) if title_el else f"{rno}R"
            m_g = re.search(r"馬場\s*[:：]\s*(良|稍重|稍|重|不良|不)", txt)
            conv_g = {"良": "良", "稍重": "稍重", "稍": "稍重", "重": "重", "不良": "不良", "不": "不良"}
            r_going = conv_g.get(m_g.group(1)) if m_g else None
            v_obj = ensure_venue(code)
            if r_going is None and v_obj["name"] in baba_venues and surf in ("芝", "ダ"):
                r_going = baba_venues[v_obj["name"]].get("turf" if surf == "芝" else "dirt")
            if not any(r["raceNo"] == rno for r in v_obj["races"]):
                v_obj["races"].append(
                    {
                        "raceId": rid, "raceNo": rno, "startTime": st_time,
                        "title": title or f"{rno}R", "surface": surf, "distance": dist,
                        "going": r_going,
                        "cardFetchedAt": None, "oddsFetchedAt": None,
                        "oddsAnnounced": False, "horses": [],
                    }
                )

    if not venues_map:
        for a in soup.find_all("a", href=re.compile(r"race_id=\d{12}")):
            m_id = re.search(r"race_id=(\d{12})", str(a.get("href", "")))
            if not m_id:
                continue
            rid = m_id.group(1)
            code = rid[4:6]
            if code not in VENUE_CODES:
                continue
            rno = int(rid[10:12])
            txt = norm(a.get_text(" ", strip=True))
            m_time = re.search(r"(\d{1,2}:\d{2})", txt)
            m_sd = re.search(r"(芝|ダ)\s*(\d{3,4})", txt)
            v_obj = ensure_venue(code)
            if not any(r["raceNo"] == rno for r in v_obj["races"]):
                v_obj["races"].append(
                    {
                        "raceId": rid, "raceNo": rno,
                        "startTime": m_time.group(1) if m_time else "",
                        "title": txt[:30] or f"{rno}R",
                        "surface": m_sd.group(1) if m_sd else None,
                        "distance": int(m_sd.group(2)) if m_sd else None,
                        "cardFetchedAt": None, "oddsFetchedAt": None,
                        "oddsAnnounced": False, "horses": [],
                    }
                )

    venues = []
    for code in sorted(venues_map.keys()):
        v = venues_map[code]
        v["races"].sort(key=lambda r: r["raceNo"])
        venues.append(v)

    return {"date": date_str, "venues": venues, "babaVenues": baba_venues}


def _parse_nk_past_td(td: Any) -> Optional[dict[str, Any]]:
    """Parse one netkeiba td.Past cell from shutuba_past.html."""
    full = norm(td.get_text(" ", strip=True))
    if len(full) < 6 or ("前走" in full and "着" not in full):
        return None

    finish = None
    num_el = td.find(class_=re.compile(r"\bNum\b"))
    if num_el:
        m_f = re.search(r"\d+", norm(num_el.get_text()))
        if m_f:
            finish = int(m_f.group(0))
    if finish is None:
        m_f2 = re.search(r"(?:^|\s)(\d{1,2})着", full)
        if m_f2:
            finish = int(m_f2.group(1))
    if finish is None:
        return None

    date_str = ""
    m_dt = re.search(r"(20\d{2})[./-](\d{1,2})[./-](\d{1,2})", full)
    if m_dt:
        date_str = f"{m_dt.group(1)}-{int(m_dt.group(2)):02d}-{int(m_dt.group(3)):02d}"

    venue = next((v for v in ALL_VENUES if v in full), "")
    m_sd = re.search(r"(芝|ダ)\s*(\d{3,4})", full)
    surface = m_sd.group(1) if m_sd else None
    distance = int(m_sd.group(2)) if m_sd else None

    m_fld = re.search(r"(\d{1,2})頭", full)
    field_size = int(m_fld.group(1)) if m_fld else 16
    m_pop = re.search(r"(\d{1,2})番?人", full)
    popularity = int(m_pop.group(1)) if m_pop else None

    d2 = td.find(class_=re.compile(r"Data02"))
    race_name = norm(d2.get_text(" ", strip=True)) if d2 else ""

    d5 = td.find(class_=re.compile(r"Data05"))
    d5_txt = norm(d5.get_text(" ", strip=True)) if d5 else full
    m_go = re.search(r"(?:^|\s)(良|稍重|稍|重|不良|不)(?:\s|$)", d5_txt)
    going = {"稍": "稍重", "不": "不良"}.get(m_go.group(1), m_go.group(1)) if m_go else None

    c4, last3f, last3f_rank = None, None, None
    d6 = td.find(class_=re.compile(r"Data06"))
    d6_txt = norm(d6.get_text(" ", strip=True)) if d6 else ""
    if d6_txt:
        m_c4 = re.search(r"\b(\d{1,2}(?:-\d{1,2})+)\b", d6_txt)
        if m_c4:
            c4 = int(m_c4.group(1).split("-")[-1])
        m_l3 = re.search(r"\((\d{2}\.\d)\)", d6_txt) or re.search(r"\b(\d{2}\.\d)\b", d6_txt)
        if m_l3:
            v3 = float(m_l3.group(1))
            if 30.0 <= v3 <= 45.0:
                last3f = v3
        if d6:
            d6_cls = " ".join(" ".join(el.get("class") or []) for el in [d6, *d6.find_all(True)])
            if "BgOrange" in d6_cls or re.search(r"\b(?:Rank|Last3f|Agari)1\b", d6_cls):
                last3f_rank = 1
            elif "BgBlue" in d6_cls or re.search(r"\b(?:Rank|Last3f|Agari)2\b", d6_cls):
                last3f_rank = 2
            elif "BgYellow" in d6_cls or re.search(r"\b(?:Rank|Last3f|Agari)3\b", d6_cls):
                last3f_rank = 3
            else:
                m_l3r = re.search(r"上(?:が)?り\s*(\d+)\s*位", d6_txt)
                if m_l3r:
                    last3f_rank = int(m_l3r.group(1))

    margin_sec = None
    d7 = td.find(class_=re.compile(r"Data07"))
    if d7:
        margin_sec = parse_margin_sec(d7.get_text(" ", strip=True))
    if margin_sec is None:
        for m_m in re.finditer(r"\(([+-]?\d+\.\d+)\)", full):
            v_m = float(m_m.group(1))
            if abs(v_m) < 15.0:
                margin_sec = round(v_m, 2)
                break
    if margin_sec is None:
        margin_sec = 0.0 if finish == 1 else 0.5

    jockey = ""
    prev_weight = None
    d3 = td.find(class_=re.compile(r"Data03"))
    if d3:
        d3_txt = norm(d3.get_text(" ", strip=True))
        m_jk = re.search(r"([一-龥ァ-ヶー]{2,6})\s*(\d{2}(?:\.\d)?)", d3_txt)
        if m_jk:
            jockey = m_jk.group(1)
            wt_v = float(m_jk.group(2))
            if 45.0 <= wt_v <= 65.0:
                prev_weight = wt_v
    if not jockey:
        m_jk2 = re.search(r"([一-龥ァ-ヶー]{2,6})\s*(\d{2}\.\d)", full)
        if m_jk2:
            jockey = m_jk2.group(1)
            if prev_weight is None:
                wt_v = float(m_jk2.group(2))
                if 45.0 <= wt_v <= 65.0:
                    prev_weight = wt_v

    return {
        "date": date_str, "venue": venue, "raceName": race_name,
        "surface": surface, "distance": distance, "going": going,
        "finish": finish, "fieldSize": field_size, "marginSec": margin_sec,
        "c4": c4, "last3f": last3f, "last3fRank": last3f_rank,
        "jockey": jockey, "weight": prev_weight, "popularity": popularity,
    }


def parse_nk_shutuba_past(html: str) -> dict[str, Any]:
    """Parse netkeiba shutuba_past.html (race card + up to 4 past runs)."""
    soup = BeautifulSoup(html, "lxml")
    rd1 = soup.find(class_=re.compile(r"RaceData01"))
    rd1_txt = norm(rd1.get_text(" ", strip=True)) if rd1 else norm(soup.get_text(" ", strip=True)[:800])
    rd2 = soup.find(class_=re.compile(r"RaceData02"))
    race_class = norm(rd2.get_text(" ", strip=True)) if rd2 else ""

    m_sd = re.search(r"(芝|ダ)\s*(\d{3,4})\s*m", rd1_txt)
    surface = m_sd.group(1) if m_sd else None
    distance = int(m_sd.group(2)) if m_sd else None
    m_baba = re.search(r"馬場[:：]\s*(良|稍重|稍|重|不良|不)", rd1_txt)
    baba_cond = {"稍": "稍重", "不": "不良"}.get(m_baba.group(1), m_baba.group(1)) if m_baba else None

    horses: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    for tr in soup.find_all("tr", class_=re.compile(r"HorseList")):
        if "Cancel" in " ".join(tr.get("class") or []):
            continue
        tds = tr.find_all("td")
        if len(tds) < 4:
            continue

        frame, number = None, None
        waku_el = tr.find("td", class_=re.compile(r"Waku"))
        uma_el = tr.find("td", class_=re.compile(r"Umaban"))
        if waku_el:
            m_f = re.search(r"\d+", norm(waku_el.get_text()))
            frame = int(m_f.group(0)) if m_f else None
        if uma_el:
            m_n = re.search(r"\d+", norm(uma_el.get_text()))
            number = int(m_n.group(0)) if m_n else None
        if number is None:
            m0 = re.search(r"\d+", norm(tds[0].get_text()))
            m1 = re.search(r"\d+", norm(tds[1].get_text()))
            if frame is None and m0:
                frame = int(m0.group(0))
            if m1:
                number = int(m1.group(0))
        if number is None or number in seen_numbers:
            continue

        name_a = tr.select_one(".Horse02 a, .HorseName a, a[href*='/horse/']")
        name = norm(name_a.get_text()) if name_a else ""
        if not name:
            continue
        seen_numbers.add(number)

        row_txt = norm(tr.get_text(" ", strip=True))
        m_sa = re.search(r"([牡牝セ]\d+)", row_txt)
        sex_age = m_sa.group(1) if m_sa else ""

        jk_a = tr.select_one("a[href*='/jockey/']")
        jockey = norm(jk_a.get_text()) if jk_a else ""
        tr_a = tr.select_one("a[href*='/trainer/']")
        trainer = norm(tr_a.get_text()) if tr_a else ""

        jk_td = tr.find("td", class_=re.compile(r"Jockey"))
        wt_src = norm(jk_td.get_text(" ", strip=True)) if jk_td else row_txt
        m_wt = re.search(r"(\d{2}\.\d)", wt_src)
        wt_val = float(m_wt.group(1)) if m_wt else None
        weight = wt_val if (wt_val is not None and 45.0 <= wt_val <= 65.0) else None

        odds, popularity = None, None
        pop_el = tr.find(class_=re.compile(r"Popular|Odds"))
        if pop_el:
            pt = norm(pop_el.get_text(" ", strip=True))
            m_o = re.search(r"(\d+\.\d+)", pt)
            m_p = re.search(r"(\d+)番?人気|\((\d+)\)", pt)
            if m_o:
                odds = float(m_o.group(1))
            if m_p:
                popularity = int(m_p.group(1) or m_p.group(2))

        past_runs: list[dict[str, Any]] = []
        for ptd in tr.find_all("td", class_=re.compile(r"\bPast\b"))[:5]:
            pr = _parse_nk_past_td(ptd)
            if pr:
                past_runs.append(pr)

        horses.append(
            {
                "frame": frame, "number": number, "name": name,
                "sexAge": sex_age, "weight": weight, "jockey": jockey, "trainer": trainer,
                "odds": odds, "popularity": popularity, "pastRuns": past_runs[:5],
            }
        )

    return {"surface": surface, "distance": distance, "baba": baba_cond, "going": baba_cond, "raceClass": race_class, "horses": horses}


def parse_nk_odds_api(raw_text: str) -> dict[str, Any]:
    """Parse netkeiba api_get_jra_odds.html JSON/JSONP response (plain or base64+zlib compressed)."""
    text = raw_text.strip()
    if not text:
        return {"announced": False, "oddsMap": {}}
    m_jsonp = re.match(r"^[A-Za-z0-9_$.]+\((.*)\)\s*;?\s*$", text, re.DOTALL)
    if m_jsonp:
        text = m_jsonp.group(1)
    try:
        obj = json.loads(text)
    except Exception:
        return {"announced": False, "oddsMap": {}}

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
            return {"announced": False, "oddsMap": {}}

    if not isinstance(data, dict):
        return {"announced": False, "oddsMap": {}}

    odds_root = data.get("odds")
    if not isinstance(odds_root, dict):
        return {"announced": False, "oddsMap": {}}
    win_odds = odds_root.get("1") or odds_root.get(1) or {}
    if not isinstance(win_odds, dict):
        return {"announced": False, "oddsMap": {}}

    odds_map: dict[int, dict[str, Any]] = {}
    for k, v in win_odds.items():
        if not str(k).isdigit() or not isinstance(v, list) or not v:
            continue
        num = int(k)
        raw_o = str(v[0]).replace(",", "").strip()
        try:
            val = float(raw_o)
            if val <= 0:
                continue
        except Exception:
            continue
        pop = int(str(v[2]).strip()) if (len(v) >= 3 and str(v[2]).strip().isdigit()) else None
        odds_map[num] = {"odds": val, "popularity": pop}

    if odds_map and any(x["popularity"] is None for x in odds_map.values()):
        for rk, (_, info) in enumerate(sorted(odds_map.items(), key=lambda kv: kv[1]["odds"]), 1):
            if info["popularity"] is None:
                info["popularity"] = rk

    return {"announced": len(odds_map) > 0, "oddsMap": odds_map}


def _extract_payout_yens(td: Any) -> list[int]:
    if td is None:
        return []
    text = td.get_text("\n", strip=True)
    yens: list[int] = []
    for m in re.finditer(r"([\d,]+)\s*円", text):
        try:
            yens.append(int(m.group(1).replace(",", "")))
        except Exception:
            pass
    if yens:
        return yens
    for line in text.splitlines():
        m = re.search(r"[\d,]+", line)
        if m:
            try:
                yens.append(int(m.group(0).replace(",", "")))
            except Exception:
                pass
    return yens


def _extract_single_numbers(td: Any) -> list[int]:
    if td is None:
        return []
    nums: list[int] = []
    # race.netkeiba.com: <div><span>4</span></div> per horse
    divs = td.find_all("div", recursive=False)
    if divs:
        for d in divs:
            m = re.search(r"\d+", norm(d.get_text(" ", strip=True)))
            if m:
                nums.append(int(m.group(0)))
        if nums:
            return nums
    # Fallback: split by <br> or newlines
    text = td.get_text("\n", strip=True)
    for line in text.splitlines():
        m = re.search(r"\d+", norm(line))
        if m:
            nums.append(int(m.group(0)))
    return nums


def _extract_pair_numbers(td: Any) -> list[tuple[int, int]]:
    if td is None:
        return []
    pairs: list[tuple[int, int]] = []
    # race.netkeiba.com: one <ul> per wide combination
    uls = td.find_all("ul")
    if uls:
        for ul in uls:
            ns = [int(x) for x in re.findall(r"\d+", norm(ul.get_text(" ", strip=True)))]
            if len(ns) >= 2:
                a, b = sorted(ns[:2])
                pairs.append((a, b))
        if pairs:
            return pairs
    # Fallback: <br>-separated lines such as "2 - 4"
    for br in td.find_all("br"):
        br.replace_with("\n")
    text = td.get_text("", strip=False)
    for line in text.splitlines():
        ns = [int(x) for x in re.findall(r"\d+", norm(line))]
        if len(ns) >= 2:
            a, b = sorted(ns[:2])
            pairs.append((a, b))
    return pairs


def _parse_nk_payouts(soup: BeautifulSoup) -> dict[str, dict[str, int]]:
    payouts: dict[str, dict[str, int]] = {"win": {}, "place": {}, "wide": {}}
    tables = soup.select("table.Payout_Detail_Table, table.pay_table_01")
    for tb in tables:
        for tr in tb.find_all("tr"):
            th = tr.find("th")
            if not th:
                continue
            label = norm(th.get_text(" ", strip=True))
            classes = " ".join(tr.get("class") or [])
            res_td = tr.find("td", class_=re.compile(r"Result"))
            pay_td = tr.find("td", class_=re.compile(r"Payout"))
            if res_td is None or pay_td is None:
                tds = tr.find_all("td")
                if len(tds) >= 2:
                    res_td = res_td or tds[0]
                    pay_td = pay_td or tds[1]
            if res_td is None or pay_td is None:
                continue

            if "Tansho" in classes or "単勝" in label:
                nums = _extract_single_numbers(res_td)
                yens = _extract_payout_yens(pay_td)
                for n, y in zip(nums, yens):
                    payouts["win"][str(n)] = y
            elif "Fukusho" in classes or "複勝" in label:
                nums = _extract_single_numbers(res_td)
                yens = _extract_payout_yens(pay_td)
                for n, y in zip(nums, yens):
                    payouts["place"][str(n)] = y
            elif "Wide" in classes or "ワイド" in label:
                pairs = _extract_pair_numbers(res_td)
                yens = _extract_payout_yens(pay_td)
                for (a, b), y in zip(pairs, yens):
                    payouts["wide"][f"{a}-{b}"] = y
    return payouts


def parse_nk_result(html: str) -> dict[str, Any]:
    """Parse netkeiba result.html for leak-free same-day bias and confirmed payouts."""
    soup = BeautifulSoup(html, "lxml")
    finishes: list[dict[str, Any]] = []
    for tr in soup.select("table.RaceTable01 tr.HorseList, table.ResultTable01 tr"):
        rank_el = tr.find(class_=re.compile(r"\bRank\b"))
        if not rank_el:
            continue
        m_fin = re.fullmatch(r"\d+", norm(rank_el.get_text()))
        if not m_fin:
            continue
        finish = int(m_fin.group(0))
        tds = tr.find_all("td")
        waku_el = tr.find("td", class_=re.compile(r"Waku"))
        uma_el = tr.find("td", class_=re.compile(r"Umaban"))
        frame = int(re.search(r"\d+", norm(waku_el.get_text())).group(0)) if (waku_el and re.search(r"\d+", norm(waku_el.get_text()))) else None
        number = int(re.search(r"\d+", norm(uma_el.get_text())).group(0)) if (uma_el and re.search(r"\d+", norm(uma_el.get_text()))) else None
        if number is None and len(tds) >= 3:
            m_n = re.search(r"\d+", norm(tds[2].get_text()))
            number = int(m_n.group(0)) if m_n else None
        if number is None:
            continue
        name_el = (
            tr.select_one("span.Horse_Name a, span.Horse_Name, td.Horse_Info a, td.Horse_Name a")
            or tr.find("a", href=re.compile(r"/horse/\d+"))
        )
        horse_name = norm(name_el.get_text()) if name_el else ""
        pop_el = tr.find(class_=re.compile(r"OddsPeople"))
        m_p = re.search(r"\d+", norm(pop_el.get_text())) if pop_el else None
        pass_el = tr.find(class_=re.compile(r"PassageRate|Passing"))
        c4_res = None
        if pass_el:
            m_c4r = re.search(r"(\d{1,2}(?:-\d{1,2})*)", norm(pass_el.get_text()))
            if m_c4r:
                c4_res = int(m_c4r.group(1).split("-")[-1])
        finishes.append(
            {
                "finish": finish,
                "frame": frame,
                "number": number,
                "name": horse_name,
                "popularity": int(m_p.group(0)) if m_p else None,
                "c4": c4_res,
            }
        )
    payouts = _parse_nk_payouts(soup)
    return {"finishes": finishes, "payouts": payouts}


def inspect_html_compact(html: str, max_tables: int = 2) -> str:
    soup = BeautifulSoup(html, "lxml")
    lines = [f"TITLE: {norm(soup.title.get_text()) if soup.title else '(none)'}"]
    rids = list(dict.fromkeys(re.findall(r"race_id=(\d{12})", html)))
    lines.append(f"race_id count: {len(rids)} sample={rids[:5]}")
    hrows = soup.find_all("tr", class_=re.compile(r"HorseList"))
    lines.append(f"tr.HorseList count: {len(hrows)}")
    for i, tr in enumerate(hrows[:2]):
        cells = [norm(c.get_text(" ", strip=True))[:28] for c in tr.find_all(["th", "td"])]
        lines.append(f"  HorseList[{i}]: {cells[:9]}")
    if not hrows:
        tables = soup.find_all("table")
        lines.append(f"TABLE count: {len(tables)}")
        for ti, tb in enumerate(tables[:max_tables]):
            for ri, tr in enumerate(tb.find_all("tr")[:3]):
                lines.append(f"  T{ti}.r{ri}: {[norm(c.get_text(' ', strip=True))[:24] for c in tr.find_all(['th', 'td'])][:8]}")
    return "\n".join(lines)
