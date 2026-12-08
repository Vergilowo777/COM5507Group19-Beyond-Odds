# NBA Trade-derived Analytics — PPT Evidence

Source: `data/runs/20261106T114812Z`; collected (UTC): 2026-11-06T11:49:35+00:00

## Results

- Markets in source catalog: **55**
- Observed trade records used: **161,417** (of 161,417 CSV rows)
- Outcome tokens with executions: **110**
- Hourly token series points: **4,850**
- Markets having trade data but no sampled API price rows: **45**
- Rejected trade rows: **0**

## How the visuals were built

1. Group trade data by market and outcome token.
2. Convert verified timestamps to UTC hour intervals.
3. Compute hourly trade count, execution-price OHLC, and execution-price VWAP.
4. Label the plotted series **trade-execution-derived hourly VWAP** rather than 'market probability' or 'historical bid/ask'.

## Market-level limitations

- Truncated trade feeds: 4 markets.
- Price history API sampling and trade-execution-derived prices are different datasets.
- No verified NBA game outcome labels or strategy backtest are included in this stage.

## Outputs

- `nba_market_analytics.csv` — per-market trade count and observed notional.
- `nba_token_analytics.csv` — per-outcome execution price statistics.
- `nba_trade_hourly.csv` — per-hour execution-price time series suitable for plotting.
- `analytics_summary.json` — inspectable counts and caveats.
