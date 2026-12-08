"""Read-only browser for archived ESPN NBA game and collection data."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pandas as pd
import streamlit as st

from bo_team_names import display_teams, espn_team_fields, matchup, team_name, team_prose

from portal_data import STATE_LABELS
from portal_ui import apply_style, banner, local_time, scorecard

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "espn_live.sqlite"
GAME_DATE = "比赛日期（美东）"
TEAM_STATS = {
    "fieldGoalsMade-fieldGoalsAttempted": "投篮命中／出手",
    "fieldGoalPct": "投篮命中率",
    "threePointFieldGoalsMade-threePointFieldGoalsAttempted": "三分命中／出手",
    "threePointFieldGoalPct": "三分命中率",
    "totalRebounds": "总篮板",
    "offensiveRebounds": "进攻篮板",
    "defensiveRebounds": "防守篮板",
    "assists": "助攻",
    "steals": "抢断",
    "blocks": "盖帽",
    "totalTurnovers": "总失误",
    "turnovers": "失误",
    "fouls": "犯规",
}
PLAYER_STATS = {
    "MIN": "出场时间", "PTS": "得分", "FG": "投篮", "3PT": "三分",
    "FT": "罚球", "REB": "篮板", "AST": "助攻", "TO": "失误",
    "STL": "抢断", "BLK": "盖帽", "PF": "犯规", "+/-": "正负值",
}
GAMES = """
    WITH ranked AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY observed_utc DESC) AS rn,
                  COUNT(*) OVER (PARTITION BY game_id) AS snapshot_count
        FROM game_snapshots
    )
    SELECT * FROM ranked WHERE rn = 1 ORDER BY tipoff_utc DESC, game_id
