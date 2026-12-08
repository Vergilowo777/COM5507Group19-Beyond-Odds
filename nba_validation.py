"""Read and reconcile NBA coverage, ESPN access evidence and book-based research."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
import sqlite3

from nba_orderbook import CITY_ALIASES, parse_time

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SCORE = DATA / "nba_scoreboard.sqlite"
BOOK = DATA / "nba_orderbook.sqlite"
ESPN = DATA / "espn_live.sqlite"
HISTORY = DATA / "nba_elo_history.sqlite"
STARTED = DATA / "nba_validation_started_utc.txt"
SHARES = 10
SPORTS_FEE_RATE = 0.05
DEFAULT_SLIPPAGE = 0.005
NAMES = ("Elo Value", "Reversal V2")
SCENARIOS = (0.0, DEFAULT_SLIPPAGE, 0.01)


def query(db, sql, params=()):
    if not db.is_file():
        return []
    with closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=10)) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute(sql, params)]


def code(value):
    abbr = str(value or "").upper()
    return CITY_ALIASES.get(abbr, abbr)


def has_value(value):
    return value is not None and bool(str(value).strip())


def coverage(snapshots):
    live = [s for s in snapshots if s["state"] == "in_progress"]
    tests = {
        "双方比分／比分差": lambda s: s["home_score"] is not None and s["away_score"] is not None,
        "当前节次": lambda s: s["period"] is not None and s["period"] > 0,
        "剩余时间": lambda s: bool(re.fullmatch(r"(?:\d{1,2}:)?\d{1,2}(?:\.\d+)?", str(s["game_clock"]).strip())),
        "分节比分": lambda s: has_value(s["away_quarters"]) and has_value(s["home_quarters"]),
        "双方剩余暂停": lambda s: s["away_timeouts"] is not None and s["home_timeouts"] is not None,
    }
    fields = []
    for label, present in tests.items():
        count = sum(present(s) for s in live)
        fields.append({"字段": label, "有值快照": count, "赛中快照": len(live),
                       "覆盖率（%）": round(count / len(live) * 100, 1) if live else None})
    by_game = defaultdict(list)
    for row in live:
        by_game[row["game_id"]].append(row)
    details = []
    for rows in by_game.values():
        ordered = sorted(parse_time(s["observed_utc"]) for s in rows if parse_time(s["observed_utc"]))
        gaps = [(b - a).total_seconds() / 60 for a, b in zip(ordered, ordered[1:])]
        row = rows[0]
        details.append({
            "日期（美东）": row["game_date"], "比赛": f'{row["away"]} vs {row["home"]}',
            "赛中快照": len(rows), "捕捉节次": ", ".join(str(n) for n in sorted({s["period"] for s in rows if s["period"]})),
            "首条（UTC）": ordered[0].isoformat() if ordered else None,
            "末条（UTC）": ordered[-1].isoformat() if ordered else None,
            "最大观测间隔（分钟）": round(max(gaps), 2) if gaps else None,
        })
    return {"全部观测比赛": len({s["game_id"] for s in snapshots}),
            "捕捉到赛中的比赛": len(by_game), "赛中快照": len(live), "字段": fields, "逐场": details}


def espn_evidence(logs):
    states = Counter(str(row["status_code"] if row["status_code"] is not None else "无 HTTP 状态") for row in logs)
    evidence, challenge_count = [], 0
    for row in logs:
        msg = str(row["detail"] or "").lower()
        challenge = any(t in msg for t in ("captcha", "cf_chl_", "browser challenge", "just a moment"))
        challenge_count += int(challenge)
        if challenge or row["status_code"] in (401, 403, 429, 451):
            evidence.append({
                "时间（UTC）": row["observed_utc"], "请求": row["endpoint"],
                "HTTP 状态": row["status_code"], "结果": row["result"],
                "明确挑战文字": challenge,
            })
    return {"总请求": len(logs), "HTTP 状态分布": dict(states),
            "403 拒绝": states["403"], "429 限流": states["429"],
            "明确挑战": challenge_count, "证据": evidence,
            "最早（UTC）": logs[0]["observed_utc"] if logs else None,
            "最晚（UTC）": logs[-1]["observed_utc"] if logs else None}


def calculate_entry(ask, slippage):
    price = ask + slippage
    if not 0 < price < 1:
        return None
    return round(SHARES * price + SHARES * SPORTS_FEE_RATE * price * (1 - price), 5)


def probability(home, away):
    return 1 / (1 + 10 ** ((away - home - 60) / 400))


def elo_at(results, cutoff):
    ratings = defaultdict(lambda: 1500.0)
    counts = Counter()
    for game in results:
        if game["tip"] >= cutoff or game["known"] > cutoff:
            continue
        home, away = game["home"], game["away"]
        won = int(game["home_score"] > game["away_score"])
        change = 20 * (won - probability(ratings[home], ratings[away]))
        ratings[home] += change
        ratings[away] -= change
        counts.update((home, away))
    return ratings, counts


def book_at(quotes, teams, cutoff, lookback):
    candidates = defaultdict(dict)
    for q in quotes:
        if q["team"] not in teams or q["status"] != "ok":
            continue
        ask, depth = q["best_ask"], q["ask_shares"]
        if ask is None or depth is None or not 0 < ask < 1 or depth < SHARES:
            continue
        obs, source = parse_time(q["observed_utc"]), parse_time(q["book_utc"])
        if not obs or not source or not cutoff - lookback <= obs <= cutoff or source > cutoff:
            continue
        if not timedelta(seconds=-3) <= obs - source <= timedelta(minutes=5):
            continue
        candidates[(obs, q["run_utc"])][q["team"]] = q
    for key in sorted(candidates, reverse=True):
        if len(candidates[key]) == 2:
            return candidates[key], key[0]
    return {}, None


def normalize_results(score_rows, backfill_rows):
    finals, ratings = {}, {}
    for src in (backfill_rows, score_rows):
        for row in src:
            tip, known = parse_time(row["tipoff_utc"]), parse_time(row["observed_utc"])
            home, away = code(row["home"]), code(row["away"])
            h, a = row["home_score"], row["away_score"]
            if not tip or not known or known <= tip or not home or not away or home == away:
                continue
            if h is None or a is None or h == a:
                continue
            rid = str(row["game_id"])
            entry = {"tip": tip, "known": known, "home": home, "away": away,
                     "home_score": h, "away_score": a, "winner": home if h > a else away}
            previous = ratings.get(rid)
            if not previous or known < previous["known"]:
                ratings[rid] = entry
            previous = finals.get(rid)
            if not previous or known >= previous["known"]:
                finals[rid] = entry
    return sorted(ratings.values(), key=lambda r: r["tip"]), finals


def choices(game, quotes, rating_input, cutoff):
    teams = (game["home"], game["away"])
    entries, observed = book_at(quotes, teams, cutoff, timedelta(minutes=5))
    if not entries:
        return [(name, "缺 T−6 真实双边盘口", None, None, None) for name in NAMES]
    output = []
    ratings, counts = elo_at(rating_input, cutoff)
    if min(counts[team] for team in teams) < 10:
        output.append((NAMES[0], f"球队历史不足（{counts[teams[0]]}／{counts[teams[1]]} 场）", None, None, observed))
    else:
        p_home = probability(ratings[teams[0]], ratings[teams[1]])
        opportunities = []
        for team, p in zip(teams, (p_home, 1 - p_home)):
            ask = entries[team]["best_ask"]
            cost = calculate_entry(ask, DEFAULT_SLIPPAGE)
            if cost is not None:
                opportunities.append((p - cost / SHARES, team, ask))
        if not opportunities or max(opportunities)[0] < .08:
            output.append((NAMES[0], "含成本优势低于 8 个百分点", None, None, observed))
        else:
            edge, team, ask = max(opportunities)
            output.append((NAMES[0], f"含成本优势 {edge:.1%}", team, ask, observed))

    older, _ = book_at(quotes, teams, cutoff - timedelta(hours=18), timedelta(minutes=90))
    if not older:
        output.append((NAMES[1], "缺 T−24 真实双边盘口", None, None, observed))
    else:
        moves = {team: round(entries[team]["best_ask"] - older[team]["best_ask"], 6) for team in teams}
        larger = max(teams, key=lambda team: abs(moves[team]))
        delta = moves[larger]
        direction = {team if change < 0 else next(t for t in teams if t != team)
                     for team, change in moves.items() if abs(change) == abs(delta)}
        if abs(delta) < .04 or len(direction) != 1:
            output.append((NAMES[1], "变动不足 4 美分或方向不唯一", None, None, observed))
        else:
            team = direction.pop()
            ask = entries[team]["best_ask"]
            if calculate_entry(ask, DEFAULT_SLIPPAGE) is None:
                output.append((NAMES[1], "含滑点的入场价格超过范围", None, None, observed))
            else:
                output.append((NAMES[1], f"基准球队变动 {delta:+.3f} 美元", team, ask, observed))
    return output


def run_strategies(matches, books, rating_input, finals, start, now):
    match_groups, quote_groups = defaultdict(list), defaultdict(list)
    for row in matches:
        match_groups[row["game_id"]].append(row)
    for row in books:
        quote_groups[(row["game_id"], row["condition_id"], row["tipoff_utc"])].append(row)

    trades = []
    for gid, rows in match_groups.items():
        game = rows[-1]
        tip = parse_time(game["tipoff_utc"])
        if not tip:
            continue
        cutoff = tip - timedelta(hours=6)
        if cutoff < start:
            continue
        if cutoff > now:
            options = [(n, "尚未到 T−6", None, None, None) for n in NAMES]
        else:
            eligible = {
                r["condition_id"] for r in rows
                if r["tipoff_utc"] == game["tipoff_utc"] and r["condition_id"]
                and (r["home"], r["away"]) == (game["home"], game["away"])
                and (seen := parse_time(r["run_utc"])) and seen <= cutoff
            }
            if len(eligible) != 1:
                options = [(n, "决策时点前无已验证唯一市场", None, None, None) for n in NAMES]
            else:
                condition = next(iter(eligible))
                quotes = quote_groups[(gid, condition, game["tipoff_utc"])]
                options = choices(game, quotes, rating_input, cutoff)
        final = finals.get(gid)
        comparable = final and final["home"] == game["home"] and final["away"] == game["away"]
        comparable = comparable and abs(final["tip"] - tip) <= timedelta(minutes=30)
        for name, reason, team, ask, observed in options:
            winner = final["winner"] if comparable and final["known"] <= now else None
            row = {"策略":name, "比赛":f'{game["away"]} vs {game["home"]}',
                   "比赛 ID":gid, "比赛日（美东）":game["game_date_et"], "决策时点（UTC）":cutoff.isoformat(),
                   "盘口采集（UTC）": observed.isoformat() if observed else None, "状态": "模拟入场" if team else "跳过",
                   "原因": reason, "选中球队":team, "观察卖一":ask, "赛果胜方":winner}
            for slip in SCENARIOS:
                tag = f"{slip:.3f}"
                cost = calculate_entry(ask, slip) if team else None
                row[f"成本 {tag}"] = cost
                row[f"模拟盈亏 {tag}"] = round((SHARES if team == winner else 0) - cost, 5) if winner and cost else None
            trades.append(row)

    performance = []
    for name in NAMES:
        entries = [r for r in trades if r["策略"] == name and r["状态"] == "模拟入场"]
        for slip in SCENARIOS:
            tag = f"{slip:.3f}"
            settled = [r for r in entries if r[f"模拟盈亏 {tag}"] is not None]
            cost = sum(r[f"成本 {tag}"] for r in settled)
            profit = sum(r[f"模拟盈亏 {tag}"] for r in settled)
            performance.append({
                "策略":name, "额外滑点（美元／份）":slip, "模拟入场":len(entries), "已按赛果结算":len(settled),
                "模拟盈亏（美元）":round(profit, 4) if settled else None,
                "模拟 ROI（%）":round(100 * profit / cost, 2) if cost else None,
            })
    return trades, performance


def build_report(days=7, now=None):
    now = now or datetime.now(timezone.utc)
    earliest = now - timedelta(days=days)
    since = earliest.isoformat()
    context_since = (earliest - timedelta(days=2)).isoformat()
    snapshots = query(SCORE, "SELECT * FROM snapshots WHERE observed_utc >= ?", (since,))
    espn_logs = query(ESPN, """
        SELECT observed_utc, endpoint, status_code, result, detail
        FROM request_log ORDER BY observed_utc, rowid
    """)
    matches = query(BOOK, """
        SELECT * FROM market_matches WHERE run_utc >= ? ORDER BY run_utc
    """, (context_since,))
    books = query(BOOK, """
        SELECT * FROM book_snapshots WHERE observed_utc >= ? AND status = 'ok'
    """, (context_since,))
    audit = query(BOOK, """
        SELECT observed_utc, endpoint, http_status, result
        FROM quote_requests WHERE endpoint = 'clob' ORDER BY id DESC LIMIT 8
    """)
    score_rows = query(SCORE, """
        WITH ranked AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY observed_utc ASC) AS seq
            FROM snapshots WHERE state = 'final' AND home_score IS NOT NULL AND away_score IS NOT NULL
        )
        SELECT * FROM ranked WHERE seq = 1
    """)
    backfill_rows = query(HISTORY, "SELECT * FROM model_finals")
    ratings, finals = normalize_results(score_rows, backfill_rows)
    start = parse_time(STARTED.read_text().strip()) if STARTED.is_file() else now
    trades, performance = run_strategies(matches, books, ratings, finals, max(start or now, earliest), now)
    return {"报告时间（UTC）":now.isoformat(), "赛中统计天数":days, "赛中覆盖":coverage(snapshots),
            "ESPN 请求":espn_evidence(espn_logs), "CLOB 最近记录":audit,
            "合格 CLOB 行":sum(row["observed_utc"] >= since for row in books),
            "Elo 已知赛果":len(ratings), "前瞻开始（UTC）":(start or now).isoformat(),
            "模拟结果":performance, "决策明细":trades}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, choices=range(1, 15), default=7, metavar="1–14")
    parser.add_argument("--detail", action="store_true", help="include every strategy decision")
    args = parser.parse_args()
    report = build_report(args.days)
    if not args.detail:
        report["决策明细"] = dict(Counter(row["原因"] for row in report["决策明细"]))
    print(json.dumps(report, ensure_ascii=False, indent=2))
