# NBA Odds Lab — Data Collection Starter

Scope: Polymarket **NBA game winner / moneyline** event and market metadata, observed trades, sampled prices, logs, and quality reports. This is a **read-only, research** implementation: no trading account, API key, execution or automatic bets.

## Requirements
- macOS / Linux, Python 3.9+
- Outbound HTTPS access to `gamma-api.polymarket.com`, `data-api.polymarket.com`, `clob.polymarket.com`

## Fastest start (Mac Terminal)

Download the ZIP, unzip it, and enter the folder. Then:

```bash
bash run_pilot.sh
```

This installs the Python dependencies and runs a deliberately small collection. It requires working network access on your Mac. Use the commands below for custom batch sizes.

## 1. Run a small collection on your Mac

```bash
unzip nba_quant_starter.zip
cd nba_quant_starter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python collector.py --max-events 12 --max-markets 12 --max-trade-pages 2 --max-price-tokens 8
```

The command scans NBA-tagged **currently open** game events, saves 12 events or fewer, then requests up to 12 selected moneyline markets. If `nba_markets.csv` contains 0 rows, inspect the original event fields and widen the query; 0 rows is *not* proof there are no NBA games. The `--max-event-pages` cap can also prevent exhaustive discovery.

A timestamped directory appears in `data/runs/`. Each snapshot includes:

| File | What one row means |
| --- | --- |
| `nba_events.csv` | NBA game event |
| `nba_markets.csv` | Market / condition ID, with its outcome token IDs |
| `nba_trades.csv` | Observed Data API v2 taker-side trade record |
| `nba_prices.csv` | Sampled price observation (v2 or CLOB fallback) |
| `trade_coverage.csv` | Each queried market's pagination coverage |
| `collection_log.csv` | API attempts, statuses, retry events, cache hits |
| `quality_report.csv` | Raw versus unique row counts and validation flags |
| `failures.json` | Any failed collection steps |
| `summary.json` | Machine-readable run summary |
| `report_for_ppt.md` | Real counts suitable for PPT evidence |

The report is intentionally strict about incomplete/truncated feeds. **Do not claim you collected the full history when `trade_truncated=true`, the event cap is hit, or some stages failed.**

## 2. Collect a historical closed-market batch

```bash
python collector.py --closed true --max-events 30 --max-markets 30 --max-trade-pages 5 --max-price-tokens 20
```

If event filters or taxonomy change, discover tags from the Gamma API (`GET /tags`). Current independent research uses NBA `tag_id=745`; test with `--tag-id 745`. New API behaviors should be checked against the official docs before using that ID as a permanent assumption. You can also include NBA futures/awards with `--include-futures` and spread/total/props with `--all-market-types`; avoid conflating those with moneylines.

Trade caps protect API and runtime costs; raise them incrementally. The fact that a server returns a page does not guarantee that the underlying historical feed is exhaustive. Old markets can have sparse price history. A separate on-chain event archive is required for a research-grade complete historical fill reconstruction.

## 3. View the local evidence dashboard

```bash
streamlit run dashboard.py
```

The dashboard shows authentic, downloaded CSV counts and charts. It does not invent sample numbers when collection has not succeeded.

## 4. Reuse cache / debug

```bash
python collector.py --use-cache --closed true --max-events 12
```

The cache is appropriate for stable historical responses, **not for real-time freshness**. New runs live in separate timestamped directories. If you are collecting live games, avoid `--use-cache`.

### Known research limits
- `closed=false` only looks at non-closed events; a current snapshot is not a full NBA season.
- A Gamma event may contain lots of spread/total/player-prop markets. Default **moneyline only** is a deliberate research scope.
- v2 trades use keyset cursors and taker-side rows; sampling does not guarantee the full on-chain fill history.
- v2 price history is sampled; legacy CLOB sampled prices are attempted only when v2 is empty (or explicitly requested). Do not treat these as historical order books.
- NBA actual final scores are **not** fetched by this program. `nba_results.csv` should be built later from a verified independent sports feed and joined on the game/team/date key; Polymarket settlement alone is not independent validation.
- Raw output includes publicly visible `proxy_wallet` strings. The provided public Dashboard hides wallet and transaction identifiers in its trade table. Nevertheless, raw CSVs still contain public wallet values for research audit; do not expose `data/` on a public web server or publish raw wallet-level rows in a class presentation.

## 5. PPT questions this project can answer
1. Exactly which endpoint and cursor was used to discover each event and collect trades?
2. How many actual rows are in each saved CSV and how many were deduplicated?
3. How many requests were made, how many failed, what did `Retry-After` do?
4. Which markets had incomplete trade pagination or unavailable price histories?
5. What market coverage and sampling limits prevent unsupported conclusions?

## Sources (verify again if APIs change)
- [Gamma official reference](https://gamma-api.polymarket.com/docs)
- [Data API v2 reference](https://data-api.polymarket.com/v2/docs)
- [Official Polymarket market data](https://docs.polymarket.com/market-data/discover-markets)
- [Polymarket Institute API overview](https://institute.polymarket.com/data)

## Security / deployment
This package is for **local collection first**. Before DigitalOcean public deployment, separate the collector (private scheduled process) from the read-only Dashboard, apply system updates, firewall/SSH restrictions, and reverse proxy HTTPS through Caddy or Nginx. Do not expose database files, raw cache, or wallets as public downloads by default. Never place a DigitalOcean access token in the repository.
