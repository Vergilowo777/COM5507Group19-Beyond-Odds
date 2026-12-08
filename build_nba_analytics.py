#!/usr/bin/env python3
"""Build read-only, privacy-minimized NBA analytics from an EXISTING collector run.

Uses only exported CSV and JSON snapshots. No network calls, API keys, bets,
trade execution, transaction hashes, or wallet addresses.

Metrics from trade executions must not be described as market mid-prices,
continuous order-book quotes, official Polymarket volume, or independent NBA outcomes.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def read_csv(path: Path):
    with path.open('r', newline='', encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)


def write_csv(path: Path, data: list[dict], fields: list[str]):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(data)


def parse_time(value: str):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def numeric(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def fresh():
    return {'trades': 0, 'shares': 0., 'notional': 0., 'weighted_price_sum': 0.,
            'low': None, 'high': None, 'first_dt': None, 'first_price': None,
            'last_dt': None, 'last_price': None}


def update(a, price, size, dt):
    a['trades'] += 1
    a['shares'] += size
    a['notional'] += price * size
    a['weighted_price_sum'] += price * size
    a['low'] = price if a['low'] is None else min(a['low'], price)
    a['high'] = price if a['high'] is None else max(a['high'], price)
    # For equal timestamps, CSV row order is used; millisecond ordering is not guaranteed.
    if a['first_dt'] is None or dt < a['first_dt']:
        a['first_dt'], a['first_price'] = dt, price
    if a['last_dt'] is None or dt >= a['last_dt']:
        a['last_dt'], a['last_price'] = dt, price


def fmt_dt(dt):
    return dt.isoformat() if dt else ''


def round_opt(n, digits=6):
    return round(n, digits) if n is not None else ''


def run(folder: Path):
    needed = ['nba_events.csv', 'nba_markets.csv', 'nba_trades.csv',
              'nba_prices.csv', 'trade_coverage.csv', 'summary.json']
    missing = [f for f in needed if not (folder/f).is_file()]
    if missing:
        raise SystemExit('Missing files: ' + ', '.join(missing))

    source_summary = json.loads((folder/'summary.json').read_text(encoding='utf-8'))
    events = {e['event_id']: e for e in read_csv(folder/'nba_events.csv')}
    markets = {m['market_id']: m for m in read_csv(folder/'nba_markets.csv')}
    coverage = {c['market_id']: c for c in read_csv(folder/'trade_coverage.csv')}
    markets_with_api_price = {p['condition_id'] for p in read_csv(folder/'nba_prices.csv')}

    token_label = {}
    for market_id, m in markets.items():
        try:
            tokens = json.loads(m.get('token_ids') or '[]')
            outcomes = json.loads(m.get('outcomes') or '[]')
            for i, token in enumerate(tokens):
                token_label[(market_id, str(token))] = str(outcomes[i]) if i < len(outcomes) else f'Token {i+1}'
        except (ValueError, TypeError):
            pass

    market_stats = defaultdict(fresh)
    token_stats = defaultdict(fresh)
    hourly_stats = defaultdict(fresh)
    rejected = {'unknown_market': 0, 'invalid_numeric': 0, 'invalid_timestamp': 0, 'invalid_token': 0}
    accepted_rows = 0
    for t in read_csv(folder/'nba_trades.csv'):
        mid, token = t.get('market_id',''), t.get('token_id','')
        if mid not in markets:
            rejected['unknown_market'] += 1
            continue
        if not token:
            rejected['invalid_token'] += 1
            continue
        price, size = numeric(t.get('price')), numeric(t.get('size_shares'))
        if price is None or size is None or not (0 <= price <= 1) or size <= 0:
            rejected['invalid_numeric'] += 1
            continue
        dt = parse_time(t.get('timestamp_utc', ''))
        if dt is None:
            rejected['invalid_timestamp'] += 1
            continue
        accepted_rows += 1
        hour = dt.replace(minute=0, second=0, microsecond=0)
        update(market_stats[mid], price, size, dt)
        update(token_stats[(mid, token)], price, size, dt)
        update(hourly_stats[(mid, token, hour)], price, size, dt)

    mrows = []
    for mid, m in markets.items():
        a = market_stats[mid]
        c = coverage.get(mid, {})
        e = events.get(m.get('event_id',''), {})
        mrows.append({
            'market_id':mid,
            'event_id':m.get('event_id',''),
            'question':m.get('question',''),
            'event_title':e.get('title',''),
            'game_start_time':m.get('game_start_time','') or e.get('game_start_time',''),
            'condition_id':m.get('condition_id',''),
            'observed_trade_rows':a['trades'],
            'observed_shares':round_opt(a['shares'],4),
            'observed_price_times_shares':round_opt(a['notional'],4),
            'first_trade_utc':fmt_dt(a['first_dt']),
            'last_trade_utc':fmt_dt(a['last_dt']),
            'trade_pagination_truncated':c.get('trade_truncated',''),
            'has_sampled_api_price':str(m.get('condition_id','') in markets_with_api_price).lower()
        })
    mrows.sort(key=lambda x: (-x['observed_trade_rows'], x['question']))
    mcols = ['market_id','event_id','question','event_title','game_start_time','condition_id',
             'observed_trade_rows','observed_shares','observed_price_times_shares',
             'first_trade_utc','last_trade_utc','trade_pagination_truncated','has_sampled_api_price']

    trows = []
    for (mid,token), a in token_stats.items():
        trows.append({
            'market_id':mid,
            'question':markets[mid].get('question',''),
            'token_id':token,
            'outcome':token_label.get((mid,token),'Unknown outcome'),
            'observed_trade_rows':a['trades'],
            'observed_shares':round_opt(a['shares'],4),
            'observed_price_times_shares':round_opt(a['notional'],4),
            'executed_price_first':a['first_price'],
            'executed_price_last':a['last_price'],
            'executed_price_min':a['low'],
            'executed_price_max':a['high'],
            'executed_price_vwap':round_opt(a['weighted_price_sum']/a['shares']) if a['shares'] else '',
            'first_trade_utc':fmt_dt(a['first_dt']),
            'last_trade_utc':fmt_dt(a['last_dt']),
        })
    trows.sort(key=lambda x: (x['market_id'], x['outcome']))
    tcols = ['market_id','question','token_id','outcome','observed_trade_rows','observed_shares',
             'observed_price_times_shares','executed_price_first','executed_price_last',
             'executed_price_min','executed_price_max','executed_price_vwap',
             'first_trade_utc','last_trade_utc']

    hrows = []
    for (mid,token,hour), a in hourly_stats.items():
        hrows.append({
            'market_id':mid,
            'question':markets[mid].get('question',''),
            'token_id':token,
            'outcome':token_label.get((mid,token),'Unknown outcome'),
            'hour_utc':hour.isoformat(),
            'observed_trade_rows':a['trades'],
            'observed_shares':round_opt(a['shares'],4),
            'observed_price_times_shares':round_opt(a['notional'],4),
            'executed_price_first':a['first_price'],
            'executed_price_high':a['high'],
            'executed_price_low':a['low'],
            'executed_price_last':a['last_price'],
            'executed_price_vwap':round_opt(a['weighted_price_sum']/a['shares']) if a['shares'] else '',
        })
    hrows.sort(key=lambda x: (x['market_id'],x['token_id'],x['hour_utc']))
    hcols = ['market_id','question','token_id','outcome','hour_utc','observed_trade_rows',
             'observed_shares','observed_price_times_shares','executed_price_first',
             'executed_price_high','executed_price_low','executed_price_last','executed_price_vwap']

    write_csv(folder/'nba_market_analytics.csv',mrows,mcols)
    write_csv(folder/'nba_token_analytics.csv',trows,tcols)
    write_csv(folder/'nba_trade_hourly.csv',hrows,hcols)

    no_api_price_with_trades = sum(x['observed_trade_rows'] and x['has_sampled_api_price']=='false' for x in mrows)
    details = {
        'source_run': str(folder),
        'source_collection_time_utc': source_summary.get('created_at_utc'),
        'market_rows':len(mrows),
        'tokens_with_trade_executions':len(trows),
        'hourly_outcome_buckets':len(hrows),
        'observed_trade_rows_accepted':accepted_rows,
        'observed_trade_rows_in_source':source_summary.get('trade_rows'),
        'markets_with_trades_but_no_api_price_rows':no_api_price_with_trades,
        'rejected_rows':rejected,
        'outputs':['nba_market_analytics.csv','nba_token_analytics.csv','nba_trade_hourly.csv','nba_analytics_for_ppt.md'],
        'caveats':[
            'These charts are built from recorded trade execution prices, NOT historical midquotes or order book prices.',
            'Hourly VWAP is computed as sum(price * size_shares) / sum(size_shares) for observed trades in an hour.',
            'Observed price times shares is a derived approximate notional, NOT independently verified official trading volume.',
            'The source collector used taker-only trade data; absence of page truncation does not prove full chain coverage.',
            'No NBA final results are independently matched here; no winning accuracy/backtest performance is claimed.',
            'Equal timestamps use CSV order; within-second open/close order is not guaranteed.',
        ],
    }
    (folder/'analytics_summary.json').write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf-8')
    report = f'''# NBA Trade-derived Analytics — PPT Evidence

Source: `{folder}`; collected (UTC): {source_summary.get('created_at_utc', 'unknown')}

## Results

- Markets in source catalog: **{len(mrows):,}**
- Observed trade records used: **{accepted_rows:,}** (of {source_summary.get('trade_rows', '?'):,} CSV rows)
- Outcome tokens with executions: **{len(trows):,}**
- Hourly token series points: **{len(hrows):,}**
- Markets having trade data but no sampled API price rows: **{no_api_price_with_trades:,}**
- Rejected trade rows: **{sum(rejected.values()):,}**

## How the visuals were built

1. Group trade data by market and outcome token.
2. Convert verified timestamps to UTC hour intervals.
3. Compute hourly trade count, execution-price OHLC, and execution-price VWAP.
4. Label the plotted series **trade-execution-derived hourly VWAP** rather than 'market probability' or 'historical bid/ask'.

## Market-level limitations

- Truncated trade feeds: {sum(str(m.get('trade_pagination_truncated')).lower()=='true' for m in mrows)} markets.
- Price history API sampling and trade-execution-derived prices are different datasets.
- No verified NBA game outcome labels or strategy backtest are included in this stage.

## Outputs

- `nba_market_analytics.csv` — per-market trade count and observed notional.
- `nba_token_analytics.csv` — per-outcome execution price statistics.
- `nba_trade_hourly.csv` — per-hour execution-price time series suitable for plotting.
- `analytics_summary.json` — inspectable counts and caveats.
'''
    (folder/'nba_analytics_for_ppt.md').write_text(report,encoding='utf-8')
    return details


def main():
    p = argparse.ArgumentParser(description='Create market analytics from an existing saved NBA collection run (no network)')
    p.add_argument('--run-dir',required=True,type=Path)
    args = p.parse_args()
    print(json.dumps(run(args.run_dir),ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
