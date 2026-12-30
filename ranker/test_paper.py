import json
import os

import pytest

import paper as pp
import ranker as rk

DAY0 = 1_798_588_800_000  # 00:00 UTC
MIN = 60_000


def trade(**kw):
    t = {"kind": "signal", "pair": "p", "coin": "X", "symbol": "X", "day": DAY0, "time": DAY0 + 5 * MIN, "entry": 100.0, "entry_slip": 0.0,
         "taker": 0.0, "stop": 90.0, "dist": 0.1, "notional": 1000.0, "status": "open"}
    return t | kw


def candles(n=72, price=100.0, **special):
    c = {DAY0 + k * pp.HOUR: (price, price, price) for k in range(n)}
    c.update({DAY0 + int(k[1:]) * pp.HOUR: v for k, v in special.items()})
    return c


END = DAY0 + 3 * rk.DAY


def test_time_exit_with_costs_and_funding():
    t = trade(taker=0.001, entry_slip=0.002)
    c = candles(h71=(100, 100, 110))
    assert not pp.settle(t, c, [], END - 1)
    assert pp.settle(t, c, [(DAY0 + 8 * pp.HOUR, 0.01)], END + MIN)
    assert t["reason"] == "time" and t["exit_time"] == END
    assert t["pnl_pct"] == pytest.approx(1.1 * 0.998 * 0.999 - 1 - 0.001 - 0.01)
    assert t["r"] == pytest.approx(t["pnl_pct"] / 0.1) and t["pnl"] == pytest.approx(1000 * t["pnl_pct"])


def test_stop_and_gap_through_the_stop():
    t = trade()
    assert pp.settle(t, candles(h10=(95, 89, 120)), [(DAY0 + 20 * pp.HOUR, 0.5)], DAY0 + rk.DAY)
    assert t["reason"] == "stop" and t["exit"] == pytest.approx(90 * 0.999) and t["funding"] == 0  # later funding is not charged
    t = trade()
    pp.settle(t, candles(h10=(80, 79, 120)), [], DAY0 + rk.DAY)
    assert t["exit"] == pytest.approx(80 * 0.999)


def test_running_hour_is_not_used_and_missing_candles_are_flagged():
    t = trade()
    assert not pp.settle(t, candles(h10=(95, 80, 80)), [], DAY0 + 10 * pp.HOUR + 30 * MIN)
    t = trade()
    for partial in (candles(n=40), candles(n=71), {}):  # wait, do not close at an old price
        with pytest.raises(rk.DataError):
            pp.settle(t, partial, [], END)
    with pytest.raises(rk.DataError):
        pp.settle(t, {}, [], END + 9 * rk.DAY)
    assert t["status"] == "open"
    assert pp.settle(t, candles(n=40), [], END + rk.DAY) and "missing" in t["reason"]


class Fake:
    name = "Fake"

    def __init__(self, fired=("A",)):
        self.fired = fired

    def contracts(self):
        return [rk.Contract("Fake", s, s, 0, 1, 1, 0.0005) for s in "ABCDEFGH"]

    def load_days(self, c, now, days):
        today = now - now % rk.DAY
        for k in range(1, 33):
            c.closes[today - k * rk.DAY] = 100 - k if c.symbol in self.fired else 100 + k

    def book(self, c):
        return [[(99.9, 1e6)], [(100.1, 1e6)]]


def ranking(venue, cfg, now):
    return [{"symbol": s, "coin": s, "daily_vol": 0.05, "taker": 0.0005, "rank": k} for k, s in enumerate("HGFEDCBA", 1)], {}


@pytest.fixture(autouse=True)
def quiet_market(monkeypatch):
    monkeypatch.setattr(pp, "hourly", lambda v, s, a, b: {t: (100, 100, 100) for t in range(a, b, pp.HOUR)})
    monkeypatch.setattr(pp, "settled_funding", lambda *a: [])


def test_entry_size_stop_control_and_single_decision_per_day():
    j = pp.load(pp.Path("/nonexistent"))
    pp.step(Fake(), j, DAY0 + 5 * MIN, ranking)
    s, c = j["trades"]
    assert (s["kind"], s["coin"], c["kind"]) == ("signal", "A", "control")
    assert s["entry"] == pytest.approx(100.1) and s["stop"] == pytest.approx(100.1 * 0.9)
    assert s["notional"] * s["dist"] == pytest.approx(100)  # 1% of 10,000
    pp.step(Fake(), j, DAY0 + 50 * MIN, ranking)
    assert len(j["trades"]) == 2 and len(j["runs"]) == 1


