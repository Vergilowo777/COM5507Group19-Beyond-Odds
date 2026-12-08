#!/usr/bin/env python3
"""Join saved Polymarket NBA moneyline markets to independent ESPN NBA scores.

Read-only retrieval; does not edit any Polymarket source CSV. Matching requires
an unambiguous 2-team pairing and a matching Eastern Time game date.
Outputs explicitly distinguish matched completed games from unresolved markets.
ESPN scoreboard is a public but unofficial/undocumented-for-developers endpoint;
verify provider terms before republishing or operating commercially.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ET = ZoneInfo('America/New_York')
API = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard'

# Team names and common alternatives, preserving 30 distinct NBA teams.
TEAMS = {
 'ATL': ['Atlanta Hawks','Hawks'],
 'BOS': ['Boston Celtics','Celtics'],
 'BKN': ['Brooklyn Nets','Nets'],
 'CHA': ['Charlotte Hornets','Hornets'],
 'CHI': ['Chicago Bulls','Bulls'],
 'CLE': ['Cleveland Cavaliers','Cavaliers','Cavs'],
 'DAL': ['Dallas Mavericks','Mavericks','Mavs'],
 'DEN': ['Denver Nuggets','Nuggets'],
 'DET': ['Detroit Pistons','Pistons'],
 'GSW': ['Golden State Warriors','Warriors'],
 'HOU': ['Houston Rockets','Rockets'],
 'IND': ['Indiana Pacers','Pacers'],
 'LAC': ['Los Angeles Clippers','LA Clippers','Clippers'],
 'LAL': ['Los Angeles Lakers','LA Lakers','Lakers'],
 'MEM': ['Memphis Grizzlies','Grizzlies'],
 'MIA': ['Miami Heat','Heat'],
 'MIL': ['Milwaukee Bucks','Bucks'],
 'MIN': ['Minnesota Timberwolves','Timberwolves','Wolves'],
 'NOP': ['New Orleans Pelicans','Pelicans'],
 'NYK': ['New York Knicks','Knicks'],
 'OKC': ['Oklahoma City Thunder','Thunder'],
 'ORL': ['Orlando Magic','Magic'],
 'PHI': ['Philadelphia 76ers','76ers','Sixers'],
 'PHX': ['Phoenix Suns','Suns'],
 'POR': ['Portland Trail Blazers','Trail Blazers','Trailblazers','Blazers'],
 'SAC': ['Sacramento Kings','Kings'],
 'SAS': ['San Antonio Spurs','Spurs'],
 'TOR': ['Toronto Raptors','Raptors'],
 'UTA': ['Utah Jazz','Jazz'],
 'WAS': ['Washington Wizards','Wizards'],
}
ABBR_ALIASES = {
 'GS':'GSW', 'GSW':'GSW','NY':'NYK','NYK':'NYK','SA':'SAS','SAS':'SAS',
 'NO':'NOP','NOP':'NOP','UTAH':'UTA','UTAHJAZZ':'UTA','PHO':'PHX',
 'PHX':'PHX','WSH':'WAS','WAS':'WAS', 'BKN':'BKN','BRK':'BKN',
 'CHA':'CHA','CHO':'CHA', 'PHI':'PHI','LAL':'LAL','LAC':'LAC',
}
TEAM_PATTERN = [(alias, abbr) for abbr, aliases in TEAMS.items() for alias in aliases]
TEAM_PATTERN.sort(key=lambda x: -len(x[0]))


def canonical_abbr(value):
    v = str(value or '').strip().upper().replace(' ', '')
    return ABBR_ALIASES.get(v, v)


def team_from_segment(segment):
    s = re.sub(r'\s+', ' ', str(segment or '')).strip()
    found = set()
    for alias, code in TEAM_PATTERN:
        if re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', s, flags=re.I):
            found.add(code)
    if len(found) == 1:
        return next(iter(found))
    return None


def teams_from_market(row):
    q = str(row.get('question') or '')
    # Split at "vs", "vs." or "@" to prevent extracting teams from an extra description.
    parts = re.split(r'\s+(?:vs\.?|versus|@|at)\s+', q, maxsplit=1, flags=re.I)
    if len(parts) == 2:
        a, b = team_from_segment(parts[0]), team_from_segment(parts[1])
        if a and b and a != b:
            return (a, b), 'question'
    slug = str(row.get('market_slug') or '')
    m = re.search(r'(?:^|-)nba-([a-z]{2,4})-([a-z]{2,4})-\d{4}-\d\d-\d\d(?:$|-)', slug.lower())
    if m:
        a, b = canonical_abbr(m.group(1)), canonical_abbr(m.group(2))
        if a in TEAMS and b in TEAMS and a != b:
            return (a, b), 'market_slug'
    return None, 'unresolved'


def parse_iso(value):
    try:
        dt = datetime.fromisoformat(str(value).strip().replace('Z','+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def game_date_from_market(m, events):
    # Market slug is generated with a nominal US game date; use it when available.
    slug = str(m.get('market_slug') or '')
    match = re.search(r'(20\d{2}-\d{2}-\d{2})(?:$|-)', slug)
    if match:
        try:
            return date.fromisoformat(match.group(1)), 'market_slug'
        except ValueError:
            pass
    e = events.get(str(m.get('event_id') or ''), {})
    for source, raw in [('market_game_start_time',m.get('game_start_time')),('event_game_start_time',e.get('game_start_time'))]:
        dt = parse_iso(raw)
        if dt:
            return dt.astimezone(ET).date(), source
    return None, 'missing'


def read_csv(path):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def to_score(value):
    try:
        if value is None or str(value).strip() == '':
            return None
        n = int(float(value))
        return n if n >= 0 else None
    except (ValueError, TypeError):
        return None


def parse_espn_payload(payload, queried_date, collected_utc):
    rows = []
    for event in payload.get('events', []) if isinstance(payload,dict) else []:
        comp = (event.get('competitions') or [{}])[0]
        participants = comp.get('competitors') or []
        home = next((t for t in participants if t.get('homeAway') == 'home'), None)
        away = next((t for t in participants if t.get('homeAway') == 'away'), None)
        if not home or not away:
            continue
        hteam, ateam = home.get('team') or {}, away.get('team') or {}
        habbr = canonical_abbr(hteam.get('abbreviation'))
        aabbr = canonical_abbr(ateam.get('abbreviation'))
        dt = parse_iso(event.get('date') or comp.get('date'))
        if not dt or habbr not in TEAMS or aabbr not in TEAMS or habbr == aabbr:
            continue
        status = event.get('status') or comp.get('status') or {}
        stype = status.get('type') or {}
        completed = bool(stype.get('completed'))
        hscore, ascore = to_score(home.get('score')), to_score(away.get('score'))
        winner = (habbr if hscore > ascore else aabbr if ascore > hscore else '') if (completed and hscore is not None and ascore is not None) else ''
        rows.append({
            'espn_game_id':str(event.get('id') or ''),
            'game_date_et':dt.astimezone(ET).date().isoformat(),
            'tipoff_utc':dt.astimezone(timezone.utc).isoformat(),
            'home_abbr':habbr,'away_abbr':aabbr,
            'home_team':hteam.get('displayName') or '',
            'away_team':ateam.get('displayName') or '',
            'home_score':hscore if hscore is not None else '',
            'away_score':ascore if ascore is not None else '',
            'winner_abbr':winner,
            'completed':str(completed).lower(),
            'status':str(stype.get('name') or stype.get('description') or ''),
            'queried_date':queried_date,
            'retrieved_at_utc':collected_utc,
            'source':'ESPN site API',
        })
    return rows


def download_scores(start, end, cache_dir, ignore_env_proxies, use_cache, delay, max_days):
    cache_dir.mkdir(parents=True,exist_ok=True)
    s = requests.Session()
    s.trust_env = not ignore_env_proxies  # TLS verification always remains enabled.
    s.headers.update({'Accept':'application/json','User-Agent':'NBA-Odds-Lab-Academic-Research/1.0'})
    all_games, fetch_log = [], []
    current = start
    n = 0
    while current <= end:
        if n >= max_days:
            raise ValueError(f'Refusing to exceed --max-days={max_days}; explicitly raise it if needed')
        n += 1
        day = current.strftime('%Y%m%d')
        cache = cache_dir/(day+'.json')
        cache_hit = bool(use_cache and cache.is_file())
        now = datetime.now(timezone.utc).isoformat()
        if cache_hit:
            payload = json.loads(cache.read_text(encoding='utf-8'))
        else:
            err = None
            payload = None
            for attempt in range(1,4):
                try:
                    response=s.get(API,params={'dates':day,'limit':100},timeout=(8,35))
                    response.raise_for_status()
                    payload=response.json()
                    if not isinstance(payload,dict) or 'events' not in payload:
                        raise ValueError('Response does not include expected events array')
                    cache.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
                    break
                except (requests.RequestException, ValueError) as exc:
                    err = str(exc)
                    if attempt < 3:
                        time.sleep(attempt*1.5)
            if payload is None:
                fetch_log.append({'day':day,'status':'FAILED','games':0,'cache_hit':False,'error':err or ''})
                current += timedelta(days=1)
                continue
            time.sleep(delay)
        games = parse_espn_payload(payload,day,now)
        all_games.extend(games)
        fetch_log.append({'day':day,'status':'OK','games':len(games),'cache_hit':cache_hit,'error':''})
        current += timedelta(days=1)
    unique = {}
    for g in all_games:
        # Scoreboard data often includes the same game only once, but idempotence matters.
        if g['espn_game_id']:
            unique[g['espn_game_id']] = g
    return list(unique.values()), fetch_log


GAME_FIELDS = ['espn_game_id','game_date_et','tipoff_utc','home_abbr','away_abbr','home_team','away_team','home_score','away_score','winner_abbr','completed','status','queried_date','retrieved_at_utc','source']
MATCH_FIELDS = ['market_id','condition_id','question','market_slug','event_id','team_a','team_b','teams_source','market_game_date_et','market_date_source','match_status','candidate_games','espn_game_id','espn_tipoff_utc','espn_game_date_et','home_abbr','away_abbr','home_score','away_score','winner_abbr','winning_outcome','result_source','notes']


def build_matches(markets, events, games, coverage):
    matches=[]
    games_by_key={}
    for g in games:
        key=(frozenset([g['home_abbr'],g['away_abbr']]),g['game_date_et'])
        games_by_key.setdefault(key,[]).append(g)
    for m in markets:
        teams,tsrc=teams_from_market(m)
        md, dsrc=game_date_from_market(m,events)
        row = {field:'' for field in MATCH_FIELDS}
        row.update({
            'market_id':m.get('market_id',''),'condition_id':m.get('condition_id',''),
            'question':m.get('question',''),'market_slug':m.get('market_slug',''),
            'event_id':m.get('event_id',''),
            'team_a':teams[0] if teams else '', 'team_b':teams[1] if teams else '',
            'teams_source':tsrc,'market_game_date_et':md.isoformat() if md else '',
            'market_date_source':dsrc,'result_source':'ESPN site API',
        })
        if not teams:
            row['match_status']='unresolved_teams'
        elif not md:
            row['match_status']='unresolved_game_date'
        else:
            candidates=games_by_key.get((frozenset(teams),md.isoformat()),[])
            row['candidate_games']=len(candidates)
            if not candidates:
                row['match_status']='no_exact_date_match'
            elif len(candidates)>1:
                row['match_status']='ambiguous_multiple_games'
                row['notes']='Multiple ESPN games with same teams and ET date; manual check required.'
            else:
                game=candidates[0]
                row.update({
                    'espn_game_id':game['espn_game_id'],'espn_tipoff_utc':game['tipoff_utc'],
                    'espn_game_date_et':game['game_date_et'],'home_abbr':game['home_abbr'],
                    'away_abbr':game['away_abbr'],'home_score':game['home_score'],
                    'away_score':game['away_score'],'winner_abbr':game['winner_abbr'],
                })
                if game['completed']=='true' and game['winner_abbr']:
                    row['match_status']='matched_final'
                    try:
                        outcomes=json.loads(m.get('outcomes') or '[]')
                    except (ValueError,TypeError):
                        outcomes=[]
                    winning=[o for o in outcomes if team_from_segment(str(o))==game['winner_abbr']]
                    row['winning_outcome']=winning[0] if len(winning)==1 else ''
                    if not row['winning_outcome']:
                        row['notes']='Winning NBA team known, but market outcome label not uniquely identified.'
                else:
                    row['match_status']='matched_not_final'
        if coverage.get(str(m.get('market_id'))) == 'true':
            row['notes'] = (row['notes']+' ' if row['notes'] else '')+'Trade feed truncated at collection page cap.'
        matches.append(row)
    return matches


def run(args):
    folder=Path(args.run_dir)
    for name in ['nba_markets.csv','nba_events.csv','summary.json']:
        if not (folder/name).is_file():
            raise SystemExit(f'Missing source file: {folder/name}')
    markets=read_csv(folder/'nba_markets.csv')
    events={x['event_id']:x for x in read_csv(folder/'nba_events.csv')}
    coverage={x['market_id']:str(x.get('trade_truncated','')).lower() for x in read_csv(folder/'trade_coverage.csv')} if (folder/'trade_coverage.csv').exists() else {}
    start=date.fromisoformat(args.start_date)
    end=date.fromisoformat(args.end_date)
    if start>end:
        raise SystemExit('--start-date must be on or before --end-date')
    if end>datetime.now(ET).date()+timedelta(days=1):
        raise SystemExit('Date range extends too far into the future; pass a completed date range')
    games,log=download_scores(start,end,Path(args.cache_dir),args.ignore_env_proxies,args.use_cache,args.delay,args.max_days)
    matches=build_matches(markets,events,games,coverage)
    write_csv(folder/'nba_espn_games.csv',games,GAME_FIELDS)
    write_csv(folder/'nba_market_results.csv',matches,MATCH_FIELDS)
    write_csv(folder/'nba_results_fetch_log.csv',log,['day','status','games','cache_hit','error'])
    statuses=Counter(r['match_status'] for r in matches)
    failed=sum(x['status']=='FAILED' for x in log)
    result={
        'source_run':str(folder),'market_count':len(markets), 'scoreboard_games_retrieved':len(games),
        'scoreboard_days_requested':len(log),'scoreboard_day_failures':failed,
        'match_status_counts':dict(sorted(statuses.items())),
        'verified_completed_market_results':statuses['matched_final'],
        'final_markets_with_mapped_outcome':sum(r['match_status']=='matched_final' and bool(r['winning_outcome']) for r in matches),
        'caveats':[
            'Only unambiguous two-team + exact US Eastern calendar date matches are automatic.',
            'ESPN is an independent scoreboard source, not Polymarket settlement evidence.',
            'No causal prediction accuracy, trading performance, or full-market completeness is inferred.',
            'ESPN endpoint availability and usage conditions must be checked before any public deployment.',
        ],
        'outputs':['nba_espn_games.csv','nba_market_results.csv','nba_results_fetch_log.csv','nba_results_summary.json','nba_results_for_ppt.md'],
    }
    (folder/'nba_results_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=[
        '# NBA Results Linkage — Evidence for PPT','',
        f'- Source collection: `{folder}`',
        f'- Independent results: ESPN NBA scoreboard API, queried by US Eastern game date {start} to {end}',
        f'- NBA games retrieved: **{len(games):,}**',
        f'- Market rows in our study: **{len(markets):,}**',
        f'- Markets matched to completed games: **{statuses["matched_final"]:,}**',
        f'- Markets with mapped winning token outcome label: **{result["final_markets_with_mapped_outcome"]:,}**',
        f'- Failed scoreboard dates: **{failed:,}**','',
        '## Matching status','',
        '| Match status | Market count |','|---|---:|',
    ]
    for status,count in sorted(statuses.items()):
        lines.append(f'| {status} | {count} |')
    lines += ['', '## Method', '',
        '1. Request independently published NBA scores for the target dates.',
        '2. Parse both teams and game date from each saved Polymarket moneyline market.',
        '3. Link only when the two teams and US Eastern calendar game date match exactly and uniquely.',
        '4. Record unmatched, not-final, and ambiguous cases; do not fill them with guesses.',
        '5. For matched completed games, record winner and final scores; link outcome labels only when unambiguous.',
        '', '## Limitations','',
        '- This method does not validate Polymarket resolution or prove a trading edge.',
        '- Missing ESPN dates, postponed games, and inconsistent market dates can leave unmatched rows.',
        '- No win-rate statistics should be claimed before checking final match coverage and market timing.',
        '- ESPN may impose terms on redistribution; check them before publishing scores on the live domain.',
    ]
    (folder/'nba_results_for_ppt.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return result


def main():
    p=argparse.ArgumentParser(description='Conservatively link saved Polymarket NBA markets to ESPN final scores')
    p.add_argument('--run-dir',type=Path,required=True)
    p.add_argument('--start-date',default='2026-10-01',help='US Eastern date YYYY-MM-DD')
    p.add_argument('--end-date',default='2026-11-07',help='US Eastern date YYYY-MM-DD')
    p.add_argument('--cache-dir',type=Path,default=Path('data/espn_scoreboard_raw'))
    p.add_argument('--ignore-env-proxies',action='store_true',help='Disable Requests environment proxies; TLS verification remains on')
    p.add_argument('--use-cache',action='store_true',help='Reuse existing scoreboard JSON (not suitable for live freshness)')
    p.add_argument('--delay',type=float,default=0.4)
    p.add_argument('--max-days',type=int,default=65)
    args=p.parse_args()
    result=run(args)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
