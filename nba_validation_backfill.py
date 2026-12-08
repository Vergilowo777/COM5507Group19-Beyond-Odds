"""Seed the Elo validation with completed NBA games from the existing provider."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
import sqlite3
import time
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

from nba_scoreboard import fetch_page, retry_deadline
from nba_validation import HISTORY, code, parse_time


def get_finals(days, key):
    today = datetime.now(ZoneInfo("America/New_York")).date()
    first = today - timedelta(days=days)
    seen = {}
    for offset in range(0, days, 5):
        if offset:
            time.sleep(22)
        dates = [first + timedelta(days=i) for i in range(offset, min(offset + 5, days))]
        payload = fetch_page(dates, key)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Invalid Games payload")
        if (payload.get("meta") or {}).get("next_cursor") is not None:
            raise ValueError("History batch had unexpected pagination")
        allowed = {d.isoformat() for d in dates}
        n = 0
        for game in payload["data"]:
            if game.get("date") not in allowed:
                raise ValueError("Out-of-range game in model history")
            status = game.get("status_state")
            if status != "final" and not (status is None and str(game.get("status", "")).lower().startswith("final")):
                continue
            tip = parse_time(game.get("datetime"))
            home = code(game["home_team"]["abbreviation"])
            away = code(game["visitor_team"]["abbreviation"])
            h, a = game.get("home_team_score"), game.get("visitor_team_score")
            if tip and home and away and home != away and isinstance(h, int) and isinstance(a, int) and h != a:
                seen[str(game["id"])] = (tip.isoformat(), home, away, h, a)
                n += 1
        print(f"History dates {dates[0]} to {dates[-1]} | final={n}", flush=True)
    return seen


def save_finals(rows):
    if not rows:
        return 0
    observed = datetime.now(timezone.utc).isoformat()
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(HISTORY, timeout=10)) as con:
        with con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS model_finals (
                    game_id TEXT PRIMARY KEY, observed_utc TEXT NOT NULL, tipoff_utc TEXT NOT NULL,
                    home TEXT NOT NULL, away TEXT NOT NULL, home_score INTEGER NOT NULL, away_score INTEGER NOT NULL
                )
            """)
            con.executemany("INSERT OR IGNORE INTO model_finals VALUES (?,?,?,?,?,?,?)",
                            ((gid, observed, *values) for gid, values in rows.items()))
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, choices=range(1, 61), default=45, metavar="1–60")
    args = parser.parse_args()
    key = os.environ.get("BALLDONTLIE_API_KEY", "").strip()
    if not key:
        parser.exit(78, "Missing existing NBA API key.\n")
    try:
        count = save_finals(get_finals(args.days, key))
    except HTTPError as e:
        if e.code == 429:
            wait = retry_deadline(e.headers.get("Retry-After"), datetime.now(timezone.utc))
            print(f"HTTP 429; only rerun after {wait.isoformat()}", flush=True)
        else:
            print(f"History request stopped with HTTP {e.code}", flush=True)
        e.close()
        raise SystemExit(1)
    except (URLError, TimeoutError, ValueError, KeyError, TypeError) as e:
        print(f"History request stopped ({type(e).__name__})", flush=True)
        raise SystemExit(1)
    print(f"Completed Elo history preparation: {count} unique games", flush=True)
