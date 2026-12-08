"""Account-scoped research events for the two report-based strategies."""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3

DB_PATH = Path(__file__).resolve().parent / "data" / "strategy_dossier_log.sqlite3"
PHASES = {
    "price_reversal": ("基线观测", "触发信号", "跳过", "跟踪报价", "模拟止损", "结算", "复盘"),
    "fatigue": ("核对赛程", "赛前价格观测", "触发信号", "跳过", "结算", "复盘"),
}


def observed_utc(value):
    try:
        time = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("请输入带时区的观测时间，例如 2026-11-19T01:30:00Z。") from error
    if time.tzinfo is None:
        raise ValueError("观测时间需要包含时区。")
    time = time.astimezone(timezone.utc)
    if time > datetime.now(timezone.utc):
        raise ValueError("观测时间晚于当前时间。")
    return time.isoformat(timespec="seconds")


def append_event(owner, strategy, version, match, market_ref, phase, observed, source, detail, database=DB_PATH):
    if not owner or not version or phase not in PHASES.get(strategy, ()):
        raise ValueError("账号或策略阶段无效。")
    match, market_ref, source, detail = (item.strip() for item in (match, market_ref, source, detail))
    if not all((match, market_ref, source, detail)):
        raise ValueError("请填写比赛、市场标识、证据来源和阶段结果。")
    if len(match) > 100 or len(source) > 600 or len(detail) > 2000:
        raise ValueError("填写的内容过长。")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", market_ref):
        raise ValueError("市场标识请用市场编号、市场条件 ID 或市场短链接标识。")
    seen = observed_utc(observed)
    saved = datetime.now(timezone.utc).isoformat(timespec="seconds")
    database.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    with closing(sqlite3.connect(database, timeout=10)) as connection, connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY,
            owner TEXT NOT NULL,
            strategy TEXT NOT NULL,
            version TEXT NOT NULL,
            match TEXT NOT NULL,
            market_ref TEXT NOT NULL,
            phase TEXT NOT NULL,
            observed_utc TEXT NOT NULL,
            source TEXT NOT NULL,
            detail TEXT NOT NULL,
            saved_utc TEXT NOT NULL,
            UNIQUE (owner, strategy, version, market_ref, phase, observed_utc, source, detail)
        )""")
        connection.execute("""CREATE INDEX IF NOT EXISTS events_by_account_strategy
            ON events(owner, strategy, observed_utc, id)""")
        cursor = connection.execute("""INSERT INTO events (
            owner, strategy, version, match, market_ref, phase, observed_utc, source, detail, saved_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(owner, strategy, version, market_ref, phase, observed_utc, source, detail) DO NOTHING""",
            (owner, strategy, version, match, market_ref, phase, seen, source, detail, saved))
        return cursor.rowcount == 1


def events_for(owner, strategy, database=DB_PATH):
    if not owner or strategy not in PHASES or not database.exists():
        return []
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=10)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("""SELECT
            id, version, match, market_ref, phase, observed_utc, source, detail, saved_utc
        FROM events WHERE owner = ? AND strategy = ? ORDER BY observed_utc DESC, id DESC""", (owner, strategy))]


def export_events(events):
    return json.dumps(events, ensure_ascii=False, indent=2)
