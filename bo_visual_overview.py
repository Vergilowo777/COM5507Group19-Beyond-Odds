"""Read-only NBA trade-execution analytics dashboard. No API keys or trading."""
from pathlib import Path
import json
import pandas as pd
import streamlit as st

from bo_team_names import display_teams, matchup_title, team_name

st.set_page_config(page_title='NBA Odds Lab | Research', page_icon='🏀', layout='wide')

# Beyond Odds web overview
from portal_ui import render_overview
render_overview()
st.caption('Historic research snapshots. No live odds, betting recommendations, execution, or wallet-level data.')
root = Path(__file__).resolve().parent/'data'/'runs'
runs = sorted([p for p in root.iterdir() if p.is_dir() and (p/'analytics_summary.json').is_file()], reverse=True) if root.exists() else []
if not runs:
    st.warning('Run build_nba_analytics.py on a saved collection folder first.')
    st.stop()
run = st.selectbox('Collection run', runs, format_func=lambda p: p.name)
summary = json.loads((run/'summary.json').read_text(encoding='utf-8'))
analytics = json.loads((run/'analytics_summary.json').read_text(encoding='utf-8'))

@st.cache_data(show_spinner=False)
def read(run_str, filename):
    p=Path(run_str)/filename
    return pd.read_csv(p,encoding='utf-8-sig',dtype={'market_id':'string','event_id':'string','token_id':'string','condition_id':'string'}) if p.is_file() else pd.DataFrame()

markets = read(str(run),'nba_market_analytics.csv')
if "question" in markets:
    markets = markets.assign(question=markets["question"].map(matchup_title))
hourly = read(str(run),'nba_trade_hourly.csv')
audit_file = run/'audit_results.json'
audit = json.loads(audit_file.read_text(encoding='utf-8')) if audit_file.is_file() else None

c1,c2,c3,c4 = st.columns(4)
c1.metric('NBA events',f"{summary.get('event_count',0):,}")
c2.metric('Moneyline markets',f"{summary.get('market_count',0):,}")
c3.metric('Observed trade rows',f"{summary.get('trade_rows',0):,}")
c4.metric('Truncated trade markets',f"{summary.get('trade_markets_truncated',0):,}")
st.caption('Collected at UTC: '+str(summary.get('created_at_utc','unknown')))
st.info('Plots below show **observed trade execution prices** and derived hourly VWAP, NOT quoted odds, midprices, complete market probabilities, or order-book depth.')

t1,t2,t3,t4,t5=st.tabs(['Market explorer','Trade-derived price trends','Data quality','Game results','PPT evidence'])
with t1:
    st.subheader('Observed trade activity by market')
    if not markets.empty:
        plot=markets.nlargest(15,'observed_trade_rows').copy()
        plot['market_label']=plot['question'].fillna('Market')+' ['+plot['market_id'].astype(str)+']'
        st.bar_chart(plot.set_index('market_label')['observed_trade_rows'],x_label='Market',y_label='Observed trades')
        st.dataframe(markets[['market_id','question','observed_trade_rows','observed_shares','observed_price_times_shares','trade_pagination_truncated','has_sampled_api_price']],hide_index=True,width='stretch')
        st.caption('Observed price × shares is a derived proxy for traded notional, not official reported market volume.')
with t2:
    st.subheader('Hourly trade-execution price trends')
    if hourly.empty:
        st.warning('No valid time-series buckets available.')
    else:
        choices=markets[['market_id','question']].drop_duplicates().copy()
        lookup={str(r['market_id']):str(r['question']) for _,r in choices.iterrows()}
        valid=[m for m in lookup if m in set(hourly['market_id'].astype(str))]
        chosen=st.selectbox('Game market',valid,format_func=lambda x: f'{lookup[x]} [{x}]') if valid else None
        if chosen:
            frame=hourly.loc[hourly['market_id'].astype(str)==chosen].copy()
            frame['hour_utc']=pd.to_datetime(frame['hour_utc'],utc=True,errors='coerce')
            frame['executed_price_vwap']=pd.to_numeric(frame['executed_price_vwap'],errors='coerce')
            frame['observed_trade_rows']=pd.to_numeric(frame['observed_trade_rows'],errors='coerce')
            frame=frame.dropna(subset=['hour_utc','executed_price_vwap'])
            tokens=frame[['token_id','outcome']].drop_duplicates()
            token_label={str(r['token_id']):str(team_name(r['outcome'])) for _,r in tokens.iterrows()}
            selected=st.selectbox('Outcome token',list(token_label),format_func=lambda x:f'{token_label[x]} [{x[:9]}…]')
            series=frame[frame['token_id'].astype(str)==selected].sort_values('hour_utc')
            if not series.empty:
                st.line_chart(series.set_index('hour_utc')['executed_price_vwap'],y_label='Hourly execution VWAP (0–1)')
                st.bar_chart(series.set_index('hour_utc')['observed_trade_rows'],y_label='Observed trades per hour')
                st.caption('Hours with zero observed trades are absent. Equal-timestamp ordering may affect first/last trade within an hour.')
                st.dataframe(series[['hour_utc','observed_trade_rows','executed_price_vwap','executed_price_high','executed_price_low']],hide_index=True,width='stretch')
