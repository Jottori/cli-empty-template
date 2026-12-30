#!/usr/bin/env python3
"""Paper trading journal for the 20-day breakout rule. No orders, no API key.

Run once a day shortly after 00:00 UTC. The rule (variant A of ../research/trend_long/PLAN.md) FAILED its
backtest; the journal checks execution and real costs, it cannot show that the rule makes money.

    python paper.py            # settle open trades, look for new entries
    python paper.py --report   # results so far
"""
import argparse
import contextlib
import json
import math
import os
import random
import statistics as st
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import ranker as rk

HOUR = 3_600_000
START, SLOTS, RISK, MAX_POS, HOLD_DAYS = 10_000.0, 5, 0.01, 0.25, 3
STOP_SIGMA, STOP_SLIP = 2.0, 0.0010  # stop slippage is assumed; it cannot be read from a book afterwards
WINDOW = 2 * HOUR  # after this, today's signal counts as missed: entering later would be chasing
BACKTEST = "backtest: mean +0.024 R, median -0.17 R, 43% winners, sd 1.2 R, 2201 trades"


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def hourly(venue, symbol, start, end):
    """Completed hourly candles with start <= open time < end, as {time: (open, low, close)}."""
    if venue.name == "OKX":
        rows = venue._get("/market/candles", instId=symbol, bar="1H", limit=100, after=end)
        out = {int(r[0]): (float(r[1]), float(r[3]), float(r[4])) for r in rows if r[8] == "1"}
    else:
        rows = venue._get("/kline/query", symbol=symbol, granularity=60, **{"from": start, "to": end})
        out = {int(r[0]): (float(r[1]), float(r[3]), float(r[4])) for r in rows}
    return {t: v for t, v in sorted(out.items()) if start <= t < end}


def settled_funding(venue, symbol, start, end):
    """Funding settlements with start < time <= end."""
    if venue.name == "OKX":
        rows = venue._get("/public/funding-rate-history", instId=symbol, limit=200, after=end + 1)
        ev = [(int(r["fundingTime"]), float(r["realizedRate"])) for r in rows]
    else:
        rows = venue._get("/contract/funding-rates", symbol=symbol, **{"from": start, "to": end}) or []
        ev = [(int(r["timepoint"]), float(r["fundingRate"])) for r in rows]
    return sorted((t, r) for t, r in ev if start < t <= end)


def settle(t, candles, funding, now):
    """Close trade `t` if its stop or time limit was reached. Returns True if closed."""
    due = t["day"] + HOLD_DAYS * rk.DAY  # the third daily close, the entry day being the first
    last, out = t["entry"], None
    for at, (open_, low, close) in candles.items():
        if at + HOUR > min(now, due):
            break
        if low <= t["stop"]:
            first = at <= t["time"]
            out = (at + HOUR, t["stop"] if first else min(t["stop"], open_), "stop")
            break
        last = close
    if out is None and now >= due:
        complete = due - HOUR in candles and len(candles) >= (due - t["time"]) // HOUR
        if not candles or not complete and now < due + rk.DAY:
            raise rk.DataError("hourly candles missing")  # wait a day for them rather than close at a stale price
        out = (due, last, "time" if complete else "time, candles missing")
    if out is None:
        return False
    end, price, reason = out
    slip = STOP_SLIP if reason == "stop" else t["entry_slip"]
    paid = sum(rate * candles.get(at - HOUR, (0, 0, t["entry"]))[2] / t["entry"] for at, rate in funding if at <= end)
    # entry price already contains slippage; fees are charged on both sides
    pnl = price * (1 - slip) / t["entry"] * (1 - t["taker"]) - 1 - t["taker"] - paid
    t.update(status="closed", exit_time=end, exit=price * (1 - slip), reason=reason, funding=paid,
             pnl_pct=pnl, pnl=pnl * t["notional"], r=pnl / t["dist"])
    return True


