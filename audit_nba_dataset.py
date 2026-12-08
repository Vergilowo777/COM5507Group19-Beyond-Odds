#!/usr/bin/env python3
"""Offline integrity audit for NBA Quant Starter V2 runs.

Usage:
    python audit_nba_dataset.py --run-dir data/runs/20261106T114812Z

Reads existing CSVs only; does not query APIs, place trades, or modify source data.
Outputs audit_results.json and audit_for_ppt.md in the selected run directory.
"""
from __future__ import annotations
import argparse
import collections
import csv
import json
from datetime import datetime
from pathlib import Path


def rows(path):
    with path.open('r', newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_tokens(value):
    try:
        arr = json.loads(value or '[]')
        return {str(x) for x in arr} if isinstance(arr, list) else set()
    except (TypeError, ValueError):
        return set()


def parse_dt(value):
    try:
        return datetime.fromisoformat((value or '').replace('Z', '+00:00'))
    except ValueError:
        return None


def audit(folder):
    required = ['summary.json','nba_events.csv','nba_markets.csv',
                'nba_trades.csv','nba_prices.csv','trade_coverage.csv']
    for name in required:
        if not (folder/name).is_file():
            raise SystemExit(f'Missing {folder/name}. Select an existing collection run folder.')
    summary = json.loads((folder/'summary.json').read_text(encoding='utf-8'))
    events = list(rows(folder/'nba_events.csv'))
    markets = list(rows(folder/'nba_markets.csv'))
    coverage = list(rows(folder/'trade_coverage.csv'))
    event_ids = {r['event_id'] for r in events}
    market_by_id = {r['market_id']: r for r in markets}
    market_by_condition = {r['condition_id']: r for r in markets}
    conditions = set(market_by_condition)
    tokens_by_condition = {c: parse_tokens(r.get('token_ids')) for c,r in market_by_condition.items()}

    metrics = {
        'events': len(events),
        'markets': len(markets),
        'trades': 0,
        'prices': 0,
        'duplicate_event_ids': len(events)-len(event_ids),
        'duplicate_market_ids': len(markets)-len(market_by_id),
        'duplicate_condition_ids': len(markets)-len(market_by_condition),
        'markets_with_unknown_event': sum(m.get('event_id') not in event_ids for m in markets),
        'trades_with_unknown_market': 0,
        'trades_with_unknown_condition': 0,
        'trades_with_market_condition_mismatch': 0,
        'trades_with_event_mismatch': 0,
        'trades_with_token_mismatch': 0,
        'trades_with_invalid_price': 0,
        'trades_with_invalid_size': 0,
        'trades_with_invalid_timestamp': 0,
        'prices_with_unknown_condition': 0,
        'prices_with_token_mismatch': 0,
        'prices_with_invalid_price': 0,
        'prices_with_invalid_timestamp': 0,
        'events_with_no_moneyline_market': len(event_ids - {r['event_id'] for r in markets}),
        'markets_without_trade_rows': 0,
        'markets_without_price_rows': 0,
        'truncated_markets': sum(str(r.get('trade_truncated','')).strip().lower() == 'true' for r in coverage),
        'trades_min_time_utc': None,
        'trades_max_time_utc': None,
    }
    trade_counts = collections.Counter()
    price_counts = collections.Counter()
    trade_min,trade_max = None,None
    for t in rows(folder/'nba_trades.csv'):
        metrics['trades'] += 1
        c,mid,e = t.get('condition_id',''),t.get('market_id',''),t.get('event_id','')
        trade_counts[c]+=1
        m = market_by_id.get(mid)
        if not m: metrics['trades_with_unknown_market']+=1
        if c not in conditions: metrics['trades_with_unknown_condition']+=1
        if m and c != m.get('condition_id'): metrics['trades_with_market_condition_mismatch']+=1
        if m and e != m.get('event_id'): metrics['trades_with_event_mismatch']+=1
        if c in conditions and tokens_by_condition.get(c) and t.get('token_id','') not in tokens_by_condition[c]:
            metrics['trades_with_token_mismatch']+=1
        p = as_float(t.get('price'))
        if p is None or not (0 <= p <= 1): metrics['trades_with_invalid_price']+=1
        v = as_float(t.get('size_shares'))
        if v is None or v <= 0: metrics['trades_with_invalid_size']+=1
        dt = parse_dt(t.get('timestamp_utc',''))
        if dt is None: metrics['trades_with_invalid_timestamp']+=1
        elif dt.tzinfo is not None:
            if trade_min is None or dt < trade_min: trade_min=dt
            if trade_max is None or dt > trade_max: trade_max=dt
    for p in rows(folder/'nba_prices.csv'):
        metrics['prices']+=1
        c = p.get('condition_id','')
        price_counts[c]+=1
        if c not in conditions: metrics['prices_with_unknown_condition']+=1
        if c in conditions and tokens_by_condition.get(c) and p.get('token_id','') not in tokens_by_condition[c]:
            metrics['prices_with_token_mismatch']+=1
        v=as_float(p.get('price'))
        if v is None or not (0 <= v <= 1): metrics['prices_with_invalid_price']+=1
        if parse_dt(p.get('timestamp_utc','')) is None: metrics['prices_with_invalid_timestamp']+=1
    metrics['trades_min_time_utc'] = trade_min.isoformat() if trade_min else None
    metrics['trades_max_time_utc'] = trade_max.isoformat() if trade_max else None
    metrics['markets_without_trade_rows'] = sum(trade_counts[c] == 0 for c in conditions)
    metrics['markets_without_price_rows'] = sum(price_counts[c] == 0 for c in conditions)

    truncated = sorted(
        [r for r in coverage if str(r.get('trade_truncated','')).strip().lower()=='true'],
        key=lambda x: int(x.get('trade_rows') or 0), reverse=True)
    truncated_detail=[]
    for r in truncated:
        m=market_by_id.get(r.get('market_id',''),{})
        truncated_detail.append({
            'market_id': r.get('market_id',''),
            'question': m.get('question',''),
            'trade_rows': int(r.get('trade_rows') or 0),
            'trade_pages': int(r.get('trade_pages') or 0)
        })
    source_rows = {
        'nba_events.csv': len(events),
        'nba_markets.csv': len(markets),
        'nba_trades.csv': metrics['trades'],
        'nba_prices.csv': metrics['prices']
    }
    summary_mismatches = {
        k:{'summary': summary.get(k),'actual_file_rows':v}
        for k,v in [('event_count',len(events)),('market_count',len(markets)),
                    ('trade_rows',metrics['trades']),('price_rows',metrics['prices'])]
        if summary.get(k) != v
    }
    report = {'run_directory':str(folder), 'summary_matches_csv':len(summary_mismatches)==0,
              'summary_mismatches':summary_mismatches, 'metrics':metrics,
              'truncated_market_details':truncated_detail,
              'source_table_rows':source_rows,
              'limitations':[
                'A 0-truncation mark only means the API reported no next page within the configured cap.',
                'NBA event discovery was not exhausted unless summary.json says so.',
                'Market close/settlement is not an independently validated NBA game score.',
                'Trade data is taker-side observed data, not a verified complete on-chain record.',
                'Price series are sampled, not historical order book snapshots.',
                'An absent game-level join must be resolved before claiming one event equals one NBA game.'
              ]}
    (folder/'audit_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    md=[
        '# NBA Data Quality & Integrity Audit',
        '',f'Run: `{folder}`','',
        '## Dataset scale','',
        '| CSV | Rows |','|---|---:|',
        *[f'| `{name}` | {n:,} |' for name,n in source_rows.items()],
        '', '## Cross-table and numeric checks','',
        '| Check | Flagged rows |','|---|---:|',
    ]
    check_names=[
        'markets_with_unknown_event','trades_with_unknown_market','trades_with_unknown_condition',
        'trades_with_market_condition_mismatch','trades_with_event_mismatch',
        'trades_with_token_mismatch','trades_with_invalid_price','trades_with_invalid_size',
        'trades_with_invalid_timestamp','prices_with_unknown_condition',
        'prices_with_token_mismatch','prices_with_invalid_price','prices_with_invalid_timestamp']
    md += [f'| {name} | {metrics[name]:,} |' for name in check_names]
    md += ['', '## Coverage & caveats','',
           f"- Events with no selected moneyline market: **{metrics['events_with_no_moneyline_market']:,}**",
           f"- Markets with no observed trade rows: **{metrics['markets_without_trade_rows']:,}**",
           f"- Markets with no sampled price rows: **{metrics['markets_without_price_rows']:,}**",
           f"- Markets truncated at configured trade pagination: **{metrics['truncated_markets']:,}**",
           f"- Summary counts equal CSV rows: **{report['summary_matches_csv']}**",
           f"- Earliest observed trade: `{metrics['trades_min_time_utc']}`",
           f"- Latest observed trade: `{metrics['trades_max_time_utc']}`",
           '', '## Markets needing further pagination','',
           '| Market ID | Question | Observed rows | Pages |','|---|---|---:|---:|']
    for d in truncated_detail:
        safe_question = d['question'].replace('|','/')
        md.append(f"| {d['market_id']} | {safe_question} | {d['trade_rows']:,} | {d['trade_pages']} |")
    if not truncated_detail: md.append('| None | — | — | — |')
    md += ['', '## Interpretation limits',''] + [f'- {x}' for x in report['limitations']]
    (folder/'audit_for_ppt.md').write_text('\n'.join(md)+'\n',encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser(description='Audit a saved Polymarket NBA collection run; no API calls')
    parser.add_argument('--run-dir',type=Path,required=True)
    args=parser.parse_args()
    report=audit(args.run_dir)
    print(json.dumps({'summary_matches_csv':report['summary_matches_csv'],
                      'metrics':report['metrics'],
                      'truncated_market_details':report['truncated_market_details']},
                     indent=2,ensure_ascii=False))
    print('Saved:',args.run_dir/'audit_for_ppt.md')

if __name__=='__main__':
    main()
