# NBA Results Linkage — Evidence for PPT

- Source collection: `data/runs/20261106T114812Z`
- Independent results: ESPN NBA scoreboard API, queried by US Eastern game date 2026-10-01 to 2026-11-07
- NBA games retrieved: **205**
- Market rows in our study: **55**
- Markets matched to completed games: **55**
- Markets with mapped winning token outcome label: **55**
- Failed scoreboard dates: **0**

## Matching status

| Match status | Market count |
|---|---:|
| matched_final | 55 |

## Method

1. Request independently published NBA scores for the target dates.
2. Parse both teams and game date from each saved Polymarket moneyline market.
3. Link only when the two teams and US Eastern calendar game date match exactly and uniquely.
4. Record unmatched, not-final, and ambiguous cases; do not fill them with guesses.
5. For matched completed games, record winner and final scores; link outcome labels only when unambiguous.

## Limitations

- This method does not validate Polymarket resolution or prove a trading edge.
- Missing ESPN dates, postponed games, and inconsistent market dates can leave unmatched rows.
- No win-rate statistics should be claimed before checking final match coverage and market timing.
- ESPN may impose terms on redistribution; check them before publishing scores on the live domain.
