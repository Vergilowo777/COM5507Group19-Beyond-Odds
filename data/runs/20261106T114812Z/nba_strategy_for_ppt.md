# NBA Odds Lab — Exploratory Strategy Research
Source: `data/runs/20261106T114812Z`

Matched markets: **55**; scanned observed trades: **161,417**
Eligible entry snapshots: **51**; momentum-rule signals: **13**

## Rules (set before seeing scores)
- Favorite: higher execution-price outcome, price 0.55–0.85 at T−2h.
- Underdog: lower execution-price outcome, price 0.15–0.45 at T−2h.
- Momentum: follow token-0 change magnitude >= 0.04 between T−24h and T−6h.
- Reversal: take the opposite outcome on the same momentum signal.

## Scenario-only metrics (entry add-on cost = 0)
| Strategy | Samples | Win rate | Mean proxy ROI |
|---|---:|---:|---:|
| favorite | 45 | 68.889 | 0.52 |
| underdog | 45 | 31.111 | -10.277 |
| momentum | 13 | 46.154 | -38.584 |
| reversal | 13 | 53.846 | 12.327 |

## Limitations
- Entry prices are last observed trade executions as of a cutoff, not executable asks or synchronized quotes. Profits/ROI are optimistic scenario proxies and must not be marketed as realized or backtested executable returns.
- No look-ahead in signal or entry selection; winner labels are used only after signal generation for retrospective scoring.
- The ESPN game time is scheduled tipoff, not independently verified actual jump ball.
- Market selection and numeric thresholds are exploratory and may have selection bias; earlier/later temporal split is descriptive, not a genuine untouched out-of-sample test.
- Taker-only trade feed may omit fills, and pagination or missing pregame history can alter signal eligibility.
- Cost stress is a fixed extra entry-price assumption per share, NOT a verified spread/slippage/fees model.
- Brier score uses normalized, possibly asynchronous trade prices; it is diagnostic only, not valid official forecast accuracy.
- This code makes no trades, never requests API keys, and does not provide investment/betting advice.
