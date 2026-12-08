"""Presentation components shared by the Beyond Odds Streamlit pages."""
from html import escape

import pandas as pd
import streamlit as st

from bo_team_names import team_name

import portal_data as data

STYLE = """
<style>
:root {
  --bo-bg: #0b1321; --bo-surface: #131f32; --bo-edge: #2a3b54;
  --bo-ink: #f2f5fa; --bo-muted: #a5b5c9; --bo-gold: #ffcb66;
  --bo-green: #87e9b3; --bo-blue: #80c7ff;
}
[data-testid="stAppViewContainer"], [data-testid="stHeader"] {background: var(--bo-bg); color:var(--bo-ink);}
[data-testid="stSidebar"] {background:#101b2c; border-right:1px solid #26364c;}
[data-testid="stSidebarNav"] a {color:var(--bo-ink);}
[data-testid="stMainBlockContainer"] h2, [data-testid="stMainBlockContainer"] h3,
[data-testid="stMetric"] p, [data-testid="stMetricValue"] {color:var(--bo-ink);}
[data-testid="stMainBlockContainer"] {max-width:1440px; padding-top:3.4rem;}
[data-testid="stMetric"] {padding:1rem 1.1rem; border:1px solid var(--bo-edge); border-radius:12px; min-height:105px; background:var(--bo-surface);}
[data-testid="stMetricValue"] {font-variant-numeric:tabular-nums;}
[data-testid="stPageLink"] a {border:1px solid var(--bo-edge); border-radius:10px; padding:.55rem .8rem;}
[data-testid="stPageLink"] a:hover {border-color:var(--bo-gold);}
.bo-banner {background: radial-gradient(ellipse at 90% 100%,#243653 0,transparent 58%),#121d30;
  border:1px solid var(--bo-edge); border-top:3px solid var(--bo-gold); border-radius:16px;
  padding:clamp(1.2rem,4vw,2.6rem); margin:0 0 1.2rem; color:var(--bo-ink);}
.bo-banner h1 {font-family:"Geist","Inter",sans-serif; font-size:clamp(2rem,4vw,3.2rem);
  line-height:1.05; margin:0; padding:0; letter-spacing:-.055em; color:var(--bo-ink);}
.bo-banner p {margin:.75rem 0 0; color:var(--bo-muted); font-size:1rem;}
.bo-match {background:#131f32; border:1px solid var(--bo-edge); border-radius:14px;
  margin:.45rem 0 1rem; padding:1.25rem clamp(.9rem,3vw,2rem); color:var(--bo-ink);}
.bo-match-grid {display:grid; grid-template-columns:1fr minmax(3.5rem,auto) 1fr;
  gap:clamp(.45rem,3vw,2rem); align-items:center; text-align:center;}
.bo-match-label {color:var(--bo-muted); font-size:.8rem;}
.bo-match-team {overflow-wrap:anywhere; font-size:clamp(1.15rem,3vw,1.65rem); font-weight:700;}
.bo-match-score {font-size:clamp(2.1rem,6vw,3.75rem); line-height:1.15;
  font-weight:700; font-variant-numeric:tabular-nums; letter-spacing:-.07em;}
.bo-match-mid {color:var(--bo-muted); font-size:.85rem; display:grid; gap:.4rem;}
.bo-state {display:inline-block; padding:.23rem .65rem; border-radius:999px;
  color:var(--bo-ink); background:#293b55; font-weight:650; font-size:.78rem;}
.bo-state.live {color:var(--bo-green); background:#163d33;}
.bo-state.final {color:var(--bo-blue); background:#183451;}
.bo-case {padding:1.1rem 1.25rem; background:#141f32; border:1px solid var(--bo-edge);
  border-left:3px solid var(--bo-gold); border-radius:12px; color:var(--bo-ink); margin:.5rem 0;}
.bo-case strong {font-size:1.12rem;}
.bo-case p {margin:.38rem 0 0; color:var(--bo-muted);}
@media(max-width:650px) {
  [data-testid="stMainBlockContainer"] {padding-top:2.6rem;}
  .bo-match-grid {gap:.45rem;}
  [data-testid="stMetric"] {min-height:unset; padding:.65rem;}
}
</style>
"""


def apply_style():
    from bo_auth_guard import require_session

    require_session()
    st.markdown(STYLE, unsafe_allow_html=True)


def banner(title, subtitle):
    st.markdown(
        f'<div class="bo-banner"><h1>{escape(title)}</h1>'
        f'<p>{escape(subtitle)}</p></div>',
        unsafe_allow_html=True,
    )


