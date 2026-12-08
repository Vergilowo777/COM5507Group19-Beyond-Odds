"""Strategy Lab UI for schedule fatigue and Reddit exploration."""


import pandas as pd
import streamlit as st

from bo_team_names import display_teams, matchup_title, team_name

from nba_research_data import COSTS, STRATEGIES, apply_cost, csv_for_download, filter_samples, load_research, summarize
from portal_ui import case_panel

OPTIONS = {"两套策略": None, **{label: key for key, label in STRATEGIES.items()}}
SEASONS = {
    "全部赛季": None, "2024–25 发现集": "2024-25",
    "2025–26 样本外验证": "2025-26", "2026–27 早季参考": "2026-27",
}


def render_research_strategies(cost):
    st.subheader("背靠背疲劳与 Reddit 社媒")
    st.caption("2026-11-06 工作簿批次。沿用左侧每份合约成本；这两份资料使用下方筛选。")
    try:
        source, evidence = load_research()
    except (OSError, KeyError, ValueError):
        st.error("策略资料暂时无法读取。请核对安装包和批次文件。")
        return

    controls = st.columns(3)
    strategy_label = controls[0].selectbox("研究策略", list(OPTIONS), key="research_strategy")
    strategy = OPTIONS[strategy_label]
    season_label = controls[1].selectbox(
        "疲劳样本", list(SEASONS), key="research_season", disabled=strategy == "social"
    )
    drop_dual = controls[2].checkbox(
        "排除社媒双边场次", key="research_single", disabled=strategy == "fatigue",
        help="双方均触发时整场排除，避免用赛果选出一侧。",
    )
    rows = filter_samples(source, strategy, SEASONS[season_label], drop_dual)
    priced = apply_cost(rows, float(cost))
    overview, cases, methods = st.tabs(["回测对比", "比赛案例", "规则与数据质量"])
    with overview:
        show_overview(rows, priced, cost)
    with cases:
        show_cases(priced)
    with methods:
        show_methods(evidence)


def show_overview(rows, priced, cost):
    if priced.empty:
        st.info("当前筛选没有符合条件的记录。")
        return
    st.subheader(f"每份加计 ${cost:.2f} 的模拟结果")
    summary = summarize(priced)
    st.bar_chart(summary, x="策略", y="平均模拟收益（%）", color="#80C7FF", horizontal=True, sort=False)
    st.dataframe(summary.round(2), hide_index=True)
    st.caption("单笔收益率＝（兑付 ÷（工作簿入场价＋每份额外成本）− 1）× 100%。汇总为各信号的算术平均。")
    st.caption("两套策略的样本时期和选样规则不同。工作簿价格用于模拟，盘口深度与可成交性需要另行验证。")
    if rows["strategy"].eq("social").any():
        st.warning("社媒 K3 为工作簿探索性回放。逐笔使用的帖子与发布截止尚未核验。")
    st.subheader("成本敏感性")
    costs = pd.concat(
        [summarize(apply_cost(rows, item)).assign(每份额外成本=f"${item:.2f}") for item in COSTS],
        ignore_index=True,
    )
    sensitivity = costs.pivot(index="每份额外成本", columns="策略", values="平均模拟收益（%）")
    st.line_chart(sensitivity)
    st.dataframe(sensitivity.reset_index().round(2), hide_index=True)
    st.download_button(
        "下载当前筛选的研究回测明细", csv_for_download(priced),
        "beyond_odds_research_backtest.csv", "text/csv", key="research_batch_csv",
    )


