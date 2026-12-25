"""Check the models on the untouched last week (24-30 Nov 2026)."""
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from app.features import CHANGE_EDGES, DELAY_EDGES
from app.predictor import GRID, class_to_minutes, p_connection, shift

D = Path(__file__).resolve().parent.parent / "data"


def calib(p, y):
    b = np.clip((p * 5).astype(int), 0, 4)
    return "  ".join(f"{p[b==i].mean():.0%}->{y[b==i].mean():.0%}" for i in range(5) if (b == i).sum() > 200)


def dists(kind, df, P, idx):
    e, low = (CHANGE_EDGES, -14) if kind == "live" else (DELAY_EDGES, -3)
    out = np.stack([class_to_minutes(P[i], e, low) for i in idx])
    if kind == "live":
        out = np.stack([shift(o, c) for o, c in zip(out, df.cur.to_numpy()[idx])])
    return out


def main():
    rng = np.random.default_rng(0)
    for kind in ("trip", "live"):
        df, P = pd.read_parquet(D / f"test_{kind}.parquet"), np.load(D / f"test_{kind}_p.npy")
        idx = rng.choice(len(df), min(120_000, len(df)), replace=False)
        ds, y = dists(kind, df, P, idx), df.y.to_numpy()[idx]
        med = GRID[(np.cumsum(ds, 1) >= .5).argmax(1)]
        p6, late = ds[:, GRID >= 6].sum(1), y >= 6
        base = df.cur.to_numpy()[idx] if kind == "live" else np.zeros(len(y))
        lg = df.cat.to_numpy()[idx] < 10
        print(f"[{kind}] n={len(y)}  MAE {np.abs(med-y).mean():.2f} (baseline {np.abs(base-y).mean():.2f})  long-distance {np.abs(med-y)[lg].mean():.2f} ({np.abs(base-y)[lg].mean():.2f})  regional {np.abs(med-y)[~lg].mean():.2f} ({np.abs(base-y)[~lg].mean():.2f})")
        print(f"   6+ min late: AUC {roc_auc_score(late,p6):.3f}  Brier {np.mean((p6-late)**2):.4f} (base rate {late.mean()*(1-late.mean()):.4f})  predicted->actual {calib(p6,late)}")

    # Connections: real pairs of trains at the same station, 3-20 min apart
    df, P = pd.read_parquet(D / "test_trip.parquet"), np.load(D / "test_trip_p.npy")
    c = duckdb.connect()
    c.register("t", df[["row", "eva", "t", "y", "is_dep", "ride", "cat"]])
    pairs = c.execute("""select a.row ra, b.row rb, date_diff('minute',a.t,b.t) gap, a.y ya, b.y yb from t a join t b
      on a.eva=b.eva and a.is_dep=0 and b.is_dep=1 and a.ride<>b.ride and b.t between a.t + interval 5 minute and a.t + interval 20 minute
      where a.cat<10 or b.cat<10 using sample 60000 rows (reservoir, 1)""").df()
    A, B = dists("trip", df, P, pairs.ra.to_numpy()), dists("trip", df, P, pairs.rb.to_numpy())
    walk = 3
    p = np.array([p_connection(a, b, g - walk) for a, b, g in zip(A, B, pairs.gap)])
    ok = (pairs.ya + walk <= pairs.yb + pairs.gap).to_numpy()
    print(f"[connections, {walk} min walk] n={len(p)}  made {ok.mean():.1%}, predicted {p.mean():.1%}  AUC {roc_auc_score(ok,p):.3f}  predicted->actual {calib(p,ok)}")


if __name__ == "__main__":
    main()
