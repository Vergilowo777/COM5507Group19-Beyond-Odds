"""Historical NBA prediction-market research with selectable assumptions and cases."""
import pandas as pd
import streamlit as st

from bo_team_names import display_teams, matchup_title

import portal_data as data
from portal_ui import apply_style, banner, case_panel

st.set_page_config(page_title="Strategy Lab | Beyond Odds", layout="wide")
apply_style()
banner("策略实验室", "复盘 NBA 历史策略，研究背靠背疲劳与 Reddit 社媒信号")
backtest, cases, candidates, research, dossiers = st.tabs(['回测对比', '比赛案例', '候选策略', '疲劳与社媒', '完整策略档案'])
runs = data.strategy_runs()

with st.sidebar:
    st.subheader("回测设置")
    if runs:
        run_label = st.selectbox("数据批次", list(runs))
    cost = st.select_slider("每份合约额外成本（美元）", [0.00, 0.01, 0.02, 0.03, 0.05], value=0.03)
    st.caption("成本用于敏感性分析。结算假设为获胜兑付 $1，失败兑付 $0。")

frame = pd.DataFrame()
invalid = 0
if runs:
    run = runs[run_label]
    rows, invalid = data.backtest_rows(run)
    period_label = {
        "全部样本": None, "按时间排序 · 前 70%": "earlier_70pct",
        "按时间排序 · 后 30%": "later_30pct",
    }
    if "phase" in rows:
        labels = [label for label, value in period_label.items() if value is None or rows["phase"].eq(value).any()]
        phase = st.sidebar.selectbox(
            "样本区间", labels, help="沿用原数据的时间分段，各策略在每段的信号数可能不同。",
        )
        if period_label[phase]:
            rows = rows[rows["phase"].eq(period_label[phase])]
    frame = data.pricing(data.with_results(rows, run), cost)

with backtest:
    if frame.empty:
        st.info("当前筛选没有可用的历史信号。")
    else:
        summary = data.strategy_summary(frame)
        st.subheader("四种策略的平均模拟收益")
        chart = summary.reset_index()
        chart["策略"] = chart["strategy"].map(data.STRATEGY_LABELS)
        chart["平均模拟收益（%）"] = chart["mean_roi"]
        st.bar_chart(chart, x="策略", y="平均模拟收益（%）", color="#80C7FF", horizontal=True, sort=False)
        table = summary.reset_index()
        table["strategy"] = table["strategy"].map(data.STRATEGY_LABELS)
        table["signals"] = table["signals"].astype(int)
        table["wins"] = table["wins"].astype(int)
        st.dataframe(table.rename(columns={
            "strategy": "策略", "signals": "信号数", "wins": "赢场数", "win_rate": "命中率（%）",
            "mean_roi": "平均模拟收益（%）", "entry_cost": "平均模拟成本（美元／份）",
        }).round(2), hide_index=True)
        st.caption("单笔模拟收益率＝（合约兑付 ÷（历史观测成交价＋额外假设成本）− 1）× 100%。表里的收益率为逐笔平均。")
        st.caption("历史成交价用于模拟入场。实际可成交价格和盘口深度需要另行验证。")
        if invalid:
            st.caption(f"因价格、赛果或策略字段不合格而剔除 {invalid} 条记录。")
        st.download_button("下载当前筛选的回测明细", frame.to_csv(index=False), "beyond_odds_backtest.csv")

