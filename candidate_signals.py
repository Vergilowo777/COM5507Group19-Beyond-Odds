#!/usr/bin/env python3
"""Research-only candidate signals (NO order placement).

Inputs are explicit, timestamped CSVs obtained from authorized sources. This script
never fetches a live order book or uses post-tipoff results as pregame features.
It checks quotes available at `--as-of` and rejects stale/future entries.
"""
import argparse
from datetime import datetime, timezone, timedelta
from math import pow
from pathlib import Path
import pandas as pd


def utc(x):
    return pd.to_datetime(x, utc=True, errors='coerce')


def load(path, required):
    d=pd.read_csv(path,dtype=str)
    missing=set(required).difference(d.columns)
    if missing: raise ValueError(f'{path}: missing {sorted(missing)}')
    return d


def elo_model(historical, asof):
    """Order chronologically; only known completed games before evaluation time."""
    d=historical.copy()
    d['game_time']=utc(d.espn_tipoff_utc)
    for name in ['home_score','away_score']:
        d[name]=pd.to_numeric(d[name],errors='coerce')
    d=d[(d.game_time < asof) & d.home_score.notna() & d.away_score.notna()]
    d=d.sort_values('game_time')
    ratings={};counts={}
    for r in d.itertuples(index=False):
        a,b=r.home_abbr,r.away_abbr
        if not isinstance(a,str) or not isinstance(b,str) or a==b:continue
        ha=ratings.get(a,1500.); ab=ratings.get(b,1500.)
        eh=1/(1+10**((ab-(ha+60.))/400))
        outcome=1. if r.home_score>r.away_score else 0. if r.home_score<r.away_score else .5
        change=20*(outcome-eh)
        ratings[a]=ha+change;ratings[b]=ab-change
        counts[a]=counts.get(a,0)+1;counts[b]=counts.get(b,0)+1
    return ratings,counts


def eval_one(m,history,trend,asof,min_games,margin,min_depth,max_quote_age):
    result=[]
    gid=str(m.espn_game_id)
    tipoff=utc(m.tipoff_utc)
    quote=utc(m.quote_utc)
    basic={'game_id':gid,'tipoff_utc':str(tipoff),'asof_utc':str(asof),'source_quote_utc':str(quote),
           'home_abbr':m.home_abbr,'away_abbr':m.away_abbr}
    if pd.isna(tipoff) or pd.isna(quote) or tipoff <= asof or quote>asof or (asof-quote)>pd.Timedelta(minutes=max_quote_age):
        for s in ['Elo_Value','Reversal_V2']:
            result.append({**basic,'strategy':s,'signal':'SKIP','selected_abbr':None,'reason':'not_pregame_or_quote_not_fresh','score':None})
        return result
    asks={m.home_abbr:float(m.home_ask),m.away_abbr:float(m.away_ask)}
    sizes={m.home_abbr:float(m.home_ask_size),m.away_abbr:float(m.away_ask_size)}
    if any(not 0<p<1 for p in asks.values()) or any(v<min_depth for v in sizes.values()):
        for s in ['Elo_Value','Reversal_V2']:
            result.append({**basic,'strategy':s,'signal':'SKIP','selected_abbr':None,'reason':'invalid_ask_or_insufficient_depth','score':None})
        return result
    ratings,counts=elo_model(history,asof)
    home=m.home_abbr;away=m.away_abbr
    if min(counts.get(home,0),counts.get(away,0)) < min_games:
        result.append({**basic,'strategy':'Elo_Value','signal':'SKIP','selected_abbr':None,'reason':f'elo_history_under_{min_games}_games_per_team','score':None})
    else:
        ph=1/(1+10**((ratings.get(away,1500.)-(ratings.get(home,1500.)+60.))/400))
        # Fee formula is an explicit research estimate, not venue-confirmed per-market fees.
        opportunities=[(p-(asks[t]+0.05*asks[t]*(1-asks[t])+0.005),t,p) for t,p in ((home,ph),(away,1-ph))]
        edge,chosen,pmodel=max(opportunities)
        ok=edge>=margin
        result.append({**basic,'strategy':'Elo_Value','signal':'CANDIDATE' if ok else 'SKIP','selected_abbr':chosen if ok else None,'reason':f'model_p={pmodel:.4f}; edge={edge:.4f}; threshold={margin:.4f}','score':round(edge,6)})
    # Reversal at T-6h with an independent, comparable T-24h benchmark.
    if trend.empty:
        result.append({**basic,'strategy':'Reversal_V2','signal':'SKIP','selected_abbr':None,'reason':'no_quote_history','score':None})
        return result
    sub=trend[trend['espn_game_id'].astype(str).eq(gid)].copy()
    sub['quote_utc']=utc(sub.quote_utc)
    sub['ask']=pd.to_numeric(sub['ask'],errors='coerce')
    cut24=tipoff-pd.Timedelta(hours=24); cut6=tipoff-pd.Timedelta(hours=6)
    # No future data at any historical decision cutoff.
    if asof < cut6:
        result.append({**basic,'strategy':'Reversal_V2','signal':'SKIP','selected_abbr':None,'reason':'before_T_minus_6h_decision_window','score':None})
        return result
    best=[]
    for team in (home,away):
        teamrows=sub[sub.team_abbr.eq(team)].copy()
        if teamrows.empty:continue
        matches=[]
        for c in (cut24,cut6):
            good=teamrows[(teamrows.quote_utc<=c)&(teamrows.quote_utc>=c-pd.Timedelta(minutes=90))].sort_values('quote_utc')
            if good.empty:break
            matches.append(float(good.iloc[-1]['ask']))
        if len(matches)==2:
            best.append((matches[1]-matches[0],team))
    if not best:
        result.append({**basic,'strategy':'Reversal_V2','signal':'SKIP','selected_abbr':None,'reason':'no_comparable_T24_T6_quote_pair','score':None})
    else:
        delta,team=max(best,key=lambda x:abs(x[0]))
        chosen=away if team==home else home if delta>0 else team
        # If price fell, favor the side that fell; if rose, favor its opponent.
        if delta<0:chosen=team
        ok=abs(delta)>=0.04
        result.append({**basic,'strategy':'Reversal_V2','signal':'CANDIDATE' if ok else 'SKIP','selected_abbr':chosen if ok else None,'reason':f'price_delta={delta:+.4f}; threshold=0.0400','score':round(abs(delta),6)})
    return result


