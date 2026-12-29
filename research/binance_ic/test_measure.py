import numpy as np
import pandas as pd
import pytest

import measure as m


def market(reversion=0.0, n=60, days=500, seed=0):
    """Coins with a BTC beta; `reversion` moves part of each residual into the next day, negated."""
    g = np.random.default_rng(seed)
    btc = g.normal(0, 0.03, days)
    e = g.normal(0, 0.04, (days, n))
    e[1:] -= reversion * e[:-1].copy()
    r = np.column_stack([btc, btc[:, None] * g.uniform(0.5, 1.5, n) + e])
    cols = ["BTCUSDT"] + [f"C{i}" for i in range(n)]
    return pd.DataFrame(100 * np.exp(r.cumsum(axis=0)), index=pd.date_range("2024-01-01", periods=days), columns=cols)


def members(close):
    x = close.notna()
    x["BTCUSDT"] = False
    return x


def test_signals_do_not_use_the_future():
    a = market()
    b = a.copy()
    b.iloc[301:] *= 3
    za, zb = m.signals(a, members(a))[0], m.signals(b, members(b))[0]
    for s in m.SIGNALS:
        pd.testing.assert_frame_equal(za[s].iloc[:301], zb[s].iloc[:301])


@pytest.mark.parametrize("reversion,sign", [(0.2, -1), (-0.2, 1)])
def test_planted_effect_is_found_with_the_right_sign(reversion, sign):
    c = market(reversion)
    table, _ = m.evaluate(c, c * 0, members(c))
    row = table[(table.signal == "M1") & (table.H == 1)].iloc[0]
    assert np.sign(row.IC) == sign and abs(row.t) > 5
    assert abs(row.IC_pearson) == pytest.approx(0.2, abs=0.04)
    assert row.net_bps > 0


def test_no_effect_in_noise():
    c = market()
    table, _ = m.evaluate(c, c * 0, members(c))
    assert table.t.abs().max() < 3.5 and not table.GO.any()


def test_residual_signal_is_not_identically_zero_and_removes_beta():
    c = market()
    z, *_ = m.signals(c, members(c))
    assert z["M7"].iloc[-1].std() > 0.5


def test_forward_delisting_hole_and_sample_end():
    c = pd.DataFrame({"BTCUSDT": 100.0, "GONE": 10.0, "HOLE": 10.0}, index=pd.date_range("2024-01-01", periods=8))
    c.loc[c.index[3], "GONE"] = 5.0
    c.loc[c.index[4]:, "GONE"] = np.nan
    c.loc[c.index[4], "HOLE"] = np.nan
    f = m.forward(c, c * 0, 2)
    assert f["GONE"].iloc[2] == pytest.approx(-0.5)
    assert np.isnan(f["HOLE"].iloc[2]) and np.isnan(f["BTCUSDT"].iloc[-1])


def test_portfolio_accounting():
    c = market(n=30, days=200)
    z = m.signals(c, members(c))[0]["M3"]
    p = m.portfolio(z, c, c * 0 + 0.001, 1)
    assert p.funding.abs().max() < 1e-12  # equal long and short pay and receive the same rate
    assert (p.cost <= 4 * m.COST + 1e-12).all() and p.cost.mean() > 0
    day = p.index[50]
    i = c.index.get_loc(day)
    ranked = z.iloc[i - 1].dropna().sort_values()
    ret = c.iloc[i] / c.iloc[i - 1] - 1
    assert p.price[day] == pytest.approx(ret[ranked.index[-5:]].mean() - ret[ranked.index[:5]].mean())
