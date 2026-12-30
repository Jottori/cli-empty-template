# Perpetual ranker (OKX, KuCoin)

Lists which USDT perpetuals are cheap to trade relative to how much they move. Public data only:
no API key, no orders. Needs Python 3.12+, nothing else.

    python ranker.py                          # both exchanges, 3 days, 1000 USDT orders
    python ranker.py --venue okx --days 2 --order 5000
    python ranker.py --side short             # signed funding, when you already know the direction
    python -m pytest                          # tests (needs pytest)

A run takes under two minutes. Results go to `output/okx.json`, `output/kucoin.json` and matching CSV files.
The exit code is 1, and no new file is written for that exchange, if the data is incomplete; a bot should
therefore also check `time` in the JSON before using it.

## Method

1. **Filter:** live crypto USDT perpetuals, listed for 90+ days, top 40 by 30-day median turnover (chosen among the
   120 largest by 24h volume). Stocks, commodities, gold tokens and stablecoins are out. So is any
   coin with daily volatility above 10%.
2. **Score**, lowest first:

       cost ratio = (2 * (taker + slippage) + days * expected funding per day) / (daily volatility * sqrt(days))

   Slippage is the median of three order book snapshots for the given order size. Funding is the 7-day mean,
   corrected as below.
   Volatility is the 30-day standard deviation of daily log returns, complete UTC days only.
3. **Picks (`*`):** the best 5, skipping any whose 30-day rank correlation with a better pick exceeds 0.8.
4. **Size:** equity share at which one standard deviation over the holding period moves equity by 1%, at most 25%.

## Funding correction

Funding is paid in full in the score, but **negative funding received by a long is cut** to 49% for holding up to
3 days, 45% at 7 and 40% at 14 or more, because strongly negative funding fades quickly. The shares are medians from
Binance 2023-24. On 2025 to June 2026 they cut the mean absolute error for such coins by 30% at 7 days
(`../research/binance_ic/funding_decay.py`).

- With `--side any` the full size of the funding counts as a cost, because the direction is unknown.
- Positive funding received by a short is **not** cut: the 2023-24 fit gave no reason to. In 2025-26 the
  median share that lasted 7 days was 78%, so long-held shorts can still look somewhat too cheap.
- It is fitted on Binance; OKX and KuCoin were not checked. One coin can differ widely from the median.

## What it does not do

- **It gives no direction and no expected profit.** The momentum rankers tested in `../research` failed.
- The 10% volatility limit and the 0.8 correlation limit are judgement, not tested optima. Without the first,
  a coin that had just lost 97% in a day ranked first on KuCoin (EVAA, December 2026).
- The size ignores jumps. It is not a stop and not a leverage recommendation.
- Order books are read now; at your trading time they may be thinner.
- OKX does not publish fees in its public API, so 0.05% (regular user, EU page, 2026-12-29) is built in. Check your
  own with `--taker`. KuCoin's fee is read from its API.
- KuCoin's daily candles show roughly half the turnover of its 24h figure. The reason is unknown; the candle
  figure is used throughout, so the order is consistent but the KuCoin volumes may be understated.

# Paper journal (`paper.py`)

Follows the 20-day breakout rule on paper, once per exchange, with real order book prices. No orders.

    python paper.py            # once a day, between 00:00 and 02:00 UTC
    python paper.py --report   # results only

**The rule failed its backtest** (`../research/trend_long/RESULTS.md`). The journal shows whether signals, prices and
costs behave as assumed. It cannot show that the rule makes money: telling the backtest's +0.024 R per trade
from zero needs about 9900 trades, roughly 28 years.

- **Entry:** last daily close is the highest of 20, among the coins `ranker.py` ranks (so not above 10% daily
  volatility). At most 5 positions; if more signal, the cheapest to trade first. The buy price is
  read from the order book for the actual size.
- **Exit:** stop 2 daily sigmas below entry, checked on hourly candles, else the third daily close.
- **Size:** 1% of paper equity at the stop, at most 25% per coin. Fees, funding and slippage are charged; the slippage of
  a stop (0.10%) is assumed, that of a timed exit is taken equal to the entry's.
- **Control:** each signal is paired with a random ranked coin under the same rules.
- **Missed days stay missed.** After 02:00 UTC the signal is logged but not entered, and days without a run are
  counted, never filled in afterwards. Open trades are still settled from past candles.
- Differences from the backtest: entry some minutes after the open, order by cost instead of momentum, the 10%
  volatility limit, and the exchange's own prices and coins.

The journal is `journal/okx.json` and `journal/kucoin.json`. Running twice a day is safe: entries are decided once.

## Automatic runs on your own computer

    python autorun.py install     # Linux, macOS or Windows; every hour at minute 5
    python autorun.py status
    python autorun.py remove      # keeps the journal

The computer must be on, awake and online at some point between 00:05 and 02:00 UTC, or that day's signals are
missed. Output goes to `journal/paper.log`. The schedule stores the path of this folder and of the Python that ran
`install`: after moving either, install again. Run it on one computer only, or you get two separate journals.

On macOS keep this folder outside Desktop, Documents and Downloads: background jobs may be denied access there.

On Windows the task runs only while you are logged on and, by default, not on battery power; both can be changed in
Task Scheduler. A trade that cannot be settled (for example a delisted coin) stays open, is marked `NOT SETTLED` in
the report and is left out of the results, which can make them look better than they are.
