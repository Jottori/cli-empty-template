import math

import pytest

import ranker as rk

NOW = 1_798_583_700_000
TODAY = NOW - NOW % rk.DAY


def test_cost_ratio_by_hand():
    cost, ratio = rk.cost_ratio(0.0005, 0.0002, -0.001, 0.05, 4, "any")
    assert cost == pytest.approx(0.0014 + 0.004) and ratio == pytest.approx(0.0054 / 0.1)
    assert rk.cost_ratio(0.0005, 0.0002, -0.001, 0.05, 4, "long")[0] == pytest.approx(0.0014 - 0.004 * 0.48)
    assert rk.cost_ratio(0.0005, 0.0002, -0.001, 0.05, 4, "short")[0] == pytest.approx(0.0014 + 0.004)


def test_slippage_walks_the_book():
    book = [[(99, 1), (98, 10)], [(101, 1), (102, 10)]]
    assert rk.slippage(book, 50) == pytest.approx(0.01, rel=0.02)
    assert rk.slippage(book, 500) > rk.slippage(book, 50)
    with pytest.raises(rk.DataError, match="thin"):
        rk.slippage(book, 5000)
    with pytest.raises(rk.DataError, match="crossed"):
        rk.slippage([[(101, 1)], [(100, 1)]], 10)


@pytest.mark.parametrize("hours", [1, 4, 8])
def test_funding_is_per_day_for_any_interval(hours):
    step = hours * 3_600_000
    events = [(NOW - k * step, 0.0001) for k in range(0, 10 * 24 // hours)]
    assert rk.funding_per_day(events, NOW) == pytest.approx(0.0001 * 24 / hours)


def test_short_funding_history_is_refused():
    with pytest.raises(rk.DataError, match="less than 6 days"):
        rk.funding_per_day([(NOW - k * 3_600_000, 0.0001) for k in range(100)], NOW)


def test_returns_need_fresh_and_complete_days():
    c = rk.Contract("x", "x", "x", 0, 1, 0, 0)
    c.closes = {TODAY - k * rk.DAY: 100 * math.exp(-0.01 * k) for k in range(1, 32)}
    assert list(rk.returns(c, NOW, 30).values()) == pytest.approx([0.01] * 30)
    del c.closes[TODAY - 5 * rk.DAY]
    assert len(rk.returns(c, NOW, 30)) == 28  # a gap is not read as a one-day return
    del c.closes[TODAY - rk.DAY]
    with pytest.raises(rk.DataError, match="yesterday"):
        rk.returns(c, NOW, 30)


class Fake:
    """60 contracts; volatility grows with the index, C1 copies C59."""
    name = "Fake"

    def __init__(self, broken=()):
        self.broken = broken

    def contracts(self):
        cs = [rk.Contract("Fake", f"C{i}", f"C{i}", 0, 1, 1000 - i, 0.0005) for i in range(60)]
        return cs + [rk.Contract("Fake", "NEW", "NEW", NOW - rk.DAY, 1, 1e9, 0.0005), rk.Contract("Fake", "PAXG", "PAXG", 0, 1, 1e9, 0.0005)]

    def load_days(self, c, now, days):
        if c.symbol in self.broken:
            raise rk.DataError("request failed")
        i = int(c.symbol[1:])
        p = 100.0
        for k in range(days, 0, -1):
            j = 59 if i == 38 else i
            p *= math.exp((0.01 + i / 1000) * math.sin(1.7 * k * (j + 1) + j))
            c.closes[TODAY - k * rk.DAY], c.turnover[TODAY - k * rk.DAY] = p, 1e6 * (100 - i)

    def funding(self, c, now):
        return [(now - k * 8 * 3_600_000, 0.0001) for k in range(30)]

    def book(self, c):
        return [[(99.99, 1e6)], [(100.01, 1e6)]]


def test_rank_end_to_end():
    rows, skipped = rk.rank(Fake(), rk.Settings(), NOW, pause=0)
    names = [r["symbol"] for r in rows]
    assert len(rows) == 40 and not skipped and "NEW" not in names and "PAXG" not in names
    assert set(names) == {f"C{i}" for i in range(40)}  # the most traded
    ratios = [r["cost_ratio"] for r in rows]
    assert ratios == sorted(ratios) and sum(r["pick"] for r in rows) == 5
    top = rows[0]
    assert top["cost_ratio"] == pytest.approx((2 * 0.0006 + 3 * 0.0003) / (top["daily_vol"] * 3**0.5), rel=0.02)
    assert top["position"] == pytest.approx(min(0.01 / (top["daily_vol"] * 3**0.5), 0.25))


def test_a_few_failures_are_reported_and_many_stop_the_ranking():
    rows, skipped = rk.rank(Fake(broken={"C0", "C1"}), rk.Settings(), NOW, pause=0)
    assert set(skipped) == {"C0", "C1"} and len(rows) == 40
    with pytest.raises(RuntimeError, match="not ranking"):
        rk.rank(Fake(broken={f"C{i}" for i in range(30)}), rk.Settings(), NOW, pause=0)


def test_pick_skips_coins_that_move_together():
    a = {d: math.sin(d) for d in range(30)}
    rets = {"A": a, "B": {d: 2 * x for d, x in a.items()}, "C": {d: math.cos(3 * d) for d in a}}
    rows = [{"symbol": s, "coin": s, "pick": False, "note": ""} for s in "ABC"]
    assert [r["symbol"] for r in rk.pick(rows, rets, 2, 0.8)] == ["A", "C"] and rows[1]["note"] == "moves with A"


def test_a_crashed_coin_is_excluded_not_ranked_first():
    class Crash(Fake):
        def load_days(self, c, now, days):
            super().load_days(c, now, days)
            if c.symbol == "C7":
                for k in range(1, 10):
                    c.closes[TODAY - k * rk.DAY] *= 0.03

    rows, skipped = rk.rank(Crash(), rk.Settings(), NOW, pause=0)
    assert "C7" not in [r["symbol"] for r in rows] and "volatility" in skipped["C7"]


def test_correlation_ignores_one_shared_crash_day():
    a = {d: math.sin(2 * d) / 50 for d in range(30)}
    b = {d: math.cos(5 * d) / 50 for d in range(30)}
    a[29], b[29] = -3.5, -0.3
    assert abs(rk.correlation(a, b)) < 0.5


def test_only_negative_funding_received_by_a_long_is_cut():
    assert rk.funding_cost(-0.001, 7, "long") == pytest.approx(-0.00045)
    assert rk.funding_cost(-0.001, 7, "short") == 0.001
    assert rk.funding_cost(0.001, 7, "long") == 0.001
    assert rk.funding_cost(0.001, 7, "short") == -0.001
    assert rk.funding_cost(-0.001, 7, "any") == 0.001


def test_lasting_share_is_interpolated_and_bounded():
    assert [rk.lasting_share(d) for d in (0.5, 3, 5, 7, 14, 60)] == pytest.approx([0.49, 0.49, 0.47, 0.45, 0.40, 0.40])


def test_dropped_connection_is_retried_then_reported(monkeypatch):
    import http.client
    calls = []

    def drop(*a, **k):
        calls.append(1)
        raise http.client.RemoteDisconnected("closed")

    monkeypatch.setattr(rk.urllib.request, "urlopen", drop)
    monkeypatch.setattr(rk.time, "sleep", lambda s: None)
    with pytest.raises(rk.DataError, match="closed"):
        rk.get("https://example.invalid", "0", rk.Throttle(0))
    assert len(calls) == 4