def open_trade(venue, contract, row, day, now, equity, kind, pair):
    dist = min(STOP_SIGMA * row["daily_vol"], 0.95)
    notional = equity * min(RISK / dist, MAX_POS)
    book = venue.book(contract)
    slip = rk.slippage(book, notional, "buy")
    price = (book[0][0][0] + book[1][0][0]) / 2 * (1 + slip)
    return {"kind": kind, "pair": pair, "coin": row["coin"], "symbol": row["symbol"], "day": day, "time": now, "entry": price,
            "entry_slip": slip, "taker": row["taker"], "stop": price * (1 - dist), "dist": dist, "notional": notional,
            "cost_rank": row["rank"], "status": "open"}


def equity_of(j):
    return START + sum(t["pnl"] for t in j["trades"] if t["kind"] == "signal" and t["status"] == "closed")


def breakout(c, today):
    closes = [c.closes.get(today - k * rk.DAY) for k in range(1, 21)]
    if None in closes:
        raise rk.DataError("daily candles missing")
    return closes[0] >= max(closes)


def step(venue, j, now, ranking=rk.rank):
    """One daily run. Mutates and returns the journal."""
    log = []
    for t in j["trades"]:
        if t["status"] != "open":
            continue
        end = min(now, t["day"] + HOLD_DAYS * rk.DAY)
        try:
            begin = t["time"] - t["time"] % HOUR
            if settle(t, hourly(venue, t["symbol"], begin, end), settled_funding(venue, t["symbol"], t["time"], end), now):
                log.append(f"closed {t['kind']} {t['coin']}: {t['reason']}, {t['r']:+.2f} R")
        except rk.DataError as e:
            log.append(f"could not settle {t['coin']}: {e}; will retry")

    today = now - now % rk.DAY
    if j["runs"] and j["runs"][-1]["day"] == today and j["runs"][-1]["decided"]:
        log.append("entries were already decided today")
        return log
    rows, _ = ranking(venue, rk.Settings(days=HOLD_DAYS, side="long", order=1000), now)
    contracts = {c.symbol: c for c in venue.contracts()}
    fired = []
    for r in rows:  # cheapest first
        c = contracts[r["symbol"]]
        try:
            venue.load_days(c, now, 32)
            if breakout(c, today):
                fired.append(r)
        except rk.DataError as e:
            log.append(f"{r['coin']} not checked: {e}")
    run = {"day": today, "time": now, "decided": True, "signals": [r["coin"] for r in fired], "missed": now - today > WINDOW}
    if j["runs"] and (gap := (today - j["runs"][-1]["day"]) // rk.DAY - 1) > 0:
        run["days_without_run"] = gap
        log.append(f"{gap} day(s) without a run; their signals are lost, not backfilled")
    j["runs"].append(run)
    if run["missed"]:
        log.append(f"signals {run['signals']} MISSED: {(now - today) / HOUR:.1f} h after the close, limit {WINDOW / HOUR:g} h")
        return log
    # a trade past its time limit that cannot be settled (say, a delisted coin) must not block a slot
    held = {t["symbol"] for t in j["trades"] if t["status"] == "open" and t["kind"] == "signal" and now < t["day"] + HOLD_DAYS * rk.DAY}
    equity, rng = equity_of(j), random.Random(f"{venue.name}{today}")
    for r in fired:
        if len(held) >= SLOTS:
            log.append(f"{r['coin']} skipped: all {SLOTS} slots in use")
            continue
        if r["symbol"] in held:
            log.append(f"{r['coin']} skipped: already held")
            continue
        other, pair = rng.choice(rows), f"{today}-{r['symbol']}"
        try:
            both = [open_trade(venue, contracts[x["symbol"]], x, today, now, equity, kind, pair) for x, kind in ((r, "signal"), (other, "control"))]
        except rk.DataError as e:
            log.append(f"{r['coin']} not opened: {e}")
            continue
        j["trades"] += both
        held.add(r["symbol"])
        t = both[0]
        log.append(f"OPEN {t['coin']} at {t['entry']:.6g}, stop {t['stop']:.6g}, {t['notional']:.0f} USDT; control {other['coin']}")
    if not fired:
        log.append("no signal")
    return log


def late(t):
    return time.time() * 1000 > t["day"] + (HOLD_DAYS + 1) * rk.DAY


def report(name, j):
    done = {k: [t for t in j["trades"] if t["kind"] == k and t["status"] == "closed"] for k in ("signal", "control")}
    live = [t for t in j["trades"] if t["kind"] == "signal" and t["status"] == "open"]
    missed = sum(r["missed"] for r in j["runs"]) + sum(r.get("days_without_run", 0) for r in j["runs"])
    lines = [f"{name}: {len(j['runs'])} runs, {missed} days missed, paper equity {equity_of(j):.2f} USDT (start {START:.0f})"]
    lines += [f"  open {t['coin']} since {iso(t['time'])}: entry {t['entry']:.6g}, stop {t['stop']:.6g}"
              + (f", NOT SETTLED since {iso(t['day'] + HOLD_DAYS * rk.DAY)}, not in the results" if late(t) else "") for t in live]
    for kind, ts in done.items():
        if ts:
            r = [t["r"] for t in ts]
            lines.append(f"  {kind:<8}{len(r):>5} closed  mean {st.mean(r):+.3f} R  median {st.median(r):+.3f} R  winners {sum(x > 0 for x in r) / len(r):.0%}"
                         f"  entry slippage {st.mean(t['entry_slip'] for t in ts):.3%}")
    ctrl = {t["pair"]: t["r"] for t in done["control"]}
    diff = [t["r"] - ctrl[t["pair"]] for t in done["signal"] if t["pair"] in ctrl]
    if len(diff) >= 2:
        half = 2 * st.stdev(diff) / math.sqrt(len(diff))
        lines.append(f"  signal minus random coin: {st.mean(diff):+.3f} R, about +-{half:.2f} (overlapping trades make this too narrow)")
    lines.append(f"  {BACKTEST}. Telling +0.024 R from zero needs about 9900 trades; this journal cannot do that.")
    return "\n".join(lines)


def load(path):
    return json.loads(path.read_text()) if path.exists() else {"runs": [], "trades": []}


def save(path, j):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(j, indent=1))
    os.replace(tmp, path)  # never leaves a half-written journal


