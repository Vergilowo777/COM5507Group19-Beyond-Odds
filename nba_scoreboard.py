"""Store timestamped BALLDONTLIE NBA game snapshots for Beyond Odds."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data/nba_scoreboard.sqlite"
URL = "https://api.balldontlie.io/v1/games"
LAST_REQUEST = "SELECT result, retry_at_utc FROM requests ORDER BY id DESC LIMIT 1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    game_id INTEGER NOT NULL,
    observed_utc TEXT NOT NULL,
    game_date TEXT NOT NULL,
    tipoff_utc TEXT,
    away TEXT NOT NULL,
    home TEXT NOT NULL,
    away_score INTEGER,
    home_score INTEGER,
    status TEXT,
    state TEXT NOT NULL,
    period INTEGER,
    game_clock TEXT,
    away_quarters TEXT,
    home_quarters TEXT,
    away_timeouts INTEGER,
    home_timeouts INTEGER,
    PRIMARY KEY (game_id, observed_utc)
);
CREATE INDEX IF NOT EXISTS snapshots_game_date ON snapshots(game_date, game_id, observed_utc);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY,
    observed_utc TEXT NOT NULL,
    requested_dates TEXT NOT NULL,
    http_status INTEGER,
    result TEXT NOT NULL,
    rows_saved INTEGER NOT NULL DEFAULT 0,
    retry_at_utc TEXT
);
"""


def stamp(moment):
    return moment.isoformat(timespec="microseconds")


def schedule_dates(now):
    eastern_today = now.astimezone(ZoneInfo("America/New_York")).date()
    return [eastern_today - timedelta(days=1), eastern_today]


def retry_deadline(header, now):
    if not header:
        return now + timedelta(minutes=5)
    if header.isascii() and header.isdecimal():
        try:
            return now + timedelta(seconds=max(60, int(header)))
        except (ValueError, OverflowError):
            return now + timedelta(minutes=5)
    try:
        deadline = parsedate_to_datetime(header)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return max(deadline.astimezone(timezone.utc), now + timedelta(minutes=1))
    except (ValueError, TypeError, OverflowError):
        return now + timedelta(minutes=5)


def quarter_scores(game, side):
    fields = ("q1", "q2", "q3", "q4", "ot1", "ot2", "ot3")
    values = [game.get(f"{side}_{field}") for field in fields]
    while values and values[-1] is None:
        values.pop()
    return " / ".join(str(value) if value is not None else "–" for value in values) or None


def normalize(game, observed):
    source_state = game.get("status_state") or "unknown"
    state = "postponed" if game.get("postponed") else source_state
    status = game.get("status")
    if state == "unknown" and status and status.lower().startswith("final"):
        state = "final"
    score_visible = state in {"in_progress", "final", "suspended", "abandoned"} or (
        state == "delayed" and (game.get("period") or 0) > 0
    )
    is_live = state == "in_progress"
    game_clock = (game.get("time") or "").strip() or None
    return (
        int(game["id"]), observed, date.fromisoformat(game["date"]).isoformat(),
        game.get("datetime"), game["visitor_team"]["abbreviation"], game["home_team"]["abbreviation"],
        game.get("visitor_team_score") if score_visible else None,
        game.get("home_team_score") if score_visible else None,
        status, state, game.get("period"),
        game_clock if is_live else None,
        quarter_scores(game, "visitor") if score_visible else None,
        quarter_scores(game, "home") if score_visible else None,
        game.get("visitor_timeouts_remaining") if is_live else None,
        game.get("home_timeouts_remaining") if is_live else None,
    )


def fetch_page(dates, key):
    params = [("per_page", 100), *(("dates[]", value.isoformat()) for value in dates)]
    request = Request(f"{URL}?{urlencode(params)}", headers={"Accept": "application/json"})
    request.add_unredirected_header("Authorization", key)
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def collect(connection, dates, key, manual=False):
    now = datetime.now(timezone.utc)
    previous = connection.execute(LAST_REQUEST).fetchone()
    if previous:
        result, retry_at = previous
        if retry_at and datetime.fromisoformat(retry_at) > now:
            print(f"Skipped: HTTP 429 cooldown until {retry_at}")
            return 75
        if result == "access_denied" and not manual:
            print("Skipped: correct API credentials, then run a manual --date test.")
            return 77

    requested_dates = ", ".join(value.isoformat() for value in dates)
    http_status, result, retry_at, rows = None, "transport_error", None, []
    try:
        payload = fetch_page(dates, key)
        http_status = 200
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Unexpected response")
        if (payload.get("meta") or {}).get("next_cursor") is not None:
            # A two-day NBA window fits a page. Fail visibly if the source exceeds it.
            raise ValueError("Unexpected additional page")
        observed = stamp(datetime.now(timezone.utc))
        rows = [normalize(game, observed) for game in payload["data"]]
        expected_dates = {value.isoformat() for value in dates}
        if any(row[2] not in expected_dates for row in rows) or len({row[0] for row in rows}) != len(rows):
            raise ValueError("Unexpected date or duplicate games")
        result = "ok"
    except HTTPError as error:
        http_status = error.code
        result = "http_error"
        if error.code in (401, 403):
            result = "access_denied"
        if error.code == 429:
            result = "rate_limited"
            retry_at = stamp(retry_deadline(error.headers.get("Retry-After"), datetime.now(timezone.utc)))
        error.close()
    except (URLError, TimeoutError):
        pass
    except (ValueError, TypeError, KeyError, AttributeError):
        http_status, result, rows = 200, "invalid_payload", []

    with connection:
        if rows:
            connection.executemany(
                "INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows
            )
        connection.execute(
            "INSERT INTO requests (observed_utc, requested_dates, http_status, result, rows_saved, retry_at_utc)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (stamp(datetime.now(timezone.utc)), requested_dates, http_status, result, len(rows), retry_at),
        )
    print(f"Date (ET): {requested_dates} | HTTP {http_status or '—'} | {result} | {len(rows)} snapshots")
    return 0 if result == "ok" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, help="Manually check one NBA date (US Eastern)")
    parser.add_argument("--db", type=Path, default=DB, help="SQLite destination")
    args = parser.parse_args()
    key = os.environ.get("BALLDONTLIE_API_KEY", "").strip()
    if not key:
        parser.exit(78, "BALLDONTLIE_API_KEY is missing.\n")
    dates = [args.date] if args.date else schedule_dates(datetime.now(timezone.utc))
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db, timeout=15)) as connection:
        connection.executescript(SCHEMA)
        return collect(connection, dates, key, manual=args.date is not None)


if __name__ == "__main__":
    raise SystemExit(main())
