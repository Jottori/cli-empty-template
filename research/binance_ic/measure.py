"""Information coefficients and net long/short returns. See README.md for the plan."""
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
SIGNALS, HORIZONS = ["M1", "M3", "M7", "M37"], [1, 2, 3]
COST, T_MIN, IC_MIN, N_LEG = 0.00075, 2.87, 0.023, 5
# Not coins: stocks, ETFs, commodities, gold tokens, indices, stablecoins. Checked against
# every contract that ever reached the top 160 by volume (see `audit`).
EXCLUDE = set((HERE / "excluded.txt").read_text().split())


def load():
    k = pd.read_pickle(HERE / "data/klines.pkl")
    k = k[k.qvol > 0].copy()  # zero-volume rows are frozen prices, not trading
    k["day"] = pd.to_datetime(k.time, unit="ms").dt.normalize()
    k = k.sort_values(["symbol", "day"])
    new = k.groupby("symbol").day.diff().dt.days > 7
    part = new.groupby(k.symbol).cumsum()
    k["id"] = k.symbol + np.where(part > 0, "#" + part.astype(str), "")
    days = pd.date_range(k.day.min(), k.day.max())
    close = k.pivot(index="day", columns="id", values="close").reindex(days)
    qvol = k.pivot(index="day", columns="id", values="qvol").reindex(days)

    f = pd.read_pickle(HERE / "data/fundingRate.pkl")
    # A settlement at 00:00 is paid by whoever held during the day that just ended.
    f["day"] = (pd.to_datetime(f.time, unit="ms").dt.round("min") - pd.Timedelta("1s")).dt.normalize()
    fund = f.pivot_table(index="day", columns="symbol", values="rate", aggfunc="sum").reindex(days)
    fund = pd.DataFrame({c: fund[c.split("#")[0]] if c.split("#")[0] in fund else 0.0 for c in close})
    return close, qvol, fund.where(close.notna()).fillna(0.0)


def excluded(symbol):
    return symbol.split("#")[0] in EXCLUDE


def universe(close, qvol, lo=0, hi=40):
    liq = qvol.rolling(30, min_periods=25).median()
    ok = (close.notna().cumsum() >= 90) & close.notna()
    ok[[c for c in close if excluded(c)]] = False
    rank = liq.where(ok).rank(axis=1, ascending=False, method="first")
    return (rank > lo) & (rank <= hi)


def zscore(x):
    return x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1), axis=0).clip(-3, 3)


def signals(close, member, residual=True):
    """z-scored signals plus the beta and sigma known at each formation close."""
    r = np.log(close).diff()
    b = r["BTCUSDT"]
    beta = r.rolling(60, min_periods=45).cov(b).div(b.rolling(60, min_periods=45).var(), axis=0)
    sigma = (r - beta.mul(b, axis=0)).rolling(30, min_periods=25).std()
    hedge = beta if residual else beta * 0
    z = {}
    for n in (1, 3, 7):
        total = r.rolling(n).sum() - hedge.mul(b.rolling(n).sum(), axis=0)
        z[f"M{n}"] = zscore((total / (sigma * np.sqrt(n))).where(member))
    z["M37"] = zscore((z["M3"] + z["M7"]) / 2)
    return z, beta, sigma


def forward(close, beta, h, lag=0):
    """Beta-hedged simple return over h days. A delisted contract exits at its last price;
    a hole in the archive (contract trades again later) gives NaN."""
    alive_later = close.bfill().notna()
    price = close.where(close.notna() | alive_later, close.ffill())
    start, end = price.shift(-lag), price.shift(-lag - h)
    end.iloc[len(end) - lag - h:] = np.nan  # the sample ends here; not a delisting
    r = end / start - 1
    return r - beta.mul(r["BTCUSDT"], axis=0)


def daily_corr(x, y, rank):
    ok = x.notna() & y.notna()
    x, y = x.where(ok), y.where(ok)
    if rank:
        x, y = x.rank(axis=1), y.rank(axis=1)
    return x.corrwith(y, axis=1)[ok.sum(axis=1) >= 20].dropna()


