"""Beyond Odds validation of live coverage, paper tests and access evidence."""
from base64 import b64encode
import json

import pandas as pd
import streamlit as st

from bo_team_names import display_teams, matchup_title
from streamlit.components.v1 import html

from nba_validation import build_report
from portal_ui import apply_style, banner

st.set_page_config(page_title="Validation Lab | Beyond Odds", layout="wide")
apply_style()
banner("赛中与策略验证", "赛中字段覆盖 · 真实盘口模拟 · ESPN 请求证据")
a, b = st.columns(2)
days = a.selectbox("最近数据范围", [3, 7, 14], index=1,
                   format_func=lambda value: f"最近 {value} 天")
b.button("刷新验证")
report = build_report(days)
coverage_tab, strategy_tab, espn_tab = st.tabs(["赛中覆盖", "前瞻模拟", "ESPN 访问记录"])
with coverage_tab:
    live = report["赛中覆盖"]
    a, b, c = st.columns(3)
    a.metric("有快照的比赛", live["全部观测比赛"])
    b.metric("采到赛中的比赛", live["捕捉到赛中的比赛"])
    c.metric("赛中快照", live["赛中快照"])
    if not live["赛中快照"]:
        st.info("所选窗口没有状态为进行中的快照。待下一场比赛期间采集后再核对字段。")
    st.dataframe(live["字段"], hide_index=True)
    st.caption("覆盖率分母为 BALLDONTLIE 标记进行中的快照。比分差要求同一快照同时有主客队比分。")
    if live["逐场"]:
        st.subheader("逐场采样时间和节次")
        st.dataframe([{**row, "比赛": matchup_title(row["比赛"])} for row in live["逐场"]], hide_index=True)
with strategy_tab:
    a, b = st.columns(2)
    a.metric("合格 CLOB 盘口行", report["合格 CLOB 行"])
    b.metric("Elo 已知历史赛果", report["Elo 已知赛果"])
    if not report["合格 CLOB 行"]:
        st.info("目前没有合格的真实盘口，策略收益仍没有可验证样本。")
    st.dataframe(report["模拟结果"], hide_index=True)
    st.caption("两个策略均在开赛前 6 小时决策，每次模拟 10 份。基准滑点 $0.005／份。体育吃单费参数为 0.05，具体市场费率仍须核实。")
    st.caption("以 NBA 终场胜负模拟兑付。ROI 为已结算样本总盈亏除以总成本。合格成交模拟仍存在挂单变化、延迟和撮合风险。")
    if report["决策明细"]:
        st.subheader("逐场决策")
        frame = pd.DataFrame(report["决策明细"])
        st.dataframe(display_teams(frame, "选中球队", "赛果胜方").assign(比赛=frame["比赛"].map(matchup_title)), hide_index=True)
        st.download_button("下载逐场模拟明细", frame.to_csv(index=False), "nba_forward_paper.csv")
    with st.expander("查看当前 CLOB 请求证据"):
        st.dataframe(report["CLOB 最近记录"], hide_index=True)

with espn_tab:
    access = report["ESPN 请求"]
    a, b, c, d = st.columns(4)
    a.metric("实际请求日志", access["总请求"])
    b.metric("HTTP 403", access["403 拒绝"])
    c.metric("HTTP 429", access["429 限流"])
    d.metric("明确挑战文字", access["明确挑战"])
    if not access["总请求"]:
        st.info("服务器没有可读的 ESPN 请求记录，无法判断该批采集是否遇到限制。")
    else:
        st.caption(f"日志覆盖 {access['最早（UTC）']} 至 {access['最晚（UTC）']}。")
        st.dataframe([{"HTTP 状态":status,"次数":count} for status,count in access["HTTP 状态分布"].items()],
                     hide_index=True)
        if access["证据"]:
            st.dataframe(access["证据"], hide_index=True)
        else:
            st.info("这批日志未发现访问拒绝、限流或明确的验证码／浏览器挑战记录。")
        st.caption("403 表示访问被拒，429 表示限流。只有日志带明确挑战信息时，才确认记录到验证挑战。")
report_json = json.dumps(report, ensure_ascii=False, indent=2)
report_b64 = b64encode(report_json.encode("utf-8")).decode("ascii")
html(
    '<style>'
    'body{margin:0;padding:4px;font:16px system-ui,sans-serif}'
    'a{display:inline-block;padding:8px 13px;border:1px solid #465873;'
    'border-radius:8px;color:#f2f5fa;background:#131f32;text-decoration:none}'
    'a:hover,a:focus-visible{border-color:#ffcb66;outline-offset:2px}'
    '</style>'
    '<a download="beyond_odds_validation.json" '
    f'href="data:application/json;base64,{report_b64}">下载完整验收报告</a>',
    height=55,
)
with st.expander("查看或复制报告 JSON"):
    st.code(report_json, language="json", height=300)
