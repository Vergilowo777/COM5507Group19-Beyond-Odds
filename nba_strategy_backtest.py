#!/usr/bin/env python3
"""NBA Odds Lab: offline, pre-tipoff, trade-price-proxy strategy experiment.

No API calls or real trades. Requires the already-collected NBA run CSVs.
Results are NOT executable fills, trading recommendations, or a proven edge.
"""
from __future__ import annotations
import argparse
import bisect
import csv
import json
import math
import statistics
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path


def csv_rows(path):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def write_rows(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore')
        w.writeheader(); w.writerows(rows)


def parse_dt(value):
    try:
        dt=datetime.fromisoformat(str(value or '').replace('Z','+00:00'))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (TypeError, ValueError, OverflowError): return None


def parse_float(value):
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError): return None


def parse_list(value):
    try:
        r=json.loads(value)
        return [str(x) for x in r] if isinstance(r,list) else []
    except (TypeError, ValueError): return []


def norm(s): return str(s or '').strip().casefold()


def is_true(v): return str(v or '').strip().lower() in ('1','true','yes','y')


def load(run):
    markets={str(r['market_id']):r for r in csv_rows(run/'nba_markets.csv')}
    results={str(r['market_id']):r for r in csv_rows(run/'nba_market_results.csv')}
    coverage={str(r['market_id']):r for r in csv_rows(run/'trade_coverage.csv')} if (run/'trade_coverage.csv').exists() else {}
    valid={}
    for mid,m in markets.items():
        r=results.get(mid,{})
        tip=parse_dt(r.get('espn_tipoff_utc'))
        outs=parse_list(m.get('outcomes'))
        toks=parse_list(m.get('token_ids'))
        winner=norm(r.get('winning_outcome'))
        if r.get('match_status')!='matched_final' or not tip or len(outs)!=2 or len(toks)!=2 or len(set(toks))!=2:
            continue
        if sum(norm(o)==winner for o in outs)!=1: continue
        truncated=is_true(coverage.get(mid,{}).get('trade_truncated'))
        valid[mid]={'market':m,'tip':tip,'outcomes':outs,'tokens':toks,'winning_index':next(i for i,o in enumerate(outs) if norm(o)==winner),'truncated':truncated}
    times=defaultdict(list)
    scan=0; rejects=Counter()
    for t in csv_rows(run/'nba_trades.csv'):
        scan+=1
        mid=str(t.get('market_id',''))
        if mid not in valid:
            rejects['unmatched_market']+=1; continue
        token=str(t.get('token_id',''))
        if token not in valid[mid]['tokens']:
            rejects['unknown_token']+=1; continue
        dt=parse_dt(t.get('timestamp_utc'))
        price=parse_float(t.get('price'))
        size=parse_float(t.get('size_shares'))
        if dt is None or price is None or size is None or not 0<price<1 or not size>0:
            rejects['invalid_trade']+=1; continue
        times[(mid,token)].append((dt,price))
    for key in times: times[key].sort(key=lambda p:p[0])
    return valid, times, {'scanned':scan,'rejected':dict(rejects),'all_market_count':len(markets)}


def asof(series, cutoff, max_age_min):
    if not series: return None
    i=bisect.bisect_right(series,(cutoff,float('inf')))-1
    if i<0: return None
    t,p=series[i]
    age=(cutoff-t).total_seconds()/60
    if age < 0 or age > max_age_min: return None
    return {'dt':t,'price':p,'age_min':age}


def pair_snapshot(mid, info, times, hours, age_min, pair_gap_min, sum_tolerance):
    cutoff=info['tip']-timedelta(hours=hours)
    points=[asof(times.get((mid,tok),[]),cutoff,age_min) for tok in info['tokens']]
    if not all(points): return None,'stale_or_missing_outcome'
    gap=abs((points[0]['dt']-points[1]['dt']).total_seconds()/60)
    if gap>pair_gap_min: return None,'asynchronous_outcomes'
    total=points[0]['price']+points[1]['price']
    if abs(total-1)>sum_tolerance: return None,'inconsistent_price_pair'
    return {'cutoff':cutoff,'points':points,'gap_min':gap,'sum':total},''


