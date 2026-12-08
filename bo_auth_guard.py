"""Recheck browser sessions for every Streamlit page execution."""
from html import escape

import streamlit as st

from bo_auth_store import COOKIE, ENABLED, find_session, logout_proof


def require_session():
    if not ENABLED.is_file():
        return
    token = st.context.cookies.get(COOKIE, "")
    account = find_session(token)
    if account is None:
        st.session_state.clear()
        st.info("登录会话已结束，请重新登录。")
        st.html('<a href="/login" target="_self">返回登录页</a>')
        st.stop()
    proof = escape(logout_proof(token), quote=True)
    st.sidebar.html(
        '<style>.bo-signout{margin:.2rem 0 .5rem}.bo-signout button{cursor:pointer;'
        'border:1px solid #536781;color:inherit;background:transparent;border-radius:7px;'
        'padding:.45rem .75rem;font:inherit}.bo-signout button:focus-visible{outline:2px solid #8dc8ff}</style>'
        '<form class="bo-signout" method="post" action="/logout" target="_self">'
        f'<input type="hidden" name="logout_proof" value="{proof}">'
        '<button type="submit">退出登录</button></form>'
    )