with t3:
    st.subheader('Coverage and integrity')
    m1,m2,m3=st.columns(3)
    m1.metric('Markets without sampled API prices',audit['metrics']['markets_without_price_rows'] if audit else analytics['markets_with_trades_but_no_api_price_rows'])
    m2.metric('Events without selected moneyline',audit['metrics']['events_with_no_moneyline_market'] if audit else 'Not audited')
    m3.metric('Invalid linked trade rows',sum(audit['metrics'].get(k,0) for k in ['trades_with_unknown_market','trades_with_unknown_condition','trades_with_market_condition_mismatch','trades_with_event_mismatch','trades_with_token_mismatch']) if audit else 'Not audited')
    if audit:
        st.json(audit['metrics'],expanded=False)
    coverage=read(str(run),'trade_coverage.csv')
    if not coverage.empty:
        st.dataframe(coverage,hide_index=True,width='stretch')
    st.warning('Gamma event discovery and historical trade feeds may remain incomplete; a passed audit does not mean completeness or independently confirmed basketball results.')
with t4:
    st.subheader('Independent NBA final scores & pre-tipoff trade observations')
    st.caption('ESPN score linkage and observed trade-execution prices are separate sources. This is not a trading strategy, official odds, or a measure of forecast accuracy.')
    results_file = run/'nba_results_insights.csv'
    if not results_file.is_file():
        st.info('Results insight file not found. Run build_nba_results_insights.py for this collection.')
    else:
        game_results = read(str(run),'nba_results_insights.csv')
        if "question" in game_results:
            game_results = game_results.assign(question=game_results["question"].map(matchup_title))
        game_results = display_teams(game_results, "away_team", "home_team", "winner_abbr", "winning_outcome")
        insights_json=run/'nba_results_insights_summary.json'
        insights_summary=json.loads(insights_json.read_text(encoding='utf-8')) if insights_json.is_file() else {}
        a,b,c=st.columns(3)
        a.metric('Linked final games',f"{insights_summary.get('matched_final_markets',0):,}")
        b.metric('Markets with pre-tipoff observed trades',f"{insights_summary.get('markets_with_any_pretipoff_trades',0):,}")
        c.metric('Both outcome tokens observed before tipoff',f"{insights_summary.get('markets_with_both_outcomes_pretipoff_trades',0):,}")
        st.caption('Pre-tipoff interval: up to '+str(insights_summary.get('lookback_hours',24))+' hours before ESPN scheduled tipoff. No data at or after scheduled tipoff enters pregame calculations.')
        if not game_results.empty:
            display_cols=['question','game_date_et','away_team','away_score','home_team','home_score','winner_abbr','match_status','observed_trade_rows_24h','winning_token_last_price_24h','winning_token_last_age_min','trade_pagination_truncated']
            st.dataframe(game_results[[c for c in display_cols if c in game_results.columns]],hide_index=True,width='stretch')
            st.subheader('Individual market record')
            selector=game_results[['market_id','question']].drop_duplicates()
            labels={str(v['market_id']):str(v['question']) for _,v in selector.iterrows()}
            if labels:
                mid=st.selectbox('Matchup',list(labels),format_func=lambda x:f'{labels[x]} [{x}]',key='score_market')
                item=game_results[game_results['market_id'].astype(str)==mid].iloc[0]
                st.write(f"**Final:** {item.get('away_team','')} {item.get('away_score','')} – {item.get('home_score','')} {item.get('home_team','')}")
                st.write(f"**Winning market outcome:** {item.get('winning_outcome','')} · **Pre-tipoff last observed execution price:** {item.get('winning_token_last_price_24h','Not observed')}")
                st.caption('This price can be old and need not be contemporaneous with the opposing token. ESPN final results do not independently verify Polymarket settlement.')
            plot=game_results.copy()
            plot['winning_token_last_price_24h']=pd.to_numeric(plot['winning_token_last_price_24h'],errors='coerce')
            plot=plot.dropna(subset=['winning_token_last_price_24h'])
            if not plot.empty:
                st.subheader('Observed last pre-tipoff execution price for eventual winning outcome')
                # Simple 0–1 bins: descriptive coverage, not claimed probability calibration.
                plot['price_range']=pd.cut(plot['winning_token_last_price_24h'],bins=[0,.2,.4,.6,.8,1.000001],include_lowest=True,labels=['0–0.2','0.2–0.4','0.4–0.6','0.6–0.8','0.8–1.0'])
                counts=plot.groupby('price_range',observed=False).size().rename('Markets').reset_index()
                st.bar_chart(counts.set_index('price_range')['Markets'],y_label='Market count')
        st.warning('Interpret cautiously: trade collection may be partial; last executions are not synchronized pregame quotes; no prediction accuracy or return estimates are claimed.')
with t5:
    st.subheader('Download reproducible evidence')
    st.write('All numbers are derived from the selected locally saved run; no demonstration data are invented.')
    for file in ['nba_results_insights_for_ppt.md','nba_results_for_ppt.md','nba_analytics_for_ppt.md','audit_for_ppt.md','report_for_ppt.md','nba_results_insights.csv','nba_market_results.csv','nba_market_analytics.csv','nba_trade_hourly.csv']:
        p=run/file
        if p.exists():
            st.download_button(f'Download {file}',data=p.read_bytes(),file_name=file,mime='text/markdown' if file.endswith('.md') else 'text/csv',key=file)
    st.code('python build_nba_analytics.py --run-dir data/runs/'+run.name)
