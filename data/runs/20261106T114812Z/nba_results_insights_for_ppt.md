# NBA Scores + Pre-tipoff Execution Snapshot — PPT Evidence

This report relates **independent NBA final scores** to **observed pre-tipoff trade executions**. It does NOT measure a proven predictive edge.

- lookback_hours: **24.0**
- market_count: **55**
- matched_final_markets: **55**
- markets_with_any_pretipoff_trades: **55**
- markets_with_winner_token_pretipoff_price: **55**
- markets_with_both_outcomes_pretipoff_trades: **55**
- truncated_market_count: **4**
- trade_rows_scanned: **161,417**

## Method

1. Match finalized games by unique teams and US Eastern game date (from results integration).
2. Identify the official winner from ESPN final scores and map the labeled market outcome to a token.
3. Restrict trades to the 24h window strictly **before the ESPN scheduled tipoff time**.
4. For each outcome, take its latest observed execution price in the window; missing values stay blank.

## Caveats

- Game outcomes are ESPN-reported scores matched by teams and Eastern game date, not Polymarket settlement.
- Pre-tipoff window uses ESPN tipoff scheduled time, not verified actual jump-ball time.
- Only observed trade executions are used; missing executions do not imply missing quotes or no trades on chain.
- Last observed execution can be stale and is NOT a timestamp-synchronized quote; other outcome prices may be from a different time.
- The capture is partial for some markets and the taker-only feed is not a full chain audit.
- No forecast accuracy, investment returns, profitability, or causal inference is asserted.
