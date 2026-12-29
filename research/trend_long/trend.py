"""Long-only trend following test. The plan and the pass/fail rule are in PLAN.md."""
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "binance_ic"))
import measure as m  # noqa: E402

FEES = {"OKX": 0.0005, "KuCoin": 0.0006}  # taker; sources in PLAN.md
MAKER = 0.0002
SLOTS, RISK, MAX_POS, DRAWS = 5, 0.01, 0.25, 1000


@dataclass(frozen=True)
class Rule:
    kind: str  # "A": out at the third daily close; "B": trailing stop, no time limit
    high: int = 20
    stop: float = 2.0
    trail: float = 3.0


@dataclass(frozen=True)
class Cost:
    entry: float
    timed: float
    stopped: float


def taker_cost(fee, mult=1.0):
    return Cost(mult * (fee + 0.00025), mult * (fee + 0.00025), mult * (fee + 0.0010))


@dataclass
class Trade:
    coin: int
    first: int  # entry day (at its open)
    last: int  # exit day
    entry: float
    exit: float
    reason: str
    dist: float  # stop distance as a fraction of the entry price
    funding: float  # paid by the long, as a fraction of entry notional

    def pnl(self, cost):
        """Net result as a fraction of entry notional."""
        out = cost.timed if self.reason in ("time", "end") else cost.stopped
        return self.exit / self.entry * (1 - out) - 1 - cost.entry - self.funding

    def r(self, cost):
        return self.pnl(cost) / self.dist


class Market:
    def __init__(self, open_, low, close, fund, member, rank):
        self.days, self.names = close.index, list(close.columns)
        self.open, self.low, self.close, self.fund = (x.to_numpy(float).copy() for x in (open_, low, close, fund))
        self.member, self.rank = member.to_numpy(bool), rank.to_numpy(float)
        self.vol = np.log(close).diff().rolling(30, min_periods=25).std().to_numpy().copy()
        self.frame = close
        ok = ~np.isnan(self.close)
        n = len(ok)
        self.last_valid = np.where(ok.any(0), n - 1 - ok[::-1].argmax(0), -1)
        ret = close.ffill().pct_change()
        self.btc = ret["BTCUSDT"].to_numpy()
        self.market = ret.where(member.shift(1, fill_value=False)).mean(axis=1).to_numpy()
        self.enough = self.member.sum(1) >= 20
        self.start = int(self.enough.argmax()) + 1

    def signal(self, high):
        top = self.frame.rolling(high, min_periods=high).max().to_numpy()
        return (self.close >= top) & self.member & self.enough[:, None]

    def trade(self, t, j, rule, late=None):
        """Trade signalled at close t, entered at open t+1. `late` = (price, low of the rest of the
        day) replaces the entry day's open and low. None if it cannot be opened."""
        d, n = t + 1, len(self.close)
        if d >= n or np.isnan(self.open[d, j]) or not self.vol[t, j] > 0:
            return None
        entry, day_low = late or (self.open[d, j], self.low[d, j])
        vol = self.vol[t, j]
        stop = entry * max(1 - rule.stop * vol, 0.0)
        dist, best, paid, held, price = 1 - stop / entry, -np.inf, 0.0, 0, entry
        for i in range(d, n):
            held += 1
            if i > self.last_valid[j]:
                return Trade(j, d, i, entry, price, "delisted", dist, paid)
            if np.isnan(self.close[i, j]):
                continue  # hole in the archive; the contract trades again later
            paid += self.fund[i, j] * price / entry
            low = day_low if i == d else self.low[i, j]
            if low <= stop:
                fill = stop if i == d else min(stop, self.open[i, j])
                return Trade(j, d, i, entry, fill, "stop", dist, paid)
            price = self.close[i, j]
            if rule.kind == "A" and held >= 3:
                return Trade(j, d, i, entry, price, "time", dist, paid)
            if rule.kind == "B":
                best = max(best, price)
                stop = max(stop, best * (1 - rule.trail * vol))
        return Trade(j, d, n - 1, entry, price, "end", dist, paid)


