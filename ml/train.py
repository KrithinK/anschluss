"""Train the two models: before the trip, and live (delay at an earlier stop known).

Both predict a probability for each delay class, so the app can answer
"how likely is 6+ minutes late" and "how likely is this connection".
"""
import json
import sys
import time
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np

from app.features import BASE, CATS, CHANGE_EDGES, DELAY_EDGES, LIVE

ROOT = Path(__file__).resolve().parent.parent
D, M = ROOT / "data", ROOT / "models"
KEYS = {"train": ["line", "num", "eva", "is_dep"], "line": ["line", "eva", "is_dep"],
        "hour": ["cat", "eva", "h"], "route": ["line"]}
SPLIT = "2026-11-24"


def connect():
    c = duckdb.connect()
    c.execute(f"set memory_limit='9GB'; set preserve_insertion_order=false; set temp_directory='{D}/tmp'")
    c.execute(f"""create temp table e as select *, coalesce(nullif(regexp_extract(line,'^[A-Z]+'),''),'?') cat,
      extract(hour from t)::int h, t::date d, least(greatest(y,-5),60) yc, (y>=6)::int late, hash(ride) % 100 r
      from '{D}/events.parquet'""")
    return c


def history(c, where):
    """Per-day sums, so a training row can exclude its own day (no leakage)."""
    for k, cols in KEYS.items():
        ks = ",".join(cols)
        c.execute(f"create or replace temp table day_{k} as select {ks}, d, sum(yc) s, sum(late) l, count(*) n from e where {where} group by {ks}, d")
        c.execute(f"create or replace temp table tot_{k} as select {ks}, sum(s) s, sum(l) l, sum(n) n from day_{k} group by {ks}")


def rows(c, where, own_day, live=False):
    joins, cols = "", {}
    for k, ks in KEYS.items():
        on = ",".join(ks)
        joins += f" left join tot_{k} using({on}) "
        minus = {x: f"tot_{k}.{x}" for x in "sln"}
        if own_day:
            joins += f" left join day_{k} on " + " and ".join(f"day_{k}.{x}=a.{x}" for x in ks) + f" and day_{k}.d=a.d "
            minus = {x: f"(tot_{k}.{x}-coalesce(day_{k}.{x},0))" for x in "sln"}
        cols[f"m_{k}"] = f"({minus['s']}/nullif({minus['n']},0))::float"
        cols[f"l_{k}"] = f"({minus['l']}/nullif({minus['n']},0))::float"
        cols[f"n_{k}"] = f"coalesce({minus['n']},0)::float"
    # line/cat/... are also USING columns, so qualify everything through alias a
    cols |= {"cat": f"coalesce(nullif(list_position({CATS!r},a.cat),0)-1,{len(CATS)})::int", "is_dep": "a.is_dep::int", "stop_no": "a.stop_no::int",
             "minute": "(a.h*60+extract(minute from a.t))::int", "dow": "isodow(a.t)::int"}
    feats = BASE
    if live:
        cols |= {"cur": "a.cur::int", "lead": "a.lead_min::int", "stops_ahead": "(a.stop_no-a.stop0)::int"}
        feats = LIVE
        src = f"""(select x.*, p.y cur, date_diff('minute',p.t,x.t) lead_min, p.stop_no stop0 from (select * from e where {where}) x
          join (select ride, stop_no, max(y) y, max(t) t from e where is_dep=1 and {where} group by all) p
          on p.ride=x.ride and p.stop_no=x.stop_no-(1+hash(x.ride,x.stop_no,x.is_dep)%12))"""
    else:
        src = f"(select * from e where {where})"
    joins = joins.replace("using(", "USING(")
    for k, ks in KEYS.items():
        joins = joins.replace(f"tot_{k} USING({','.join(ks)})", f"tot_{k} on " + " and ".join(f"tot_{k}.{x}=a.{x}" for x in ks))
    df = c.execute(f"select a.y, a.t, a.eva, a.ride, {','.join(f'{cols[f]} AS "{f}"' for f in feats)} from {src} a {joins}").df()
    return df, df[feats].to_numpy(np.float32)


def fit(X, y, Xv, yv, n_class, rounds):
    p = dict(objective="multiclass", num_class=n_class, learning_rate=0.12, num_leaves=63, min_child_samples=200, max_bin=127,
             feature_fraction=0.8, bagging_fraction=0.7, bagging_freq=1, num_threads=7, verbose=-1, seed=1)
    ds = lgb.Dataset(X, y, categorical_feature=[0])
    return lgb.train(p, ds, rounds, [lgb.Dataset(Xv, yv, reference=ds)], callbacks=[lgb.early_stopping(10, verbose=False), lgb.log_evaluation(20)])


def main(kind):
    c = connect()
    sample = f"(cat in ('ICE','IC','EC','ECE','RJ','RJX','NJ','FLX') or r < 9)"
    history(c, f"d < '{SPLIT}'")
    live = kind == "live"
    tr, X = rows(c, f"d < '{SPLIT}' and {sample}", True, live)
    te, Xt = rows(c, f"d >= '{SPLIT}' and {sample}", False, live)
    edges = CHANGE_EDGES if live else DELAY_EDGES
    cls = lambda df: np.searchsorted(edges, df.y - (df.cur if live else 0))
    # early stopping uses the last 2 training days, the test week stays untouched
    v = (tr.t >= "2026-11-22").to_numpy()
    print(kind, "rows", (~v).sum(), v.sum(), len(te), flush=True)
    t = time.time()
    m = fit(X[~v], cls(tr)[~v], X[v], cls(tr)[v], len(edges) + 1, 120)
    print(f"trained in {time.time()-t:.0f}s, rounds {m.best_iteration}", flush=True)
    m.save_model(M / f"{kind}.txt", num_iteration=m.best_iteration)
    te["row"] = range(len(te))
    te.to_parquet(D / f"test_{kind}.parquet")
    np.save(D / f"test_{kind}_p.npy", m.predict(Xt, num_threads=7).astype(np.float32))


def tables():
    """Lookup tables for the app, from all days. Written as one small DuckDB-readable set."""
    c = connect()
    history(c, "true")
    for k, ks in KEYS.items():
        extra, join = "", ""
        if k == "train":
            extra, join = ", stop_no", "left join (select num, line, eva, is_dep, mode(stop_no)::int stop_no from e group by all) using(num, line, eva, is_dep)"
        c.execute(f"copy (select {','.join(ks)}, (s/n)::float m, (l/n)::float l, n::int n{extra} from tot_{k} {join}) to '{M}/hist_{k}.parquet' (format parquet, compression zstd)")
    print({k: c.execute(f"select count(*) from tot_{k}").fetchone()[0] for k in KEYS})
    (M / "meta.json").write_text(json.dumps({"data_until": str(c.execute("select max(d) from e").fetchone()[0]), "trained_until": SPLIT}))


if __name__ == "__main__":
    tables() if sys.argv[1] == "tables" else main(sys.argv[1])
