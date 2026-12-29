"""Which outside information really helps? Trains the same model with different inputs and tests all on the same unseen weeks.

  python -m ml.compare trip      (or: live, cancel)

Uses the archive years only. Trains on 40 % of the trains to save time, but tests on every stop of the unseen weeks.
Differences are checked by drawing whole days again and again: a storm day counts once, not ten thousand times.
"""
import sys
import time

from sklearn.metrics import roc_auc_score  # first: on Windows it brings the OpenMP library that lightgbm needs

import duckdb
import lightgbm as lgb
import numpy as np

from app.features import BASE, CHANGE_EDGES, DELAY_EDGES
from app.outside import CALENDAR, WEATHER
from ml import DATA

ROWS = DATA / "bv/rows"
HISTORY = BASE + ["l_train"]
CANCEL = ["c_train", "c_line", "c_route"]
LIVE = ["cur", "lead", "stops_ahead"]
WINTER = ("2025-01-08", "2025-02-20")  # held out as well, or the test would be autumn only
AUTUMN, END = "2025-10-01", "2026-01-01"
SHARE, THREADS = 40, 6


def load(kind, cols):
    c = duckdb.connect()
    c.execute("set enable_progress_bar=false; set threads=4; set memory_limit='2500MB'")
    where = {"trip": "y is not null", "live": "y is not null and cur is not null", "cancel": "true"}[kind]
    few = f"(hash(ride, 3) % 100 < {SHARE} or t::date between '{WINTER[0]}' and '{WINTER[1]}' or t >= '{AUTUMN}')"
    q = c.execute(f"select t::date d, eva, coalesce(y,0) y, canc::int canc, {','.join(f'\"{x}\"::float \"{x}\"' for x in cols)} from '{ROWS}/*.parquet' where {where} and {few} and t < '{END}'").fetchnumpy()
    X = np.empty((len(q["y"]), len(cols)), np.float32)
    for i, x in enumerate(cols):
        a = q.pop(x)
        X[:, i] = a.filled(np.nan) if np.ma.isMaskedArray(a) else a
    return X, np.asarray(q["y"]), np.asarray(q["canc"]), np.asarray(q["d"]).astype("datetime64[D]")


def split(d):
    end = d.max()
    if d.min() > end - np.timedelta64(200, "D"):  # only a few months: the last fifth is the test, for trying things out
        a, b = np.quantile(d.astype(int), [.65, .8]).astype(int)
        x = d.astype(int)
        return x < a, (x >= a) & (x < b), x < 0, x >= b
    winter = (d >= np.datetime64(WINTER[0])) & (d <= np.datetime64(WINTER[1]))
    autumn = d >= np.datetime64(AUTUMN)
    # stop training by the 30 days with data before that: in September 2025 the collector was down
    val = ~(winter | autumn)
    val &= d >= np.unique(d[val])[-30]
    return ~(winter | autumn | val), val, winter, autumn


def fit(X, y, Xv, yv, n, rounds=250, threads=THREADS):
    p = dict(learning_rate=.1, num_leaves=63, min_child_samples=100, max_bin=127, feature_fraction=.7, bagging_fraction=.7, bagging_freq=1, num_threads=threads, verbose=-1, seed=1)
    p |= dict(objective="multiclass", num_class=n) if n > 2 else dict(objective="binary")
    ds = lgb.Dataset(X, y, categorical_feature=[0])
    return lgb.train(p, ds, rounds, [lgb.Dataset(Xv, yv, reference=ds)], callbacks=[lgb.early_stopping(10, verbose=False)])


def daily(loss, d):
    days, i = np.unique(d, return_inverse=True)
    return np.bincount(i, loss), np.bincount(i)


def gain(base, new, d, rng):
    """Improvement of the mean loss in percent with a 95 % range over days."""
    b, n = daily(base, d)
    a, _ = daily(new, d)
    k = rng.integers(0, len(n), (2000, len(n)))
    g = 100 * (1 - a[k].sum(1) / b[k].sum(1))
    return f"{100*(1-a.sum()/b.sum()):+.2f}% [{np.quantile(g,.025):+.2f}, {np.quantile(g,.975):+.2f}]"


def main(kind):
    base = HISTORY + (LIVE if kind == "live" else CANCEL if kind == "cancel" else [])
    cols = base + ([] if kind == "cancel" else CANCEL) + WEATHER + CALENDAR
    X, y, canc, d = load(kind, cols)
    tr, va, winter, autumn = split(d)
    edges = CHANGE_EDGES if kind == "live" else DELAY_EDGES
    cls = canc if kind == "cancel" else np.searchsorted(edges, y - (X[:, cols.index("cur")] if kind == "live" else 0))
    n = 2 if kind == "cancel" else len(edges) + 1
    print(f"{kind}: {len(y):,} rows, train {tr.sum():,} on {len(np.unique(d[tr]))} days, test winter {winter.sum():,} autumn {autumn.sum():,}", flush=True)
    late = canc if kind == "cancel" else (y >= 6).astype(int)
    sets = {"history": base, "+ weather": base + WEATHER, "+ calendar": base + CALENDAR, "+ both": base + WEATHER + CALENDAR}
    if kind != "cancel":
        sets["+ both + cancellations"] = cols
    ref, rng = {}, np.random.default_rng(0)
    for name, use in sets.items():
        i, t0 = [cols.index(c) for c in use], time.time()
        m = fit(X[tr][:, i], cls[tr], X[va][:, i], cls[va], n)
        out = f"{name:24s} rounds {m.best_iteration:3d} {time.time()-t0:4.0f}s"
        for part, k in (("winter", winter), ("autumn", autumn)):
            if not k.any():
                continue
            p = m.predict(X[k][:, i], num_threads=THREADS)
            p = np.stack([1 - p, p], 1) if n == 2 else p
            loss = -np.log(np.clip(p[np.arange(k.sum()), cls[k]], 1e-6, 1))
            if kind == "cancel":
                late_p = p[:, 1]
            elif kind == "trip":
                late_p = p[:, np.searchsorted(edges, 5) + 1:].sum(1)
            else:
                hi, lo = np.array([*edges, edges[-1] + 60]), np.array([edges[0] - 4, *edges])
                need = 6 - X[k][:, cols.index("cur")][:, None]
                late_p = (p * np.clip((hi - need + 1) / (hi - lo), 0, 1)).sum(1)  # share of each class at 6 minutes or more
            ref.setdefault(part, loss)
            out += f" | {part} loss {loss.mean():.4f} {gain(ref[part], loss, d[k], rng):28s} AUC {roc_auc_score(late[k], late_p):.4f} Brier {np.mean((late_p-late[k])**2):.4f}"
        print(out, flush=True)
        if name.startswith("+ both"):
            g = m.feature_importance("gain")
            print("   weight:", ", ".join(f"{use[j]} {g[j]/g.sum():.1%}" for j in np.argsort(-g)[:22]), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
