"""TRACK EDGE - JRA Dashboard (Streamlit local / netkeiba edition)."""
from __future__ import annotations

import datetime as dt
from typing import Any, Optional
import streamlit as st
import compute, db, fetcher, parser

st.set_page_config(page_title="TRACK EDGE", page_icon="🏇", layout="centered", initial_sidebar_state="collapsed")

st.markdown(
    """
    <style>
    :root {
        --bg:#0a0a0b; --surface:#17181d; --surface2:#1f2026;
        --accent:#d4af37; --on-accent:#171300; --text:#ececf1;
        --dim:#9a9aa5; --border:#26272e; --red:#e5484d; --blue:#4a9eff;
    }
    html, body, [data-testid="stAppViewContainer"], .stApp { background:var(--bg)!important; color:var(--text)!important; color-scheme:dark; }
    [data-testid="stHeader"] { display: none !important; }
    [data-testid="stToolbar"] { visibility: hidden !important; }
    .block-container { max-width:768px!important; padding-top:1.2rem!important; padding-bottom:3rem!important; }
    .te-card { background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:14px; margin-bottom:10px; }
    .te-warn { background:#221215; border:1px solid var(--red); border-radius:10px; padding:10px 14px; margin-bottom:10px; color:#ff9a9e; font-size:.9rem; }
    .te-info { background:var(--surface2); border:1px solid var(--accent); border-radius:10px; padding:10px 14px; margin-bottom:10px; font-size:.88rem; }
    .te-badge { display:inline-block; padding:2px 7px; border-radius:6px; font-size:.75rem; font-weight:700; margin-right:4px; }
    .te-edge-S { background:#d4af37; color:#171300; } .te-edge-A { background:#b58d22; color:#171300; }
    .te-edge-B { background:#2c2e38; color:#ececf1; } .te-edge-C { background:#202128; color:#9a9aa5; } .te-edge-D { background:#18191e; color:#6e6e78; }
    .te-red-b { background:rgba(229,72,77,.2); color:#ff6b70; border:1px solid #e5484d; }
    .te-blue-b { background:rgba(74,158,255,.2); color:#7cb8ff; border:1px solid #4a9eff; }
    .te-gold-b { background:rgba(212,175,55,.2); color:#f0cf65; border:1px solid #d4af37; }
    .te-dim { color:var(--dim); font-size:.82rem; } .te-gold { color:var(--accent); font-weight:700; } .te-red { color:var(--red); font-weight:700; }
    .te-grid3 { display:grid; grid-template-columns:repeat(3,1fr); gap:8px; margin-bottom:12px; }
    .te-box { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:10px; text-align:center; }
    .te-row { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:10px 12px; margin-bottom:6px; }
    .stButton>button { min-height:36px!important; border-radius:8px!important; border:1px solid var(--border)!important; background:var(--surface2)!important; color:var(--text)!important; font-weight:600!important; }
    .stButton>button[kind="primary"] { background:var(--accent)!important; color:var(--on-accent)!important; border:none!important; }
    .stTabs [data-baseweb="tab-list"] { gap:4px; background:var(--surface); padding:4px; border-radius:10px; border:1px solid var(--border); }
    .stTabs [data-baseweb="tab"] { flex:1; justify-content:center; color:var(--dim)!important; }
    .stTabs [aria-selected="true"] { color:var(--accent)!important; font-weight:700!important; }
    h1, h2, h3, [data-testid="stRadio"] label, [data-testid="stRadio"] label p, [data-testid="stCaptionContainer"] {
        color: var(--text) !important;
    }
    .stButton>button p { color: var(--text) !important; }
    .stButton>button[kind="primary"] p { color: var(--on-accent) !important; font-weight: 700 !important; }
    </style>
    """,
    unsafe_allow_html=True,
)


def fmt_ts(ms: Optional[int]) -> str:
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S") if ms else "未取得"


def fmt_date_jp(date_str: Optional[str]) -> str:
    if not date_str:
        return "開催未取得"
    try:
        d = dt.datetime.strptime(date_str, "%Y-%m-%d")
        return f"{d.month}/{d.day}({'月火水木金土日'[d.weekday()]})の開催"
    except Exception:
        return date_str


