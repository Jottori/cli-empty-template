"""Descriptive, not a planned test: are a coin's risk and cost predictable, unlike its return?

Mean daily Spearman correlation, within the top 40, between what is known at the close and
what happens over the next 3 days. Prints t only for scale; the targets overlap.
"""
import numpy as np
import pandas as pd

import measure as m

H, FEE, SLIP = 3, 0.0006, 0.00025  # KuCoin taker, assumed slippage


def main():
    close, qvol, fund = m.load()
    top = m.universe(close, qvol)
    r = np.log(close).diff()
    vol = r.rolling(30, min_periods=25).std()
    ahead = lambda x: x[::-1].rolling(H, min_periods=H).mean()[::-1].shift(-1)  # noqa: E731
    fund7 = fund.where(close.notna()).rolling(7, min_periods=7).mean()
    cost = 2 * (FEE + SLIP) + H * fund7.abs()
    real_cost = 2 * (FEE + SLIP) + H * ahead(fund.where(close.notna())).abs()
    move = (close.shift(-H) / close - 1)
    pairs = {
        "volatility -> size of the 3-day move": (vol, move.abs()),
        "volatility -> mean absolute daily return, next 3 days": (vol, ahead(r.abs())),
        "30d median volume -> volume, next 3 days": (qvol.rolling(30, min_periods=25).median(), ahead(qvol)),
        "7d mean funding -> funding, next 3 days": (fund7, ahead(fund.where(close.notna()))),
        "cost / volatility -> realised cost / realised |r|": (cost / (vol * H**0.5), real_cost / ahead(r.abs())),
        "cost / volatility -> 3-day return (direction)": (cost / (vol * H**0.5), move),
    }
    rows = {}
    for name, (x, y) in pairs.items():
        ic = m.daily_corr(x.where(top), y, True)
        rows[name] = {"rank_corr": ic.mean(), "t": m.nw_t(ic), "min_year": ic.groupby(ic.index.year).mean().min(),
                      "max_year": ic.groupby(ic.index.year).mean().max(), "days": len(ic)}
    table = pd.DataFrame(rows).T
    table.round(4).to_csv(m.HERE / "results/tradability.csv")
    print(table.round(3).to_string())
    s = (cost / (vol * H**0.5)).where(top).stack()
    print("cost as a share of one 3-day sigma, quantiles\n", s.quantile([.1, .5, .9]).round(4).to_dict())


if __name__ == "__main__":
    main()
