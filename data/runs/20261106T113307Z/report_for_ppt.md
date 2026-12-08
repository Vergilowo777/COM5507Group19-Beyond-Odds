# NBA Data Collection — Evidence Report

Generated (UTC): 2026-11-06T11:33:35+00:00

## Collection scope
- Event scope: NBA game events
- Event startDate minimum: 2026-10-01T00:00:00Z
- Event startDate maximum: 2026-11-07T00:00:00Z
- Event sorting: newest ID first
- Market types: moneyline
- Gamma pages read: 1
- Full event discovery exhausted: False
- Trading markets queried: 9
- Price tokens attempted: 12

## Actual saved CSV rows (not estimates)
| Table | Rows | Columns | Duplicate rows removed | Missing critical rows | Invalid price rows |
|---|---:|---:|---:|---:|---:|
| nba_events | 20 | 14 | 0 | 0 | 0 |
| nba_markets | 9 | 18 | 0 | 0 | 0 |
| nba_trades | 25440 | 15 | 0 | 0 | 0 |
| nba_prices | 196 | 9 | 0 | 0 | 0 |

## Collection diagnostics
- Logged request attempts: 27
- Local cache hits: 40
- Market trade feeds capped before exhaustion: 0
- Failed market/token stages: 0

## Interpretation limits
- A page cap may stop a trade feed early. The observed rows must not be labeled the market's entire trade history.
- Price history is sampled and not a historical limit order book.
- This starter does not verify real NBA game scores from an independent results provider.
- Inspect failures.json, trade_coverage.csv, collection_log.csv, and quality_report.csv before claiming completeness.
