"""NBA pregame moneyline book snapshots and coverage audit."""
from contextlib import closing
from datetime import timedelta
import sqlite3

import pandas as pd
import streamlit as st

from bo_team_names import display_teams, event_label, team_name

from nba_orderbook import DB, FRESH_SECONDS
from portal_ui import apply_style, banner, local_time

STATUS = {
    "ok": "正常", "gamma_summary_only": "已保存 Gamma 价格摘要 · CLOB 暂无合格盘口", "no_upcoming_games": "没有待开赛比赛",
    "no_verified_markets": "没有通过匹配的市场", "no_usable_books": "没有合格的双边盘口",
    "matched": "已匹配", "market_not_found": "未找到市场", "market_unavailable": "市场尚不可用",
    "tipoff_mismatch": "开赛时间未核对通过", "outcomes_unverified": "球队与合约未核对通过",
    "ambiguous_market": "市场对应关系不唯一", "ambiguous_schedule": "赛程对应关系不唯一",
    "missing_book": "缺少盘口", "ambiguous_book": "重复盘口", "condition_mismatch": "市场条件不符",
    "after_tipoff": "采集时已到开赛时间", "bad_book_timestamp": "来源时间无效",
    "stale_book": "来源盘口过旧", "empty_side": "缺买价或卖价", "crossed_book": "盘口价格异常",
}


def read(sql, params=()):
    with closing(sqlite3.connect(f"{DB.as_uri()}?mode=ro", uri=True, timeout=10)) as conn:
        return pd.read_sql_query(sql, conn, params=params)


def window_status(frame, tipoff, hours):
    target = tipoff - timedelta(hours=hours)
    if pd.Timestamp.now(tz="UTC") < target:
        return "未到时点"
    qualified = frame[
        frame["best_ask"].notna()
        & frame["ask_shares"].ge(10)
        & frame["observed"].between(target - timedelta(minutes=90), target)
        & frame["source_observed"].le(target)
    ]
    if qualified.groupby("observed")["team"].nunique().ge(2).any():
        return "有双边报价"
    return "缺合格报价"


st.set_page_config(page_title="NBA Orderbook | Beyond Odds", layout="wide")
apply_style()
banner("NBA 盘口观测", "赛前 Moneyline · Polymarket 订单簿")
st.button("刷新页面数据")
if not DB.is_file():
    st.info("等服务器首次运行盘口采集后，这里会显示比赛和日志。")
    st.stop()

runs = read("SELECT * FROM collection_runs ORDER BY run_utc DESC LIMIT 50")
if runs.empty:
    st.info("等待首条盘口采集记录。")
    st.stop()

has_gamma_summary = not read("""
    SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?
""", ("gamma_outcomes",)).empty
recent = runs.iloc[0]
st.caption(f"最近一次运行 {local_time(recent['ended_utc'])}（UTC+8） · {STATUS.get(recent['result'], recent['result'])}")
a, b, c, d = st.columns(4)
a.metric("该轮赛前比赛", int(recent["scheduled_games"]))
b.metric("该轮匹配胜负市场", int(recent["matched_games"]))
c.metric("该轮合格盘口对", int(recent["usable_pairs"]))
gamma_count = read("SELECT COUNT(*) AS rows FROM gamma_outcomes WHERE run_utc = ?",
                   (recent["run_utc"],)).iloc[0]["rows"] if has_gamma_summary else 0
