#!/usr/bin/env python3
"""Read-only, rate-limited NBA data research collector.

ESPN Site API is undocumented. Responses may change and access may be denied.
Never circumvents access restrictions. Stores timestamped snapshots and request audit logs.
"""
import argparse
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
import requests

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
HEADERS = {"User-Agent": "BeyondOdds-Academic-Research/0.1", "Accept": "application/json"}


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def db_init(db):
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS request_log (
            observed_utc TEXT, endpoint TEXT, status_code INTEGER, latency_ms INTEGER,
            attempt INTEGER, result TEXT, detail TEXT, next_delay_seconds REAL
        );
        CREATE TABLE IF NOT EXISTS game_snapshots (
            game_id TEXT, observed_utc TEXT, tipoff_utc TEXT, status TEXT, state TEXT,
            period INTEGER, display_clock TEXT, home_team TEXT, home_abbr TEXT,
            home_score INTEGER, home_quarters_json TEXT, away_team TEXT, away_abbr TEXT,
            away_score INTEGER, away_quarters_json TEXT, home_id TEXT, away_id TEXT,
            PRIMARY KEY(game_id, observed_utc)
        );
        CREATE TABLE IF NOT EXISTS player_snapshots (
            game_id TEXT, observed_utc TEXT, team_abbr TEXT, athlete_id TEXT, name TEXT,
            starter INTEGER, did_not_play INTEGER, stats_json TEXT,
            PRIMARY KEY(game_id, observed_utc, team_abbr, athlete_id)
        );
        CREATE TABLE IF NOT EXISTS team_snapshots (
            game_id TEXT, observed_utc TEXT, team_abbr TEXT, statistics_json TEXT,
            PRIMARY KEY(game_id, observed_utc, team_abbr)
        );
        CREATE TABLE IF NOT EXISTS play_snapshots (
            game_id TEXT, play_id TEXT, observed_utc TEXT, period INTEGER, clock TEXT,
            play_type TEXT, text TEXT, home_score INTEGER, away_score INTEGER,
            PRIMARY KEY(game_id, play_id)
        );
        CREATE TABLE IF NOT EXISTS injury_snapshots (
            game_id TEXT, observed_utc TEXT, payload_json TEXT,
            PRIMARY KEY(game_id, observed_utc)
        );
    """)
    con.commit()
    return con


def get_json(con, session, endpoint, params, raw_dir, max_attempts=3):
    url = BASE + endpoint
    last = None
    for attempt in range(1, max_attempts + 1):
        started = time.monotonic()
        stamp = utcnow()
        code = None
        detail = ""
        delay = 0.0
        try:
            r = session.get(url, params=params, headers=HEADERS, timeout=(6, 18))
            code = r.status_code
            if code == 403 or code == 401:
                detail = 'access_denied_stop_no_bypass'
                raise PermissionError(f'HTTP {code}: access denied; stop for this endpoint')
            if code == 429:
                h = r.headers.get('Retry-After', '10')
                try:
                    delay = max(2, min(60, float(h)))
                except ValueError:
                    delay = 10.0
                detail = 'rate_limited_respect_retry_after'
                raise RuntimeError(f'HTTP 429, retry after {delay}s')
            if 500 <= code < 600:
                delay = min(30, 2**attempt)
                detail = 'server_error_backoff'
                raise RuntimeError(f'HTTP {code}, server error')
            r.raise_for_status()
            data = r.json()
            safe = endpoint.replace('/', '_')
            ident = str(params.get('event') or params.get('dates') or 'now')
            raw_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{safe}_{ident}_{stamp.replace(':','-').replace('.','-')}.json"
            (raw_dir / filename).write_text(json.dumps({"fetched_utc": stamp, "url": r.url, "data": data}, ensure_ascii=False), encoding='utf-8')
            con.execute('INSERT INTO request_log VALUES (?,?,?,?,?,?,?,?)', (stamp, r.url, code, int((time.monotonic()-started)*1000), attempt, 'ok', filename, 0))
            con.commit()
            return data
        except PermissionError:
            con.execute('INSERT INTO request_log VALUES (?,?,?,?,?,?,?,?)', (stamp, url+'?'+urlencode(params), code, int((time.monotonic()-started)*1000), attempt, 'stopped', detail, 0))
            con.commit()
            return None
        except (requests.RequestException, ValueError, RuntimeError) as e:
            last = str(e)
            if not delay:
                delay = min(30, 2**attempt)
            con.execute('INSERT INTO request_log VALUES (?,?,?,?,?,?,?,?)', (stamp, url+'?'+urlencode(params), code, int((time.monotonic()-started)*1000), attempt, 'retry' if attempt < max_attempts else 'failed', (detail+' '+last)[:300], delay if attempt < max_attempts else 0))
            con.commit()
            if attempt < max_attempts:
                time.sleep(delay)
    return None


def first_competition(event):
    competitions = event.get('competitions') or []
    return competitions[0] if competitions else {}


def score_for(competition, homeaway):
    return next((x for x in competition.get('competitors', []) if x.get('homeAway') == homeaway), {})


def integer(v):
    try:
        return int(v)
    except (ValueError, TypeError):
        return None


def normalize_games(con, data, observed):
    count = 0
    for event in data.get('events', []) or []:
        comp = first_competition(event)
        home, away = score_for(comp, 'home'), score_for(comp, 'away')
        stat = event.get('status') or comp.get('status') or {}
        stype = stat.get('type') or {}
        if not home or not away:
            continue
        def periods(team):
            return json.dumps([{ 'period': integer(x.get('period')), 'score': integer(x.get('value') if x.get('value') is not None else x.get('score'))} for x in (team.get('linescores') or [])], ensure_ascii=False)
        con.execute('''INSERT OR REPLACE INTO game_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
            str(event.get('id','')), observed, event.get('date'), stype.get('description') or stype.get('name'), stype.get('state'),
            integer(stat.get('period')), stat.get('displayClock') or '0:00',
            (home.get('team') or {}).get('displayName'), (home.get('team') or {}).get('abbreviation'), integer(home.get('score')),
            periods(home), (away.get('team') or {}).get('displayName'), (away.get('team') or {}).get('abbreviation'), integer(away.get('score')),
            periods(away), str((home.get('team') or {}).get('id','')), str((away.get('team') or {}).get('id',''))
        ))
        count += 1
    con.commit()
    return count


def normalize_summary(con, data, game_id, observed):
    box = data.get('boxscore') or {}
    teams = box.get('teams') or []
    for item in teams:
        team = item.get('team') or {}
        abbr = team.get('abbreviation') or str(team.get('id',''))
        stats = item.get('statistics') or []
        con.execute('INSERT OR REPLACE INTO team_snapshots VALUES (?,?,?,?)', (game_id, observed, abbr, json.dumps(stats, ensure_ascii=False)))
    for team_rec in box.get('players') or []:
        team = team_rec.get('team') or {}
        abbr = team.get('abbreviation') or str(team.get('id',''))
        for group in team_rec.get('statistics') or []:
            labels = group.get('labels') or group.get('names') or []
            for item in group.get('athletes') or []:
                athlete = item.get('athlete') or {}
                ident = str(athlete.get('id') or athlete.get('uid') or athlete.get('displayName') or '')
                values = item.get('stats') or []
                stats = dict(zip(labels, values)) if labels else {'raw_values': values}
                con.execute('INSERT OR REPLACE INTO player_snapshots VALUES (?,?,?,?,?,?,?,?)', (
                    game_id, observed, abbr, ident, athlete.get('displayName'), int(bool(item.get('starter'))),
                    int(bool(item.get('didNotPlay'))), json.dumps(stats, ensure_ascii=False)
                ))
    for play in data.get('plays') or []:
        ident = str(play.get('id') or play.get('sequenceNumber') or '')
        if not ident:
            continue
        con.execute('INSERT OR REPLACE INTO play_snapshots VALUES (?,?,?,?,?,?,?,?,?)', (
            game_id, ident, observed, integer((play.get('period') or {}).get('number')),
            (play.get('clock') or {}).get('displayValue'), (play.get('type') or {}).get('text'),
            play.get('text'), integer(play.get('homeScore')), integer(play.get('awayScore'))
        ))
    injuries = data.get('injuries')
    if injuries:  # Not always available; absence does not mean nobody is injured.
        con.execute('INSERT OR REPLACE INTO injury_snapshots VALUES (?,?,?)', (game_id, observed, json.dumps(injuries, ensure_ascii=False)))
    con.commit()


def collect_once(con, session, args):
    observed = utcnow()
    dates = args.date.replace('-', '')
    scoreboard = get_json(con, session, 'scoreboard', {'dates': dates, 'limit': 100}, Path(args.raw_dir))
    if scoreboard is None:
        print('No scoreboard; review request_log and access terms')
        return
    n = normalize_games(con, scoreboard, observed)
    print(f'{observed}: stored {n} scoreboard games')
    if not args.details:
        return
    for event in scoreboard.get('events') or []:
        status = (event.get('status') or {}).get('type') or {}
        if args.live_only and status.get('state') != 'in':
            continue
        game_id = str(event.get('id',''))
        if not game_id:
            continue
        time.sleep(args.spacing)
        fetched_at = utcnow()
        details = get_json(con, session, 'summary', {'event': game_id}, Path(args.raw_dir))
        if details is not None:
            normalize_summary(con, details, game_id, fetched_at)
            print('  saved summary:', game_id)


def main():
    ap = argparse.ArgumentParser(description='ESPN NBA read-only snapshots for academic research')
    ap.add_argument('--date', default=datetime.now(timezone.utc).date().isoformat(), help='YYYY-MM-DD, ESPN game-date query')
    ap.add_argument('--db', default='data/espn_live.sqlite')
    ap.add_argument('--raw-dir', default='data/espn_raw')
    ap.add_argument('--details', action='store_true', help='also fetch box scores, plays, and any included injury records')
    ap.add_argument('--live-only', action='store_true', help='summary only for games currently in progress')
    ap.add_argument('--spacing', type=float, default=1.5, help='polite delay between per-game details, >=1s')
    ap.add_argument('--poll', type=int, default=0, help='repeat seconds, >=60 if nonzero')
    ap.add_argument('--cycles', type=int, default=1, help='number of polling cycles; 0 means continuous')
    args = ap.parse_args()
    if args.poll and args.poll < 60:
        ap.error('--poll must be >=60 seconds')
    if args.spacing < 1:
        ap.error('--spacing must be >=1 second')
    con = db_init(Path(args.db))
    session = requests.Session()
    cycle = 0
    try:
        while True:
            collect_once(con, session, args)
            cycle += 1
            if not args.poll or (args.cycles and cycle >= args.cycles):
                break
            time.sleep(args.poll)
    finally:
        session.close()
        con.close()

if __name__ == '__main__':
    main()