def test_late_run_and_skipped_days_never_backfill():
    j = {"runs": [], "trades": []}
    pp.step(Fake(), j, DAY0 + 5 * pp.HOUR, ranking)
    assert not j["trades"] and j["runs"][0]["missed"] and j["runs"][0]["signals"] == ["A"]
    pp.step(Fake(()), j, DAY0 + 3 * rk.DAY, ranking)
    assert j["runs"][1]["days_without_run"] == 2 and "3 days missed" in pp.report("Fake", j)


def test_slots_order_and_release_after_three_days():
    j = {"runs": [], "trades": []}
    for d in range(3):
        pp.step(Fake("ABCDEFGH"), j, DAY0 + d * rk.DAY + MIN, ranking)
    live = [t["coin"] for t in j["trades"] if t["kind"] == "signal"]
    assert live == list("HGFED")  # cheapest five, never the same coin twice
    pp.step(Fake(()), j, END + MIN, ranking)
    assert all(t["status"] == "closed" for t in j["trades"])
    assert pp.equity_of(j) < pp.START  # a flat market still costs fees
    assert "signal minus random coin" in pp.report("Fake", j)


def test_settled_trades_survive_a_failed_entry_part(tmp_path, monkeypatch):
    monkeypatch.setattr(pp.rk, "OKX", Fake)
    pp.save(tmp_path / "fake.json", {"runs": [], "trades": [trade(symbol="A", day=DAY0 - 900 * rk.DAY, time=DAY0 - 900 * rk.DAY + MIN)]})

    def broken(*a):
        raise RuntimeError("no data")

    monkeypatch.setattr(pp.step, "__defaults__", (broken,))
    assert pp.main(["--venue", "okx", "--dir", str(tmp_path)]) == 1
    j = json.loads((tmp_path / "fake.json").read_text())
    assert j["trades"][0]["status"] == "closed" and not j["runs"]


def test_second_run_waits_its_turn_and_old_lock_is_ignored(tmp_path, capsys):
    with pp.only_one_run(tmp_path) as first:
        assert first and pp.main(["--dir", str(tmp_path)]) == 0
        assert "another run is active" in capsys.readouterr().out and not (tmp_path / "okx.json").exists()
    with pp.only_one_run(tmp_path) as again:
        assert again
    (tmp_path / "run.lock").touch()
    os.utime(tmp_path / "run.lock", (0, 0))
    with pp.only_one_run(tmp_path) as after_crash:
        assert after_crash


def test_delisted_coins_do_not_block_the_slots(monkeypatch):
    def gone(*a):
        raise rk.DataError("delisted")

    monkeypatch.setattr(pp, "hourly", gone)
    old = DAY0 - 900 * rk.DAY
    j = {"runs": [], "trades": [trade(symbol=s, coin=s, day=old, time=old) for s in "VWXYZ"]}
    pp.step(Fake(), j, DAY0 + MIN, ranking)
    assert [t["coin"] for t in j["trades"][5:] if t["kind"] == "signal"] == ["A"]
    assert "NOT SETTLED" in pp.report("Fake", j)


def test_entry_uses_the_ask_side():
    class Lopsided(Fake):
        def book(self, c):
            return [[(99.0, 1e6)], [(101.0, 1), (103.0, 1e6)]]

    row = ranking(None, None, 0)[0][0]
    t = pp.open_trade(Lopsided(), Fake().contracts()[0], row, DAY0, DAY0, 10_000, "signal", "p")
    assert t["entry"] == pytest.approx(1000 / (1 + (1000 - 101) / 103))


def test_bad_data_from_one_exchange_does_not_stop_the_other(tmp_path, monkeypatch, capsys):
    class Bad(Fake):
        name = "Bad"

        def contracts(self):
            raise ValueError("bad number")

    monkeypatch.setattr(pp.rk, "OKX", Bad)
    monkeypatch.setattr(pp.rk, "KuCoin", Fake)
    monkeypatch.setattr(pp.step, "__defaults__", (lambda v, cfg, now: (v.contracts() and ranking(v, cfg, now)[0], {}),))
    assert pp.main(["--dir", str(tmp_path)]) == 1
    assert "ValueError" in capsys.readouterr().err and json.loads((tmp_path / "fake.json").read_text())["runs"]
