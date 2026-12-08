#!/usr/bin/env python3
"""Public, read-only Polymarket NBA dataset collector. Python 3.9+.

This script writes a timestamped, auditable research snapshot. A cap on pages is
*not* a full historical archive. It makes no trades and stores no credentials.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

GAMMA = 'https://gamma-api.polymarket.com'
DATA = 'https://data-api.polymarket.com'
CLOB = 'https://clob.polymarket.com'
RETRY_CODES = {429, 500, 502, 503, 504}
HEADERS = {'User-Agent': 'NBA-Research-Collector/1.0 (student academic project)', 'Accept': 'application/json'}

EVENT_COLS = ['event_id','slug','title','game_id','game_start_time','start_date','end_date','closed','active','volume','liquidity','n_markets','tags','source']
MARKET_COLS = ['event_id','event_slug','market_id','condition_id','market_slug','question','market_type','game_id','game_start_time','outcomes','token_ids','closed','active','accepting_orders','volume','liquidity','resolution_status','source']
TRADE_COLS = ['event_id','condition_id','market_id','transaction_hash','token_id','side','outcome','outcome_index','price','size_shares','timestamp','timestamp_utc','proxy_wallet','row_hash','source']
PRICE_COLS = ['event_id','condition_id','token_id','outcome','timestamp','timestamp_utc','price','resolution_seconds','source']
LOG_COLS = ['requested_at_utc','source','endpoint','http_status','attempt','elapsed_ms','row_count','cache_hit','cursor_hash','error','trace_id']
QUALITY_COLS = ['table','raw_rows','unique_rows','duplicates_removed','critical_missing_rows','invalid_value_rows','columns','notes']


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def to_iso(epoch: Any) -> str:
    try:
        return datetime.fromtimestamp(int(float(epoch)), tz=timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError):
        return ''


def parse_json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    if isinstance(value, str):
        try:
            obj = json.loads(value)
            return obj if isinstance(obj, list) else []
        except (ValueError, TypeError):
            return []
    return []


def string(value: Any) -> str:
    return '' if value is None else str(value)


def stable_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str).encode('utf-8')).hexdigest()


def extract_rows(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in ('events','data','history','items'):
            if isinstance(payload.get(key), list):
                return [p for p in payload[key] if isinstance(p, dict)]
    return []


class APIClient:
    def __init__(self, log_rows: List[Dict[str, Any]], cache_dir: Path, use_cache: bool = False, delay: float = 0.55, retries: int = 4, ignore_env_proxies: bool = False):
        self.session = requests.Session()
        # Optional: avoid macOS urllib proxy environment auto-detection. HTTPS verification stays ON.
        self.session.trust_env = not ignore_env_proxies
        self.session.headers.update(HEADERS)
        self.logs = log_rows
        self.cache_dir = cache_dir
        self.use_cache = use_cache
        self.delay = delay
        self.retries = retries
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def get(self, base: str, endpoint: str, params: Dict[str, Any]) -> Any:
        url = base + endpoint
        params = {k: v for k, v in params.items() if v is not None and v != ''}
        cache_hash = stable_hash({'url': url, 'params': params})
        cache_file = self.cache_dir / (cache_hash + '.json')
        cursor_hash = stable_hash(params.get('cursor') or params.get('after_cursor') or '')[:12] if ('cursor' in params or 'after_cursor' in params) else ''
        if self.use_cache and cache_file.exists():
            obj = json.loads(cache_file.read_text(encoding='utf-8'))
            self.logs.append(dict(requested_at_utc=iso_now(),source=base,endpoint=endpoint,http_status='CACHE',attempt=0,elapsed_ms=0,row_count=len(extract_rows(obj)),cache_hit=1,cursor_hash=cursor_hash,error='',trace_id=''))
            return obj
        error = None
        for attempt in range(1,self.retries+2):
            started = time.monotonic()
            status = 'NETWORK_ERROR'
            trace_id = ''
            try:
                response = self.session.get(url, params=params, timeout=(8, 45))
                status = response.status_code
                trace_id = response.headers.get('x-trace-id','')
                response.raise_for_status()
                obj = response.json()
                self.logs.append(dict(requested_at_utc=iso_now(),source=base,endpoint=endpoint,http_status=status,attempt=attempt,elapsed_ms=round(1000*(time.monotonic()-started)),row_count=len(extract_rows(obj)),cache_hit=0,cursor_hash=cursor_hash,error='',trace_id=trace_id))
                cache_file.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
                time.sleep(self.delay)
                return obj
            except (requests.RequestException, ValueError) as e:
                error = str(e)
                self.logs.append(dict(requested_at_utc=iso_now(),source=base,endpoint=endpoint,http_status=status,attempt=attempt,elapsed_ms=round(1000*(time.monotonic()-started)),row_count=0,cache_hit=0,cursor_hash=cursor_hash,error=error[:280],trace_id=trace_id))
                retryable = status in RETRY_CODES or status == 'NETWORK_ERROR'
                if not retryable or attempt > self.retries:
                    break
                retry_after = 0.0
                if 'response' in locals() and hasattr(response,'headers'):
                    try: retry_after = float(response.headers.get('Retry-After',0))
                    except ValueError: pass
                time.sleep(min(45.0, max(retry_after, 1.5 * (2**(attempt-1)))))
        raise RuntimeError('Failed GET {}: {}'.format(url, error))


def is_game_event(event: Dict[str,Any]) -> bool:
    if event.get('gameId') or event.get('game_id'):
        return True
    slug = string(event.get('slug')).lower()
    if re.match(r'^nba-[a-z]{2,4}-[a-z]{2,4}-20\d\d-\d\d-\d\d$', slug):
        return True
    return any(bool(m.get('gameId') or m.get('gameStartTime')) for m in (event.get('markets') or []) if isinstance(m,dict))


def event_row(e: Dict[str,Any]) -> Dict[str,Any]:
    tags = [string(t.get('slug') or t.get('label') or t.get('id')) for t in (e.get('tags') or []) if isinstance(t,dict)]
    markets = e.get('markets') or []
    game_start = next((m.get('gameStartTime') for m in markets if isinstance(m,dict) and m.get('gameStartTime')), '')
    game_id = e.get('gameId') or next((m.get('gameId') for m in markets if isinstance(m,dict) and m.get('gameId')), '')
    return dict(event_id=string(e.get('id')),slug=string(e.get('slug')),title=string(e.get('title')),game_id=string(game_id),game_start_time=string(game_start or e.get('startTime')),start_date=string(e.get('startDate')),end_date=string(e.get('endDate')),closed=e.get('closed'),active=e.get('active'),volume=e.get('volume'),liquidity=e.get('liquidity'),n_markets=len(markets),tags='|'.join(tags),source='Gamma')


def market_row(m: Dict[str,Any],e: Dict[str,Any]) -> Dict[str,Any]:
    return dict(event_id=string(e.get('id')), event_slug=string(e.get('slug')),market_id=string(m.get('id')),condition_id=string(m.get('conditionId') or m.get('condition_id')), market_slug=string(m.get('slug')),question=string(m.get('question')),market_type=string(m.get('sportsMarketType') or m.get('marketType')),game_id=string(m.get('gameId') or e.get('gameId')),game_start_time=string(m.get('gameStartTime')),outcomes=json.dumps(parse_json_list(m.get('outcomes')),ensure_ascii=False),token_ids=json.dumps(parse_json_list(m.get('clobTokenIds')),ensure_ascii=False),closed=m.get('closed'),active=m.get('active'),accepting_orders=m.get('acceptingOrders'),volume=m.get('volume'),liquidity=m.get('liquidity'),resolution_status=string(m.get('umaResolutionStatus')),source='Gamma')


def normalize_trade(t: Dict[str,Any], m: Dict[str,Any]) -> Dict[str,Any]:
    ts = t.get('timestamp') or t.get('block_timestamp')
    return dict(event_id=m['event_id'],condition_id=string(t.get('condition_id') or t.get('conditionId') or m['condition_id']),market_id=m['market_id'], transaction_hash=string(t.get('transaction_hash') or t.get('transactionHash')),token_id=string(t.get('token_id') or t.get('asset')),side=string(t.get('side')),outcome=string(t.get('outcome')),outcome_index=t.get('outcome_index',t.get('outcomeIndex')),price=t.get('price'),size_shares=t.get('size'),timestamp=ts,timestamp_utc=to_iso(ts),proxy_wallet=string(t.get('proxy_wallet') or t.get('proxyWallet')),row_hash=stable_hash(t),source='Data API v2')


def normalize_price(p: Dict[str,Any],m: Dict[str,Any], token_id: str,outcome: str,src: str) -> Dict[str,Any]:
    ts = p.get('timestamp',p.get('t'))
    price = p.get('price',p.get('p'))
    return dict(event_id=m['event_id'],condition_id=m['condition_id'],token_id=token_id,outcome=outcome,timestamp=ts,timestamp_utc=to_iso(ts),price=price,resolution_seconds=p.get('resolution_seconds','') if src == 'Data API v2' else '',source=src)


def get_events(client: Any, args: argparse.Namespace) -> Tuple[List[Dict[str,Any]],Dict[str,Any]]:
    events: List[Dict[str,Any]] = []
    seen = set()
    cursor = None
    pages = 0
    exhausted = False
    while pages < args.max_event_pages and len(events) < args.max_events:
        params = {'tag_slug': args.tag_slug if not args.tag_id else None,'tag_id': args.tag_id,'limit': min(100,args.event_page_size),'closed': None if args.closed == 'any' else args.closed, 'start_date_min': args.start_date_min, 'start_date_max': args.start_date_max, 'order': 'id', 'ascending': str(args.oldest_first).lower(), 'after_cursor': cursor}
        payload = client.get(GAMMA,'/events/keyset',params)
        rows = payload.get('events',[]) if isinstance(payload,dict) else []
        if not isinstance(rows,list): raise RuntimeError('Unexpected Gamma events/keyset response shape')
        pages += 1
        for e in rows:
            if not isinstance(e,dict) or not e.get('id') or string(e['id']) in seen: continue
            seen.add(string(e['id']))
            if args.games_only and not is_game_event(e): continue
            events.append(e)
            if len(events)>=args.max_events: break
        next_cursor = payload.get('next_cursor') if isinstance(payload,dict) else None
        if not rows or not next_cursor or next_cursor == cursor:
            exhausted = True
            break
        cursor = next_cursor
    return events,dict(event_pages=pages,event_discovery_exhausted=exhausted,discovered_ids_scanned=len(seen))


def collect_trades(client: Any,m: Dict[str,Any],args: argparse.Namespace) -> Tuple[List[Dict[str,Any]],bool,int]:
    result = []
    cursor = None
    pages = 0
    truncated = False
    for _ in range(args.max_trade_pages):
        params = {'condition': m['condition_id'],'limit': args.trade_page_size,'cursor':cursor,'taker_only':'true'}
        payload = client.get(DATA,'/v2/trades',params)
        pages += 1
        result.extend(normalize_trade(t,m) for t in extract_rows(payload))
        pagination = payload.get('pagination') or {} if isinstance(payload,dict) else {}
        nxt = pagination.get('next_cursor')
        if not pagination.get('has_more') or not nxt or nxt == cursor:
            truncated = False
            break
        cursor = nxt
        truncated = True
    return result,truncated,pages


def collect_prices(client: Any,m: Dict[str,Any],token_id: str,outcome: str,args:argparse.Namespace) -> Tuple[List[Dict[str,Any]],bool,int]:
    result = []
    cursor = None
    truncated = False
    pages = 0
    if args.price_source in ('auto','v2'):
        for _ in range(args.max_price_pages):
            params = {'token_id':token_id,'interval':args.price_interval,'limit': 10000,'cursor':cursor}
            payload = client.get(DATA,'/v2/prices-history',params)
            pages += 1
            result.extend(normalize_price(p,m,token_id,outcome,'Data API v2') for p in extract_rows(payload))
            pagination = payload.get('pagination') or {} if isinstance(payload,dict) else {}
            nxt = pagination.get('next_cursor')
            if not pagination.get('has_more') or not nxt or nxt == cursor:
                truncated = False
                break
            cursor=nxt
            truncated=True
    if args.price_source == 'clob' or (args.price_source == 'auto' and not result):
        payload = client.get(CLOB,'/prices-history',{'market':token_id,'interval':'max','fidelity':720})
        pages += 1
        result.extend(normalize_price(p,m,token_id,outcome,'CLOB historical sampling') for p in extract_rows(payload))
    return result,truncated,pages


def dedupe(rows: List[Dict[str,Any]], key_fields: List[str]) -> Tuple[List[Dict[str,Any]],int]:
    seen = set()
    clean = []
    for row in rows:
        key = tuple(string(row.get(c)) for c in key_fields)
        if key in seen:
            continue
        seen.add(key)
        clean.append(row)
    return clean, len(rows)-len(clean)


def write_csv(path: Path,rows: List[Dict[str,Any]],columns:List[str]) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def quality_row(name:str, original:List[Dict[str,Any]], clean:List[Dict[str,Any]],cols:List[str], critical:List[str],note:str) -> Dict[str,Any]:
    missing = sum(any(x.get(c) is None or x.get(c)=='' for c in critical) for x in clean)
    invalid = 0
    if name in ('nba_trades','nba_prices'):
        for r in clean:
            try:
                value=float(r['price'])
                if not (0 <= value <= 1):invalid += 1
            except (ValueError, TypeError,KeyError): invalid += 1
    return dict(table=name,raw_rows=len(original),unique_rows=len(clean),duplicates_removed=len(original)-len(clean),critical_missing_rows=missing,invalid_value_rows=invalid,columns=len(cols),notes=note)


def run(args:argparse.Namespace, client:Optional[Any]=None) -> Dict[str,Any]:
    path = Path(args.outdir)
    path.mkdir(parents=True,exist_ok=True)
    log_rows:List[Dict[str,Any]] = []
    client = client or APIClient(log_rows,Path(args.cache_dir),use_cache=args.use_cache,delay=args.delay,ignore_env_proxies=args.ignore_env_proxies)
    if hasattr(client,'logs'): log_rows=client.logs
    failures = []
    events,discovery = get_events(client,args)
    event_raw = [event_row(e) for e in events]
    market_raw = []
    for e in events:
        markets = e.get('markets') or []
        for m in markets:
            if not isinstance(m,dict): continue
            if args.moneyline_only and string(m.get('sportsMarketType') or m.get('marketType')).lower() != 'moneyline':
                continue
            market_raw.append(market_row(m,e))
    events_clean,_=dedupe(event_raw,['event_id'])
    markets_clean,_=dedupe(market_raw,['condition_id'])
    trades_raw=[]
    prices_raw=[]
    coverage = []
    remaining_tokens = args.max_price_tokens
    for m in markets_clean[:args.max_markets]:
        condition = m['condition_id']
        if not condition or not re.match('^0x[0-9a-fA-F]{64}$',condition):
            failures.append(dict(stage='trades',market_id=m['market_id'],message='Missing/invalid condition_id'))
            continue
        try:
            rows,truncated,pages=collect_trades(client,m,args)
            trades_raw.extend(rows)
            coverage.append(dict(market_id=m['market_id'], condition_id=condition, trade_rows=len(rows),trade_pages=pages,trade_truncated=truncated))
        except Exception as exc:
            failures.append(dict(stage='trades',market_id=m['market_id'],message=str(exc)))
            coverage.append(dict(market_id=m['market_id'],condition_id=condition, trade_rows=0,trade_pages=0,trade_truncated=None))
        tokens=parse_json_list(m['token_ids'])
        outcomes=parse_json_list(m['outcomes'])
        for i,token in enumerate(tokens):
            if remaining_tokens <= 0: break
            if not token: continue
            remaining_tokens -= 1
            try:
                p_rows,p_truncated,p_pages=collect_prices(client,m,string(token),string(outcomes[i]) if i<len(outcomes) else str(i),args)
                prices_raw.extend(p_rows)
            except Exception as exc:
                failures.append(dict(stage='prices',market_id=m['market_id'],token_id=string(token),message=str(exc)))
    trades_clean,_=dedupe(trades_raw,['row_hash','condition_id'])
    prices_clean,_=dedupe(prices_raw,['token_id','timestamp','resolution_seconds','source'])
    # Invalid numeric entries remain visible for audit; a flag is written to the quality report.
    tables=[
      ('nba_events',event_raw,events_clean,EVENT_COLS,['event_id','title'],'One row per unique NBA event.'),
      ('nba_markets',market_raw,markets_clean,MARKET_COLS,['event_id','market_id','condition_id'],'Moneyline markets only when --moneyline-only is used.'),
      ('nba_trades',trades_raw,trades_clean,TRADE_COLS,['condition_id','timestamp','token_id'],'Observed trade rows; capped pages can truncate history.'),
      ('nba_prices',prices_raw,prices_clean,PRICE_COLS,['token_id','timestamp'],'Sampled prices, NOT historical orderbooks.')]
    q = []
    for name,raw,clean,cols,critical,note in tables:
        write_csv(path/(name+'.csv'),clean,cols)
        q.append(quality_row(name,raw,clean,cols,critical,note))
    write_csv(path/'collection_log.csv',log_rows,LOG_COLS)
    write_csv(path/'quality_report.csv',q,QUALITY_COLS)
    write_csv(path/'trade_coverage.csv',coverage,['market_id','condition_id','trade_rows','trade_pages','trade_truncated'])
    (path/'failures.json').write_text(json.dumps(failures,indent=2,ensure_ascii=False),encoding='utf-8')
    summary = dict(collection_filters=dict(start_date_min=args.start_date_min,start_date_max=args.start_date_max,order='id',ascending=args.oldest_first,ignore_env_proxies=args.ignore_env_proxies),created_at_utc=iso_now(),scope='NBA game events' if args.games_only else 'NBA tagged events',market_filter='moneyline' if args.moneyline_only else 'all types',event_count=len(events_clean),market_count=len(markets_clean),markets_trade_attempted=min(len(markets_clean),args.max_markets),trade_rows=len(trades_clean),price_rows=len(prices_clean),price_tokens_attempted=args.max_price_tokens-remaining_tokens,request_attempts=len([l for l in log_rows if not l.get('cache_hit')]),cache_hits=len([l for l in log_rows if l.get('cache_hit')]),trade_markets_truncated=sum(c['trade_truncated'] is True for c in coverage),failures_count=len(failures),data_quality=q,discovery=discovery,limits=dict(max_events=args.max_events,max_event_pages=args.max_event_pages,max_markets=args.max_markets,max_trade_pages=args.max_trade_pages,max_price_pages=args.max_price_pages,max_price_tokens=args.max_price_tokens),limitations=['May be incomplete due to pagination/event caps and historical availability.','Prices are sampled, not historical order book depth.','Polymarket market settlement is not an independently validated NBA final score.','Taker-only v2 trade feed is not an on-chain complete-fill audit.'],run_dir=str(path))
    (path/'summary.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding='utf-8')
    report = f'''# NBA Data Collection — Evidence Report\n\nGenerated (UTC): {summary['created_at_utc']}\n\n## Collection scope\n- Event scope: {summary['scope']}\n- Event startDate minimum: {args.start_date_min or 'none'}\n- Event startDate maximum: {args.start_date_max or 'none'}\n- Event sorting: {'oldest' if args.oldest_first else 'newest'} ID first\n- Market types: {summary['market_filter']}\n- Gamma pages read: {discovery['event_pages']}\n- Full event discovery exhausted: {discovery['event_discovery_exhausted']}\n- Trading markets queried: {summary['markets_trade_attempted']}\n- Price tokens attempted: {summary['price_tokens_attempted']}\n\n## Actual saved CSV rows (not estimates)\n| Table | Rows | Columns | Duplicate rows removed | Missing critical rows | Invalid price rows |\n|---|---:|---:|---:|---:|---:|\n'''
    for item in q:
        report += '| {table} | {unique_rows} | {columns} | {duplicates_removed} | {critical_missing_rows} | {invalid_value_rows} |\n'.format(**item)
    report += f'''\n## Collection diagnostics\n- Logged request attempts: {summary['request_attempts']}\n- Local cache hits: {summary['cache_hits']}\n- Market trade feeds capped before exhaustion: {summary['trade_markets_truncated']}\n- Failed market/token stages: {summary['failures_count']}\n\n## Interpretation limits\n- A page cap may stop a trade feed early. The observed rows must not be labeled the market's entire trade history.\n- Price history is sampled and not a historical limit order book.\n- This starter does not verify real NBA game scores from an independent results provider.\n- Inspect failures.json, trade_coverage.csv, collection_log.csv, and quality_report.csv before claiming completeness.\n'''
    (path/'report_for_ppt.md').write_text(report,encoding='utf-8')
    return summary


def make_parser() -> argparse.ArgumentParser:
    p=argparse.ArgumentParser(description='Collect Polymarket NBA markets + trade/price snapshots with CSV audit')
    p.add_argument('--outdir',default='data/runs/'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    p.add_argument('--cache-dir',default='data/cache')
    p.add_argument('--use-cache',action='store_true',help='Reuse stored responses. Not suitable for live freshness checks.')
    p.add_argument('--tag-slug',default='nba')
    p.add_argument('--tag-id',type=int,default=None,help='Alternative to tag slug if needed, e.g. discover from Gamma /tags')
    p.add_argument('--closed',choices=['true','false','any'],default='false',help='false = upcoming/open; true = resolved/closed; any = both')
    p.add_argument('--start-date-min',default=None,help='Gamma event startDate >= ISO 8601 UTC, e.g. 2026-10-01T00:00:00Z')
    p.add_argument('--start-date-max',default=None,help='Gamma event startDate <= ISO 8601 UTC')
    p.add_argument('--oldest-first',action='store_true',help='Default order is newest id first; this flag sorts oldest id first')
    p.add_argument('--ignore-env-proxies',action='store_true',help='Do not inherit system/environment proxies; TLS certificate verification remains on')
    p.add_argument('--games-only',action='store_true',default=True)
    p.add_argument('--include-futures',action='store_false',dest='games_only')
    p.add_argument('--moneyline-only',action='store_true',default=True)
    p.add_argument('--all-market-types',action='store_false',dest='moneyline_only')
    p.add_argument('--max-events',type=int,default=12)
    p.add_argument('--max-event-pages',type=int,default=15)
    p.add_argument('--event-page-size',type=int,default=50)
    p.add_argument('--max-markets',type=int,default=12)
    p.add_argument('--max-trade-pages',type=int,default=2)
    p.add_argument('--trade-page-size',type=int,default=500)
    p.add_argument('--max-price-pages',type=int,default=2)
    p.add_argument('--max-price-tokens',type=int,default=8)
    p.add_argument('--price-source',choices=['auto','v2','clob'],default='auto')
    p.add_argument('--price-interval',choices=['max','all','1m','1w','1d','6h','1h'],default='max')
    p.add_argument('--delay',type=float,default=0.55)
    return p


def main():
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    args=make_parser().parse_args()
    for name in ('max_events','max_event_pages','event_page_size','max_markets','max_trade_pages','trade_page_size','max_price_pages','max_price_tokens'):
        if getattr(args,name)<1:
            raise SystemExit('--{} must be positive'.format(name.replace('_','-')))
    try:
        summary=run(args)
    except Exception as exc:
        raise SystemExit('Collection stopped: {}\nCheck network/API access; no successful collection is claimed.'.format(exc))
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    print('\nCSV and PPT evidence saved in:',Path(args.outdir).resolve())

if __name__=='__main__':
    main()
