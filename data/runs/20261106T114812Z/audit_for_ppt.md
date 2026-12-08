# NBA Data Quality & Integrity Audit

Run: `data/runs/20261106T114812Z`

## Dataset scale

| CSV | Rows |
|---|---:|
| `nba_events.csv` | 150 |
| `nba_markets.csv` | 55 |
| `nba_trades.csv` | 161,417 |
| `nba_prices.csv` | 332 |

## Cross-table and numeric checks

| Check | Flagged rows |
|---|---:|
| markets_with_unknown_event | 0 |
| trades_with_unknown_market | 0 |
| trades_with_unknown_condition | 0 |
| trades_with_market_condition_mismatch | 0 |
| trades_with_event_mismatch | 0 |
| trades_with_token_mismatch | 0 |
| trades_with_invalid_price | 0 |
| trades_with_invalid_size | 0 |
| trades_with_invalid_timestamp | 0 |
| prices_with_unknown_condition | 0 |
| prices_with_token_mismatch | 0 |
| prices_with_invalid_price | 0 |
| prices_with_invalid_timestamp | 0 |

## Coverage & caveats

- Events with no selected moneyline market: **95**
- Markets with no observed trade rows: **0**
- Markets with no sampled price rows: **45**
- Markets truncated at configured trade pagination: **4**
- Summary counts equal CSV rows: **True**
- Earliest observed trade: `2026-10-24T07:25:18+00:00`
- Latest observed trade: `2026-11-06T05:52:15+00:00`

## Markets needing further pagination

| Market ID | Question | Observed rows | Pages |
|---|---|---:|---:|
| 6167325 | 76ers vs. Hornets | 6,000 | 12 |
| 6110056 | Lakers vs. Warriors | 6,000 | 12 |
| 6101711 | Knicks vs. 76ers | 6,000 | 12 |
| 6071103 | Cavaliers vs. Hawks | 6,000 | 12 |

## Interpretation limits

- A 0-truncation mark only means the API reported no next page within the configured cap.
- NBA event discovery was not exhausted unless summary.json says so.
- Market close/settlement is not an independently validated NBA game score.
- Trade data is taker-side observed data, not a verified complete on-chain record.
- Price series are sampled, not historical order book snapshots.
- An absent game-level join must be resolved before claiming one event equals one NBA game.