def main():
    ap=argparse.ArgumentParser(description='Two research strategy signals; no funds or order placement')
    ap.add_argument('--latest',required=True,help='CSV with verified, timestamped Polymarket best ask & size by ESPN game')
    ap.add_argument('--history',required=True,help='Historical ESPN results CSV; older games ONLY')
    ap.add_argument('--quotes',required=True,help='Timestamped historical best ask CSV, for Reversal V2')
    ap.add_argument('--as-of',default=datetime.now(timezone.utc).isoformat())
    ap.add_argument('--output',default='data/candidate_signals.csv')
    ap.add_argument('--min-elo-games',type=int,default=10)
    ap.add_argument('--edge-threshold',type=float,default=.08)
    ap.add_argument('--min-ask-size',type=float,default=10)
    ap.add_argument('--max-quote-age-min',type=int,default=5)
    args=ap.parse_args()
    latest=load(args.latest,['espn_game_id','tipoff_utc','home_abbr','away_abbr','home_ask','away_ask','home_ask_size','away_ask_size','quote_utc'])
    history=load(args.history,['espn_tipoff_utc','home_abbr','away_abbr','home_score','away_score'])
    quote=load(args.quotes,['espn_game_id','team_abbr','quote_utc','ask'])
    asof=utc(args.as_of)
    if pd.isna(asof) or asof>pd.Timestamp.now(tz='UTC')+pd.Timedelta(seconds=15):
        ap.error('--as-of must be a valid UTC time no later than now')
    results=[]
    for m in latest.itertuples(index=False):
        results+=eval_one(m,history,quote,asof,args.min_elo_games,args.edge_threshold,args.min_ask_size,args.max_quote_age_min)
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(results).to_csv(output,index=False)
    print(f'Research-only signal evaluation rows={len(results)}, candidates={sum(x["signal"]=="CANDIDATE" for x in results)}, file={output}')
    print('No trade placed. Candidate != profitable/feasible order. Need market mapping and genuine execution quotes.')

if __name__=='__main__':main()