@contextlib.contextmanager
def only_one_run(folder, stale=1800):
    """Two runs at once would overwrite each other's journal. Yields False if another run is active."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / "run.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime > stale:  # left behind by a crash or power cut
        lock.unlink(missing_ok=True)
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        yield False
        return
    try:
        yield True
    finally:
        lock.unlink(missing_ok=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--venue", choices=["okx", "kucoin", "both"], default="both")
    p.add_argument("--report", action="store_true", help="print results only; no network")
    p.add_argument("--dir", type=Path, default=Path(__file__).parent / "journal")
    a = p.parse_args(argv)
    if a.report:
        return run(a)
    with only_one_run(a.dir) as free:
        if not free:
            print("another run is active; nothing done")
            return 0
        return run(a)


def run(a):
    failed = False
    for cls in {"okx": [rk.OKX], "kucoin": [rk.KuCoin], "both": [rk.OKX, rk.KuCoin]}[a.venue]:
        path = a.dir / f"{cls.name.lower()}.json"
        j = load(path)
        if not a.report:
            now = int(time.time() * 1000)
            print(f"\n{cls.name} {iso(now)} UTC")
            try:
                for line in step(cls(), j, now):
                    print("  " + line)
            except Exception as e:  # unexpected data from one exchange must not stop the other
                print(f"  ERROR {type(e).__name__}: {e}; run again", file=sys.stderr)
                failed = True
            save(path, j)  # settled trades are kept even if the entry part failed
        print(report(cls.name, j))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
