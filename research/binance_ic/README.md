# IC measurement: short-horizon residual momentum on Binance USD-M perpetuals

Measures whether the residual momentum signals M_1, M_3 and M_7 rank the 1-3 day
returns of liquid coins. Research only: no trading code, no API key.

## Plan (fixed before any result was computed)

**Data.** Daily klines and funding from data.binance.vision, January 2020 to June 2026,
delisted contracts included. July 2026 onward is the holdout: it is not downloaded, and
is opened once, only if the decision rule below passes.

**Universe.** At each daily close (00:00 UTC): the 40 contracts with the highest trailing
30-day median quote volume and at least 90 days of history. BTC (the hedge), stablecoins,
indices and tokenised stocks, ETFs and commodities are excluded. A ticker that returns
after 7 or more days without trading counts as a new instrument.

**Signals.** `M_L = sum over L days of (r - beta * r_btc) / (sigma * sqrt(L))`, beta over
60 days, sigma = 30-day residual volatility, both known at formation. L = 1, 3, 7, and
`M37`, the mean of the cross-sectional z-scores of M_3 and M_7. z-scores are clipped at 3.

**Targets.** Next 1, 2 and 3 day return minus beta times BTC's, entered at the formation close.

**Statistics.** Daily Spearman IC; Pearson IC of z against return / sigma (the IC that
`IC * sigma * z` needs); Newey-West t with 10 lags. 4 signals x 3 horizons = 12 tests, so the
two-sided 5% Bonferroni threshold is |t| >= 2.87.

**Portfolio.** Long the top 5, short the bottom 5, equal weight, overlapping H-day tranches,
actual funding, 7.5 bps per side (5 taker + 2.5 assumed slippage).

**Decision rule.** GO for a signal at a horizon only if all hold: |t| >= 2.87; |Pearson IC| >= 0.023;
the IC has the same sign in at least 5 of the 7 calendar years; the net portfolio return is
positive in that direction. M_3, M_7 and M37 must be positive (momentum); M_1 may have either sign.

**Descriptive only, not part of the rule:** entry delayed by one day, raw instead of residual
returns, and contracts ranked 41-150 by volume.

## Result: NO-GO

No signal passed at any horizon. The holdout (July 2026 onward) was not downloaded or opened.
Sample: 2,239 daily cross-sections, 283 instruments ever in the top 40, 56 of them gone by the end.

| Signal | H | Spearman IC | t | Pearson IC (needs 0.023) |
|---|---|---|---|---|
| M1 | 1 | -0.026 | -5.5 | -0.007 |
| M3 | 1 | -0.034 | -7.0 | -0.003 |
| M7 | 1 | -0.035 | -7.5 | 0.004 |
| M37 | 1 | -0.039 | -8.2 | 0.001 |
| M37 | 3 | -0.032 | -4.7 | 0.005 |

- Ranks point to reversal, not momentum, at every signal and horizon. The sign flipped in 2026.
- The reversal book still loses money before costs, so the rank effect is not tradable this way.
- The Pearson IC is indistinguishable from zero, so sizing by `IC * sigma * z` has no support here.

All tables are in `results/`.

### Post hoc (`explore.py`, not part of the plan)

The strongest octile of M37 has a next-day residual return of -62 bps at the median but +16 bps at
the mean: most strong coins fade, a few keep running. Rank IC sees the first, a portfolio the second.
The momentum-direction book therefore had a positive net return, best at M37 H=1: 20.9 bps a day on
1 long + 1 short, Sharpe 0.88, t = 2.2. It is not evidence of an edge: it is the best of 12 tried after the
fact (threshold 2.87), 2020-21 supplied about 73% of it, 2023-25 lost money, a one-day entry delay cuts it to
5.6 bps, and the drawdown reached 172% of one leg's notional.

### Limits

- Costs are assumed (7.5 bps per side), not measured; market impact and liquidation are not modelled.
- Weights are reset daily without charging for drift. Returns are summed, not compounded.
- The non-coin exclusion list is manual, because `exchangeInfo` was unavailable from the test machine.
- The decision rule took the portfolio direction from the rank IC. With returns this skewed that was a poor
  choice; a new plan should test the portfolio mean directly.

## Run

    pip install -r requirements.txt
    python download.py          # about 7 minutes
    python measure.py --audit   # data checks
    python measure.py           # planned tests
    python explore.py           # post hoc
    pytest

## Descriptive: risk and cost are predictable (`tradability.py`)

Not a planned test. Mean daily rank correlation within the top 40, known value against the next 3 days:
volume 0.82, funding 0.60, absolute daily return 0.46, cost relative to movement 0.40. Direction is not:
0.04, with the wrong sign for a cost ranker (cheap-to-trade coins are the volatile ones, and their typical
return was slightly lower). A ranker can therefore choose where trading is cheap, not where it is profitable.
