# NBA Data Collection — Evidence Report

Generated (UTC): 2026-11-06T11:49:35+00:00

## Collection scope
- Event scope: NBA game events
- Event startDate minimum: 2026-10-01T00:00:00Z
- Event startDate maximum: 2026-11-07T00:00:00Z
- Event sorting: newest ID first
- Market types: moneyline
- Gamma pages read: 2
- Full event discovery exhausted: False
- Trading markets queried: 55
- Price tokens attempted: 20

## Actual saved CSV rows (not estimates)
| Table | Rows | Columns | Duplicate rows removed | Missing critical rows | Invalid price rows |
|---|---:|---:|---:|---:|---:|
| nba_events | 150 | 14 | 0 | 0 | 0 |
| nba_markets | 55 | 18 | 0 | 0 | 0 |
| nba_trades | 161417 | 15 | 0 | 0 | 0 |
| nba_prices | 332 | 9 | 0 | 0 | 0 |

## Collection diagnostics
- Logged request attempts: 80
- Local cache hits: 290
- Market trade feeds capped before exhaustion: 4
- Failed market/token stages: 0

## Interpretation limits
- A page cap may stop a trade feed early. The observed rows must not be labeled the market's entire trade history.
- Price history is sampled and not a historical limit order book.
- This starter does not verify real NBA game scores from an independent results provider.
- Inspect failures.json, trade_coverage.csv, collection_log.csv, and quality_report.csv before claiming completeness.