def select(mk, rule, rank=None, cache=None):
    """Trades taken with at most SLOTS open. Candidates are served by descending rank."""
    sig = mk.signal(rule.high)
    rank = mk.rank if rank is None else rank
    cache = {} if cache is None else cache
    active, taken = [], []
    for t in range(mk.start - 1, len(mk.close) - 1):
        active = [x for x in active if x.last > t]  # exits during day t free their slot at close t
        free = SLOTS - len(active)
        if not free:
            continue
        held = {x.coin for x in active}
        cand = [j for j in np.flatnonzero(sig[t]) if j not in held]
        for j in sorted(cand, key=lambda j: -np.nan_to_num(rank[t, j], nan=-np.inf)):
            if (t, j) not in cache:
                cache[t, j] = mk.trade(t, j, rule)
            if cache[t, j] and free:
                active.append(cache[t, j])
                taken.append(cache[t, j])
                free -= 1
    return taken


def equity(mk, trades, cost):
    """Compounded daily returns marked at each close, plus each trade's profit over equity at entry."""
    by_day = {}
    for x in trades:
        by_day.setdefault(x.first, []).append(x)
    n, cash, book = len(mk.close), 1.0, []  # book: [trade, notional, funding paid so far]
    value, gross, share = np.ones(n), np.zeros(n), {}
    for i in range(mk.start, n):
        eq = value[i - 1]
        for x in by_day.get(i, []):
            size = eq * min(RISK / x.dist, MAX_POS)
            cash -= size * cost.entry
            book.append([x, size])
            share[id(x)] = size * x.pnl(cost) / eq
        gross[i] = sum(size * mk_price(mk, x, i - 1) for x, size in book) / eq
        rest = []
        for x, size in book:
            if x.last == i:
                cash += size * (x.pnl(cost) + cost.entry)
            else:
                rest.append([x, size])
        book = rest
        # open positions: unrealised gain less funding to date
        value[i] = cash + sum(size * (mk_price(mk, x, i) - 1 - mk_paid(mk, x, i)) for x, size in book)
    ret = value[mk.start:] / value[mk.start - 1:-1] - 1
    return pd.Series(ret, mk.days[mk.start:]), pd.Series(gross[mk.start:], mk.days[mk.start:]), [share[id(x)] for x in trades]


def mk_price(mk, x, i):
    """Latest known price of an open trade over its entry price."""
    while i >= x.first and np.isnan(mk.close[i, x.coin]):
        i -= 1
    return mk.close[i, x.coin] / x.entry if i >= x.first else 1.0


def mk_paid(mk, x, i):
    prev, paid = x.entry, 0.0
    for d in range(x.first, i + 1):
        if not np.isnan(mk.close[d, x.coin]):
            paid += mk.fund[d, x.coin] * prev / x.entry
            prev = mk.close[d, x.coin]
    return paid


def alpha(mk, ret, lags=10):
    """Daily alpha against BTC and the equal-weight top 40, its Newey-West t, betas, and yearly alpha."""
    at = mk.days.get_indexer(ret.index)
    x = np.column_stack([np.ones(len(ret)), mk.btc[at], mk.market[at]])
    y = ret.to_numpy()
    inv = np.linalg.inv(x.T @ x)
    b = inv @ x.T @ y
    e = y - x @ b
    u = x * e[:, None]
    s = u.T @ u
    for k in range(1, lags + 1):
        g = u[k:].T @ u[:-k]
        s += (1 - k / (lags + 1)) * (g + g.T)
    se = np.sqrt((inv @ s @ inv)[0, 0])
    yearly = pd.Series(b[0] + e, ret.index).groupby(ret.index.year).mean()
    return b[0], b[0] / se, b[1:], yearly


def drawdown(ret):
    eq = np.concatenate([[1.0], (1 + ret).cumprod()])
    return float((eq / np.maximum.accumulate(eq) - 1).min())