"""


def read(sql, params=()):
    with closing(sqlite3.connect(f"{DB.as_uri()}?mode=ro", uri=True, timeout=10)) as conn:
        return pd.read_sql_query(sql, conn, params=params)


def dates_et(series):
    return pd.to_datetime(series, utc=True, errors="coerce", format="mixed").dt.tz_convert("America/New_York")


def parse_json(value):
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def state_of(row):
    status = str(row.status or "").lower()
    for hint, state in (("postpon", "postponed"), ("cancel", "canceled"),
                        ("delay", "delayed"), ("suspend", "suspended")):
        if hint in status:
            return state
    return {"pre": "scheduled", "in": "in_progress", "post": "final"}.get(row.state, "unknown")


def period_label(period):
    return f"第 {period} 节" if period <= 4 else f"加时 {period - 4}"


def quarter_scores(value):
    parts = parse_json(value)
    if not isinstance(parts, list):
        return {}
    return {
        part.get("period") or index: part.get("score")
        for index, part in enumerate(parts, start=1)
        if isinstance(part, dict)
    }


def clock_seconds(value):
    tokens = str(value).split(":")
    try:
        if len(tokens) == 2:
            return float(tokens[0]) * 60 + float(tokens[1])
        return float(tokens[0])
    except ValueError:
        return None


def team_table(raw, away_key, home_key, away, home):
    values = {}
    for row in raw.itertuples(index=False):
        for item in parse_json(row.statistics_json) or []:
            if not isinstance(item, dict):
                continue
            key = item.get("name") or item.get("label") or item.get("abbreviation")
            if key:
                _, teams = values.setdefault(key, (item.get("label") or key, {}))
                teams[row.team_abbr] = item.get("displayValue")
    order = [key for key in TEAM_STATS if key in values]
    order.extend(key for key in values if key not in TEAM_STATS)
    return pd.DataFrame([
        {"指标": TEAM_STATS.get(key, values[key][0]), away: values[key][1].get(away_key), home: values[key][1].get(home_key)}
        for key in order
    ])


def player_table(raw):
    records = []
    for row in raw.itertuples(index=False):
        stats = parse_json(row.stats_json) or {}
        if not isinstance(stats, dict):
            stats = {}
        minutes = clock_seconds(stats.get("MIN"))
        if row.did_not_play == 1:
            participation = "未出场"
        elif minutes is not None and minutes > 0:
            participation = "已出场"
        else:
            participation = "未确认"
        details = {
            PLAYER_STATS.get(key, key): value
            for key, value in stats.items() if key != "raw_values"
        }
        records.append({
            "球队": team_name(row.team_abbr), "球员": row.name,
            "首发": "是" if row.starter == 1 else "—", "出场状态": participation,
            **details,
        })
    frame = pd.DataFrame(records)
    leading = ["球队", "球员", "首发", "出场状态", *PLAYER_STATS.values()]
    order = [key for key in leading if key in frame]
    order.extend(key for key in frame if key not in leading)
    return frame[order]


def render_audit():
    logs = read("""
        SELECT observed_utc, endpoint, status_code, latency_ms, attempt, result, detail, next_delay_seconds
        FROM request_log ORDER BY observed_utc DESC, rowid DESC LIMIT 200
    """)
    if logs.empty:
        st.info("这个 ESPN 历史库没有请求日志。")
        return
    issues = logs["result"].ne("ok")
    a, b, c = st.columns(3)
    a.metric("最近记录（UTC+8）", local_time(logs.iloc[0]["observed_utc"]))
    b.metric("成功请求", int((~issues).sum()))
    c.metric("异常请求", int(issues.sum()))
    st.caption("显示 ESPN 最近 200 条历史日志。")
    filtered = logs[issues] if st.checkbox("只看异常请求") else logs
    if filtered.empty:
        st.info("当前日志中没有异常请求。")
        return
    st.dataframe(filtered.assign(时间=filtered["observed_utc"].map(local_time))[[
        "时间", "status_code", "result", "latency_ms", "attempt", "endpoint", "detail", "next_delay_seconds"
    ]].rename(columns={
        "时间": "时间（UTC+8）", "status_code": "HTTP 状态", "result": "结果",
        "latency_ms": "用时（毫秒）", "attempt": "尝试次数", "endpoint": "请求路径",
        "detail": "记录详情", "next_delay_seconds": "记录的等待秒数",
    }), hide_index=True)
    st.download_button("下载当前日志", filtered.to_csv(index=False), "espn_request_log.csv")


st.set_page_config(page_title="ESPN 历史比赛资料 | Beyond Odds", layout="wide")
apply_style()
banner("ESPN 历史比赛资料", "查看已保存的比赛快照、技术统计与逐回合事件")
left, right = st.columns(2)
if (ROOT / "pages/07_NBA_Scoreboard.py").is_file():
    left.page_link("pages/07_NBA_Scoreboard.py", label="查看 NBA 赛况与定时采集")
if (ROOT / "pages/08_Strategy_Lab.py").is_file():
    right.page_link("pages/08_Strategy_Lab.py", label="查看策略回测与比赛案例")

if not DB.is_file():
    st.info("服务器上还没有 ESPN 历史资料。请导入已有的比赛数据库。")
    st.stop()

games = read(GAMES)
if games.empty:
    st.info("这个 ESPN 历史库还没有比赛记录。")
    with st.expander("查看采集日志"):
        render_audit()
    st.stop()

games[GAME_DATE] = dates_et(games["tipoff_utc"]).dt.strftime("%Y-%m-%d").fillna("日期未知")
games["archive_state"] = [state_of(row) for row in games.itertuples()]
date_col, match_col = st.columns(2)
days = games[GAME_DATE].drop_duplicates().tolist()
chosen_day = date_col.selectbox(GAME_DATE, days)
filtered = games[games[GAME_DATE].eq(chosen_day)]
options = {
    row.game_id: matchup(row.away_abbr or row.away_team, row.home_abbr or row.home_team)
    for row in filtered.itertuples()
}
game_id = match_col.selectbox("选择历史比赛", list(options), format_func=options.__getitem__)
game = filtered.loc[filtered["game_id"].eq(game_id)].iloc[0]
overview, box_tab, plays_tab, audit_tab = st.tabs(["比赛概况", "技术统计与阵容", "逐回合事件", "采集日志"])

show_score = game.archive_state in {"final", "in_progress", "suspended"}
away_key = game.away_abbr or game.away_team or "客队"
home_key = game.home_abbr or game.home_team or "主队"
away, home = team_name(away_key), team_name(home_key)
if away == home:
    away, home = "客队", "主队"

with overview:
    a, b, c = st.columns(3)
    a.metric("当日历史比赛", len(filtered))
    b.metric("当日终场记录", int(filtered["archive_state"].eq("final").sum()))
    c.metric("本场快照", int(game.snapshot_count))
    scorecard(SimpleNamespace(
        state=game.archive_state, away=away, home=home,
        away_score=game.away_score if show_score else None,
        home_score=game.home_score if show_score else None,
        period=game.period, game_clock=game.display_clock if game.archive_state == "in_progress" else None,
    ))
    tipoff = dates_et(pd.Series([game.tipoff_utc])).iloc[0]
    observed = local_time(game.observed_utc)
    if pd.notna(tipoff):
        st.caption(f"开赛时间 {tipoff:%Y-%m-%d %H:%M}（美东） · 快照采集 {observed}（UTC+8）")
    elif observed != "—":
        st.caption(f"快照采集 {observed}（UTC+8）")
    if show_score and pd.notna(game.home_score) and pd.notna(game.away_score):
        st.caption(f"比分差（主队减客队） {int(game.home_score - game.away_score):+d}")

    away_q, home_q = quarter_scores(game.away_quarters_json), quarter_scores(game.home_quarters_json)
    periods = sorted(away_q.keys() | home_q.keys())
    if periods:
        st.subheader("分节得分")
        period_table = pd.DataFrame({
            "节次": [period_label(period) for period in periods],
            away: [away_q.get(period) for period in periods],
            home: [home_q.get(period) for period in periods],
        })
        st.bar_chart(period_table, x="节次", y=[away, home], stack=False, sort=False,
                     color=["#80C7FF", "#FFCB66"])
        st.dataframe(period_table, hide_index=True)
    else:
        st.info("这一场的 ESPN 快照没有分节得分。")

    if game.snapshot_count > 1:
        history = read("""
            SELECT observed_utc, away_score, home_score FROM game_snapshots
            WHERE game_id = ? AND state IN ('in', 'post')
            AND away_score IS NOT NULL AND home_score IS NOT NULL ORDER BY observed_utc
        """, (game_id,))
        if len(history) >= 2:
            history["快照时间"] = (
                pd.to_datetime(history["observed_utc"], utc=True, format="mixed")
                .dt.tz_convert("Asia/Hong_Kong").dt.tz_localize(None)
            )
            st.subheader("已保存的比分走势")
            st.line_chart(history.rename(columns={"away_score": away, "home_score": home}),
                          x="快照时间", y=[away, home], color=["#80C7FF", "#FFCB66"])

    with st.expander("查看同日比赛"):
        table = filtered[["away_team", "away_score", "home_team", "home_score", "archive_state"]].copy()
        unavailable = ~table["archive_state"].isin(["in_progress", "final", "suspended"])
        table.loc[unavailable, ["away_score", "home_score"]] = pd.NA
        table["archive_state"] = table["archive_state"].map(STATE_LABELS)
        st.dataframe(display_teams(table, "away_team", "home_team").rename(columns={
            "away_team": "客队", "away_score": "客队得分", "home_team": "主队",
            "home_score": "主队得分", "archive_state": "状态",
        }), hide_index=True)

with box_tab:
    st.subheader("球队技术统计")
    teams = read("""
        WITH ranked AS (
            SELECT team_abbr, statistics_json,
                   ROW_NUMBER() OVER (PARTITION BY team_abbr ORDER BY observed_utc DESC) AS rn
            FROM team_snapshots WHERE game_id = ?
        )
        SELECT team_abbr, statistics_json FROM ranked WHERE rn = 1
    """, (game_id,))
    stats = team_table(teams, away_key, home_key, away, home)
    if stats.empty:
        st.info("本场没有已保存的球队技术统计。")
    else:
        st.dataframe(stats, hide_index=True)
        st.download_button("下载球队统计", stats.to_csv(index=False), "espn_team_stats.csv")

    st.subheader("首发与球员技术统计")
    players = read("""
        WITH ranked AS (
            SELECT team_abbr, name, starter, did_not_play, stats_json,
                   ROW_NUMBER() OVER (PARTITION BY team_abbr, athlete_id ORDER BY observed_utc DESC) AS rn
            FROM player_snapshots WHERE game_id = ?
        )
        SELECT team_abbr, name, starter, did_not_play, stats_json FROM ranked
        WHERE rn = 1 ORDER BY team_abbr, starter DESC, name
    """, (game_id,))
    if players.empty:
        st.info("本场没有已保存的球员记录。")
    else:
        player_stats = player_table(players)
        choices = ["全部", *player_stats["球队"].drop_duplicates().tolist()]
        team = st.selectbox("球队", choices)
        if team != "全部":
            player_stats = player_stats[player_stats["球队"].eq(team)]
        st.dataframe(player_stats, hide_index=True)
        st.caption("ESPN 标记未出场时显示「未出场」，有正的上场时间时显示「已出场」。")
        st.download_button("下载当前球员统计", player_stats.to_csv(index=False), "espn_player_stats.csv")

    with st.expander("查看伤病资料"):
        injury = read("""
            SELECT observed_utc, payload_json FROM injury_snapshots WHERE game_id = ?
            ORDER BY observed_utc DESC LIMIT 1
        """, (game_id,))
        payload = parse_json(injury.iloc[0]["payload_json"]) if not injury.empty else None
        if payload:
            st.caption(f"资料采集于 {local_time(injury.iloc[0]['observed_utc'])}（UTC+8）")
            st.json(espn_team_fields(payload), expanded=False)
        else:
            st.info("本场历史响应没有保存伤病资料，球员伤病和缺阵情况未知。")

with plays_tab:
    plays = read("""
        SELECT play_id, period, clock, play_type, text, away_score, home_score
        FROM play_snapshots WHERE game_id = ? ORDER BY rowid
    """, (game_id,))
    if plays.empty:
        st.info("本场没有已保存的逐回合事件。")
    else:
        a, b = st.columns(2)
        event_type = plays["play_type"].fillna("类型未知")
        periods = sorted(int(period) for period in plays["period"].dropna().unique())
        chosen_period = a.selectbox("节次", [None, *periods],
                                   format_func=lambda period: "全部" if period is None else period_label(period))
        chosen_type = b.selectbox("事件类型（ESPN 原始标签）", ["全部", *sorted(event_type.unique())])
        view = plays
        if chosen_period is not None:
            view = view[view["period"].eq(chosen_period)]
        if chosen_type != "全部":
            view = view[view["play_type"].fillna("类型未知").eq(chosen_type)]
        if view.empty:
            st.info("这个节次没有所选类型的已保存事件。")
        else:
            view = view.assign(seconds=view["clock"].map(clock_seconds)).sort_values(
                ["period", "seconds"], ascending=[True, False], kind="stable",
            ).drop(columns="seconds")
            st.caption(f"显示 {len(view)} / {len(plays)} 条已保存事件。")
            play_display = view.assign(text=view["text"].map(team_prose))
            st.dataframe(play_display[["period", "clock", "play_type", "text", "away_score", "home_score"]].rename(columns={
                "period": "节次", "clock": "剩余时间", "play_type": "事件类型", "text": "现场描述",
                "away_score": "客队得分", "home_score": "主队得分",
            }), hide_index=True)
            st.download_button("下载当前逐回合事件", view.to_csv(index=False), "espn_play_by_play.csv")

with audit_tab:
    render_audit()
