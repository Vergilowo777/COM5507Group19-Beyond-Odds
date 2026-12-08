"""Historical research inputs for the Beyond Odds Strategy Lab."""

from pathlib import Path
import json

import pandas as pd

BATCH_DIR = Path(__file__).resolve().parent / "data" / "beyond_odds_research" / "2026-11-06"
STRATEGIES = {"fatigue": "背靠背疲劳", "social": "Reddit 社媒 K3"}
COSTS = (0.00, 0.01, 0.02, 0.03, 0.05)
FILES = {"fatigue": "fatigue.csv", "social": "social_k3.csv"}
COMMON = {
    "game", "tipoff_utc", "selection", "entry_price", "won", "source_row",
    "reported_return", "lifetime_volume_usd",
}
EXTRA = {
    "fatigue": {"season", "better_rested_hours", "shorter_rest_hours", "rest_gap_hours", "outcome0_t24", "outcome0_t2"},
    "social": {"posts_reported"},
}
NUMERIC = {
    "fatigue": {"better_rested_hours", "shorter_rest_hours", "rest_gap_hours", "outcome0_t24", "outcome0_t2"},
    "social": {"posts_reported"},
}


def load_research(root=BATCH_DIR):
    evidence = json.loads((root / "evidence.json").read_text(encoding="utf-8"))
    if evidence.get("schema") != 1:
        raise ValueError("未知的策略数据版本")
    frames = []
    for strategy, filename in FILES.items():
        frame = pd.read_csv(root / filename, dtype=str, keep_default_na=False)
        if set(frame.columns) != COMMON | EXTRA[strategy] or len(frame) != evidence[strategy]["rows"]:
            raise ValueError(f"{filename} 字段或条数与批次记录不符")
        for column in NUMERIC[strategy] | {"entry_price", "won", "source_row", "reported_return", "lifetime_volume_usd"}:
            frame[column] = pd.to_numeric(frame[column], errors="raise")
        if (frame[["game", "tipoff_utc", "selection"]].eq("").any().any()
                or not frame["entry_price"].between(0, 1, inclusive="neither").all()
                or not frame["won"].isin((0, 1)).all()
                or not frame["source_row"].is_unique
                or frame.duplicated(["game", "tipoff_utc", "selection"]).any()):
            raise ValueError(f"{filename} 存在无效或重复信号")
        frame["strategy"] = strategy
        frame["workbook"] = evidence[strategy]["workbook"]
        frame["sheet"] = evidence[strategy]["sheet"]
        frame["dual_signal"] = frame.duplicated(["game", "tipoff_utc"], keep=False)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True), evidence


def filter_samples(frame, strategy=None, season=None, drop_dual=False):
    keep = pd.Series(True, index=frame.index)
    if strategy:
        keep &= frame["strategy"].eq(strategy)
    if season:
        keep &= frame["strategy"].ne("fatigue") | frame["season"].eq(season)
    if drop_dual:
        keep &= ~frame["dual_signal"]
    return frame.loc[keep].copy()


def apply_cost(frame, extra_cost):
    if not 0 <= extra_cost <= max(COSTS):
        raise ValueError("每份成本必须在 0 到 0.05 美元之间")
    result = frame.assign(added_cost_per_share=extra_cost)
    result["simulated_entry_cost"] = result["entry_price"] + extra_cost
    result["simulated_return_pct"] = 100 * (result["won"] / result["simulated_entry_cost"] - 1)
    return result


def summarize(priced):
    rows = []
    for strategy, group in priced.groupby("strategy", sort=False):
        rows.append({
            "策略": STRATEGIES[strategy],
            "比赛数": len(group[["game", "tipoff_utc"]].drop_duplicates()),
            "信号数": len(group),
            "命中数": int(group["won"].sum()),
            "命中率（%）": 100 * group["won"].mean(),
            "平均模拟收益（%）": group["simulated_return_pct"].mean(),
            "平均模拟成本（美元／份）": group["simulated_entry_cost"].mean(),
        })
    return pd.DataFrame(rows)


def csv_for_download(priced):
    fields = [
        "strategy", "game", "tipoff_utc", "selection", "won", "entry_price", "added_cost_per_share",
        "simulated_entry_cost", "simulated_return_pct", "season", "better_rested_hours",
        "shorter_rest_hours", "rest_gap_hours", "outcome0_t24", "outcome0_t2", "posts_reported",
        "dual_signal", "reported_return", "lifetime_volume_usd", "workbook", "sheet", "source_row",
    ]
    return priced.reindex(columns=fields).to_csv(index=False).encode("utf-8-sig")