def random_rank_chunk(args):
    mk, rule, costs, seeds = args
    cache, out = {}, []
    for s in seeds:
        rank = np.random.default_rng(s).random(mk.close.shape)
        taken = select(mk, rule, rank, cache)
        out.append([np.mean([x.r(c) for x in taken]) for c in costs])
    return out


def late_entry(mk, trades, rule, hours):
    """The same trades entered at the close of the first hour. hours: (day, symbol) -> (price, low after)."""
    pairs = []
    for x in trades:
        h = hours.get((mk.days[x.first], mk.names[x.coin].split("#")[0]))
        if h:
            pairs.append((x, mk.trade(x.first - 1, x.coin, rule, late=h)))
    return pairs


def judge(mk, name, rule, fee, taken, random_r, null_rank, hours, neighbours):
    c = taker_cost(fee)
    ret, gross, share = equity(mk, taken, c)
    a, t, beta, yearly = alpha(mk, ret)
    r = np.array([x.r(c) for x in taken])
    coins = pd.Series(share).groupby([mk.names[x.coin] for x in taken]).sum().sort_values()
    late = late_entry(mk, taken, rule, hours)
    base_r = np.mean([x.r(c) for x, _ in late])
    late_r = np.mean([y.r(c) for _, y in late])
    doubled = equity(mk, taken, taker_cost(fee, 2))[0]
    mid = ret[(ret.index.year >= 2023) & (ret.index.year <= 2025)]
    near = [alpha(mk, equity(mk, tr, c)[0])[0] for tr in neighbours]
    maker = Cost(MAKER, MAKER, fee + 0.0010)
    total = lambda s: float((1 + s).prod() - 1)  # noqa: E731
    p_coin = (1 + (random_r >= r.mean()).sum()) / (1 + len(random_r))
    p_rank = (1 + (null_rank >= r.mean()).sum()) / (1 + len(null_rank))
    checks = {
        "1_alpha": a > 0 and t >= 3,
        "2_random_coin": p_coin < 0.025,
        "3_stability": int((yearly > 0).sum()) >= 5 and total(mid) > 0,
        "4_concentration": coins.iloc[:-3].sum() > 0,
        "5_double_cost": total(doubled) > 0,
        "6_late_entry": base_r > 0 and late_r >= 0.7 * base_r,
        "7_drawdown": drawdown(ret) >= -0.30,
        "8_neighbours": np.mean(np.array(near) > 0) >= 0.75,
    }
    info = {"variant": name, "venue_fee": fee, "trades": len(taken), "total_return": total(ret),
            "cagr": (1 + total(ret)) ** (365 / len(ret)) - 1, "sharpe": ret.mean() / ret.std() * 365**0.5,
            "alpha_bps_day": a * 1e4, "alpha_t": t, "beta_btc": beta[0], "beta_top40": beta[1],
            "years_alpha_positive": int((yearly > 0).sum()), "return_2023_25": total(mid),
            "max_drawdown": drawdown(ret), "mean_R": r.mean(), "median_R": np.median(r), "win_rate": (r > 0).mean(),
            "stop_share": np.mean([x.reason == "stop" for x in taken]),
            "mean_days": np.mean([x.last - x.first + 1 for x in taken]), "mean_exposure": gross.mean(), "max_exposure": gross.max(),
            "random_coin_mean_R": random_r.mean(), "p_random_coin": p_coin,
            "random_rank_mean_R": null_rank.mean(), "p_ranker": p_rank,
            "sum_trade_pnl": coins.sum(), "sum_wo_best3": coins.iloc[:-3].sum(), "best3": " ".join(coins.index[-3:]),
            "double_cost_return": total(doubled), "late_covered": len(late) / len(taken), "late_R_ratio": late_r / base_r,
            "neighbour_alpha_bps": " ".join(f"{x * 1e4:.2f}" for x in near),
            "maker_upper_bound_return": total(equity(mk, taken, maker)[0])}
    year = pd.DataFrame({"alpha_bps_day": yearly * 1e4, "return": ret.groupby(ret.index.year).apply(total)})
    return checks, info, year, ret


