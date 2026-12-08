"""Lightweight local NBA collection evidence dashboard (read-only)."""
from pathlib import Path
import json
import pandas as pd
import streamlit as st

st.set_page_config(page_title='NBA Odds Lab',page_icon='🏀',layout='wide')
st.title('NBA Odds Lab — Polymarket Data Evidence')
st.caption('Research dashboard. Not a trading or live betting service. Data are collected snapshots.')

root=Path(__file__).resolve().parent/'data'/'runs'
runs=sorted([p for p in root.iterdir() if p.is_dir() and (p/'summary.json').exists()],reverse=True) if root.exists() else []
if not runs:
    st.info('No collected runs yet. Run collector.py first. Demo/mock data is not shown as real data.')
    st.stop()
run=st.selectbox('Collection run',runs,format_func=lambda x:x.name)
summary=json.loads((run/'summary.json').read_text(encoding='utf-8'))
c1,c2,c3,c4=st.columns(4)
for c,name,key in zip((c1,c2,c3,c4),('NBA events','Markets','Observed trades','Price points'),('event_count','market_count','trade_rows','price_rows')):
    c.metric(name,f"{summary.get(key,0):,}")
st.caption('Collected UTC: '+summary.get('created_at_utc','unknown'))
st.warning('Page limits and price-history availability can make datasets incomplete. See the coverage and audit tables below.')

def load(name):
    path=run/(name+'.csv')
    return pd.read_csv(path,encoding='utf-8-sig') if path.exists() else pd.DataFrame()

section=st.tabs(['NBA markets','Prices','Trades','Quality & logs'])
with section[0]:
    df=load('nba_markets')
    st.subheader('Market catalog')
    if len(df):
        st.dataframe(df,hide_index=True,use_container_width=True)
        volumes=pd.to_numeric(df.get('volume',pd.Series(dtype='float')),errors='coerce').fillna(0)
        view=df.assign(volume_numeric=volumes).sort_values('volume_numeric',ascending=False).head(12)
        st.bar_chart(view.set_index('question')['volume_numeric'])
with section[1]:
    p=load('nba_prices')
    if len(p):
        ids=p['token_id'].astype(str).unique().tolist()
        token=st.selectbox('Outcome token',ids)
        d=p[p['token_id'].astype(str)==token].copy()
        d['timestamp_utc']=pd.to_datetime(d['timestamp_utc'],utc=True,errors='coerce')
        d['price']=pd.to_numeric(d['price'],errors='coerce')
        d=d.dropna(subset=['timestamp_utc','price']).sort_values('timestamp_utc')
        st.line_chart(d.set_index('timestamp_utc')['price'])
        st.dataframe(d,hide_index=True,use_container_width=True)
    else: st.info('No price points were available in this run.')
with section[2]:
    t=load('nba_trades')
    if len(t):
        public_view=t.drop(columns=['proxy_wallet','transaction_hash','row_hash'],errors='ignore')
        st.dataframe(public_view.head(1000),hide_index=True,use_container_width=True)
        st.caption('Showing first 1,000 rows. Wallet addresses, transaction hashes and record hashes are hidden from the public dashboard. Exact counts are in quality_report.csv.')
    else: st.info('No trade data available for this run.')
with section[3]:
    st.subheader('Data quality')
    st.dataframe(load('quality_report'),hide_index=True,use_container_width=True)
    st.subheader('Trade feed pagination coverage')
    st.dataframe(load('trade_coverage'),hide_index=True,use_container_width=True)
    st.subheader('API collection log')
    st.dataframe(load('collection_log'),hide_index=True,use_container_width=True)
    failures=json.loads((run/'failures.json').read_text(encoding='utf-8'))
    if failures: st.error(f'{len(failures)} collection steps failed; see failures.json')
    st.download_button('Download evidence report', (run/'report_for_ppt.md').read_text(encoding='utf-8'),file_name='nba_evidence_report.md')
