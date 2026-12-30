#!/usr/bin/env python3
"""Rank USDT perpetuals on OKX and KuCoin by how much of the expected move trading costs eat.

    cost ratio = (2 * (taker fee + slippage) + days * expected funding per day) / (daily volatility * sqrt(days))

Lowest is best. It says where trading is cheap relative to movement. It does NOT predict
direction or profit. Public market data only: no API key, no orders. Standard library only.
"""
import argparse
import csv
import http.client
import json
import math
import statistics as st
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DAY = 86_400_000
# Gold tokens and stablecoins that an exchange may class as crypto.
NOT_COINS = {"PAXG", "XAUT", "USDC", "USDE", "FDUSD", "TUSD", "DAI", "USD1", "BUSD", "USDP"}


class DataError(Exception):
    """This contract cannot be ranked; the message says why."""


class Throttle:
    """At most one request every `gap` seconds, across threads."""

    def __init__(self, gap):
        import threading
        self.gap, self.next, self.lock = gap, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(at - now)


def get(url, ok, throttle, tries=4, **query):
    url += "?" + urllib.parse.urlencode(query) if query else ""
    for k in range(tries):
        throttle.wait()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "perp-ranker"})
            with urllib.request.urlopen(req, timeout=20) as r:
                body = json.load(r)
            if str(body.get("code")) == ok:
                return body["data"]
            error = f"{body.get('code')} {body.get('msg')}"
        except urllib.error.HTTPError as e:
            error = f"HTTP {e.code}"
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:  # incl. dropped connections
            error = str(e)
        if k < tries - 1:
            time.sleep(2**k)
    raise DataError(f"request failed: {error}")


@dataclass
class Contract:
    venue: str
    symbol: str
    coin: str
    listed: int  # ms
    size: float  # coins per contract
    volume_24h: float  # USDT, only to choose which contracts to look at
    taker: float
    closes: dict = field(default_factory=dict)  # UTC day start (ms) -> close, complete days only
    turnover: dict = field(default_factory=dict)  # same days, USDT


class OKX:
    name, url = "OKX", "https://www.okx.com/api/v5"
    taker = 0.0005  # regular user, okx.com/en-eu/fees, read 2026-12-29; not in the public API

    def __init__(self, taker=None):
        self.fee, self.t = taker or self.taker, Throttle(0.11)

    def _get(self, path, **q):
        return get(self.url + path, "0", self.t, **q)

    def contracts(self):
        vol = {x["instId"]: float(x["volCcy24h"] or 0) * float(x["last"] or 0) for x in self._get("/market/tickers", instType="SWAP")}
        out = []
        for x in self._get("/public/instruments", instType="SWAP"):
            if (x["settleCcy"], x["ctType"], x["state"], x["ruleType"], x["instCategory"]) == ("USDT", "linear", "live", "normal", "1"):
                listed = max(int(x["listTime"] or 0), int(x.get("contTdSwTime") or 0))
                out.append(Contract(self.name, x["instId"], x["ctValCcy"], listed, float(x["ctVal"]) * float(x["ctMult"]),
                                    vol.get(x["instId"], 0.0), self.fee))
        return out

    def load_days(self, c, now, days):
        for r in self._get("/market/candles", instId=c.symbol, bar="1Dutc", limit=days + 1):
            if r[8] == "1":
                c.closes[int(r[0])], c.turnover[int(r[0])] = float(r[4]), float(r[7])

    def funding(self, c, now):
        rows = self._get("/public/funding-rate-history", instId=c.symbol, limit=200)
        return [(int(r["fundingTime"]), float(r["realizedRate"])) for r in rows]

    def book(self, c):
        b = self._get("/market/books", instId=c.symbol, sz=400)[0]
        return [[(float(p), float(q) * c.size) for p, q, *_ in b[s]] for s in ("bids", "asks")]


