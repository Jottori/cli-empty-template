"""Daily lows and first-hour candles missing from ../binance_ic/data. Same source, same end date."""
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "binance_ic"))
import download as base  # noqa: E402
import measure as m  # noqa: E402


def first_hours():
    """Close of the 00:00 candle and the low of the other 23 hours, on every entry day."""
    import csv, io, urllib.parse, zipfile
    from concurrent.futures import ThreadPoolExecutor
    import pandas as pd
    import trend as tr

    mk = tr.load()
    need = {}
    for rule in tr.RULES.values():
        for x in tr.select(mk, rule):
            day = mk.days[x.first]
            need.setdefault((mk.names[x.coin].split("#")[0], day.strftime("%Y-%m")), set()).add(day)

    def one(item):
        (symbol, month), days = item
        blob = base.get(base.BASE + urllib.parse.quote(f"{base.ROOT}klines/{symbol}/1h/{symbol}-1h-{month}.zip"))
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            rows = [r for r in csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]))) if r and r[0].isdigit()]
        found = {}
        for day in days:
            t0 = int(day.timestamp() * 1000)
            hours = {(int(r[0]) - t0) // 3600000: r for r in rows if 0 <= int(r[0]) - t0 < 86400000}
            if len(hours) == 24:
                found[day, symbol] = (float(hours[0][4]), min(float(hours[h][3]) for h in range(1, 24)))
        return found

    with ThreadPoolExecutor(32) as ex:
        out = {k: v for part in ex.map(one, need.items()) for k, v in part.items()}
    pd.to_pickle(out, HERE / "data/first_hour.pkl")
    print("first hour:", len(out), "of", sum(map(len, need.values())), "entry days")


if __name__ == "__main__":
    base.OUT = HERE / "data"
    base.OUT.mkdir(exist_ok=True)
    close, qvol, _ = m.load()
    member = m.universe(close, qvol)
    symbols = sorted({c.split("#")[0] for c in member.columns[member.any()]})
    base.fetch("klines", symbols, {"time": 0, "low": 3})
    first_hours()