def make_signal(strategy, mid, info, snap, chosen, delta=''):
    point=snap['points'][chosen]
    return {'strategy':strategy,'market_id':mid,
        'question':info['market'].get('question',''),'tipoff_utc':info['tip'].isoformat(),
        'entry_cutoff_utc':snap['cutoff'].isoformat(),
        'selected_outcome':info['outcomes'][chosen], 'selected_token_id':info['tokens'][chosen],
        'observed_entry_price':round(point['price'],8),
        'observed_trade_time_utc':point['dt'].isoformat(),
        'last_trade_staleness_min':round(point['age_min'],2),
        'outcome_timestamp_gap_min':round(snap['gap_min'],2),
        'price_pair_sum':round(snap['sum'],6), 'momentum_price_change':delta,
        'winning_outcome':info['outcomes'][info['winning_index']],
        'winner_indicator':int(chosen==info['winning_index']),
        'trade_data_truncated':str(info['truncated']).lower(),
        'phase':''}


def run_experiments(data, times, options):
    signals=[]; availability=[]; calibration=[]
    for mid,info in sorted(data.items(),key=lambda x:(x[1]['tip'],x[0])):
        reason=''
        if info['truncated'] and not options.include_truncated:
            availability.append({'market_id':mid,'strategy_group':'all','eligible':False,'reason':'pagination_truncated'})
            continue
        fast,err=pair_snapshot(mid,info,times,options.entry_hours,options.max_age_min,options.pair_gap_min,options.pair_sum_tolerance)
        if fast:
            prices=[p['price'] for p in fast['points']]
            fav=max(range(2),key=lambda i:prices[i]); dog=1-fav
            if options.favorite_low<=prices[fav]<=options.favorite_high:
                signals.append(make_signal('favorite',mid,info,fast,fav))
            if options.underdog_low<=prices[dog]<=options.underdog_high:
                signals.append(make_signal('underdog',mid,info,fast,dog))
            # Diagnostic only: normalization of two asynchronous execution prices is a proxy, not a quote.
            calibration.append({'market_id':mid,'tipoff_utc':info['tip'].isoformat(),
                'normalized_first_outcome_price':prices[0]/sum(prices),
                'first_outcome_won':int(info['winning_index']==0),
                'first_outcome_price':prices[0], 'second_outcome_price':prices[1],
                'pair_timestamp_gap_min':round(fast['gap_min'],2)})
            availability.append({'market_id':mid,'strategy_group':'favorite_underdog','eligible':True,'reason':'pass'})
        else:
            availability.append({'market_id':mid,'strategy_group':'favorite_underdog','eligible':False,'reason':err})
        recent,reason=pair_snapshot(mid,info,times,options.momentum_hours,options.max_age_min,options.pair_gap_min,options.pair_sum_tolerance)
        first_tok=info['tokens'][0]
        old_cutoff=info['tip']-timedelta(hours=options.momentum_history_hours)
        old=asof(times.get((mid,first_tok),[]),old_cutoff,options.history_max_age_min)
        if recent and old:
            delta=recent['points'][0]['price']-old['price']
            if abs(delta)>=options.momentum_threshold:
                following=0 if delta>0 else 1
                signals.append(make_signal('momentum',mid,info,recent,following,round(delta,6)))
                signals.append(make_signal('reversal',mid,info,recent,1-following,round(delta,6)))
                availability.append({'market_id':mid,'strategy_group':'momentum_reversal','eligible':True,'reason':'signal'})
            else:
                availability.append({'market_id':mid,'strategy_group':'momentum_reversal','eligible':False,'reason':'below_momentum_threshold'})
        else:
            availability.append({'market_id':mid,'strategy_group':'momentum_reversal','eligible':False,'reason':reason or 'missing_history_checkpoint'})
    # Chronological 70/30 descriptive split: not out-of-sample validation of chosen rules.
    chronological=sorted(data.items(),key=lambda x:(x[1]['tip'],x[0]))
    cutoff_idx=max(1,math.ceil(len(chronological)*0.7))
    early={mid for mid,_ in chronological[:cutoff_idx]}
    for row in signals: row['phase']='earlier_70pct' if row['market_id'] in early else 'later_30pct'
    return signals,availability,calibration


