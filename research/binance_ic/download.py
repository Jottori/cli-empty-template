"""Download public Binance USD-M daily klines and funding, delisted contracts included.

Source: data.binance.vision (no API key). Months after RESEARCH_END are never
requested, so the holdout stays unseen.
"""
import csv
import io
import re
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

RESEARCH_END = "2026-06"
LIST = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
BASE = "https://data.binance.vision/"
ROOT = "data/futures/um/monthly/"
OUT = Path(__file__).parent / "data"


def get(url, tries=5):
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(2**k)


def listing(prefix, folders):
    out, marker = [], ""
    pat = r"<CommonPrefixes><Prefix>([^<]+)</Prefix>" if folders else r"<Key>([^<]+\.zip)</Key>"
    while True:
        query = {"prefix": prefix, "marker": marker}
        if folders:
            query["delimiter"] = "/"
        text = get(LIST + "?" + urllib.parse.urlencode(query)).decode()
        out += re.findall(pat, text)
        if "<IsTruncated>true" not in text:
            return out
        nxt = re.search(r"<NextMarker>([^<]+)<", text)
        marker = nxt[1] if nxt else re.findall(r"<Key>([^<]+)</Key>", text)[-1]


def read_zip(key):
    with zipfile.ZipFile(io.BytesIO(get(BASE + urllib.parse.quote(key)))) as z:
        rows = list(csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]))))
    return [r for r in rows if r and r[0].isdigit()]  # older files have no header


def keys_for(kind, symbol):
    tail = "/1d/" if kind == "klines" else "/"
    return [k for k in listing(f"{ROOT}{kind}/{symbol}{tail}", False) if k[-11:-4] <= RESEARCH_END]


def fetch(kind, symbols, columns):
    def one(job):
        symbol, key = job
        return [(symbol, *(float(r[i]) for i in columns.values())) for r in read_zip(key)]

    with ThreadPoolExecutor(32) as ex:
        per_symbol = list(ex.map(lambda s: keys_for(kind, s), symbols))
        jobs = [(s, k) for s, ks in zip(symbols, per_symbol) for k in ks]
        print(kind, len(jobs), "files", flush=True)
        rows = [r for part in ex.map(one, jobs) for r in part]
    frame = pd.DataFrame(rows, columns=["symbol", *columns])
    frame.to_pickle(OUT / f"{kind}.pkl")
    print(kind, frame.shape, frame.symbol.nunique(), "symbols", flush=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    names = [p.rstrip("/").split("/")[-1] for p in listing(ROOT + "klines/", True)]
    symbols = [s for s in names if s.endswith(("USDT", "USDT_SETTLED"))]
    print(len(symbols), "USDT perpetual symbols")
    fetch("klines", symbols, {"time": 0, "open": 1, "close": 4, "qvol": 7})
    fetch("fundingRate", symbols, {"time": 0, "rate": 2})
