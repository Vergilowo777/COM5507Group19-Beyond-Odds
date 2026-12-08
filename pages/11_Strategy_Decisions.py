"""Read the server's stored pregame research decisions."""
from base64 import b64encode
from contextlib import closing
import json

import pandas as pd
import streamlit as st

from bo_team_names import decision_evidence, team_name
from streamlit.components.v1 import html

from portal_ui import apply_style, banner, local_time
from strategy_decisions import DB, NAMES, read_connection, rows

st.set_page_config(page_title="Strategy Decisions | Beyond Odds", layout="wide")
apply_style()
banner("自动策略决策日志", "Elo Value 与 Reversal V2 · 决策窗口为开赛前 6 小时")
st.button("刷新决策日志")
if not DB.is_file():
    st.info("等待服务器首次检查。")
    st.stop()

with closing(read_connection(DB)) as conn:
    runner = conn.execute("SELECT enabled_utc, last_checked_utc FROM decision_runner WHERE id = 1").fetchone()
    totals = dict(conn.execute("SELECT status, COUNT(*) FROM strategy_decisions GROUP BY status"))
    decisions = rows(conn, """
        SELECT * FROM strategy_decisions ORDER BY cutoff_utc DESC, game_id, strategy LIMIT 500
    """)

a, b, c, d = st.columns(4)
a.metric("最近后台检查（UTC+8）", local_time(runner["last_checked_utc"]) if runner else "—")
b.metric("累计跳过", totals.get("跳过", 0))
c.metric("累计模拟入场", totals.get("模拟入场", 0))
d.metric("累计错过窗口", totals.get("错过决策窗口", 0))
if runner:
    st.caption(f"日志启用（UTC+8） {local_time(runner['enabled_utc'])}")
if not decisions:
    st.info("后台检查已就绪。等赛程到达首个决策时点，结果会写入日志。")
    st.stop()

left, right = st.columns(2)
strategy = left.selectbox("策略", ["全部", *NAMES])
status = right.selectbox("结果", ["全部", "跳过", "模拟入场", "错过决策窗口"])
view = [r for r in decisions if (strategy == "全部" or r["strategy"] == strategy)
        and (status == "全部" or r["status"] == status)]
st.caption("筛选范围为最近 500 条存档。时间显示为 UTC+8；导出保留完整 UTC 时间戳。")
if not view:
    st.info("当前条件下没有存档。")
    st.stop()

frame = pd.DataFrame(view)
display = pd.DataFrame({
    "比赛日（美东）": frame["game_date_et"],
    "对阵": frame["away"].map(team_name) + " vs " + frame["home"].map(team_name),
    "策略": frame["strategy"],
    "决策时点（UTC+8）": frame["cutoff_utc"].map(local_time),
    "检查时间（UTC+8）": frame["recorded_utc"].map(local_time),
    "结果": frame["status"],
    "原因": frame["reason"],
})
st.dataframe(display, hide_index=True)
labels = {i: f"{item['决策时点（UTC+8）']} · {item['对阵']} · {item['策略']}"
          for i, item in display.iterrows()}
idx = st.selectbox("查看一条决策的证据", list(labels), format_func=labels.__getitem__)
row = view[idx]
evidence = json.loads(row["evidence_json"])
clob = evidence.get("CLOB", {})
denied = clob.get("此前访问拒绝")
if denied:
    st.caption(f"此前 CLOB 访问拒绝 · HTTP {denied['http_status']} · {local_time(denied['observed_utc'])}（UTC+8）")
st.json({
    "规则版本": row["rule_version"], "市场条件 ID": row["condition_id"], "选中球队": team_name(row["selected_team"]),
    "观察卖一": row["observed_best_ask"], "估计入场成本（美元）": row["estimated_cost"], **decision_evidence(evidence),
}, expanded=False)

contents = json.dumps([{**r, "evidence_json": json.loads(r["evidence_json"])} for r in view],
                      ensure_ascii=False, indent=2)
payload = b64encode(contents.encode("utf-8")).decode("ascii")
html(
    '<style>body{margin:4px;font:16px system-ui}a{display:inline-block;padding:9px 13px;'
    'border:1px solid #465873;border-radius:8px;color:#f2f5fa;background:#131f32;text-decoration:none}'
    'a:hover,a:focus-visible{border-color:#ffcb66}</style>'
    '<a download="nba_strategy_decisions.json" '
    f'href="data:application/json;base64,{payload}">下载当前决策日志</a>',
    height=55,
)
with st.expander("查看或复制日志 JSON"):
    readable = [dict(r, away=team_name(r["away"]), home=team_name(r["home"]),
                     selected_team=team_name(r["selected_team"]),
                     evidence_json=decision_evidence(json.loads(r["evidence_json"]))) for r in view]
    st.code(json.dumps(readable, ensure_ascii=False, indent=2), language="json", height=300)
