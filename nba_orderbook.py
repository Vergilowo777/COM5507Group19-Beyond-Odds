"""Collect read-only, pre-tipoff NBA moneyline book snapshots."""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import gzip
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from nba_scoreboard import fetch_page, retry_deadline, stamp

DB = Path(__file__).resolve().parent / "data" / "nba_orderbook.sqlite"
ET = ZoneInfo("America/New_York")
GAMMA = "https://gamma-api.polymarket.com/events/keyset"
CLOB = "https://clob.polymarket.com/books"
# The earlier joined game sample uses "was"; BALLDONTLIE may supply either spelling.
CITY_ALIASES = {"WSH": "WAS", "PHO": "PHX", "BRK": "BKN", "GS": "GSW", "SA": "SAS", "NO": "NOP", "NY": "NYK"}
CONDITION = re.compile(r"0x[0-9a-fA-F]{64}")
TOKEN = re.compile(r"[0-9]{1,78}")
FRESH_SECONDS = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_runs (
    run_utc TEXT PRIMARY KEY, ended_utc TEXT NOT NULL, result TEXT NOT NULL,
    scheduled_games INTEGER NOT NULL, matched_games INTEGER NOT NULL,
    snapshots INTEGER NOT NULL, usable_pairs INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS market_matches (
    run_utc TEXT NOT NULL, game_id TEXT NOT NULL, game_date_et TEXT NOT NULL,
    tipoff_utc TEXT NOT NULL, away TEXT NOT NULL, home TEXT NOT NULL,
    event_slug TEXT NOT NULL, condition_id TEXT, status TEXT NOT NULL,
    PRIMARY KEY (run_utc, game_id)
);
CREATE TABLE IF NOT EXISTS book_snapshots (
    run_utc TEXT NOT NULL, observed_utc TEXT NOT NULL, book_utc TEXT, game_id TEXT NOT NULL,
    game_date_et TEXT NOT NULL, tipoff_utc TEXT NOT NULL, event_slug TEXT NOT NULL,
    condition_id TEXT NOT NULL, team TEXT NOT NULL, token_id TEXT NOT NULL,
    best_bid REAL, bid_shares REAL, best_ask REAL, ask_shares REAL, spread REAL,
    status TEXT NOT NULL, PRIMARY KEY (run_utc, game_id, token_id)
);
CREATE INDEX IF NOT EXISTS book_game ON book_snapshots(game_id, condition_id, observed_utc);
CREATE TABLE IF NOT EXISTS gamma_outcomes (
    run_utc TEXT NOT NULL, observed_utc TEXT NOT NULL, market_updated_utc TEXT,
    game_id TEXT NOT NULL, game_date_et TEXT NOT NULL, tipoff_utc TEXT NOT NULL,
    event_slug TEXT NOT NULL, condition_id TEXT NOT NULL, team TEXT NOT NULL,
    outcome_price REAL NOT NULL, PRIMARY KEY (run_utc, game_id, team)
);
CREATE INDEX IF NOT EXISTS gamma_game ON gamma_outcomes(game_id, condition_id, observed_utc);
CREATE TABLE IF NOT EXISTS quote_requests (
    id INTEGER PRIMARY KEY, run_utc TEXT NOT NULL, observed_utc TEXT NOT NULL,
    endpoint TEXT NOT NULL, http_status INTEGER, result TEXT NOT NULL, retry_at_utc TEXT
);
"""


@dataclass(frozen=True)
class Fixture:
    id: str
    date: str
    tip: datetime
    away: str
    home: str
    aliases: dict

    @property
    def slug(self):
        return f"nba-{self.away.lower()}-{self.home.lower()}-{self.date}"


@dataclass(frozen=True)
class Match:
    fixture: Fixture
    condition: str
    tokens: dict
    outcome_prices: dict
    market_updated: datetime | None


def utcnow():
    return datetime.now(timezone.utc)


def parse_time(value):
    if isinstance(value, (int, str)) and str(value).isascii() and str(value).isdigit():
        ticks = int(value)
        try:
            return datetime.fromtimestamp(ticks / 1000 if ticks >= 10**11 else ticks, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def label(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def fixture_rows(payload, dates, now):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("schedule payload")
    if (payload.get("meta") or {}).get("next_cursor") is not None:
        raise ValueError("schedule pagination exceeded two-day scope")
    expected_dates = {day.isoformat() for day in dates}
    games = {}
    for row in payload["data"]:
        if not isinstance(row, dict):
            raise ValueError("schedule row")
        if row.get("date") not in expected_dates:
            raise ValueError("schedule returned unexpected date")
        tip = parse_time(row.get("datetime"))
        scheduled = row.get("status_state") == "scheduled" or (
            row.get("status_state") is None
            and re.fullmatch(r"\d{1,2}:\d{2}\s*(am|pm) ET", str(row.get("status")), flags=re.I)
        )
        if not scheduled or row.get("postponed") or tip is None or tip <= now:
            continue
        if tip.astimezone(ET).date().isoformat() != row["date"]:
            continue
        fixture_id = str(row["id"])
        if not fixture_id.isdigit() or fixture_id in games:
            raise ValueError("invalid or duplicate game ID")
        abbreviations, aliases = [], {}
        for field in ("visitor_team", "home_team"):
            team = row[field]
            abbr = team["abbreviation"].strip().upper()
            canonical = CITY_ALIASES.get(abbr, abbr)
            if not re.fullmatch(r"[A-Z]{2,4}", canonical):
                raise ValueError("invalid team code")
            abbreviations.append(canonical)
            aliases[canonical] = {label(x) for x in (abbr, canonical, team.get("name"), team.get("full_name")) if x}
        away, home = abbreviations
        if away == home:
            raise ValueError("identical teams")
        games[fixture_id] = Fixture(fixture_id, row["date"], tip, away, home, aliases)
    return list(games.values())


def json_list(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def outcome_price(value):
    try:
        price = Decimal(str(value))
        return float(price) if price.is_finite() and 0 <= price <= 1 else None
    except InvalidOperation:
        return None


def match_game(fixture, events):
    candidates = {}
    problem = "market_not_found"
    for event in events:
        if event.get("slug") != fixture.slug or event.get("closed") is True:
            continue
        for market in event.get("markets") or []:
            kind = str(market.get("sportsMarketType") or "").strip().casefold()
            if kind != "moneyline" and (kind or market.get("slug") != fixture.slug):
                continue
            if market.get("closed") is True or market.get("active") is False or market.get("acceptingOrders") is not True:
                problem = "market_unavailable"
                continue
            tip = parse_time(market.get("gameStartTime") or market.get("eventStartTime") or event.get("startTime"))
            if tip is None or abs(fixture.tip - tip) > timedelta(minutes=30):
                problem = "tipoff_mismatch"
                continue
            condition = str(market.get("conditionId", "")).lower()
            tokens = json_list(market.get("clobTokenIds"))
            outcomes = json_list(market.get("outcomes"))
            if not CONDITION.fullmatch(condition) or len(tokens) != 2 or len(outcomes) != 2:
                problem = "outcomes_unverified"
                continue
            mapping, prices = {}, {}
            raw_prices = json_list(market.get("outcomePrices"))
            for index, (outcome, token) in enumerate(zip(outcomes, tokens)):
                expected = [team for team, names in fixture.aliases.items() if label(outcome) in names]
                if len(expected) == 1 and TOKEN.fullmatch(str(token)):
                    team = expected[0]
                    mapping[team] = str(token)
                    if len(raw_prices) == 2:
                        price = outcome_price(raw_prices[index])
                        if price is not None:
                            prices[team] = price
            if len(mapping) == 2 and len(set(mapping.values())) == 2:
                marker = (condition, tuple(sorted(mapping.items())))
                candidates[marker] = Match(fixture, condition, mapping, prices, parse_time(market.get("updatedAt")))
            else:
                problem = "outcomes_unverified"
    if len(candidates) == 1:
        return next(iter(candidates.values())), "matched"
    return None, "ambiguous_market" if candidates else problem


def level(book, side):
    levels = book.get(side)
    if not isinstance(levels, list):
        return None, None
    valid = {}
    for item in levels:
        try:
            price, size = Decimal(str(item["price"])), Decimal(str(item["size"]))
            if price.is_finite() and size.is_finite() and 0 < price < 1 and 0 < size <= Decimal("1e12"):
                valid[price] = valid.get(price, Decimal(0)) + size
        except (KeyError, TypeError, InvalidOperation):
            continue
    if not valid:
        return None, None
    best = (max if side == "bids" else min)(valid)
    return float(best), float(valid[best])


def quote_row(run, observed, match, team, books):
    fixture = match.fixture
    token = match.tokens[team]
    group = books.get(token, [])
    book = group[0] if len(group) == 1 else {}
    status = "ok"
    ts, bid, bid_size, ask, ask_size, spread = None, None, None, None, None, None
    if not book:
        status = "ambiguous_book" if group else "missing_book"
    elif str(book.get("market", "")).lower() != match.condition:
        status = "condition_mismatch"
    else:
        ts = parse_time(book.get("timestamp"))
        bid, bid_size = level(book, "bids")
        ask, ask_size = level(book, "asks")
        if bid is not None and ask is not None:
            spread = round(ask - bid, 10)
        if observed >= fixture.tip:
            status = "after_tipoff"
        elif ts is None or ts > observed + timedelta(seconds=3) or ts >= fixture.tip:
            status = "bad_book_timestamp"
        elif (observed - ts).total_seconds() > FRESH_SECONDS:
            status = "stale_book"
        elif spread is None:
            status = "empty_side"
        elif spread < 0:
            status = "crossed_book"
    return (run, stamp(observed), stamp(ts) if ts else None, fixture.id, fixture.date,
            stamp(fixture.tip), fixture.slug, match.condition, team, token, bid, bid_size,
            ask, ask_size, spread, status)


def get_json(url, params=None, body=None):
    suffix = f"?{urlencode(params, doseq=True)}" if params else ""
    headers = {"Accept": "application/json", "Accept-Encoding": "gzip"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url + suffix, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    with urlopen(request, timeout=15) as response:
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            with gzip.GzipFile(fileobj=response) as payload:
                return json.load(payload)
        return json.load(response)


def request_guard(connection, audit, run, endpoint, fetch, manual):
    now = utcnow()
    recent = connection.execute("""
        SELECT result, retry_at_utc FROM quote_requests
        WHERE endpoint = ? AND result NOT IN ('blocked', 'cooldown') ORDER BY id DESC LIMIT 1
    """, (endpoint,)).fetchone()
    if recent and recent[1] and parse_time(recent[1]) > now:
        audit.append((run, stamp(now), endpoint, None, "cooldown", recent[1]))
        return None
    if recent and recent[0] == "access_denied" and not manual:
        audit.append((run, stamp(now), endpoint, None, "blocked", None))
        return None
    try:
        payload = fetch()
    except HTTPError as error:
        retry = None
        result = "http_error"
        if error.code in (401, 403, 451):
            result = "access_denied"
        elif error.code == 429:
            result = "rate_limited"
            retry = stamp(retry_deadline(error.headers.get("Retry-After"), utcnow()))
        audit.append((run, stamp(utcnow()), endpoint, error.code, result, retry))
        error.close()
        return None
    except (URLError, TimeoutError, HTTPException):
        audit.append((run, stamp(utcnow()), endpoint, None, "network_error", None))
        return None
    except ValueError:
        audit.append((run, stamp(utcnow()), endpoint, 200, "invalid_json", None))
        return None
    audit.append((run, stamp(utcnow()), endpoint, 200, "ok", None))
    return payload


def gamma_events(fetch, fixtures):
    slugs = sorted({fixture.slug for fixture in fixtures})
    params = {"slug": slugs, "limit": 100, "closed": "false"}
    events, cursors = [], set()
    for _ in range(3):
        payload = fetch("gamma", lambda: get_json(GAMMA, params=params))
        if payload is None:
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
            raise ValueError("invalid Gamma payload")
        page = payload["events"]
        if any(not isinstance(event, dict) or event.get("slug") not in slugs for event in page):
            raise ValueError("Gamma did not apply exact slug filter")
        events.extend(page)
        cursor = payload.get("next_cursor")
        if not cursor:
            return events
        if not isinstance(cursor, str) or cursor in cursors:
            raise ValueError("Gamma cursor repeated")
        cursors.add(cursor)
        params["after_cursor"] = cursor
    raise ValueError("Gamma pagination exceeded scope")


def gather(connection, key, manual=False):
    start = utcnow()
    run = stamp(start)
    today = start.astimezone(ET).date()
    dates = [today, today + timedelta(days=1)]
    audit, matches, saved, summaries = [], [], [], []
    fixtures, matched, usable = [], [], 0
    result = "ok"
    endpoint = "schedule"

    def fetch(name, call):
        return request_guard(connection, audit, run, name, call, manual)

    try:
        schedule = fetch(endpoint, lambda: fetch_page(dates, key))
        if schedule is None:
            result = "schedule_unavailable"
        else:
            fixtures = fixture_rows(schedule, dates, utcnow())
        if not fixtures and result == "ok":
            result = "no_upcoming_games"
        if fixtures:
            endpoint = "gamma"
            events = gamma_events(fetch, fixtures)
            gamma_observed = utcnow()
            if events is None:
                result = "gamma_unavailable"
            slug_counts = Counter(fixture.slug for fixture in fixtures)
            for fixture in fixtures:
                if events is None:
                    market, status = None, "gamma_unavailable"
                elif slug_counts[fixture.slug] != 1:
                    market, status = None, "ambiguous_schedule"
                else:
                    market, status = match_game(fixture, events)
                matches.append((run, fixture.id, fixture.date, stamp(fixture.tip), fixture.away,
                                fixture.home, fixture.slug, market.condition if market else None, status))
                if market is not None:
                    matched.append(market)
                    if gamma_observed < fixture.tip and len(market.outcome_prices) == 2:
                        market_updated = stamp(market.market_updated) if market.market_updated else None
                        summaries.extend(
                            (run, stamp(gamma_observed), market_updated, fixture.id, fixture.date, stamp(fixture.tip),
                             fixture.slug, market.condition, team, price)
                            for team, price in market.outcome_prices.items()
                        )
            if not matched and result == "ok":
                result = "no_verified_markets"
        if matched:
            endpoint = "clob"
            tokens = sorted({token for market in matched for token in market.tokens.values()})
            payload = fetch(endpoint, lambda: get_json(CLOB, body=[{"token_id": token} for token in tokens]))
            if payload is None:
                result = "clob_unavailable"
            elif not isinstance(payload, list):
                raise ValueError("invalid order book payload")
            else:
                observed, books = utcnow(), {}
                for item in payload:
                    if isinstance(item, dict):
                        books.setdefault(str(item.get("asset_id")), []).append(item)
                for market in matched:
                    rows = [quote_row(run, observed, market, team, books) for team in market.tokens]
                    usable += int(all(row[-1] == "ok" for row in rows))
                    saved.extend(rows)
                if not usable:
                    result = "no_usable_books"
    except (ValueError, AttributeError, TypeError, KeyError) as error:
        result = f"{endpoint}_invalid_payload"
        print(f"{endpoint}: rejected unexpected response ({type(error).__name__})")

    if summaries and result in {"clob_unavailable", "clob_invalid_payload", "no_usable_books"}:
        result = "gamma_summary_only"

    with connection:
        connection.execute("INSERT INTO collection_runs VALUES (?,?,?,?,?,?,?)",
                           (run, stamp(utcnow()), result, len(fixtures), len(matched), len(saved), usable))
        connection.executemany("INSERT INTO market_matches VALUES (?,?,?,?,?,?,?,?,?)", matches)
        connection.executemany("INSERT INTO book_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", saved)
        connection.executemany("INSERT INTO gamma_outcomes VALUES (?,?,?,?,?,?,?,?,?,?)", summaries)
        connection.executemany("""
            INSERT INTO quote_requests (run_utc, observed_utc, endpoint, http_status, result, retry_at_utc)
            VALUES (?,?,?,?,?,?)
        """, audit)
    print(f"NBA books: {result} | scheduled={len(fixtures)} | matched={len(matched)} | "
          f"token_rows={len(saved)} | usable_pairs={usable} | gamma_price_pairs={len(summaries) // 2}")
    return 0 if result in {"ok", "gamma_summary_only", "no_upcoming_games", "no_verified_markets", "no_usable_books"} else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--check-after-restore", action="store_true",
                        help="one manual check after legitimate source access is restored")
    args = parser.parse_args()
    key = os.environ.get("BALLDONTLIE_API_KEY", "").strip()
    if not key:
        parser.exit(78, "BALLDONTLIE_API_KEY is missing.\n")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db, timeout=15)) as connection:
        connection.executescript(SCHEMA)
        return gather(connection, key, args.check_after_restore)


if __name__ == "__main__":
    raise SystemExit(main())
