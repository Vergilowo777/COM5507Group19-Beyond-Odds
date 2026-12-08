# NBA Data Collection — Evidence Report

Generated (UTC): 2026-11-06T11:22:27+00:00

## Collection scope
- Event scope: NBA game events
- Market types: moneyline
- Gamma pages read: 1
- Full event discovery exhausted: False
- Trading markets queried: 8
- Price tokens attempted: 4

## Actual saved CSV rows (not estimates)
| Table | Rows | Columns | Duplicate rows removed | Missing critical rows | Invalid price rows |
|---|---:|---:|---:|---:|---:|
| nba_events | 8 | 14 | 0 | 0 | 0 |
| nba_markets | 24 | 18 | 0 | 0 | 0 |
| nba_trades | 80 | 15 | 0 | 0 | 0 |
| nba_prices | 42 | 9 | 0 | 0 | 0 |

## Collection diagnostics
- Logged request attempts: 13
- Local cache hits: 0
- Market trade feeds capped before exhaustion: 0
- Failed market/token stages: 0

## Interpretation limits
- A page cap may stop a trade feed early. The observed rows must not be labeled the market's entire trade history.
- Price history is sampled and not a historical limit order book.
- This starter does not verify real NBA game scores from an independent results provider.
- Inspect failures.json, trade_coverage.csv, collection_log.csv, and quality_report.csv before claiming completeness.
