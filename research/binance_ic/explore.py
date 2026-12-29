"""POST HOC, not part of the plan: why the rank IC says reversal while the momentum book earns money.

The rank IC weighs every coin equally; a portfolio is paid by the size of the moves.
"""
import numpy as np
import pandas as pd

import measure as m


def stats(p, cost_mult=1.0):
    net = p.price + p.funding - cost_mult * p.cost
    eq = net.cumsum()
    best = net.sort_values(ascending=False)
    n1 = int(len(net) * 0.01)
    return {"net_bps": net.mean() * 1e4, "t": m.nw_t(net), "sharpe": net.mean() / net.std() * 365**0.5,
            "maxDD_simple": (eq - eq.cummax()).min(), "worst_day": net.min(),
            "net_bps_wo_best_1pct_days": best.iloc[n1:].mean() * 1e4,
            "net_bps_trim_1pct_both": best.iloc[n1:-n1].mean() * 1e4,
            "long_bps": (p.price - p.short).mean() * 1e4, "short_bps": p.short.mean() * 1e4}


def main():
    pd.set_option("display.width", 250, "display.max_columns", 30)
    close, qvol, fund = m.load()
    top = m.universe(close, qvol)
    z, beta, sigma = m.signals(close, top)
    rows, years, books = [], {}, {}
    for s in m.SIGNALS:
        for h in m.HORIZONS:
            for lag in (0, 1):
                p = m.portfolio(z[s], close, fund, h, lag)
                rows.append({"signal": s, "H": h, "lag": lag, **stats(p), "net_bps_2x_cost": stats(p, 2)["net_bps"]})
                net = p.price + p.funding - p.cost
                if lag == 0:
                    books[s, h] = net
                    years[f"{s} H={h}"] = net.groupby(net.index.year).sum()
    table = pd.DataFrame(rows)
    table.round(4).to_csv(m.HERE / "results/posthoc_momentum_book.csv", index=False)
    print("MOMENTUM-direction book, net\n", table.round(3).to_string(index=False))
    print("net return by year, sum of daily returns on 1 long + 1 short\n", pd.DataFrame(years).T.round(2).to_string())

    y = m.forward(close, beta, 1).where(z["M37"].notna())
    pct = z["M37"].rank(axis=1, pct=True)
    bins = np.ceil(pct * 8).clip(1, 8)
    d = pd.DataFrame({"bin": bins.stack(), "ret": y.stack()}).dropna()
    g = d.groupby("bin").ret
    shape = pd.DataFrame({"mean_bps": g.mean() * 1e4, "median_bps": g.median() * 1e4, "share_up": g.apply(lambda x: (x > 0).mean()),
                          "p1": g.quantile(0.01), "p99": g.quantile(0.99), "skew": g.skew()})
    shape.round(4).to_csv(m.HERE / "results/posthoc_return_shape.csv")
    print("next-day residual return by M37 octile (8 = strongest)\n", shape.round(3).to_string())

    # which coins and days carry the M37 H=1 book
    t = z["M37"].rank(axis=1, method="first")
    n = t.max(axis=1)
    w = ((t.gt(n - 5, axis=0)).astype(float) - t.le(5).astype(float)).where(t.notna(), 0) / 5
    w = w.mul(z["M37"].notna().sum(axis=1) >= 20, axis=0)
    pnl = w.shift(1).fillna(0) * close.ffill().pct_change().fillna(0)
    coin = pnl.sum().sort_values()
    print("gross total", round(coin.sum(), 2), "top coins", coin.tail(8).round(2).to_dict(), "worst", coin.head(5).round(2).to_dict())
    print("best days", books["M37", 1].sort_values().tail(6).round(3).to_dict(), "\nworst days", books["M37", 1].sort_values().head(6).round(3).to_dict())
    btc = close["BTCUSDT"].pct_change()
    b = books["M37", 1]
    print("correlation with BTC", round(b.corr(btc), 3))


if __name__ == "__main__":
    main()
