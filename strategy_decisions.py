"""Persist scheduled, research-only strategy decisions with their evidence."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import cache
import json
import sqlite3

from nba_orderbook import stamp
from nba_validation import (
    BOOK, DATA, HISTORY, SCORE, NAMES, DEFAULT_SLIPPAGE, SPORTS_FEE_RATE, SHARES,
    book_at, calculate_entry, choices, elo_at, normalize_results, parse_time, probability,
)

DB = DATA / "nba_strategy_decisions.sqlite"
VERSION = "t6-v1"
DUE_LEEWAY = timedelta(minutes=5)
RECOVERY_WINDOW = timedelta(days=3)
SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_runner (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled_utc TEXT NOT NULL, last_checked_utc TEXT, last_inserted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS strategy_decisions (
    game_id TEXT NOT NULL, cutoff_utc TEXT NOT NULL, strategy TEXT NOT NULL,
    recorded_utc TEXT NOT NULL, rule_version TEXT NOT NULL, tipoff_utc TEXT NOT NULL,
    game_date_et TEXT NOT NULL, away TEXT NOT NULL, home TEXT NOT NULL,
    condition_id TEXT, status TEXT NOT NULL, reason TEXT NOT NULL,
    selected_team TEXT, observed_best_ask REAL, estimated_cost REAL, evidence_json TEXT NOT NULL,
    PRIMARY KEY (game_id, cutoff_utc, strategy)
);
CREATE INDEX IF NOT EXISTS strategy_decision_time ON strategy_decisions(cutoff_utc DESC);
"""


def read_connection(path):
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params)]