def load_state() -> dict[str, Any]:
    db.init_db()
    rd = db.kv_get("race_day")
    results = db.kv_get(f"results:{rd['date']}", default=[]) if rd and rd.get("date") else []
    c = compute.compute_day(rd, results)
    return {
        **c, "weather": db.kv_get("weather"), "baba": db.kv_get("baba"),
        "gate": db.get_gate(), "banner": db.kv_get("banner"),
        "diagnostics": db.get_recent_diagnostics(40), "sourceSummaries": db.get_source_summaries(),
    }


def render_header(state: dict[str, Any]) -> None:
    rd = state["raceDay"]
    v_txt = "・".join(v["name"] for v in rd["venues"]) if rd and rd.get("venues") else "手動で取得してください"
    c1, c2, c3 = st.columns([2.2, 1.1, 1.3])
    with c1:
        st.markdown(f"### {fmt_date_jp(rd['date'] if rd else None)}")
        st.markdown(f"<div class='te-dim'>{v_txt}</div>", unsafe_allow_html=True)
    with c2:
        if st.button("次の開催日へ", use_container_width=True):
            st.session_state["last_msg"] = fetcher.discover_and_init_race_day(pick_next=True)["message"]
            st.rerun()
    with c3:
        if st.button("全レース全情報更新", type="primary", use_container_width=True):
            prog = st.progress(0.0, text="一括更新中...")
            res = fetcher.refresh_all(progress_cb=lambda l, d, t: prog.progress(min(1.0, d / max(1, t)), text=f"{l} ({d}/{t})"))
            prog.empty()
            st.session_state["last_msg"] = res["message"]
            st.rerun()
    gate = state["gate"]
    if gate["backoffUntil"] > db.now_ms():
        st.markdown(f"<div class='te-warn'>⛔ 403バックオフ中（終了予定 {fmt_ts(gate['backoffUntil'])}）: {gate.get('reason','')}</div>", unsafe_allow_html=True)
    if state.get("banner") and state["banner"].get("message"):
        st.markdown(f"<div class='te-info'>ℹ️ {state['banner']['message']}</div>", unsafe_allow_html=True)
    if st.session_state.get("last_msg"):
        st.caption(f"直近の結果: {st.session_state['last_msg']}")