with cases:
    if frame.empty:
        st.info("目前没有可复盘的比赛。")
    else:
        a, b = st.columns(2)
        available = [strategy for strategy in data.STRATEGY_LABELS if frame["strategy"].eq(strategy).any()]
        strategy = a.selectbox("策略", available, format_func=data.STRATEGY_LABELS.__getitem__)
        selection = b.selectbox("信号结果", ["全部", "命中", "未命中"])
        subset = frame[frame["strategy"].eq(strategy)]
        if selection != "全部":
            subset = subset[subset["winner_indicator"].eq(int(selection == "命中"))]
        if subset.empty:
            st.info("当前条件下没有匹配的比赛。")
        else:
            subset = subset.sort_values("tipoff_utc", ascending=False)
            if "question" in subset:
                subset = subset.assign(question=subset["question"].map(matchup_title))
            subset = display_teams(subset, "selected_outcome", "winning_outcome", "away_abbr", "home_abbr")
            eastern = pd.to_datetime(subset["tipoff_utc"], utc=True, errors="coerce").dt.tz_convert("America/New_York")
            dates = eastern.dt.strftime("%Y-%m-%d").fillna("日期未知")
            options = (subset["question"] + " · " + dates).to_dict()
            row = subset.loc[st.selectbox("比赛案例", list(options), format_func=options.__getitem__)]
            details = [
                f"信号选择 {row['selected_outcome']} · 历史观测成交价 ${row['observed_entry_price']:.2f}",
                f"获胜方 {row['winning_outcome']} · 模拟收益 {row['proxy_roi_pct']:+.2f}%",
            ]
            if pd.notna(row.get("away_score")) and pd.notna(row.get("home_score")):
                details.append(
                    f"ESPN 终场比分 · {row['away_abbr']} {int(row['away_score'])} – "
                    f"{row['home_abbr']} {int(row['home_score'])}"
                )
            case_panel(row["question"], details)
            st.caption(f"策略观察截止（UTC） {row['entry_cutoff_utc']} · 来源市场 {row['market_id']}")
            visible = ["question", "selected_outcome", "winning_outcome", "observed_entry_price", "proxy_roi_pct"]
            st.dataframe(subset[visible].rename(columns={
                "question": "比赛", "selected_outcome": "选择", "winning_outcome": "获胜方",
                "observed_entry_price": "历史成交价", "proxy_roi_pct": "模拟收益（%）",
            }).round(2), hide_index=True)

with candidates:
    st.subheader("待验证的两套策略")
    case_panel("Elo Value｜赛前价值", [
        "假设 · 球队实力模型可能发现市场低估的胜率。",
        "信号 · 比较模型胜率与含成本的市场买价，筛掉历史场次或盘口深度不足的比赛。",
        "验证所需 · 带时间戳的两边买价与深度、赛前球队历史、前瞻模拟记录。",
    ])
    case_panel("Reversal V2｜赛前反转", [
        "假设 · 赛前价格的大幅变化可能偏离合理区间。",
        "信号 · 比较开赛前 24 小时和 6 小时附近的盘口报价，达到波动门槛才筛选反向信号。",
        "验证所需 · 两个窗口的可比盘口快照、前瞻模拟与成本记录。",
    ])
    st.caption("候选策略已有原型，等待真实盘口覆盖和前瞻结果。")

# Beyond Odds fatigue and social research
with research:
    from nba_research_ui import render_research_strategies

    render_research_strategies(cost)

    st.divider()

    with st.expander(
        "Injury Chatter｜伤病社媒信号策略",
        expanded=True,
    ):
        st.caption(
            "探索性历史回测 · 研究汇总展示 · 非真实交易"
        )

        c1, c2, c3, c4 = st.columns(4)

        c1.metric("历史模拟交易", "108")
        c2.metric("命中率", "56.0%")
        c3.metric("平均模拟收益", "+6.3%")
        c4.metric("统计检验 p 值", "0.27")

        st.markdown("#### 策略规则")
        st.markdown("""
1. 收集比赛开始前 48 小时内的伤病相关帖子。
2. 至少一条符合条件的帖子产生候选信号。
3. 在 T−24h 按规则选择被讨论的球队。
4. 根据比赛结算结果计算历史模拟收益。
        """)

        st.markdown("#### 研究结论")
        st.warning(
            "虽然历史平均模拟收益为正，但 p = 0.27，"
            "未达到常用的统计显著性水平。"
            "目前不能证明这套策略有稳定的盈利优势。"
        )

        st.info(
            "本模块展示的是 Injury Chatter 的历史研究汇总，"
            "与 Reddit K3 研究分别记录，不能直接合并统计。"
        )

        st.caption(
            "来源：COM5507 Group 19 最终 PPT，第 19 页。"
            "统计采用每份合约 $0.03 的固定成本假设；"
            "这里的汇总数字不随页面成本滑块变化。"
        )

# Beyond Odds PDF strategy dossiers
with dossiers:
    from bo_strategy_dossiers import render_report_dossiers

    render_report_dossiers()