def rating_inputs():
    with closing(read_connection(SCORE)) as conn:
        scores = rows(conn, """
            WITH ranked AS (
                SELECT game_id, tipoff_utc, observed_utc, home, away, home_score, away_score,
                       ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY observed_utc ASC) AS rn
                FROM snapshots
                WHERE state = 'final' AND home_score IS NOT NULL AND away_score IS NOT NULL
            )
            SELECT * FROM ranked WHERE rn = 1
        """)
    history = []
    if HISTORY.is_file():
        with closing(read_connection(HISTORY)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'model_finals'").fetchone():
                history = rows(conn, "SELECT * FROM model_finals")
    ratings, _ = normalize_results(scores, history)
    return ratings


def latest_clob(conn, cutoff):
    latest = conn.execute("""
        SELECT observed_utc, http_status, result FROM quote_requests
        WHERE endpoint = 'clob' AND observed_utc <= ? ORDER BY id DESC LIMIT 1
    """, (stamp(cutoff),)).fetchone()
    evidence = {"截止时最新CLOB日志": dict(latest) if latest else None}
    if latest and latest["result"] == "blocked":
        denied = conn.execute("""
            SELECT observed_utc, http_status, result FROM quote_requests
            WHERE endpoint = 'clob' AND result = 'access_denied'
            AND observed_utc <= ? ORDER BY id DESC LIMIT 1
        """, (stamp(cutoff),)).fetchone()
        evidence["此前访问拒绝"] = dict(denied) if denied else None
    return evidence


def quote_evidence(books, teams, cutoff, lookback):
    paired, _ = book_at(books, teams, cutoff, lookback)
    names = ("team", "token_id", "observed_utc", "book_utc", "best_bid", "best_ask", "ask_shares", "run_utc")
    return [{name: quote[name] for name in names} for quote in paired.values()]


def outcome_rows(conn, game, matches, cutoff, now, get_ratings):
    if now - cutoff > DUE_LEEWAY:
        outcome = [(name, "错过决策窗口", "服务器没有在这场比赛的决策窗口内记录判断", None, None)
                   for name in NAMES]
        return None, outcome, {}

    eligible = [
        r for r in matches
        if r["tipoff_utc"] == game["tipoff_utc"] and r["home"] == game["home"]
        and r["away"] == game["away"] and r["condition_id"] and r["status"] == "matched"
        and parse_time(r["available_utc"]) <= cutoff
    ]
    conditions = {r["condition_id"] for r in eligible}
    clob = latest_clob(conn, cutoff)
    if len(conditions) != 1:
        outcome = [(name, "跳过", "决策时点前无已验证唯一市场", None, None) for name in NAMES]
        return None, outcome, {"CLOB": clob, "已验证条件ID": sorted(conditions)}

    condition = next(iter(conditions))
    books = rows(conn, """
        SELECT b.* FROM book_snapshots b
        JOIN collection_runs r ON r.run_utc = b.run_utc
        WHERE b.game_id = ? AND b.condition_id = ? AND b.tipoff_utc = ?
          AND b.status = 'ok' AND b.observed_utc >= ? AND r.ended_utc <= ?
    """, (game["game_id"], condition, game["tipoff_utc"],
          stamp(cutoff - timedelta(hours=20)), stamp(cutoff)))
    teams = (game["home"], game["away"])
    entry = quote_evidence(books, teams, cutoff, DUE_LEEWAY)
    evidence = {
        "市场确认完成UTC": eligible[-1]["available_utc"],
        "CLOB": clob,
        "T−6真实双边盘口": entry,
        "模拟成本参数": {"份数": SHARES, "费率参数": SPORTS_FEE_RATE, "每份额外滑点": DEFAULT_SLIPPAGE},
    }
    ratings = get_ratings() if entry else []
    if entry:
        team_ratings, counts = elo_at(ratings, cutoff)
        evidence["Elo"] = {
            "已知场次": {team: counts[team] for team in teams},
            "评级": {team: round(team_ratings[team], 3) for team in teams},
            "主队胜率": probability(team_ratings[teams[0]], team_ratings[teams[1]]),
        }
        evidence["T−24真实双边盘口"] = quote_evidence(
            books, teams, cutoff - timedelta(hours=18), timedelta(minutes=90),
        )
    outcome = [(name, "模拟入场" if team else "跳过", reason, team, ask)
               for name, reason, team, ask, _ in choices(game, books, ratings, cutoff)]
    return condition, outcome, evidence


def run(now=None):
    now = now or datetime.now(timezone.utc)
    DB.parent.mkdir(parents=True, exist_ok=True)
    checked = stamp(now)
    with closing(sqlite3.connect(DB, timeout=15)) as ledger:
        ledger.executescript(SCHEMA)
        with ledger:
            ledger.execute("BEGIN IMMEDIATE")
            ledger.execute("INSERT OR IGNORE INTO decision_runner (id, enabled_utc) VALUES (1, ?)", (checked,))
            enabled = parse_time(ledger.execute("SELECT enabled_utc FROM decision_runner WHERE id=1").fetchone()[0])
            lower = max(enabled, now - RECOVERY_WINDOW)
            seen = set(ledger.execute("""
                SELECT DISTINCT game_id, cutoff_utc FROM strategy_decisions WHERE cutoff_utc >= ?
            """, (stamp(lower),)))
            decisions = []
            with closing(read_connection(BOOK)) as conn:
                conn.execute("BEGIN")
                window = stamp(lower - timedelta(days=3))
                matches = rows(conn, """
                    SELECT m.*, r.ended_utc AS available_utc FROM market_matches m
                    JOIN collection_runs r ON r.run_utc = m.run_utc
                    WHERE m.run_utc >= ? AND r.ended_utc <= ?
                    ORDER BY r.ended_utc, m.run_utc
                """, (window, checked))
                by_game = defaultdict(list)
                for row in matches:
                    by_game[row["game_id"]].append(row)
                get_ratings = cache(rating_inputs)
                for history in by_game.values():
                    game = history[-1]
                    tipoff = parse_time(game["tipoff_utc"])
                    if tipoff is None:
                        continue
                    cutoff = tipoff - timedelta(hours=6)
                    cutoff_utc = stamp(cutoff)
                    if not lower <= cutoff <= now or (game["game_id"], cutoff_utc) in seen:
                        continue
                    condition, outcomes, evidence = outcome_rows(conn, game, history, cutoff, now, get_ratings)
                    details = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
                    for name, status, reason, team, ask in outcomes:
                        cost = calculate_entry(ask, DEFAULT_SLIPPAGE) if ask is not None else None
                        decisions.append((
                            game["game_id"], cutoff_utc, name, checked, VERSION, stamp(tipoff),
                            game["game_date_et"], game["away"], game["home"], condition,
                            status, reason, team, ask, cost, details,
                        ))
            ledger.executemany("INSERT INTO strategy_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", decisions)
            ledger.execute("UPDATE decision_runner SET last_checked_utc = ?, last_inserted = ? WHERE id = 1",
                           (checked, len(decisions)))
    counts = Counter(row[10] for row in decisions)
    print(f"Strategy Decisions checked={checked} inserted={len(decisions)} "
          f"skipped={counts['跳过']} simulated={counts['模拟入场']} missed={counts['错过决策窗口']}")
    return counts


if __name__ == "__main__":
    run()