def render_tab_races(state: dict[str, Any]) -> None:
    rd, s = state["raceDay"], state["summary"]
    if not rd or not rd.get("venues"):
        st.markdown("<div class='te-card'><b>レース情報はまだ取得していません</b><div class='te-dim' style='margin-top:6px;'>更新は手動のみです。「全レース全情報更新」を押すと netkeiba から出馬表・過去4走・オッズを取得します（直列・6〜8秒ランダム間隔、403時は20分バックオフ）。</div></div>", unsafe_allow_html=True)
        if st.button("全レース全情報更新 ", type="primary"):
            st.session_state["last_msg"] = fetcher.refresh_all()["message"]
            st.rerun()
        return

    dc = len(s["dangerousList"])
    st.markdown(
        f"<div class='te-grid3'>"
        f"<div class='te-box'><div class='te-dim'>コース適性 S/A</div><b>{s['courseS']} / {s['courseA']}頭</b></div>"
        f"<div class='te-box'><div class='te-dim'>騎手評価 S/E</div><b>{s['jockeyS']} / {s['jockeyE']}頭</b></div>"
        f"<div class='te-box'><div class='te-dim'>危険な人気馬</div><span class='te-red'>{dc}頭</span></div></div>",
        unsafe_allow_html=True,
    )
    if dc > 0:
        d_txt = " / ".join(f"{d['venue']}{d['raceNo']}R {d['number']}.{d['name']}({d['popularity']}人気)" for d in s["dangerousList"][:8])
        st.markdown(f"<div class='te-warn'>⚠️ 危険な人気馬: {d_txt}</div>", unsafe_allow_html=True)

    v_name = st.radio("開催場", [v["name"] for v in rd["venues"]], horizontal=True, label_visibility="collapsed")
    venue = next(v for v in rd["venues"] if v["name"] == v_name)
    races = venue.get("races", [])
    if not races:
        st.info("レース一覧が未取得です。")
        return
    r_idx = st.selectbox("レース", range(len(races)), format_func=lambda i: f"{races[i]['raceNo']}R {races[i].get('startTime','')}" + ("" if races[i].get("cardFetchedAt") else " (未)"), label_visibility="collapsed")
    race = races[r_idx]
    sort_mode = st.radio("並び替え", ["馬番順", "EV順", "人気順", "コース適性順", "騎手順"], horizontal=True, label_visibility="collapsed")

    bias_b = "<span class='te-badge te-gold-b'>当日バイアス反映済み</span>" if race.get("biasApplied") else "<span class='te-dim'>当日バイアス未反映</span>"
    st.markdown(
        f"<div class='te-card'><div style='display:flex;justify-content:space-between;'>"
        f"<b>{v_name} {race['raceNo']}R {race.get('title','')}</b>"
        f"<span class='te-gold'>{race.get('startTime','')} / {race.get('surface') or '?'}{race.get('distance') or '?'}m</span></div>"
        f"<div class='te-dim' style='margin-top:4px;'>出馬表:{fmt_ts(race.get('cardFetchedAt'))} / オッズ:{fmt_ts(race.get('oddsFetchedAt'))} {bias_b}</div></div>",
        unsafe_allow_html=True,
    )
    b1, b2 = st.columns(2)
    with b1:
        if not race.get("cardFetchedAt"):
            if st.button("出馬表を取得", key=f"c_{v_name}_{race['raceNo']}", use_container_width=True):
                st.session_state["last_msg"] = fetcher.refresh_race_card(v_name, race["raceNo"])["message"]
                st.rerun()
        else:
            st.caption("出馬表取得済み（キャッシュ保持）")
    with b2:
        if st.button("オッズのみ更新", key=f"o_{v_name}_{race['raceNo']}", use_container_width=True):
            st.session_state["last_msg"] = fetcher.refresh_odds(v_name, race["raceNo"])["message"]
            st.rerun()

    horses = list(race.get("horses") or [])
    if not horses:
        st.info("出馬表は未取得です。")
        return
    if sort_mode == "EV順": horses.sort(key=lambda h: h["ev"] if h["ev"] is not None else -1.0, reverse=True)
    elif sort_mode == "人気順": horses.sort(key=lambda h: h["popularity"] if h["popularity"] is not None else 999)
    elif sort_mode == "コース適性順": horses.sort(key=lambda h: h["courseScore"] if h["courseScore"] is not None else -1.0, reverse=True)
    elif sort_mode == "騎手順": horses.sort(key=lambda h: h["jockeyScore"] if h["jockeyScore"] is not None else -1.0, reverse=True)
    else: horses.sort(key=lambda h: h.get("number") or 99)

    for h in horses:
        eg = h.get("edgeGrade")
        edge_h = f"<span class='te-badge te-edge-{eg}'>EDGE {eg} {h['index']}</span>" if eg else "<span class='te-dim'>指数なし</span>"
        sign_h = ("<span class='te-badge te-red-b'>危険な人気馬</span>" if h.get("dangerous") else "") + ("<span class='te-badge te-gold-b'>穴サイン</span>" if h.get("hole") else "")
        odds_h = f"単勝 <b>{h['odds']:.1f}</b> ({h.get('popularity') or '-'}人気)" if (race.get("oddsAnnounced") and h.get("odds") is not None) else "<span class='te-gold'>未発表</span>"
        ev = h.get("ev")
        ev_h = f"EV <span class='{'te-gold' if ev >= 1.0 else ''}'>{ev:.2f}</span>" if ev is not None else "<span class='te-dim'>EV -</span>"
        c_h = f"<span class='te-badge te-red-b'>コース {h['courseGrade']} (×{h['courseScore']:.2f})</span>" if h.get("courseGrade") else "<span class='te-dim'>コース:データ不足</span>"
        j_h = f"<span class='te-badge te-blue-b'>騎手 {h['jockeyGrade']} (×{h['jockeyScore']:.2f})</span>" if h.get("jockeyGrade") else "<span class='te-dim'>騎手:データ不足</span>"
        ai_p = f"{h['aiWinRate']*100:.1f}%" if h.get("aiWinRate") is not None else "-"
        st.markdown(
            f"<div class='te-row'>"
            f"<div style='display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px;'>"
            f"<div><span class='te-gold'>{h['number']:02d}</span> <b>{h['name']}</b> {sign_h} <span class='te-dim'>{h.get('jockey','')} {h.get('weight') or ''} {h.get('sexAge','')}</span></div>"
            f"<div>{edge_h} <span class='te-dim'>AI勝率 {ai_p}</span></div></div>"
            f"<div style='display:flex;justify-content:space-between;margin-top:6px;flex-wrap:wrap;font-size:.86rem;'>"
            f"<div>{odds_h} | {ev_h}</div><div>{c_h} {j_h}</div></div></div>",
            unsafe_allow_html=True,
        )
        with st.expander(f"過去走・詳細（{h['number']}番 {h['name']}）"):
            prs = h.get("pastRuns") or []
            if not prs:
                st.caption("過去走データなし（指数は算出しません）")
            else:
                for pr in prs[:4]:
                    st.caption(f"{pr.get('date','')} {pr.get('venue','')} {pr.get('surface') or ''}{pr.get('distance') or ''}m | {pr.get('finish')}着/{pr.get('fieldSize')}頭 ({pr.get('popularity') or '-'}人気) 着差{pr.get('marginSec')}s")
                st.caption(f"指数 = 0.55×prior({h.get('prior')}) + 0.30×opp({h.get('opp')}) + 0.15×bias({h.get('biasValue')})")
    st.caption("※ コース適性・騎手評価はこのサイト独自の計算であり、Eval Sign の公式 TrackSign / JockeySign ではありません。サンプル不足時は「データ不足」と表示します。")


