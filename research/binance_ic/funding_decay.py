"""How much of a coin's 7-day mean funding is still there over the next h days?

Fitted on 2023-24, checked on 2025 to June 2026 (Binance, top 40). Funding in % per day.
"""
import numpy as np
import pandas as pd

import measure as m

BINS = [-np.inf, -0.10, -0.04, -0.01, 0, 0.02, 0.05, 0.10, np.inf]


def panel(h):
    close, qvol, fund = m.load()
    top = m.universe(close, qvol)
    fund = fund.where(close.notna()) * 100
    past = fund.rolling(7, min_periods=7).mean().where(top)
    ahead = fund[::-1].rolling(h, min_periods=h).mean()[::-1].shift(-1)
    d = pd.DataFrame({"past": past.stack(), "next": ahead.stack()}).dropna()
    return d, d.index.get_level_values(0)


def main():
    rows, scores = [], []
    for h in (1, 2, 3, 7, 14):
        d, day = panel(h)
        train, test = d[(day >= "2023") & (day < "2025")], d[day >= "2025"]
        for name, part in (("train", train), ("test", test)):
            g = part.groupby(pd.cut(part.past, BINS))
            t = pd.DataFrame({"n": g.size(), "past_mean": g.past.mean(), "median_ratio": g.apply(lambda x: (x.next / x.past).median()),
                              "mean_ratio": g.next.mean() / g.past.mean()})
            rows.append(t.assign(h=h, sample=name))
        k = {s: np.median((x.next / x.past)) for s, x in (("neg", train[train.past <= -0.01]), ("pos", train[train.past >= 0.01]))}
        guess = test.past * np.where(test.past < 0, k["neg"], k["pos"])
        for label, sel in (("all", test.past.notna()), ("neg", test.past <= -0.01), ("pos", test.past >= 0.01)):
            x = test[sel]
            scores.append({"h": h, "group": label, "k_neg": k["neg"], "k_pos": k["pos"], "n": len(x),
                           "MAE_unchanged": (x.next - x.past).abs().mean(), "MAE_scaled": (x.next - guess[sel]).abs().mean(),
                           "bias_unchanged": (x.past - x.next).mean(), "bias_scaled": (guess[sel] - x.next).mean(),
                           "median_test_ratio": (x.next / x.past).median(), "mean_test_ratio": x.next.mean() / x.past.mean()})
    pd.set_option("display.width", 220, "display.max_rows", 200)
    table, score = pd.concat(rows), pd.DataFrame(scores)
    score.round(4).to_csv(m.HERE / "results/funding_decay.csv", index=False)
    print(table[table.h.isin([2, 7])].round(3).to_string(), "\n", score.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
