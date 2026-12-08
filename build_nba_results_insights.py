#!/usr/bin/env python3
"""Offline NBA result enrichment: link independent final scores to observed PRE-tipoff trades.

Produces research descriptors only. This does NOT infer prediction accuracy, independent
probability calibration, market returns, or full trade history. No network access.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
from datetime import datetime, timezone, timedelta
from pathlib import Path


def rows(path):
    with path.open('r', newline='', encoding='utf-8-sig') as handle:
        yield from csv.DictReader(handle)


def dtparse(v):
    if not str(v or '').strip():
        return None
    try:
        result = datetime.fromisoformat(str(v).strip().replace('Z','+00:00'))
        return result.astimezone(timezone.utc) if result.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def validfloat(v):
    try:
        n=float(v)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def parse_list(v):
    try:
        x=json.loads(v or '[]')
        return [str(y) for y in x] if isinstance(x,list) else []
    except (TypeError, ValueError):
        return []


def result_rows(run, window_hours):
    markets={str(m['market_id']):m for m in rows(run/'nba_markets.csv')}
    results={str(m['market_id']):m for m in rows(run/'nba_market_results.csv')}
    coverage={str(m['market_id']):m for m in rows(run/'trade_coverage.csv')} if (run/'trade_coverage.csv').exists() else {}
    tipoffs={m:dtparse(r.get('espn_tipoff_utc')) for m,r in results.items()}
    tokens={}
    for mid,market in markets.items():
        outcomes=parse_list(market.get('outcomes'))
        tids=parse_list(market.get('token_ids'))
        tokens[mid] = {tid:outcomes[i] for i,tid in enumerate(tids) if i < len(outcomes)}

    last={}
    pre_counts={}
    rejected={'unknown_market':0,'invalid_datetime':0,'invalid_trade':0,'unknown_token':0}
    scanned=0
    for t in rows(run/'nba_trades.csv'):
        scanned+=1
        mid=str(t.get('market_id') or '')
        tip=tipoffs.get(mid)
        if mid not in markets or mid not in results:
            rejected['unknown_market']+=1
            continue
        tok=str(t.get('token_id') or '')
        if tok not in tokens[mid]:
            rejected['unknown_token']+=1
            continue
        at=dtparse(t.get('timestamp_utc'))
        if at is None:
            rejected['invalid_datetime']+=1
            continue
        price=validfloat(t.get('price'))
        size=validfloat(t.get('size_shares'))
        if price is None or size is None or not 0 <= price <= 1 or size<=0:
            rejected['invalid_trade']+=1
            continue
        if not tip or not tip-timedelta(hours=window_hours) <= at < tip:
            continue
        pre_counts[mid]=pre_counts.get(mid,0)+1
        key=(mid,tok)
        # Equal timestamps use row order; no subsecond ordering claim.
        if key not in last or at >= last[key][0]:
            last[key]=(at,price)
    out=[]
    fields=['market_id','question','match_status','espn_game_id','game_date_et','tipoff_utc',
            'home_team','away_team','home_score','away_score','winner_abbr','winning_outcome',
            'winning_token_id','observed_trade_rows_24h','winning_token_last_price_24h',
            'winning_token_last_trade_utc','winning_token_last_age_min',
            'other_token_last_price_24h','both_outcomes_observed_24h','trade_pagination_truncated',
            'data_note']
    for mid,market in markets.items():
        r=results.get(mid,{})
        tip=tipoffs.get(mid)
        winner_label=(r.get('winning_outcome') or '').strip()
        winner_tokens=[tid for tid,label in tokens.get(mid,{}).items() if label.strip() == winner_label] if winner_label else []
        wt=winner_tokens[0] if len(winner_tokens)==1 else ''
        wlast=last.get((mid,wt)) if wt else None
        other_toks=[tid for tid in tokens.get(mid,{}) if tid!=wt] if wt else []
        other=last.get((mid,other_toks[0])) if len(other_toks)==1 else None
        out.append({
            'market_id':mid,
            'question':r.get('question') or market.get('question',''),
            'match_status':r.get('match_status','unmatched'),
            'espn_game_id':r.get('espn_game_id',''),
            'game_date_et':r.get('espn_game_date_et') or r.get('market_game_date_et',''),
            'tipoff_utc':r.get('espn_tipoff_utc',''),
            'home_team':r.get('home_abbr',''),
            'away_team':r.get('away_abbr',''),
            'home_score':r.get('home_score',''),
            'away_score':r.get('away_score',''),
            'winner_abbr':r.get('winner_abbr',''),
            'winning_outcome':winner_label,
            'winning_token_id':wt,
            'observed_trade_rows_24h':pre_counts.get(mid,0),
            'winning_token_last_price_24h':round(wlast[1],6) if wlast else '',
            'winning_token_last_trade_utc':wlast[0].isoformat() if wlast else '',
            'winning_token_last_age_min':round((tip-wlast[0]).total_seconds()/60,2) if wlast and tip else '',
            'other_token_last_price_24h':round(other[1],6) if other else '',
            'both_outcomes_observed_24h':str(bool(wlast and other)).lower(),
            'trade_pagination_truncated':str(coverage.get(mid,{}).get('trade_truncated','')).lower(),
            'data_note':'Pre-tipoff TRADE EXECUTIONS only; no order-book quote or prediction accuracy.'
        })
    summary={
        'source_run':str(run),
        'lookback_hours':window_hours,
        'market_count':len(markets),
        'matched_final_markets':sum(x['match_status']=='matched_final' for x in out),
        'markets_with_any_pretipoff_trades':sum(x['observed_trade_rows_24h']>0 for x in out),
        'markets_with_winner_token_pretipoff_price':sum(x['winning_token_last_price_24h']!='' for x in out),
        'markets_with_both_outcomes_pretipoff_trades':sum(x['both_outcomes_observed_24h']=='true' for x in out),
        'truncated_market_count':sum(x['trade_pagination_truncated']=='true' for x in out),
        'trade_rows_scanned':scanned,
        'rejected_trade_rows':rejected,
        'outputs':['nba_results_insights.csv','nba_results_insights_summary.json','nba_results_insights_for_ppt.md'],
        'caveats':[
            'Game outcomes are ESPN-reported scores matched by teams and Eastern game date, not Polymarket settlement.',
            'Pre-tipoff window uses ESPN tipoff scheduled time, not verified actual jump-ball time.',
            'Only observed trade executions are used; missing executions do not imply missing quotes or no trades on chain.',
            'Last observed execution can be stale and is NOT a timestamp-synchronized quote; other outcome prices may be from a different time.',
            'The capture is partial for some markets and the taker-only feed is not a full chain audit.',
            'No forecast accuracy, investment returns, profitability, or causal inference is asserted.',
        ]
    }
    return out, fields, summary


def main():
    p=argparse.ArgumentParser(description='Offline independent final-score / pre-tipoff-trade linkage')
    p.add_argument('--run-dir',type=Path,required=True)
    p.add_argument('--lookback-hours',type=float,default=24.0)
    args=p.parse_args()
    if not 0 < args.lookback_hours <= 168:
        p.error('--lookback-hours must be greater than 0 and <= 168')
    needed=['nba_markets.csv','nba_trades.csv','nba_market_results.csv']
    missing=[x for x in needed if not (args.run_dir/x).is_file()]
    if missing: p.error('Missing files: '+', '.join(missing))
    out, fields, summary=result_rows(args.run_dir,args.lookback_hours)
    with (args.run_dir/'nba_results_insights.csv').open('w',newline='',encoding='utf-8-sig') as handle:
        writer=csv.DictWriter(handle,fieldnames=fields)
        writer.writeheader()
        writer.writerows(out)
    (args.run_dir/'nba_results_insights_summary.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding='utf-8')
    report='''# NBA Scores + Pre-tipoff Execution Snapshot — PPT Evidence

This report relates **independent NBA final scores** to **observed pre-tipoff trade executions**. It does NOT measure a proven predictive edge.

'''
    report+='\n'.join(f'- {key}: **{val:,}**' if isinstance(val,int) else f'- {key}: **{val}**' for key,val in summary.items() if key in ['market_count','matched_final_markets','markets_with_any_pretipoff_trades','markets_with_winner_token_pretipoff_price','markets_with_both_outcomes_pretipoff_trades','lookback_hours','truncated_market_count','trade_rows_scanned'])
    report+='\n\n## Method\n\n1. Match finalized games by unique teams and US Eastern game date (from results integration).\n2. Identify the official winner from ESPN final scores and map the labeled market outcome to a token.\n3. Restrict trades to the 24h window strictly **before the ESPN scheduled tipoff time**.\n4. For each outcome, take its latest observed execution price in the window; missing values stay blank.\n\n## Caveats\n\n'
    report+='\n'.join('- '+x for x in summary['caveats'])+'\n'
    (args.run_dir/'nba_results_insights_for_ppt.md').write_text(report,encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__': main()