def show_cases(priced):
    if priced.empty:
        st.info("当前筛选没有可复盘的比赛。")
        return
    controls = st.columns(2)
    available = [s for s in STRATEGIES if priced["strategy"].eq(s).any()]
    selected = controls[0].selectbox(
        "案例策略", available, format_func=STRATEGIES.__getitem__, key="research_case_strategy"
    )
    outcome = controls[1].selectbox("案例结果", ["全部", "命中", "未命中"], key="research_case_outcome")
    subset = priced.loc[priced["strategy"].eq(selected)].sort_values("tipoff_utc", ascending=False)
    if outcome != "全部":
        subset = subset.loc[subset["won"].eq(int(outcome == "命中"))]
    if subset.empty:
        st.info("当前策略和结果筛选没有符合的比赛。")
        return

    choices = {
        index: f"{matchup_title(row.game)} · {row.tipoff_utc} UTC · {team_name(row.selection)}"
        for index, row in subset.iterrows()
    }
    row_id = st.selectbox("研究比赛案例", list(choices), format_func=choices.__getitem__, key="research_case")
    row = subset.loc[row_id]
    result = "命中" if row.won else "未命中"
    details = [
        f"开赛 · {row.tipoff_utc} UTC",
        f"选择 · {team_name(row.selection)} · 工作簿入场价 ${row.entry_price:.3f}",
        f"工作簿结果 · {result} · 本次模拟收益 {row.simulated_return_pct:+.2f}%",
    ]
    if selected == "fatigue":
        details += [
            f"休息多的一侧 {row.better_rested_hours:g} 小时 · 休息少的一侧 {row.shorter_rest_hours:g} 小时",
            "回测决策时点为 T−2h。原表记录低价侧，未提供对应的具体买入球队或终场比分。",
        ]
    else:
        details += [
            f"工作簿记录 48h 相关帖子 {row.posts_reported:.0f} 条 · {'双边触发' if row.dual_signal else '单边触发'}",
            "回测标注在 T−24h 决策。工作簿只列月日和 UTC 时刻，未提供该行的帖子 ID 或终场比分。",
        ]
    case_panel(matchup_title(row.game), details)
    st.caption(f"原始记录 · {row.workbook} · {row.sheet} · 第 {row.source_row} 行")
    columns = {
        "game": "比赛", "tipoff_utc": "开赛（UTC）", "selection": "选择",
        "entry_price": "工作簿入场价", "won": "命中", "simulated_return_pct": "模拟收益（%）",
    }
    if selected == "social":
        columns["dual_signal"] = "双边触发"
    view = subset[list(columns)].rename(columns=columns).copy()
    view = display_teams(view, "选择").assign(比赛=view["比赛"].map(matchup_title))
    view["命中"] = view["命中"].map({0: "未命中", 1: "命中"})
    st.dataframe(view.round(3), hide_index=True)
    st.download_button(
        "下载当前案例筛选明细", csv_for_download(subset),
        "beyond_odds_research_cases.csv", "text/csv", key="research_cases_csv",
    )


def show_methods(evidence):
    case_panel("背靠背疲劳", [
        "条件 · 休息少的一队距上一场开赛不足 30 小时，另一队至少 48 小时。",
        "规则 · T−2h 买入 0.30 ≤ 价格 < 0.50 的低价侧，并持有至结算。",
        "入场价 · 决策截止前 3 小时的工作簿窗口均价。赛季筛选沿用发现集、样本外和参考期。",
        "统计说明 · 全样本单侧 p=0.0035，未达到工作簿使用的 Bonferroni 门槛 0.00119。2025–26 样本外 p=0.0627。",
    ])
    social = evidence["social"]
    case_panel("Reddit 社媒 K3", [
        "规则 · 工作簿在 T−24h 模拟买入至少有 3 条相关帖子的球队。",
        f"帖子审计 · {social['post_rows']} 行去重后为 {social['unique_post_ids']} 条。带相关分类且标出球队的记录由 {social['qualifying_raw_rows']} 行变成 {social['qualifying_unique_posts']} 条。",
        f"样本粒度 · {social['rows']} 条回测信号来自 30 场比赛，其中 {social['dual_signal_games']} 场双方都触发。",
        "数据边界 · K3 上游的逐笔帖子计数和发布截止未完成核验。按帖子 ID 去重的审计不能直接改写原表信号。",
    ])
    st.subheader("社媒原型汇总")
    variants = pd.DataFrame(
        evidence["social_prototypes"],
        columns=["原型", "工作簿信号数", "工作簿 ROI", "命中率", "工作簿平均价", "单侧 p 值"],
    )
    variants["工作簿 ROI"] = variants["工作簿 ROI"].map(lambda roi: f"{roi:+.2%}")
    variants["工作簿平均价"] = pd.to_numeric(variants["工作簿平均价"], errors="coerce")
    st.dataframe(variants, hide_index=True)
    st.caption("本表引用工作簿原型汇总。K3 提供逐笔明细及成本重算。")
    st.subheader("前瞻验证条件")
    st.write("疲劳策略需要可在 T−2h 核验的赛程、市场映射与价量。社媒策略需要按帖子 ID 去重的时间戳和球队映射，并在 T−24h 冻结计数。当前页面使用历史资料回放。")
    st.caption(f"资料 · {evidence['fatigue']['workbook']} / {evidence['social']['workbook']} · {evidence['batch']}")
