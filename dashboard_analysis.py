"""Chinese navigation for the Beyond Odds Streamlit workbench."""

import streamlit as st

pages = [
    st.Page("pages/11_Strategy_Decisions.py", title="策略决策", url_path="Strategy_Decisions"),
    st.Page("bo_visual_overview.py", title="数据总览", default=True),
    st.Page("pages/06_NBA_Live_Data.py", title="NBA 实时数据", url_path="NBA_Live_Data"),
    st.Page("pages/07_NBA_Scoreboard.py", title="NBA 赛况", url_path="NBA_Scoreboard"),
    st.Page("pages/08_Strategy_Lab.py", title="策略实验室", url_path="Strategy_Lab"),
    st.Page("pages/09_NBA_Orderbook.py", title="NBA 盘口", url_path="NBA_Orderbook"),
    st.Page("pages/10_Validation_Lab.py", title="验证实验室", url_path="Validation_Lab"),
]

st.navigation(pages).run()