def count_label(number):
    return f"{int(number):,}" if pd.notna(number) else "—"


def local_time(value):
    moment = pd.to_datetime(value, utc=True, errors="coerce")
    return moment.tz_convert("Asia/Hong_Kong").strftime("%m-%d %H:%M:%S") if pd.notna(moment) else "—"


def render_overview():
    apply_style()
    banner("Beyond Odds", "NBA 赛况与 Polymarket 研究")
    routes = [
        ("pages/07_NBA_Scoreboard.py", "NBA 赛况与采集日志"),
        ("pages/08_Strategy_Lab.py", "策略实验室"),
        ("pages/06_NBA_Live_Data.py", "ESPN 历史资料"),
    ]
    available = [route for route in routes if (data.ROOT / route[0]).is_file()]
    if available:
        for col, (path, label) in zip(st.columns(len(available)), available):
            col.page_link(path, label=label)

    if data.DB.is_file():
        last = data.read("""
            SELECT MAX(CASE WHEN result = 'ok' THEN observed_utc END) AS last_ok,
                   SUM(CASE WHEN result = 'ok' THEN rows_saved ELSE 0 END) AS snapshots
            FROM requests
        """).iloc[0]
        a, b = st.columns(2)
        a.metric("最近成功采集（UTC+8）", local_time(last.last_ok))
        b.metric("累计赛况快照", count_label(last.snapshots), help="一场比赛可以保存多条快照。")
    st.subheader("Polymarket 历史市场")


def scorecard(game):
    state = str(game.state)
    css_class = {"in_progress": "live", "final": "final"}.get(state, "")
    label = data.STATE_LABELS.get(state, data.STATE_LABELS["unknown"])
    clock = str(game.game_clock) if pd.notna(game.game_clock) else ""
    period = f"第 {int(game.period)} 节" if pd.notna(game.period) and 0 < game.period <= 4 else ""
    if pd.notna(game.period) and game.period > 4:
        period = f"加时 {int(game.period) - 4}"
    mid = " · ".join(x for x in (period, clock) if x)
    st.markdown(f"""
<div class="bo-match">
  <div class="bo-match-grid">
    <div><div class="bo-match-label">客队</div><div class="bo-match-team">{escape(str(team_name(game.away)))}</div>
      <div class="bo-match-score">{count_label(game.away_score)}</div></div>
    <div class="bo-match-mid"><span class="bo-state {css_class}">{escape(label)}</span><span>{escape(mid)}</span></div>
    <div><div class="bo-match-label">主队</div><div class="bo-match-team">{escape(str(team_name(game.home)))}</div>
      <div class="bo-match-score">{count_label(game.home_score)}</div></div>
  </div>
</div>
""", unsafe_allow_html=True)


def case_panel(name, details):
    lines = "".join(f"<p>{escape(line)}</p>" for line in details)
    st.markdown(f'<div class="bo-case"><strong>{escape(str(name))}</strong>{lines}</div>', unsafe_allow_html=True)

# Beyond Odds sidebar footer layout
STYLE += '<style>\n[data-testid="stSidebarContent"]:has(.bo-signout) {\n  display: flex;\n  flex-direction: column;\n}\n\n[data-testid="stSidebarContent"]:has(.bo-signout) > :not([data-testid="stSidebarUserContent"]) {\n  flex-shrink: 0;\n}\n\n[data-testid="stSidebarUserContent"]:has(.bo-signout),\n[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlockBorderWrapper"]:has(.bo-signout) {\n  display: flex;\n  flex: 1 0 auto;\n  flex-direction: column;\n}\n\n[data-testid="stSidebarUserContent"]:has(.bo-signout) {\n  padding-bottom: 0;\n}\n\n[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]:has(.bo-signout) {\n  flex: 1 0 auto;\n}\n\n[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:has(.bo-signout) {\n  order: 1;\n  position: sticky;\n  bottom: 0;\n  z-index: 3;\n  margin-top: auto;\n  padding: .55rem 0 max(.9rem, env(safe-area-inset-bottom));\n  background: #101b2c;\n  border-top: 1px solid #2a3b54;\n}\n\n[data-testid="stSidebar"] form.bo-signout {\n  margin: 0;\n}\n\n[data-testid="stSidebar"] form.bo-signout button {\n  display: inline-flex;\n  align-items: center;\n  min-height: 44px;\n  white-space: nowrap;\n}\n</style>\n'
