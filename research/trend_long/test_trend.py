import numpy as np
import pandas as pd
import pytest

import trend as tr

FREE = tr.Cost(0, 0, 0)


def market(close, open_=None, low=None, fund=None, vol=0.05, member=None):
    close = pd.DataFrame(close, dtype=float)
    close.index = pd.date_range("2024-01-01", periods=len(close))
    if "BTCUSDT" not in close:
        close["BTCUSDT"] = 100.0
    f = lambda x, d: d if x is None else pd.DataFrame(x, dtype=float).set_axis(close.index).reindex(columns=close.columns).fillna(d)  # noqa: E731
    open_ = f(open_, close.shift(1).fillna(close))
    low = f(low, np.minimum(open_, close))
    mem = close.notna() if member is None else member.set_axis(close.index)
    mk = tr.Market(open_, low, close, f(fund, close * 0), mem, close * 0)
    if vol:
        mk.vol[:] = vol
    return mk


def test_stop_gap_time_exit_and_delisting():
    c = {"X": [100, 100, 98, 97, 96, 95]}
    x = market(c, low={"X": [100, 99, 89, 97, 96, 95]}).trade(0, 0, tr.Rule("A"))
    assert (x.reason, x.last, x.exit) == ("stop", 2, pytest.approx(90))
    x = market(c, open_={"X": [100, 100, 85, 97, 96, 95]}, low={"X": [100, 99, 84, 97, 96, 95]}).trade(0, 0, tr.Rule("A"))
    assert x.exit == 85 and x.r(FREE) == pytest.approx(-1.5)
    x = market(c).trade(0, 0, tr.Rule("A"))
    assert (x.reason, x.first, x.last, x.exit) == ("time", 1, 3, 97)
    x = market({"X": [100, 100, 99, np.nan, np.nan, np.nan]}).trade(0, 0, tr.Rule("B"))
    assert (x.reason, x.last, x.exit) == ("delisted", 3, 99)


def test_trailing_stop_moves_only_after_the_close():
    c = {"X": [100, 100, 150, 140, 120, 120]}
    # day 2 dips to 101 after closing range up to 150: the old stop (90) applies, not 127.5
    x = market(c, low={"X": [100, 100, 101, 135, 119, 119]}).trade(0, 0, tr.Rule("B"))
    assert (x.reason, x.last, x.exit) == ("stop", 4, pytest.approx(127.5))


def test_costs_and_funding():
    mk = market({"X": [100, 110, 110, 110, 110]}, fund={"X": [0, 0.01, 0, 0, 0]})
    x = mk.trade(0, 0, tr.Rule("A"))
    assert x.pnl(tr.Cost(0.001, 0.002, 0.003)) == pytest.approx(1.1 * 0.998 - 1 - 0.001 - 0.01)


def world(drift=0.0, n=45, days=900, seed=0):
    """Coins with a BTC beta; `drift` makes each coin's residual follow its own past 20 days."""
    g = np.random.default_rng(seed)
    btc = g.normal(0.0005, 0.03, days)
    e = g.normal(0, 0.04, (days, n))
    for t in range(20, days):
        e[t] += drift * np.sign(e[t - 20:t].sum(0))
    p = pd.DataFrame(100 * np.exp((btc[:, None] + e).cumsum(0)), columns=[f"C{i}" for i in range(n)])
    p["BTCUSDT"] = 100 * np.exp(btc.cumsum())
    p.index = pd.date_range("2021-01-01", periods=days)
    return p


def built(p):
    mem = p.notna()
    mem["BTCUSDT"] = False
    return market(p, vol=None, member=mem)


def test_no_lookahead():
    a = world()
    b = a.copy()
    b.iloc[500:] *= 2
    ta, tb = (tr.select(built(x), tr.Rule("B")) for x in (a, b))
    early = lambda ts: [(x.coin, x.first, x.exit) for x in ts if x.last < 500]  # noqa: E731
    assert early(ta) and early(ta) == early(tb)


@pytest.mark.parametrize("kind", ["A", "B"])
def test_planted_trend_is_found_and_noise_is_not(kind):
    t = {}
    for drift in (0.0, 0.02):
        mk = built(world(drift))
        ret = tr.equity(mk, tr.select(mk, tr.Rule(kind)), FREE)[0]
        t[drift] = tr.alpha(mk, ret)[1]
    assert t[0.02] > 3 and abs(t[0.0]) < 3


def test_portfolio_limits_and_accounting():
    mk = built(world(0.01))
    trades = tr.select(mk, tr.Rule("B"))
    cost = tr.taker_cost(0.0005)
    ret, gross, share = tr.equity(mk, trades, cost)
    for d in range(mk.start, len(mk.close)):
        now = [x.coin for x in trades if x.first <= d <= x.last]
        opened = [x for x in trades if x.first <= d < x.last]
        assert len(opened) <= tr.SLOTS and len(set(x.coin for x in opened)) == len(opened), now
    one = tr.equity(mk, trades[:1], cost)
    assert (1 + one[0]).prod() - 1 == pytest.approx(one[2][0])
    x = trades[0]
    assert one[2][0] == pytest.approx(min(tr.RISK / x.dist, tr.MAX_POS) * x.pnl(cost))