def render_tab_value(state: dict[str, Any]) -> None:
    rd, s, vhs = state["raceDay"], state["summary"], state["valueHorses"]
    if rd and rd.get("venues"):
        st.markdown("#### 1日分一気に取得（未取得最大12R + オッズ）")
        for col, v in zip(st.columns(len(rd["venues"])), rd["venues"]):
            with col:
                if st.button(f"{v['name']}を一括取得", key=f"vd_{v['name']}", use_container_width=True):
                    st.session_state["last_msg"] = fetcher.refresh_venue_day(v["name"])["message"]
                    st.rerun()
    if s and s.get("unannouncedRaces", 0) > 0:
        st.markdown(f"<div class='te-info'>ℹ️ オッズ未発表レースが {s['unannouncedRaces']}R あります（EVなし）。</div>", unsafe_allow_html=True)
    if not vhs:
        st.markdown("<div class='te-card'><b>EVを計算できる馬がいません</b><div class='te-dim'>出馬表と単勝オッズを取得するとEV降順に表示します。</div></div>", unsafe_allow_html=True)
        return
    for it in vhs[:50]:
        hole_h = "<span class='te-badge te-gold-b'>穴サイン</span>" if it.get("hole") else ""
        st.markdown(
            f"<div class='te-row'><div style='display:flex;justify-content:space-between;'>"
            f"<div><span class='te-dim'>{it['venue']}{it['raceNo']}R {it['startTime']}</span> <b>{it['number']:02d} {it['name']}</b> {hole_h}</div>"
            f"<div class='{'te-gold' if it['ev']>=1.0 else ''}'>EV {it['ev']:.2f}</div></div>"
            f"<div class='te-dim' style='margin-top:4px;'>騎手:{it['jockey']} | {it.get('popularity') or '-'}人気 | 単勝{it['odds']:.1f} | AI勝率{it['aiWinRate']*100:.1f}%</div></div>",
            unsafe_allow_html=True,
        )


