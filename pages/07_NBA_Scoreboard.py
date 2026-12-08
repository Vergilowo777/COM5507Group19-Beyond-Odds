"""Beyond Odds NBA scoreboard and request audit."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st

from bo_team_names import display_teams, matchup, team_name

import portal_data as data
from portal_ui import apply_style, banner, local_time, scorecard

st.set_page_config(page_title="NBA Scoreboard | Beyond Odds", layout="wide")
apply_style()
banner("NBA 赛况", "BALLDONTLIE · 比赛日期按美东时间 · 服务器每五分钟采集一次")
st.button("刷新页面数据")

if not data.DB.is_file():
    st.info("等服务器完成首次采集后，比赛数据和日志会显示在这里。")
    st.stop()

games_tab, audit_tab = st.tabs(["比赛与走势", "采集日志"])
with games_tab:
    dates = data.read("""
        SELECT DISTINCT game_date FROM snapshots ORDER BY game_date DESC
    """)["game_date"].tolist()
    if not dates:
        st.info("当前数据库还没有比赛快照。可在采集日志查看接口状态。")
    else:
        day_col, status_col = st.columns(2)
        game_date = day_col.selectbox("比赛日期（美东）", dates)
        games = data.latest_games(game_date)
        states = status_col.selectbox("比赛状态", ["全部", "进行中", "未开赛", "已结束"])
        cols = st.columns(3)
        cols[0].metric("当日比赛", len(games))
        cols[1].metric("进行中", int(games["state"].eq("in_progress").sum()))
        cols[2].metric("已结束", int(games["state"].eq("final").sum()))

        games["状态"] = games["state"].map(data.STATE_LABELS).fillna("状态未知")
        filtered = games if states == "全部" else games[games["状态"].eq(states)]
        if filtered.empty:
            st.info("该日期没有符合所选状态的比赛。")
        else:
            labels = {
                row.game_id: f"{matchup(row.away, row.home)} · {row.状态}"
                for row in filtered.itertuples()
            }
            game_id = st.selectbox("选择比赛", list(labels), format_func=labels.__getitem__)
            game = filtered.loc[filtered["game_id"].eq(game_id)].iloc[0]
            scorecard(game)
            latest_obs = local_time(game.observed_utc)
            st.caption(f"最近比赛快照（UTC+8） {latest_obs}。比分差按主队减客队计算。")

            c1, c2, c3 = st.columns(3)
            scores_known = pd.notna(game.home_score) and pd.notna(game.away_score)
            margin = f"{int(game.home_score - game.away_score):+d}" if scores_known else "—"
            c1.metric("比分差", margin)
            def rest_label(team):
                rest = data.rest_context(game_date, team)
                if rest is None:
                    return "资料不足"
                return "0 天 · 背靠背" if rest == 0 else f"{rest} 天"

            c2.metric("客队休息", rest_label(game.away))
            c3.metric("主队休息", rest_label(game.home))
            st.caption("休息天数按美东日期计算。只有已有前一场终场记录且期间赛程覆盖连续时才显示。")

            away = data.quarters(game.away_quarters)
            home = data.quarters(game.home_quarters)
            n = max(len(away), len(home))
            if n:
                periods = [f"第 {i + 1} 节" if i < 4 else f"加时 {i - 3}" for i in range(n)]
                st.dataframe(pd.DataFrame({
                    "节次": periods, team_name(game.away): away + ["—"] * (n - len(away)),
                    team_name(game.home): home + ["—"] * (n - len(home)),
                }), hide_index=True)
            if game.state == "in_progress":
                away_left = int(game.away_timeouts) if pd.notna(game.away_timeouts) else "—"
                home_left = int(game.home_timeouts) if pd.notna(game.home_timeouts) else "—"
                st.caption(f"剩余暂停 · 客队 {away_left} · 主队 {home_left}")

            history = data.read("""
                SELECT observed_utc, away_score, home_score, period, game_clock, state
                FROM snapshots WHERE game_id = ? AND game_date = ? ORDER BY observed_utc
            """, (int(game_id), game_date))
            complete = history.dropna(subset=["away_score", "home_score"])
            st.subheader("比分走势")
            if len(complete) >= 2:
                plot = complete[["observed_utc", "away_score", "home_score"]].copy()
                plot["采集时间"] = (
                    pd.to_datetime(plot["observed_utc"], utc=True)
                    .dt.tz_convert("Asia/Hong_Kong").dt.tz_localize(None)
                )
                plot = plot.rename(columns={"away_score": "客队", "home_score": "主队"})
                st.line_chart(plot, x="采集时间", y=["客队", "主队"], y_label="比分",
                              color=["#80C7FF", "#FFCB66"])
                st.caption("时间轴采用 UTC+8。一场比赛全部快照来自赛后时，比分曲线会是水平线。")
            else:
                st.info("同一场比赛至少有两条带比分的快照后，这里会绘制比分走势。")
            st.download_button("下载这场比赛的快照", history.to_csv(index=False), "nba_game_snapshots.csv")

            with st.expander("同日比赛一览"):
                columns = ["away", "away_score", "home", "home_score", "状态", "period", "game_clock"]
                st.dataframe(display_teams(filtered[columns], "away", "home").rename(columns={
                    "away": "客队", "away_score": "客队得分", "home": "主队", "home_score": "主队得分",
                    "period": "节次", "game_clock": "剩余时间",
                }), hide_index=True)

with audit_tab:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    stats = data.read("""
        SELECT MAX(CASE WHEN result = 'ok' THEN observed_utc END) AS last_ok,
               SUM(CASE WHEN result = 'ok' AND observed_utc >= ? THEN 1 ELSE 0 END) AS successes,
               SUM(CASE WHEN result != 'ok' AND observed_utc >= ? THEN 1 ELSE 0 END) AS issues
        FROM requests
    """, (cutoff, cutoff)).iloc[0]
    a, b, c = st.columns(3)
    a.metric("最近成功（UTC+8）", local_time(stats.last_ok))
    b.metric("近 24 小时成功请求", int(stats.successes or 0))
    c.metric("近 24 小时异常请求", int(stats.issues or 0))
    logs = data.read("""
        SELECT observed_utc, requested_dates, http_status, result, rows_saved, retry_at_utc
        FROM requests ORDER BY id DESC LIMIT 200
    """)
    if logs.empty:
        st.info("还没有采集日志。")
    else:
        if logs.iloc[0]["result"] != "ok":
            st.warning("最近一次接口请求未成功。比赛页面展示最近已保存的快照。")
        issues_only = st.checkbox("只看异常请求")
        view = logs[logs["result"].ne("ok")] if issues_only else logs
        if view.empty:
            st.info("最近 200 条日志里没有异常请求。")
        else:
            display = view.assign(采集时间=view["observed_utc"].map(local_time))
            display = display[["采集时间", "requested_dates", "http_status", "result", "rows_saved", "retry_at_utc"]]
            st.dataframe(display.rename(columns={
                "采集时间": "采集时间（UTC+8）", "requested_dates": "请求日期（美东）",
                "http_status": "HTTP 状态", "result": "结果", "rows_saved": "保存快照",
                "retry_at_utc": "可重试时间（UTC）",
            }), hide_index=True)
            st.download_button("下载当前日志", view.to_csv(index=False), "nba_collection_log.csv")
    st.caption("401／403 会暂停自动请求。429 会记录服务端允许的重试时间。")