def stats(signals, costs=(0,0.01,0.03,0.05)):
    out=[]
    strategies=('favorite','underdog','momentum','reversal')
    for strategy in strategies:
        for phase in ('all','earlier_70pct','later_30pct'):
            sel=[x for x in signals if x['strategy']==strategy and (phase=='all' or x['phase']==phase)]
            sel.sort(key=lambda x:(x['tipoff_utc'],x['market_id']))
            for cost in costs:
                rets=[]
                for r in sel:
                    effective=r['observed_entry_price']+cost
                    # Fixed $1 nominal stake at a simulated proxy execution price.
                    rets.append(r['winner_indicator']/effective-1 if 0<effective<1 else None)
                rets=[x for x in rets if x is not None]
                n=len(rets)
                wins=sum(x['winner_indicator'] for x in sel)
                cumulative=0; peak=0; max_dd=0
                for v in rets:
                    cumulative+=v;peak=max(peak,cumulative);max_dd=max(max_dd,peak-cumulative)
                out.append({'strategy':strategy,'phase':phase,'cost_per_share':cost,
                    'signals':len(sel),'valid_valuation_count':n,'wins':wins,
                    'win_rate_pct':round(wins/len(sel)*100,3) if sel else '',
                    'mean_proxy_roi_pct':round(statistics.mean(rets)*100,3) if rets else '',
                    'median_proxy_roi_pct':round(statistics.median(rets)*100,3) if rets else '',
                    'sum_proxy_pnl_1usd_stakes':round(sum(rets),5) if rets else '',
                    'max_cumulative_drawdown_1usd_stakes':round(max_dd,5) if rets else '',
                    'caveat':'Proxy entry from last observed trade; no historical ask/liquidity/fees verified'})
    return out


