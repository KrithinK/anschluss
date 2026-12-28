"""Train the models for the app and compare them with the ones it uses now.

  python -m ml.final years      which years to learn from, judged on October and November 2026 up to the 23rd
  python -m ml.final train      final models from all days until 23 November 2026, into data/bv/models
  python -m ml.final tables     delay history for the app, into models/
  python -m ml.final week       test rows for 24-30 November, then: python -m ml.final test
"""
import json
import sys
import time
from datetime import date, timedelta

from sklearn.metrics import roc_auc_score  # first: on Windows it brings the OpenMP library that lightgbm needs

import duckdb
import lightgbm as lgb
import numpy as np

from app.features import BASE, CHANGE_EDGES, DELAY_EDGES
from app.features import LIVE as NOW_LIVE
from app.outside import CALENDAR, WEATHER

from ml import DATA
from ml.compare import CANCEL, HISTORY, LIVE, gain
from ml.dataset import CAT, COVERED, D, DAYS, ROOT, SUMS, WINDOW, connect, left_out, one

DEV, TEST = "2026-10-01", "2026-11-24"
STRICT = dict(num_leaves=31, min_child_samples=2000, feature_fraction=.5, lambda_l2=20, learning_rate=.1, max_bin=127, bagging_fraction=.7, bagging_freq=1, num_threads=8, verbose=-1, seed=1)
WEEK = [f"2026-11-{x}" for x in range(24, 31)]


def load(kind, cols, files, where):
    c = duckdb.connect()
    c.execute("set enable_progress_bar=false; set threads=6; set memory_limit='3GB'")
    ok = {"trip": "y is not null", "live": "y is not null and cur is not null", "cancel": "true"}[kind]
    q = c.execute(f"select t::date d, coalesce(y,0)::smallint y, canc::tinyint canc, {','.join(f'\"{x}\"::float \"{x}\"' for x in cols)} from '{files}' where {ok} and {where} order by ride, eva, is_dep, t").fetchnumpy()
    X = np.empty((len(q["y"]), len(cols)), np.float32)
    for i, x in enumerate(cols):
        a = q.pop(x)
        X[:, i] = a.filled(np.nan) if np.ma.isMaskedArray(a) else a
    return X, np.asarray(q["y"]).astype(int), np.asarray(q["canc"]).astype(int), np.asarray(q["d"]).astype("datetime64[D]")


def classes(kind, X, y, canc, cols):
    if kind == "cancel":
        return canc, 2
    edges = CHANGE_EDGES if kind == "live" else DELAY_EDGES
    return np.searchsorted(edges, y - (X[:, cols.index("cur")] if kind == "live" else 0)), len(edges) + 1


def fit(X, cls, val, n, rounds=600):
    p = STRICT | (dict(objective="multiclass", num_class=n) if n > 2 else dict(objective="binary"))
    ds = lgb.Dataset(X[~val], cls[~val], categorical_feature=[0])
    return lgb.train(p, ds, rounds, [lgb.Dataset(X[val], cls[val], reference=ds)], callbacks=[lgb.early_stopping(20, verbose=False)])


def probs(m, X):
    p = m.predict(X, num_threads=8)
    return p if p.ndim == 2 else np.stack([1 - p, p], 1)


def late(kind, p, cur):
    """Chance of 6 minutes or more (or of a cancellation)."""
    if kind == "cancel":
        return p[:, 1]
    if kind == "trip":
        return p[:, np.searchsorted(DELAY_EDGES, 5) + 1:].sum(1)
    e = CHANGE_EDGES
    hi, lo = np.array([*e, e[-1] + 60]), np.array([e[0] - 4, *e])
    return (p * np.clip((hi - (6 - cur[:, None]) + 1) / (hi - lo), 0, 1)).sum(1)


def score(kind, p, X, y, canc, cls, cols):
    real, chance = canc if kind == "cancel" else (y >= 6).astype(int), late(kind, p, X[:, cols.index("cur")] if kind == "live" else None)
    loss = -np.log(np.clip(p[np.arange(len(cls)), cls], 1e-6, 1))
    return loss, f"loss {loss.mean():.4f} AUC {roc_auc_score(real, chance):.4f} Brier {np.mean((chance - real) ** 2):.4f} expected {chance.mean():.3f} real {real.mean():.3f}"


def wanted(kind):
    base = HISTORY + (LIVE if kind == "live" else CANCEL if kind == "cancel" else [])
    return {"live": {"history": base}, "trip": {"history": base, "+ calendar": base + CALENDAR, "+ both": base + WEATHER + CALENDAR},
            "cancel": {"history": base, "+ weather": base + WEATHER}}[kind]


def years(kinds):
    rng = np.random.default_rng(0)
    for kind in kinds:
        sets = wanted(kind)
        cols = max(sets.values(), key=len)
        X, y, canc, d = load(kind, cols, f"{D}/rows/*.parquet", f"t < '{TEST}' and (t >= '{DEV}' or hash(ride, 3) % 2 = 0)")
        cls, n = classes(kind, X, y, canc, cols)
        dev, val = d >= np.datetime64(DEV), d.astype(int) // 14 % 6 == 2
        print(f"{kind}: {(~dev).sum():,} rows to learn from, {dev.sum():,} to test on {len(np.unique(d[dev]))} days", flush=True)
        ref = None
        for start in ("2021-01-01", "2024-01-01", "2025-01-01", "2026-01-01"):
            for name, use in sets.items():
                i, k, t0 = [cols.index(c) for c in use], ~dev & (d >= np.datetime64(start)), time.time()
                m = fit(X[k][:, i], cls[k], val[k], n)
                loss, text = score(kind, probs(m, X[dev][:, i]), X[dev], y[dev], canc[dev], cls[dev], cols)
                ref = loss if ref is None else ref
                print(f"  from {start[:4]} {name:11s} rounds {m.best_iteration:3d} {time.time() - t0:4.0f}s {text} | {gain(ref, loss, d[dev], rng)}", flush=True)


