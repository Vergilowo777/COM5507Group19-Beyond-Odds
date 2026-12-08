"""Read-only datasets and calculations for the Beyond Odds portal."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3

import pandas as pd

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "nba_scoreboard.sqlite"
RUNS = ROOT / "data" / "runs"
BASELINE = ROOT / "data" / "beyond_odds_portal" / "20261106T114812Z"
STRATEGY_LABELS = {
    "favorite": "热门 Favorite",
    "underdog": "冷门 Underdog",
    "momentum": "动量 Momentum",
    "reversal": "反转 Reversal",
}
SIGNALS_FILE = "nba_strategy_signals.csv"
RESULTS_FILE = "nba_market_results.csv"
STATE_LABELS = {
    "in_progress": "进行中", "final": "已结束", "scheduled": "未开赛",
    "postponed": "延期", "canceled": "取消", "delayed": "延迟",
    "suspended": "暂停比赛", "abandoned": "中止", "unknown": "状态未知",
}


def read(sql, params=()):
    with closing(sqlite3.connect(f"{DB.as_uri()}?mode=ro", uri=True, timeout=10)) as connection:
        return pd.read_sql_query(sql, connection, params=params)


def latest_games(game_date):
    return read("""
        WITH ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY observed_utc DESC) AS rn
            FROM snapshots WHERE game_date = ?
        )
        SELECT * FROM ranked WHERE rn = 1
        ORDER BY CASE state WHEN 'in_progress' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,
                 tipoff_utc, game_id
    """, (game_date,))


def strategy_runs():
    runs = {p.name: p for p in RUNS.glob("*") if (p / SIGNALS_FILE).is_file()}
    if (BASELINE / SIGNALS_FILE).is_file():
        runs.setdefault(BASELINE.name, BASELINE)
    return dict(sorted(runs.items(), reverse=True))


def backtest_rows(run):
    frame = pd.read_csv(run / SIGNALS_FILE, encoding="utf-8-sig", dtype={"market_id": "string"})
    frame = frame.assign(
        observed_entry_price=pd.to_numeric(frame["observed_entry_price"], errors="coerce"),
        winner_indicator=pd.to_numeric(frame["winner_indicator"], errors="coerce"),
    )
    valid = (
        frame["observed_entry_price"].between(0, 1, inclusive="neither")
        & frame["winner_indicator"].isin([0, 1])
        & frame["strategy"].isin(STRATEGY_LABELS)
        & frame["market_id"].notna()
    )
    return frame[valid].copy(), int((~valid).sum())


def with_results(frame, run):
    source = run / RESULTS_FILE
    if not source.is_file() and run.name == BASELINE.name:
        source = BASELINE / RESULTS_FILE
    if not source.is_file():
        return frame
    results = pd.read_csv(source, encoding="utf-8-sig", dtype={"market_id": "string"})
    fields = ["market_id", "espn_game_date_et", "away_abbr", "away_score", "home_abbr", "home_score"]
    final = results.loc[results["match_status"].eq("matched_final"), fields]
    return frame.merge(final.drop_duplicates("market_id", keep=False), on="market_id", how="left")


def pricing(frame, extra_cost):
    frame = frame.assign(entry_cost=frame["observed_entry_price"] + extra_cost)
    return frame.assign(proxy_roi_pct=100 * (frame["winner_indicator"] / frame["entry_cost"] - 1))


def strategy_summary(frame):
    data = frame.groupby("strategy").agg(
        signals=("winner_indicator", "size"),
        wins=("winner_indicator", "sum"),
        mean_roi=("proxy_roi_pct", "mean"),
        entry_cost=("entry_cost", "mean"),
    ).reindex(STRATEGY_LABELS).dropna(subset=["signals"])
    data["win_rate"] = data["wins"] / data["signals"] * 100
    return data


def rest_context(game_date, team):
    """Completed previous fixture plus a contiguous observed schedule through yesterday."""
    day = date.fromisoformat(game_date)
    first = (day - timedelta(days=14)).isoformat()
    start_utc = (day - timedelta(days=15)).isoformat()
    history = read("""
        WITH ranked AS (
            SELECT game_date, tipoff_utc, state,
                   ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY observed_utc DESC) AS rn
            FROM snapshots
            WHERE game_date >= ? AND game_date < ? AND (home = ? OR away = ?)
        )
        SELECT game_date, state FROM ranked
        WHERE rn = 1 AND state NOT IN ('postponed', 'canceled')
        ORDER BY game_date DESC, tipoff_utc DESC LIMIT 1
    """, (first, game_date, team, team))
    if history.empty or history.iloc[0]["state"] != "final":
        return None
    previous = date.fromisoformat(history.iloc[0]["game_date"])
    gap = (day - previous).days
    # Yesterday's final establishes a back-to-back directly.
    if gap == 1:
        return 0
    logs = read("""
        SELECT DISTINCT requested_dates FROM requests
        WHERE result = 'ok' AND observed_utc >= ?
    """, (start_utc,))
    covered = set()
    for dates in logs["requested_dates"]:
        # Automated polling requests previous day and current day together.
        # Use the closed previous day for schedule coverage.
        pair = dates.split(", ")
        if len(pair) == 2:
            earlier, later = map(date.fromisoformat, pair)
            if later - earlier == timedelta(days=1):
                covered.add(earlier)
    between = {previous + timedelta(days=offset) for offset in range(1, gap)}
    return gap - 1 if between.issubset(covered) else None


def quarters(value):
    return str(value).split(" / ") if pd.notna(value) else []
