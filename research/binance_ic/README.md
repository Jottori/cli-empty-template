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