def week():
    """The test week twice: with 28 days of history for the new models, and with 1-23 November, what the current ones know."""
    for folder, window in (("test_new", 28), ("test_now", 23)):
        (D / folder).mkdir(exist_ok=True)
        for x in WEEK:
            one(x, D / folder, "2026-11-23", window, 6)


ROUNDS = {"live": 350, "trip": 115, "cancel": 60}  # a little more than "years" found, because there is twice the data
USE = {"live": HISTORY + LIVE, "trip": HISTORY + WEATHER + CALENDAR, "cancel": HISTORY + CANCEL + WEATHER}


def train(kinds):
    out = DATA / "bv/models"
    out.mkdir(exist_ok=True)
    rng = np.random.default_rng(0)
    for kind in kinds:
        cols, t0 = USE[kind], time.time()
        X, y, canc, d = load(kind, cols, f"{D}/rows/*.parquet", f"t < '{TEST}'")
        cls, n = classes(kind, X, y, canc, cols)
        w = [i for i, c in enumerate(cols) if c in WEATHER]
        if w:  # the app must also work without a forecast
            X[np.ix_(rng.random(len(X)) < .15, w)] = np.nan
        p = STRICT | (dict(objective="multiclass", num_class=n) if n > 2 else dict(objective="binary"))
        m = lgb.train(p, lgb.Dataset(X, cls, categorical_feature=[0], feature_name=cols), ROUNDS[kind])
        m.save_model(out / f"{kind}.txt")
        print(f"{kind}: {len(X):,} stops until {d.max()}, {time.time() - t0:.0f}s, {(out / f'{kind}.txt').stat().st_size / 1e6:.0f} MB", flush=True)


def test(kinds):
    """Once, on the last week of November 2026. Both models get the same stops."""
    rng = np.random.default_rng(0)
    for kind in kinds:
        cols = USE[kind]
        X, y, canc, d = load(kind, cols, f"{D}/test_new/*.parquet", "true")
        cls, _ = classes(kind, X, y, canc, cols)
        m = lgb.Booster(model_file=DATA / f"bv/models/{kind}.txt")
        loss, text = score(kind, probs(m, X), X, y, canc, cls, cols)
        print(f"[{kind}] {len(y):,} stops\n  new              {text}")
        w = [i for i, c in enumerate(cols) if c in WEATHER]
        if w:
            blank = X.copy()
            blank[:, w] = np.nan
            print("  new, no weather ", score(kind, probs(m, blank), blank, y, canc, cls, cols)[1])
        if kind == "cancel":
            i = cols.index("c_train"), cols.index("c_line")
            usual = np.clip(np.where(np.isnan(X[:, i[0]]), np.nan_to_num(X[:, i[1]], nan=.03), X[:, i[0]]), .001, .999)
            print("  usual share only", score(kind, np.stack([1 - usual, usual], 1), X, y, canc, cls, cols)[1])
            continue
        now = NOW_LIVE if kind == "live" else BASE
        N, *_ = load(kind, now, f"{D}/test_now/*.parquet", "true")
        old, text = score(kind, probs(lgb.Booster(model_file=ROOT / f"models/{kind}.txt"), N), N, y, canc, cls, now)
        print(f"  current          {text}\n  new against current: {gain(old, loss, d, rng)}")


def tables(last="2026-11-30"):
    """Delay history of the last 28 days for the app, the same sums the models were trained with."""
    c = connect()
    c.execute("set threads=6; set memory_limit='3GB'")
    first = date.fromisoformat(last) - timedelta(days=WINDOW - 1)
    days = [x for x in (first + timedelta(days=i) for i in range(WINDOW)) if x not in left_out() and (DAYS / f"{x}.parquet").exists()]
    c.execute(f"""create temp table e as select *, eva::varchar station, {CAT} cat, hour(t) h from read_parquet({[f"{DAYS}/{x}.parquet" for x in days]}) semi join '{COVERED}' using(eva)""")
    out = "(s/nullif(n,0))::float m, (l/nullif(n,0))::float l, n::int n"
    for k, by in {"train": "line, num, station, is_dep", "line": "line, station, is_dep", "hour": "cat, station, h", "route": "line"}.items():
        extra = "" if k == "hour" else ", (c/a)::float c"
        stop = ", stop_no::int stop_no" if k == "train" else ""
        c.execute(f"copy (select {by.replace('station', 'station eva')}, {out}{extra}{stop} from (select {by}, {SUMS}{', mode(stop_no) stop_no' if stop else ''} from e group by {by})) to '{ROOT}/models/hist_{k}.parquet' (format parquet, compression zstd)")
        print(k, c.execute(f"select count(*), sum(n) from '{ROOT}/models/hist_{k}.parquet'").fetchone(), flush=True)
    (ROOT / "models/meta.json").write_text(json.dumps({"data_until": str(days[-1]), "trained_until": TEST}))


if __name__ == "__main__":
    {"tables": tables, "years": lambda: years(sys.argv[2:] or ["cancel", "live", "trip"]), "week": week, "train": lambda: train(sys.argv[2:] or ["cancel", "trip", "live"]), "test": lambda: test(sys.argv[2:] or ["cancel", "trip", "live"])}[sys.argv[1]]()