def render_tab_weather(state: dict[str, Any]) -> None:
    w_snap, b_snap, rd = state.get("weather"), state.get("baba"), state.get("raceDay")
    t_date = rd.get("date") if rd else None
    c1, c2 = st.columns(2)
    with c1:
        if st.button("天気を更新", use_container_width=True):
            st.session_state["last_msg"] = fetcher.refresh_weather()["message"]
            st.rerun()
        st.caption(f"天気取得: {fmt_ts(w_snap.get('fetchedAt') if w_snap else None)}")
    with c2:
        if st.button("馬場情報を更新", use_container_width=True):
            st.session_state["last_msg"] = fetcher.refresh_baba(t_date)["message"]
            st.rerun()
        st.caption(f"馬場取得: {fmt_ts(b_snap.get('fetchedAt') if b_snap else None)}")

    wv = (w_snap or {}).get("venues", {})
    bv = (b_snap or {}).get("venues", {}) if (b_snap and (not t_date or b_snap.get("targetDate") == t_date)) else {}
    for i in range(0, len(parser.ALL_VENUES), 2):
        for col, vn in zip(st.columns(2), parser.ALL_VENUES[i : i + 2]):
            w, b = wv.get(vn), bv.get(vn)
            wh = f"<div><b>{w['label']}</b> {w['temp']}℃ <span class='te-dim'>({w['tempMax']}°/{w['tempMin']}° 降水{w['precipProb']}% 風{w['wind']}m/s)</span></div>" if w else "<div class='te-dim'>天気未取得</div>"
            bh = f"<div style='margin-top:4px;font-size:.84rem;'>芝:{b.get('turf') or '-'} / ダ:{b.get('dirt') or '-'}</div>" if b else "<div class='te-dim' style='margin-top:4px;'>馬場: 未発表（開催当日に取得）</div>"
            with col:
                st.markdown(f"<div class='te-card'><div class='te-gold'>{vn}</div>{wh}{bh}</div>", unsafe_allow_html=True)
    st.caption("天気データ出典: Open-Meteo (CC BY 4.0) / レースデータ: netkeiba")

    with st.expander("取得診断パネル（通信ログ・バックオフ・疎通テスト）"):
        g = state["gate"]
        bo = f"有効（終了予定 {fmt_ts(g['backoffUntil'])}）" if g["backoffUntil"] > db.now_ms() else "なし"
        st.markdown(f"**取得間隔:** 6〜8秒（ランダム・直列） / **バックオフ:** {bo} / **HTTP:** {'curl_cffi' if fetcher.HAS_CFFI else 'requests'}")
        t1, t2 = st.columns(2)
        with t1:
            if st.button("当日バイアス結果を取得（最大5R）", use_container_width=True):
                r = fetcher.refresh_results_for_bias(5)
                st.session_state["last_msg"] = r.get("message") or f"確定結果 {r.get('fetched', 0)}R 取得"
                st.rerun()
        with t2:
            if st.button("JBIS疎通テスト（1回のみ）", use_container_width=True):
                st.session_state["last_msg"] = f"JBIS: {fetcher.test_jbis()['message']}"
                st.rerun()
        st.dataframe(
            [{"取得元": k, "最終試行": fmt_ts(v["lastAt"]), "最終成功": fmt_ts(v["lastSuccessAt"]), "HTTP": v["lastStatus"] or "-", "結果": v["lastMessage"] or "-"} for k, v in state["sourceSummaries"].items()],
            use_container_width=True, hide_index=True,
        )
        if state["diagnostics"]:
            st.dataframe(
                [{"時刻": fmt_ts(r["at"]), "取得元": r["source"], "対象": r["label"], "HTTP": r["status"] or "-", "文字コード": r["charset"] or "-", "件数": r["count"] if r["count"] is not None else "-", "成否": "OK" if r["ok"] else "NG", "メッセージ": r["message"] or ""} for r in state["diagnostics"]],
                use_container_width=True, hide_index=True,
            )


def main() -> None:
    state = load_state()
    render_header(state)
    t1, t2, t3 = st.tabs(["指数・出馬表", "妙味馬まとめ", "天気・馬場"])
    with t1: render_tab_races(state)
    with t2: render_tab_value(state)
    with t3: render_tab_weather(state)


if __name__ == "__main__":
    main()