class KuCoin:
    name, url = "KuCoin", "https://api-futures.kucoin.com/api/v1"

    def __init__(self, taker=None):
        self.fee, self.t = taker, Throttle(0.06)

    def _get(self, path, **q):
        return get(self.url + path, "200000", self.t, **q)

    def contracts(self):
        out = []
        for x in self._get("/contracts/active"):
            if (x["settleCurrency"], x["isInverse"], x["expireDate"], x["status"], x["assetClass"], x["marketStage"]) == (
                    "USDT", False, None, "Open", "CRYPTO", "NORMAL"):
                coin = "BTC" if x["baseCurrency"] == "XBT" else x["baseCurrency"]
                out.append(Contract(self.name, x["symbol"], coin, int(x["firstOpenDate"]), float(x["multiplier"]),
                                    float(x["turnoverOf24h"] or 0), self.fee or float(x["takerFeeRate"])))
        return out

    def load_days(self, c, now, days):
        today = now - now % DAY
        rows = self._get("/kline/query", symbol=c.symbol, granularity=1440, **{"from": today - days * DAY, "to": now})
        for r in rows:
            if int(r[0]) < today:
                c.closes[int(r[0])], c.turnover[int(r[0])] = float(r[4]), float(r[6])

    def funding(self, c, now):
        rows = []
        for k in (0, 1):  # two windows: hourly funding would not fit in one reply
            end = now - k * 7 * DAY // 2
            rows += self._get("/contract/funding-rates", symbol=c.symbol, **{"from": end - 7 * DAY // 2, "to": end}) or []
        return list({int(r["timepoint"]): float(r["fundingRate"]) for r in rows}.items())

    def book(self, c):
        b = self._get("/level2/depth100", symbol=c.symbol)
        return [[(float(p), float(q) * c.size) for p, q in b[s]] for s in ("bids", "asks")]


def returns(c, now, days):
    """Log returns by day over the last `days` complete UTC days; both days of a pair must exist."""
    today = now - now % DAY
    if today - DAY not in c.closes:
        raise DataError("yesterday's candle is missing")
    out = {}
    for k in range(1, days + 1):
        d = today - k * DAY
        if c.closes.get(d, 0) > 0 and c.closes.get(d - DAY, 0) > 0:
            out[d] = math.log(c.closes[d] / c.closes[d - DAY])
    if len(out) < 0.8 * days:
        raise DataError(f"only {len(out)} of {days} daily returns")
    return out


def median_turnover(c, now, days=30):
    today = now - now % DAY
    return st.median(c.turnover.get(today - k * DAY, 0.0) for k in range(1, days + 1))


def funding_per_day(events, now):
    """Mean daily sum of settled funding over 7 days. Works for any funding interval."""
    recent = [(t, r) for t, r in events if now - 7 * DAY < t <= now]
    if not recent:
        raise DataError("no funding in the last 7 days")
    if min(t for t, _ in recent) > now - 6 * DAY:
        raise DataError("funding history covers less than 6 days")
    return sum(r for _, r in recent) / 7


def slippage(book, notional, action="both"):
    """One-way cost against the mid price of trading `notional` USDT; "both" is the mean of buying and selling."""
    bids, asks = book
    if not bids or not asks or bids[0][0] >= asks[0][0]:
        raise DataError("empty or crossed order book")
    mid, cost = (bids[0][0] + asks[0][0]) / 2, []
    for side in {"both": (bids, asks), "buy": (asks,)}[action]:
        left, coins = notional, 0.0
        for price, qty in side:
            take = min(left, price * qty)
            coins += take / price
            left -= take
            if left <= 1e-9:
                break
        else:
            raise DataError(f"order book too thin for {notional:g} USDT")
        cost.append(abs(notional / coins / mid - 1))
    return sum(cost) / len(cost)


# Share of a negative 7-day mean funding that typically (median) lasts over the next h days. Fitted on Binance
# 2023-24, confirmed on 2025 to June 2026: ../research/binance_ic/funding_decay.py
NEGATIVE_FUNDING_LASTS = [(3, 0.49), (7, 0.45), (14, 0.40)]


def lasting_share(days):
    points = NEGATIVE_FUNDING_LASTS
    if days <= points[0][0]:
        return points[0][1]
    for (d0, k0), (d1, k1) in zip(points, points[1:]):
        if days <= d1:
            return k0 + (k1 - k0) * (days - d0) / (d1 - d0)
    return points[-1][1]


def funding_cost(funding, days, side):
    """Funding per day the position is expected to pay; negative means it receives.

    Only negative funding received by a long is cut. Positive funding showed no gain from a correction, and
    funding we pay stays whole: on average more of it lasts than the median says, with rare very large values.
    """
    if side == "any":
        return abs(funding)
    if side == "short":
        return -funding
    return funding * lasting_share(days) if funding < 0 else funding


def cost_ratio(taker, slip, funding, vol, days, side):
    paid = funding_cost(funding, days, side)
    cost = 2 * (taker + slip) + days * paid
    return cost, cost / (vol * math.sqrt(days))


def correlation(a, b):
    """Rank correlation, so that one crash day shared by two coins does not decide it."""
    days = sorted(a.keys() & b.keys())
    if len(days) < 20:
        return 1.0  # unknown: treat as the same bet
    x, y = [a[d] for d in days], [b[d] for d in days]
    return st.correlation(x, y, method="ranked") if st.pstdev(x) and st.pstdev(y) else 1.0


def pick(rows, rets, n, max_corr):
    """Best n rows, skipping any that moves too closely with one already picked."""
    chosen = []
    for r in rows:
        clash = next((q for q in chosen if correlation(rets[r["symbol"]], rets[q["symbol"]]) > max_corr), None)
        if clash:
            r["note"] = f"moves with {clash['coin']}"
        elif len(chosen) < n:
            chosen.append(r)
            r["pick"] = True
    return chosen


@dataclass
class Settings:
    days: float = 3  # holding period
    order: float = 1000  # USDT, for slippage
    side: str = "any"
    universe: int = 40
    picks: int = 5
    max_corr: float = 0.8
    min_age: int = 90
    risk: float = 0.01  # equity moved by one sigma over the holding period
    max_position: float = 0.25
    max_vol: float = 0.10  # daily; about the top tenth of the 2020-26 top 40. A crash must not look like a bargain.
    scan: int = 120  # contracts by 24h volume whose 30-day median volume is checked
    samples: int = 3  # order book snapshots


def rank(venue, cfg, now=None, pause=2.0):
    """Returns (ranked rows, {symbol: reason} for contracts that could not be ranked)."""
    now = now or int(time.time() * 1000)
    skipped, too_wild, rets = {}, {}, {}
    pool = [c for c in venue.contracts() if c.coin not in NOT_COINS and now - c.listed >= cfg.min_age * DAY]
    pool = sorted(pool, key=lambda c: -c.volume_24h)[: cfg.scan]

    def attempt(work, items):
        def one(c):
            try:
                return c, work(c)
            except DataError as e:
                skipped[c.symbol] = str(e)
        with ThreadPoolExecutor(8) as ex:
            return [x for x in ex.map(one, items) if x]

    loaded = attempt(lambda c: venue.load_days(c, now, 32), pool)
    if len(loaded) < 0.8 * len(pool) or not pool:
        raise RuntimeError(f"{venue.name}: candles for only {len(loaded)} of {len(pool)} contracts, not ranking")
    top = sorted((c for c, _ in loaded), key=lambda c: -median_turnover(c, now))[: cfg.universe]

    books = {c.symbol: [] for c in top}
    for k in range(cfg.samples):
        if k:
            time.sleep(pause)
        for c, s in attempt(lambda c: slippage(venue.book(c), cfg.order), top):
            books[c.symbol].append(s)

    def measure(c):
        r = returns(c, now, 30)
        vol = st.stdev(r.values())
        if not vol > 0:
            raise DataError("price did not move")
        if vol > cfg.max_vol:
            too_wild[c.symbol] = f"daily volatility {vol:.0%} (largest day {math.expm1(max(r.values(), key=abs)):+.0%})"
            return None
        if len(books[c.symbol]) < cfg.samples:
            raise DataError(skipped.get(c.symbol, "order book unavailable"))
        slip, fund = st.median(books[c.symbol]), funding_per_day(venue.funding(c, now), now)
        cost, ratio = cost_ratio(c.taker, slip, fund, vol, cfg.days, cfg.side)
        rets[c.symbol] = r
        return {"venue": c.venue, "symbol": c.symbol, "coin": c.coin, "cost_ratio": ratio, "cost": cost, "taker": c.taker,
                "slippage": slip, "funding_per_day": fund,
                "expected_funding_cost": funding_cost(fund, cfg.days, cfg.side), "daily_vol": vol, "median_turnover": median_turnover(c, now),
                "position": min(cfg.risk / (vol * math.sqrt(cfg.days)), cfg.max_position), "pick": False, "note": ""}

    rows = sorted((r for _, r in attempt(measure, top) if r), key=lambda r: r["cost_ratio"])
    if len(rows) + len(too_wild) < 0.8 * len(top) or not rows:
        raise RuntimeError(f"{venue.name}: only {len(rows)} of {len(top)} contracts usable, not ranking: {skipped}")
    pick(rows, rets, cfg.picks, cfg.max_corr)
    for k, r in enumerate(rows, 1):
        r["rank"] = k
    return rows, skipped | too_wild


def show(rows, n):
    print(f"{'#':>3} {'':1} {'coin':<10}{'cost/move':>10}{'cost':>8}{'slip':>8}{'fund/day':>10}{'exp.pay':>9}{'vol/day':>9}{'volume M$':>11}{'size':>7}  note")
    for r in rows:
        if r["rank"] <= n or r["pick"]:
            print(f"{r['rank']:>3} {'*' if r['pick'] else '':1} {r['coin']:<10}{r['cost_ratio']:>10.2%}{r['cost']:>8.3%}{r['slippage']:>8.3%}"
                  f"{r['funding_per_day']:>10.3%}{r['expected_funding_cost']:>9.3%}{r['daily_vol']:>9.2%}{r['median_turnover'] / 1e6:>11.1f}{r['position']:>7.1%}  {r['note']}")


def main(argv=None):
    d = Settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--venue", choices=["okx", "kucoin", "both"], default="both")
    p.add_argument("--days", type=float, default=d.days, help="holding period in days (default 3)")
    p.add_argument("--order", type=float, default=d.order, help="order size in USDT, for slippage (default 1000)")
    p.add_argument("--side", choices=["any", "long", "short"], default=d.side, help="signed funding if you know the direction")
    p.add_argument("--picks", type=int, default=d.picks)
    p.add_argument("--max-corr", type=float, default=d.max_corr)
    p.add_argument("--max-vol", type=float, default=d.max_vol, help="exclude coins above this daily volatility (default 0.10)")
    p.add_argument("--taker", type=float, help="your own taker fee as a fraction, e.g. 0.0005; needs a single --venue")
    p.add_argument("--show", type=int, default=15)
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "output")
    a = p.parse_args(argv)
    if a.days <= 0 or a.order <= 0 or (a.taker is not None and (a.venue == "both" or not 0 < a.taker < 0.01)):
        p.error("--days and --order must be positive; --taker needs one venue and a fraction below 0.01")
    cfg = Settings(days=a.days, order=a.order, side=a.side, picks=a.picks, max_corr=a.max_corr, max_vol=a.max_vol)
    a.out.mkdir(parents=True, exist_ok=True)
    failed = False
    for cls in {"okx": [OKX], "kucoin": [KuCoin], "both": [OKX, KuCoin]}[a.venue]:
        when = datetime.now(timezone.utc)
        try:
            rows, skipped = rank(cls(a.taker), cfg)
        except (RuntimeError, DataError) as e:
            print(f"{cls.name}: ERROR {e}", file=sys.stderr)
            failed = True
            continue
        print(f"\n{cls.name}  {when:%Y-%m-%d %H:%M} UTC  {cfg.days:g} days, {cfg.order:g} USDT, side: {cfg.side}   (* = pick)")
        show(rows, a.show)
        if skipped:
            print("skipped:", "; ".join(f"{k}: {v}" for k, v in sorted(skipped.items())))
        base = a.out / cls.name.lower()
        base.with_suffix(".json").write_text(json.dumps({"time": when.isoformat(timespec="seconds"), "settings": asdict(cfg),
                                                         "warning": "Cost ranking only. Not a forecast of direction or profit.",
                                                         "rows": rows, "skipped": skipped}, indent=1))
        with open(base.with_suffix(".csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["rank", *(k for k in rows[0] if k != "rank")])
            w.writeheader()
            w.writerows(rows)
    print("\nCheap to trade is not the same as profitable: this list gives no direction.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