def nw_t(s, lags=10):
    e = (s - s.mean()).to_numpy()
    n = len(e)
    var = e @ e / n + 2 * sum((1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n for k in range(1, lags + 1))
    return s.mean() / np.sqrt(var / n)


def portfolio(z, close, fund, h, lag=0):
    """Daily gross price return, funding and cost of the momentum-direction book (1 long, 1 short)."""
    enough = z.notna().sum(axis=1) >= 20
    order = z.rank(axis=1, method="first")
    count = order.max(axis=1)
    target = (order.gt(count - N_LEG, axis=0).astype(float) - order.le(N_LEG).astype(float)) / N_LEG
    target = target.where(order.notna(), 0.0).mul(enough, axis=0)
    w = target.shift(lag).rolling(h, min_periods=1).mean().fillna(0.0)
    held = w.shift(1).fillna(0.0)
    ret = close.ffill().pct_change().fillna(0.0)
    cost = w.diff().abs().sum(axis=1).shift(1) * COST
    out = pd.DataFrame({"price": (held * ret).sum(axis=1), "funding": -(held * fund).sum(axis=1),
                        "cost": cost, "short": (held.clip(upper=0) * ret).sum(axis=1)})
    return out[held.abs().sum(axis=1) > 0]


def evaluate(close, fund, member, residual=True, lag=0):
    z, beta, sigma = signals(close, member, residual)
    rows, years = [], {}
    for s in SIGNALS:
        for h in HORIZONS:
            y = forward(close, beta, h, lag)
            ic = daily_corr(z[s], y, True)
            pearson = daily_corr(z[s], y / sigma, False)
            p = portfolio(z[s], close, fund, h, lag)
            year = ic.groupby(ic.index.year).mean()
            sign = np.sign(ic.mean())
            net = sign * (p.price + p.funding) - p.cost
            years[f"{s} H={h}"] = year
            row = {"signal": s, "H": h, "days": len(ic), "IC": ic.mean(), "t": nw_t(ic),
                   "IC_pearson": pearson.mean(), "t_pearson": nw_t(pearson),
                   "years_same_sign": int((np.sign(year) == sign).sum()),
                   "direction": "momentum" if sign > 0 else "reversal",
                   "gross_bps": sign * p.price.mean() * 1e4, "funding_bps": sign * p.funding.mean() * 1e4,
                   "cost_bps": p.cost.mean() * 1e4, "net_bps": net.mean() * 1e4,
                   "net_t": nw_t(net), "net_sharpe": net.mean() / net.std() * np.sqrt(365)}
            row["GO"] = bool(abs(row["t"]) >= T_MIN and abs(row["IC_pearson"]) >= IC_MIN
                             and row["IC_pearson"] * sign > 0 and row["years_same_sign"] >= 5
                             and row["net_bps"] > 0 and (sign > 0 or s == "M1"))
            rows.append(row)
    return pd.DataFrame(rows), pd.DataFrame(years).T


def audit(close, qvol):
    """Data checks that do not touch any signal: members that look like stocks, and huge moves."""
    r = np.log(close).diff().abs()
    weekend = r.index.dayofweek >= 5
    ratio = r[weekend].median() / r[~weekend].median()
    member = universe(close, qvol, 0, 160)
    ever = member.columns[member.any()]
    print("lowest weekend/weekday move ratio among members:\n", ratio[ever].sort_values().head(25).round(2).to_string())
    top = universe(close, qvol)
    jumps = np.log(close).diff().where(top.shift(1, fill_value=False)).stack()
    print("moves over 100% (log) while in the top 40:\n", jumps[jumps.abs() > 1].round(2).to_string())
    print("members per day:", top.sum(axis=1).groupby(top.index.year).median().to_dict())
    print("instruments ever in the top 40:", int(top.any().sum()), "- of which gone before the end:",
          int((top.any() & close.iloc[-1].isna()).sum()))


def main():
    close, qvol, fund = load()
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    pd.set_option("display.width", 250, "display.max_columns", 30)
    top = universe(close, qvol)
    cases = {"main": (top, {}), "entry_delayed_1d": (top, {"lag": 1}), "raw_momentum": (top, {"residual": False}),
             "rank_41_150": (universe(close, qvol, 40, 150), {})}
    for name, (member, kw) in cases.items():
        table, years = evaluate(close, fund, member, **kw)
        table.round(5).to_csv(out / f"{name}.csv", index=False)
        print(f"\n=== {name}\n{table.round(4).to_string(index=False)}")
        if name == "main":
            years.round(4).to_csv(out / "main_ic_by_year.csv")
            print(years.round(3).to_string())


if __name__ == "__main__":
    import sys
    audit(*load()[:2]) if "--audit" in sys.argv else main()