def random_coin_r(mk, trades, rule, costs, seed=1):
    """Mean net R when every trade is replaced by a random top-40 coin on the same day."""
    pools = []
    for t in (x.first - 1 for x in trades):
        alt = [mk.trade(t, j, rule) for j in np.flatnonzero(mk.member[t])]
        pools.append(np.array([[y.r(c) for c in costs] for y in alt if y]))
    g, total = np.random.default_rng(seed), np.zeros((DRAWS, len(costs)))
    for p in pools:
        total += p[g.integers(len(p), size=DRAWS)]
    return total / len(pools)


def load():
    close, qvol, fund = m.load()
    raw = pd.read_pickle(HERE.parent / "binance_ic/data/klines.pkl")
    low = pd.read_pickle(HERE / "data/klines.pkl")
    member = m.universe(close, qvol)
    cols = ["BTCUSDT", *member.columns[member.any()]]

    def wide(frame, field):
        x = frame.assign(day=pd.to_datetime(frame.time, unit="ms").dt.normalize()).pivot(index="day", columns="symbol", values=field)
        x = x.reindex(close.index)
        return pd.DataFrame({c: x[c.split("#")[0]] if c.split("#")[0] in x else np.nan for c in cols}).where(close[cols].notna())

    z = m.signals(close, member)[0]["M37"]
    return Market(wide(raw, "open"), wide(low, "low"), close[cols], fund[cols], member[cols], z[cols])


RULES = {"A": Rule("A"), "B": Rule("B")}


def neighbours_of(rule):
    out = [replace(rule, high=10), replace(rule, high=40), replace(rule, stop=1.5), replace(rule, stop=3.0)]
    return out + ([replace(rule, trail=2.0), replace(rule, trail=4.0)] if rule.kind == "B" else [])


def main():
    pd.set_option("display.width", 200, "display.max_rows", 200)
    mk = load()
    hours = pd.read_pickle(HERE / "data/first_hour.pkl")
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    costs = [taker_cost(f) for f in FEES.values()]
    infos, rows, years = [], [], []
    with ProcessPoolExecutor(4) as ex:
        for name, rule in RULES.items():
            taken = select(mk, rule)
            coin_null = random_coin_r(mk, taken, rule, costs)
            jobs = [(mk, rule, costs, range(k, DRAWS, 4)) for k in range(4)]
            rank_null = np.array([r for part in ex.map(random_rank_chunk, jobs) for r in part])
            near = [select(mk, n) for n in neighbours_of(rule)]
            for k, (venue, fee) in enumerate(FEES.items()):
                checks, info, year, ret = judge(mk, name, rule, fee, taken, coin_null[:, k], rank_null[:, k], hours, near)
                key = f"{name}_{venue}"
                infos.append(pd.Series(info, name=key))
                rows.append(pd.Series({**checks, "GO": all(checks.values()), "RANKER": info["p_ranker"] < 0.05}, name=key))
                years.append(year.add_prefix(key + "_"))
                ret.round(6).to_csv(out / f"returns_{key}.csv", header=["net_return"])
    table, verdict, by_year = pd.DataFrame(infos).T, pd.DataFrame(rows).T, pd.concat(years, axis=1)
    table.to_csv(out / "summary.csv")
    verdict.to_csv(out / "verdict.csv")
    by_year.round(4).to_csv(out / "by_year.csv")
    at = slice(mk.start, None)
    for label, s in (("BTC", mk.btc[at]), ("top40", mk.market[at])):
        print(label, "buy and hold: return", round(float((1 + s).prod() - 1), 2), "max drawdown", round(drawdown(s), 2))
    print(table.map(lambda v: round(v, 4) if isinstance(v, float) else v).to_string(), "\n", verdict.to_string(), "\n", by_year.round(3).to_string())


if __name__ == "__main__":
    main()
