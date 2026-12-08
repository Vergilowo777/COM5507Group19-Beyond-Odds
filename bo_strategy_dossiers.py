"""Report evidence, validated trade rows, and a personal research log."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import pandas as pd
import streamlit as st

from bo_strategy_records import PHASES, append_event, events_for, export_events

REPORT_DIR = Path(__file__).resolve().parent / "data" / "strategy_dossiers" / "2026-11-05"
REPORTS = "strategy_reports.json"
FATIGUE_COLUMNS = {
    "source_row": "工作簿行号", "game": "对阵", "tipoff_utc": "开赛时间（UTC）", "season": "赛季",
    "selection": "模拟选择", "shorter_rest_hours": "休息较少队（小时）",
    "better_rested_hours": "休息较多队（小时）", "rest_gap_hours": "休息差（小时）",
    "outcome0_t24": "合约 0 的赛前 24 小时价格",
    "outcome0_t2": "合约 0 的赛前 2 小时价格",
    "entry_price": "模拟入场价", "won": "结算命中", "reported_return": "原表每注收益率",
    "reproduced_pct": "重算每注收益（%）", "lifetime_volume_usd": "市场累计成交额（美元）",
}


def show_table(rows, columns):
    st.dataframe(pd.DataFrame(rows, columns=columns), hide_index=True)


def team_names(game):
    try:
        from bo_team_names import matchup_title
    except ModuleNotFoundError as error:
        if error.name != "bo_team_names":
            raise
        return game
    return matchup_title(game)


def load_fatigue():
    table = pd.read_csv(REPORT_DIR / "fatigue_rows.csv")
    required = set(FATIGUE_COLUMNS) - {"reproduced_pct"}
    if required - set(table) or len(table) != 195 or not table.source_row.is_unique:
        raise ValueError("逐笔工作簿记录缺失或不完整。")
    if not (
        table.entry_price.ge(0.30) & table.entry_price.lt(0.50)
        & table.shorter_rest_hours.lt(30) & table.better_rested_hours.ge(48)
        & table.won.isin([0, 1])
    ).all():
        raise ValueError("逐笔工作簿记录含有不满足主策略的价格或休息条件。")
    table["reproduced_pct"] = 100 * (table.won / table.entry_price - 1)
    return table


def select_fatigue():
    with st.expander("逐笔历史记录 · 195 笔", expanded=True):
        try:
            trades = load_fatigue()
        except (OSError, ValueError) as error:
            st.error(str(error))
            return
        st.caption("来源为此前导入的《nba_疲劳策略数据(1).xlsx》「08_交易明细」。按兑付除以入场价减 1 重算零额外成本收益。")
        seasons = st.selectbox("逐笔记录赛季", ("全部", "2024-25", "2025-26", "2026-27"), key="bo_dossier_fatigue_season")
        view = trades if seasons == "全部" else trades.loc[trades.season.eq(seasons)]
        metrics = st.columns(3)
        metrics[0].metric("样本笔数", len(view))
        metrics[1].metric("结算命中", int(view.won.sum()))
        metrics[2].metric("重算平均收益", f"{view.reproduced_pct.mean():+.2f}%")
        display = view.assign(game=view.game.map(team_names), won=view.won.map({0: "未命中", 1: "命中"}))
        display["reported_return"] = display["reported_return"].map(lambda value: f"{value:+.2%}")
        st.dataframe(display[list(FATIGUE_COLUMNS)].rename(columns=FATIGUE_COLUMNS).round(3), hide_index=True)
        st.download_button("导出筛选后的逐笔记录", view.to_csv(index=False).encode("utf-8-sig"),
                           "fatigue_history.csv", "text/csv", key="bo_dossier_fatigue_csv")


def current_owner():
    from bo_auth_store import COOKIE, find_session
    account = find_session(st.context.cookies.get(COOKIE, ""))
    return account["username"] if account else None


def render_log(strategy, version):
    st.caption("用同一个市场标识录入各阶段。每条记录保留原始证据、观测时间、写入时间和策略版本，可按市场追溯。")
    owner = current_owner()
    if not owner:
        st.info("登录会话结束后，需要重新登录才能读取或写入研究记录。")
        return

    with st.expander("新增模拟研究记录"):
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        with st.form(f"bo_dossier_{strategy}_record_form", clear_on_submit=False):
            left, right = st.columns(2)
            match = left.text_input("比赛对阵", max_chars=100)
            market_ref = right.text_input("市场标识", max_chars=160)
            phase = left.selectbox("阶段", PHASES[strategy])
            observation = right.text_input("观测时间（带时区）", value=now, max_chars=50)
            source = st.text_input("证据来源", max_chars=600, placeholder="快照链接、文件行号或核验出处")
            detail = st.text_area("观测值、规则判断或结算结果", max_chars=2000)
            submitted = st.form_submit_button("保存研究记录")
        if submitted:
            verified_owner = current_owner()
            if verified_owner != owner:
                st.error("登录会话已变化，请重新登录。")
                return
            try:
                created = append_event(owner, strategy, version, match, market_ref, phase, observation, source, detail)
            except (ValueError, sqlite3.Error) as error:
                st.error(str(error) if isinstance(error, ValueError) else "保存失败，请稍后重试。")
            else:
                if created:
                    st.success("已保存到研究日志。")
                else:
                    st.info("相同的研究记录已存在。")
    try:
        entries = events_for(owner, strategy)
    except sqlite3.Error:
        st.error("暂时无法读取研究日志。")
        return
    if not entries:
        st.info("此账号暂无研究记录。")
        return
    markets = sorted({event["market_ref"] for event in entries})
    selected = st.selectbox("按市场查看记录", ["全部", *markets], key=f"bo_dossier_{strategy}_market")
    shown = entries if selected == "全部" else [event for event in entries if event["market_ref"] == selected]
    labels = {
        "id": "记录编号", "version": "策略版本", "match": "比赛", "market_ref": "市场标识", "phase": "阶段",
        "observed_utc": "观测时间（UTC）", "source": "证据来源", "detail": "阶段结果",
        "saved_utc": "保存时间（UTC）",
    }
    st.dataframe(pd.DataFrame(shown).rename(columns=labels), hide_index=True)
    st.download_button("导出当前研究日志", export_events(shown), f"{strategy}_research_log.json",
                       "application/json", key=f"bo_dossier_{strategy}_log_json")


def report_panel(strategy, report):
    st.caption(report["summary"])
    for column, (label, number) in zip(st.columns(4), report["metrics"]):
        column.metric(label, number)
    process, testing, proof, log = st.tabs(["方案与流程", "回测与验证", "案例与原始资料", "模拟研究日志"])
    with process:
        st.subheader("量化研究的八个阶段")
        show_table(report["steps"], ["阶段", "做法", "原报告位置"])
        st.subheader("逐场记录顺序")
        show_table(report["schedule"], ["时点", "记录内容"])
    with testing:
        st.caption("本节汇总引用报告中的口径。费用情景、观测价与入场假设依原报告。")
        for table in report["tables"]:
            st.subheader(table["name"])
            show_table(table["rows"], table["headers"])
            st.caption(table["source"])
        if strategy == "fatigue":
            select_fatigue()
        else:
            st.info("当前已收录报告的 662 笔汇总和人工案例。逐笔价格、止损及结算明细需要原工作簿或回测脚本输出。")
    with proof:
        st.subheader("报告中的人工案例")
        show_table(report["cases"], ["日期", "比赛", "价格或报告收益", "报告记录"])
        st.caption(f"原报告{report['case_page']}。")
        st.subheader("来源核对记录")
        for note in report["notes"]:
            st.markdown(f"- {note}")
        st.caption(f"报告版本 · {report['version']} · {report['pages']} 页")
        try:
            pdf = (REPORT_DIR / report["file"]).read_bytes()
        except OSError:
            st.error("原报告文件暂不可读。")
        else:
            if sha256(pdf).hexdigest() != report["source_sha256"]:
                st.error("原报告文件校验失败。")
            else:
                st.download_button("下载原报告 PDF", pdf, report["original"], "application/pdf",
                                   key=f"bo_dossier_{strategy}_pdf")
        st.download_button("导出策略档案 JSON", json.dumps(report, ensure_ascii=False, indent=2),
                           f"{strategy}_dossier.json", "application/json", key=f"bo_dossier_{strategy}_json")
    with log:
        render_log(strategy, report["version"])


def render_report_dossiers():
    try:
        reports = json.loads((REPORT_DIR / REPORTS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st.error("暂时无法加载两份策略档案。")
        return
    options = ("price_reversal", "fatigue")
    strategy = st.radio("选择策略档案", options, format_func=lambda key: reports[key]["title"],
                        horizontal=True, key="bo_dossier_strategy")
    report_panel(strategy, reports[strategy])