d.metric("该轮 Gamma 摘要对", int(gamma_count) // 2)
summary_tab, history_tab, match_tab, audit_tab = st.tabs(["市场价格摘要", "CLOB 盘口与观察窗口", "赛事匹配", "采集日志"])
with summary_tab:
    st.caption("价格来自 Gamma 的 outcomePrices。可观察走势；成交模拟仍需要 CLOB 买卖报价与挂单深度。")
    if has_gamma_summary:
        available = read("""
            SELECT game_id, condition_id, game_date_et, event_slug FROM gamma_outcomes
            GROUP BY game_id, condition_id, game_date_et, event_slug
            ORDER BY game_date_et DESC, event_slug, condition_id LIMIT 120
        """)
    else:
        available = pd.DataFrame()
    if available.empty:
        st.info("暂未保存 Gamma 价格摘要。")
    else:
        index = st.selectbox("选择价格摘要的比赛（美东日期）", available.index.tolist(), format_func=lambda i: (
            event_label(available.at[i, "event_slug"]) + " · " + available.at[i, "condition_id"][-8:]
        ))
        item = available.loc[index]
        series = read("""
            SELECT observed_utc, market_updated_utc, game_id, game_date_et, tipoff_utc,
                   event_slug, condition_id, team, outcome_price
            FROM gamma_outcomes WHERE game_id = ? AND condition_id = ? AND game_date_et = ?
            ORDER BY observed_utc DESC, team LIMIT 2500
        """, (item["game_id"], item["condition_id"], item["game_date_et"]))
        observed = series.iloc[0]["observed_utc"]
        most_recent = series[series["observed_utc"].eq(observed)]
        st.caption(f"最近快照 {local_time(observed)}（UTC+8）")
        st.dataframe(display_teams(most_recent[["team", "outcome_price"]], "team").rename(columns={
            "team": "球队", "outcome_price": "Gamma 价格（美元／份）",
        }), hide_index=True)
        plot = series.pivot(index="observed_utc", columns="team", values="outcome_price").sort_index()
        if len(plot) >= 2:
            plot.index = pd.to_datetime(plot.index, utc=True).tz_convert("Asia/Hong_Kong").tz_localize(None)
            plot.index.name = "观测时间（UTC+8）"
            st.line_chart(plot.rename(columns=team_name), y_label="Gamma 价格（美元／份）")
        st.download_button("下载所选比赛的价格摘要", series.to_csv(index=False), "nba_gamma_market_prices.csv")
with history_tab:
    options = read("""
        SELECT game_id, condition_id, game_date_et, event_slug FROM book_snapshots
        GROUP BY game_id, condition_id, game_date_et, event_slug
        ORDER BY game_date_et DESC, event_slug, condition_id LIMIT 120
    """)
    if options.empty:
        st.info("尚未保存盘口快照。可在赛事匹配和采集日志查看原因。")
    else:
        market_index = st.selectbox("比赛（美东日期）", options.index.tolist(), format_func=lambda i: (
            event_label(options.at[i, "event_slug"]) + " · " + options.at[i, "condition_id"][-8:]
        ))
        selected = options.loc[market_index]
        frame = read("""
            SELECT observed_utc, book_utc, game_id, game_date_et, tipoff_utc, event_slug, condition_id,
                   team, token_id, best_bid, bid_shares, best_ask, ask_shares, spread, status
            FROM book_snapshots WHERE game_id = ? AND condition_id = ? AND game_date_et = ?
            ORDER BY observed_utc DESC, team LIMIT 2500
        """, (selected["game_id"], selected["condition_id"], selected["game_date_et"]))
        if not frame.empty:
            observed = frame.iloc[0]["observed_utc"]
            latest = frame[frame["observed_utc"].eq(observed)]
            cols = ["team", "best_bid", "bid_shares", "best_ask", "ask_shares", "spread", "book_utc", "status"]
            display = latest[cols].copy()
            display["status"] = display["status"].map(STATUS).fillna(display["status"])
            st.subheader("最近一次买卖报价")
            st.dataframe(display_teams(display, "team").rename(columns={
                "team": "球队", "best_bid": "最高买价", "bid_shares": "买一份数", "best_ask": "最低卖价",
                "ask_shares": "卖一份数", "spread": "买卖价差", "book_utc": "来源时间（UTC）", "status": "状态",
            }), hide_index=True)
            st.caption(f"采集时间 {local_time(observed)}（UTC+8）。价格单位为美元／份。")

            tipoff_value = frame.iloc[0]["tipoff_utc"]
            tip = pd.to_datetime(tipoff_value, utc=True, format="mixed")
            valid = frame[frame["status"].eq("ok") & frame["tipoff_utc"].eq(tipoff_value)].copy()
            valid["observed"] = pd.to_datetime(valid["observed_utc"], utc=True, format="mixed")
            valid["source_observed"] = pd.to_datetime(valid["book_utc"], utc=True, format="mixed")
            st.subheader("赛前盘口覆盖")
            t24, t6 = st.columns(2)
            t24.metric("开赛前 24 小时", window_status(valid, tip, 24))
            t6.metric("开赛前 6 小时", window_status(valid, tip, 6))
            st.caption(
                f"取各观察时点之前 90 分钟内的快照。双方卖一深度各至少 10 份，来源盘口不早于采集时间 {FRESH_SECONDS // 60} 分钟。"
            )
            if not valid.empty:
                plot = valid.pivot(index="observed", columns="team", values="best_ask").sort_index()
                if len(plot) >= 2:
                    plot.index = plot.index.tz_convert("Asia/Hong_Kong").tz_localize(None)
                    plot.index.name = "观测时间（UTC+8）"
                    st.line_chart(plot.rename(columns=team_name), y_label="最低卖价（美元／份）")
            st.download_button("下载所选比赛的盘口快照", frame.to_csv(index=False), "nba_orderbook_snapshots.csv")

with match_tab:
    rows = read("""
        SELECT game_date_et, away, home, tipoff_utc, event_slug, condition_id, status
        FROM market_matches WHERE run_utc = ? ORDER BY tipoff_utc, game_id
    """, (recent["run_utc"],))
    if rows.empty:
        st.info("最近一次采集没有待匹配的赛程行。")
    else:
        statuses = rows["status"].map(STATUS).fillna(rows["status"])
        st.dataframe(display_teams(rows, "away", "home").assign(status=statuses).rename(columns={
            "game_date_et": "比赛日期（美东）", "away": "客队", "home": "主队",
            "tipoff_utc": "开赛时间（UTC）", "event_slug": "Polymarket 赛事标识",
            "condition_id": "市场条件 ID", "status": "匹配结果",
        }), hide_index=True)
        st.download_button("下载该轮匹配记录", rows.to_csv(index=False), "nba_market_links.csv")

with audit_tab:
    requests = read("""
        SELECT observed_utc, endpoint, http_status, result, retry_at_utc
        FROM quote_requests ORDER BY id DESC LIMIT 200
    """)
    st.dataframe(runs, hide_index=True)
    issues_only = st.checkbox("只看异常请求")
    filtered = requests[requests["result"].ne("ok")] if issues_only else requests
    if filtered.empty:
        st.info("当前筛选没有请求记录。")
    else:
        st.dataframe(filtered, hide_index=True)
        st.download_button("下载当前请求日志", filtered.to_csv(index=False), "orderbook_request_log.csv")