def main(argv=None):
    ap=argparse.ArgumentParser(description='Offline NBA strategy lab; NO live trades')
    ap.add_argument('--run-dir',type=Path,required=True)
    ap.add_argument('--entry-hours',type=float,default=2)
    ap.add_argument('--momentum-hours',type=float,default=6)
    ap.add_argument('--momentum-history-hours',type=float,default=24)
    ap.add_argument('--max-age-min',type=float,default=180)
    ap.add_argument('--history-max-age-min',type=float,default=360)
    ap.add_argument('--pair-gap-min',type=float,default=120)
    ap.add_argument('--pair-sum-tolerance',type=float,default=0.15)
    ap.add_argument('--momentum-threshold',type=float,default=0.04)
    ap.add_argument('--favorite-low',type=float,default=0.55)
    ap.add_argument('--favorite-high',type=float,default=0.85)
    ap.add_argument('--underdog-low',type=float,default=0.15)
    ap.add_argument('--underdog-high',type=float,default=0.45)
    ap.add_argument('--include-truncated',action='store_true')
    a=ap.parse_args(argv)
    if a.entry_hours<=0 or a.momentum_hours<=0 or a.momentum_history_hours<=a.momentum_hours:
        ap.error('Lookback hours must be positive, with momentum history older than entry')
    if any(x<=0 for x in (a.max_age_min,a.history_max_age_min,a.pair_gap_min)):
        ap.error('Staleness and gap limits must be positive')
    if not 0<=a.pair_sum_tolerance<1 or not 0<a.momentum_threshold<1: ap.error('Invalid thresholds')
    if not (0<a.underdog_low<a.underdog_high<0.5<a.favorite_low<a.favorite_high<1): ap.error('Invalid favorite/underdog bands')
    needed=['nba_markets.csv','nba_trades.csv','nba_market_results.csv']
    missing=[x for x in needed if not (a.run_dir/x).is_file()]
    if missing: ap.error('Missing '+', '.join(missing))
    data,times,loadinfo=load(a.run_dir)
    sig,elig,cal=run_experiments(data,times,a)
    metrics=stats(sig)
    fields=['strategy','market_id','question','tipoff_utc','entry_cutoff_utc','selected_outcome','selected_token_id','observed_entry_price','observed_trade_time_utc','last_trade_staleness_min','outcome_timestamp_gap_min','price_pair_sum','momentum_price_change','winning_outcome','winner_indicator','trade_data_truncated','phase']
    metric_fields=['strategy','phase','cost_per_share','signals','valid_valuation_count','wins','win_rate_pct','mean_proxy_roi_pct','median_proxy_roi_pct','sum_proxy_pnl_1usd_stakes','max_cumulative_drawdown_1usd_stakes','caveat']
    write_rows(a.run_dir/'nba_strategy_signals.csv',sig,fields)
    write_rows(a.run_dir/'nba_strategy_metrics.csv',metrics,metric_fields)
    write_rows(a.run_dir/'nba_strategy_eligibility.csv',elig,['market_id','strategy_group','eligible','reason'])
    cal_fields=['market_id','tipoff_utc','normalized_first_outcome_price','first_outcome_won','first_outcome_price','second_outcome_price','pair_timestamp_gap_min']
    write_rows(a.run_dir/'nba_strategy_calibration.csv',cal,cal_fields)
    brier=statistics.mean([(r['normalized_first_outcome_price']-r['first_outcome_won'])**2 for r in cal]) if cal else None
    overview={'source_run':str(a.run_dir),'matched_markets':len(data),'markets_truncated':sum(x['truncated'] for x in data.values()),'trade_rows_scanned':loadinfo['scanned'], 'trade_rows_rejected':loadinfo['rejected'],
        'pre_tipoff_cutoff_hours':a.entry_hours,'momentum_cutoff_hours':a.momentum_hours,'momentum_history_hours':a.momentum_history_hours,
        'max_staleness_min':a.max_age_min,'history_max_staleness_min':a.history_max_age_min,
        'max_inter_outcome_timestamp_gap_min':a.pair_gap_min,'pair_sum_tolerance':a.pair_sum_tolerance,
        'exclude_truncated_by_default':not a.include_truncated,
        'eligible_markets_at_entry_cutoff':sum(e['strategy_group']=='favorite_underdog' and e['eligible'] for e in elig),
        'eligible_momentum_market_signals':sum(e['strategy_group']=='momentum_reversal' and e['eligible'] for e in elig),
        'calibration_market_count':len(cal),
        'diagnostic_brier_normalized_trade_proxy':round(brier,6) if brier is not None else None,
        'strategy_signal_counts':dict(Counter(x['strategy'] for x in sig)),
        'outputs':['nba_strategy_signals.csv','nba_strategy_metrics.csv','nba_strategy_eligibility.csv','nba_strategy_calibration.csv','nba_strategy_summary.json','nba_strategy_for_ppt.md'],
        'warnings':[
            'Entry prices are last observed trade executions as of a cutoff, not executable asks or synchronized quotes. Profits/ROI are optimistic scenario proxies and must not be marketed as realized or backtested executable returns.',
            'No look-ahead in signal or entry selection; winner labels are used only after signal generation for retrospective scoring.',
            'The ESPN game time is scheduled tipoff, not independently verified actual jump ball.',
            'Market selection and numeric thresholds are exploratory and may have selection bias; earlier/later temporal split is descriptive, not a genuine untouched out-of-sample test.',
            'Taker-only trade feed may omit fills, and pagination or missing pregame history can alter signal eligibility.',
            'Cost stress is a fixed extra entry-price assumption per share, NOT a verified spread/slippage/fees model.',
            'Brier score uses normalized, possibly asynchronous trade prices; it is diagnostic only, not valid official forecast accuracy.',
            'This code makes no trades, never requests API keys, and does not provide investment/betting advice.'
        ]}
    (a.run_dir/'nba_strategy_summary.json').write_text(json.dumps(overview,indent=2,ensure_ascii=False),encoding='utf-8')
    report=['# NBA Odds Lab — Exploratory Strategy Research',
        f"Source: `{a.run_dir}`",'',
        f"Matched markets: **{len(data)}**; scanned observed trades: **{loadinfo['scanned']:,}**",
        f"Eligible entry snapshots: **{overview['eligible_markets_at_entry_cutoff']}**; momentum-rule signals: **{overview['eligible_momentum_market_signals']}**",'',
        '## Rules (set before seeing scores)',
        f'- Favorite: higher execution-price outcome, price {a.favorite_low:.2f}–{a.favorite_high:.2f} at T−{a.entry_hours:g}h.',
        f'- Underdog: lower execution-price outcome, price {a.underdog_low:.2f}–{a.underdog_high:.2f} at T−{a.entry_hours:g}h.',
        f'- Momentum: follow token-0 change magnitude >= {a.momentum_threshold:.2f} between T−{a.momentum_history_hours:g}h and T−{a.momentum_hours:g}h.',
        '- Reversal: take the opposite outcome on the same momentum signal.',
        '', '## Scenario-only metrics (entry add-on cost = 0)',
        '| Strategy | Samples | Win rate | Mean proxy ROI |', '|---|---:|---:|---:|']
    for x in metrics:
        if x['phase']=='all' and x['cost_per_share']==0:
            report.append(f"| {x['strategy']} | {x['signals']} | {x['win_rate_pct'] or 'N/A'} | {x['mean_proxy_roi_pct'] if x['mean_proxy_roi_pct']!='' else 'N/A'} |")
    report+=['','## Limitations']+['- '+x for x in overview['warnings']]
    (a.run_dir/'nba_strategy_for_ppt.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print(json.dumps(overview,indent=2,ensure_ascii=False))
    return overview


if __name__=='__main__': main()
