# COM5507 — Beyond Odds

NBA Prediction Market Research and Quantitative Strategy Analysis

Group 19 · City University of Hong Kong · COM5507

## 1. Project overview

Beyond Odds studies NBA moneyline prediction markets through historical data collection, data quality checks, independent game-result matching, descriptive analysis, exploratory strategy evaluation, and a separately documented real-money pilot. Observed trades, sampled prices, simulated returns, and actual cash results are distinct evidence types.

## 2. Research application

- [Public project homepage](https://headless-kbprljeatsi-vincentenxxx-140c.wix-site-host.com/)
- [Research dashboard](https://beyondoddslab.duckdns.org/) (access may require authentication)

The dashboard includes Strategy Decisions, Data Overview, NBA Live Data, NBA Scoreboard, Strategy Lab, NBA Orderbook and Validation Lab. Availability of live data and executable quotes depends on source access. Website access has not been tested as part of the repository import.

## 3. Repository guide

| Location | Purpose |
|---|---|
| [data/runs/](data/runs/) | Seven timestamped historical collection runs, including raw CSVs and collection/quality logs |
| [Final historical run](data/runs/20261106T114812Z/) | Main NBA research batch, analytics, independent outcome matching and strategy results |
| [data/beyond_odds_research/](data/beyond_odds_research/) | Archived fatigue and social-signal research files |
| [data/strategy_dossiers/](data/strategy_dossiers/) | Strategy research documents and associated data |
| [datasets/report_extracts/](datasets/report_extracts/) | Report-derived numerical excerpts; not original raw datasets |
| [collector.py](collector.py) | Market discovery, trade and sampled-price collection |
| [audit_nba_dataset.py](audit_nba_dataset.py) | Offline dataset integrity audit |
| [build_nba_analytics.py](build_nba_analytics.py) | Historical analytics and trade aggregation |
| [match_nba_results.py](match_nba_results.py) | Independent NBA result matching using ESPN |
| [build_nba_results_insights.py](build_nba_results_insights.py) | Matched-result analysis |
| [nba_strategy_backtest.py](nba_strategy_backtest.py) | Exploratory historical strategy evaluation |
| [dashboard.py](dashboard.py), [dashboard_analysis.py](dashboard_analysis.py), [pages/](pages/) | Dashboard and research application source |
| [tests/](tests/) | Collector tests |
| [README_original.md](README_original.md) | Original collection starter instructions and technical limitations |

The earlier archived audit script in `scripts/` is retained. Use the imported root-level scripts with the corresponding research batch.

## 4. Main historical dataset

Run: `20261106T114812Z`. Collection filters: 2026-10-01 to 2026-11-07 UTC. Actual observed trade timestamps span 2026-10-24 to 2026-11-06 UTC.

| Recorded metric | Count |
|---|---:|
| NBA events | 150 |
| Moneyline markets | 55 |
| Observed trade rows | 161,417 |
| Sampled price rows | 332 |
| Independently matched final market results | 55 |
| Markets with truncated trade pagination | 4 |
| Markets without sampled price rows | 45 |

Evidence: [collection summary](data/runs/20261106T114812Z/summary.json), [audit results](data/runs/20261106T114812Z/audit_results.json), [result matching summary](data/runs/20261106T114812Z/nba_results_summary.json), [strategy summary](data/runs/20261106T114812Z/nba_strategy_summary.json).

The saved audit reports no detected duplicates or invalid trade values in this batch. These are archived audit outputs, not a new independent rerun. Earlier runs may overlap; do not add the row counts across runs as if they were unique trades.

The original four exploratory strategies produced 45 favorite, 45 underdog, 13 momentum and 13 reversal signals. These are historical signals, not actual orders or independent games. Entry prices are observed trade proxies, not guaranteed executable quotes.

## 5. Review and reproduce

Use an isolated Python environment from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python audit_nba_dataset.py --run-dir data/runs/20261106T114812Z
```

The offline audit writes audit outputs into the selected run directory. Run it on a local copy if preserving the archived files unchanged. See [original collection instructions](README_original.md) for live collection options, API assumptions and limitations. Historical CSVs are already included; no new collection is needed to inspect the archived batch.

## 6. Submission status and limitations

This repository contains the archived server-side research package imported on 2026-12-08, not a complete inventory of every group member's report inputs. The final technical report with the contribution table on its title page, remaining group datasets and corresponding processing code, and appropriately handled real-money evidence must still be supplied or submitted separately. Running production database snapshots are not included. The report extracts do not replace the full source workbooks.

The historical data are sampled and capped, not an exhaustive market census or complete on-chain fill history. Sampled prices are not historical order-book snapshots. Hypothetical scaled results must never be reported as realized cash. The source package has not been fully security-audited or independently executed after import.

## 7. Responsible data handling

Do not commit credentials, API keys, private keys, login databases or unreviewed transaction evidence. Raw trade records may include publicly visible wallet and transaction identifiers; restrict repository access to authorized reviewers and avoid redistributing wallet-level data unnecessarily. Review data-source usage conditions and group consent before any public release.
