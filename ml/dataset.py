"""Training rows from the cleaned Bahn-Vorhersage days, each with only what was known before that day.

  python -m ml.dataset      -> data/bv/rows/<day>.parquet, about 5000 stops per day. Finished days are skipped.

History: the 28 days that ended 1 to 14 days earlier, because the app's own tables are not always from yesterday either.
Weather: what was really measured. The app uses the forecast, so expect a little less from it there.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from app.features import CATS, LONG
from app.outside import CALENDAR, CODES, POINTS, WEATHER, Calendar, around, nationwide
from ml import DATA

ROOT = Path(__file__).resolve().parent.parent
D, W = DATA / "bv", DATA / "weather"
DAYS, AGG, ROWS = D / "days", D / "agg", D / "rows"
WINDOW, MIN_DAYS = 28, 14
# Stations in both sources. The archive also has stops abroad, and a Swiss S1 or IC must not count for the German line of that name.
COVERED = D / "covered.parquet"
# Nationwide rail strikes. Nobody can learn "normal" from these days, so they are left out everywhere.
STRIKES = {date.fromisoformat(d) for d in (
    "2021-09-02 2021-09-03 2021-09-04 2021-09-05 2021-09-06 2023-03-26 2023-03-27 2023-04-21 2023-11-15 2023-11-16 2023-12-07 2023-12-08 2024-01-10 2024-01-11 2024-01-12 "
    "2024-01-24 2024-01-25 2024-01-26 2024-01-27 2024-01-28 2024-01-29 2024-03-07 2024-03-08 2024-03-12").split()}
OUTAGE = 12  # ten-minute slots without data. Above this (2 hours) most trains look on time only because nobody was watching.
CAT = "coalesce(nullif(regexp_extract(line,'^[A-Z]+'),''),'?')"
SUMS = "sum(least(greatest(y,-5),60)) s, sum((y>=6)::int) l, count(y) n, sum(canc::int) c, count(*) a"


def connect():
    c = duckdb.connect()
    c.execute("set enable_progress_bar=false; set threads=2; set memory_limit='1100MB'; set preserve_insertion_order=false")
    return c


@lru_cache(1)
def left_out():
    """Strike days and days on which the collector was down."""
    stats = [json.loads(f.read_text()) for f in (D / "stats").glob("*.json")]
    return STRIKES | {date.fromisoformat(s["d"]) for s in stats if s["gaps"] > OUTAGE}


def aggregate(d):
    """Sums of one day per line and station, per type, station and hour, and per line."""
    to = AGG / f"{d}.parquet"
    if not to.exists():
        connect().execute(f"""copy (select case when grouping(cat)=0 then 'hour' when grouping(eva)=0 then 'line' else 'route' end k, line, eva, is_dep, cat, h, {SUMS}
          from (select *, {CAT} cat, hour(t) h from '{DAYS}/{d}.parquet' semi join '{COVERED}' using(eva))
          group by grouping sets ((line, eva, is_dep), (cat, eva, h), (line))) to '{to}.tmp' (format parquet, compression zstd)""")
        Path(f"{to}.tmp").replace(to)


@lru_cache(1)
def weather():
    """Hourly features per weather station as arrays on disk, shared by all workers."""
    z = np.load(W / "hourly.npz")
    return np.datetime64(str(z["start"])), z["pos"], np.load(W / "local.npy", mmap_mode="r"), np.load(W / "country.npy")


def near(a, b):
    """Nearest row of b for each row of a (lat, lon) and the distance in km."""
    scale = np.array([111.2, 71.5])
    out, km = [], []
    for part in np.array_split(a, max(1, len(a) // 500)):
        d = np.linalg.norm((part[:, None] - b[None]) * scale, axis=2)
        out.append(d.argmin(1))
        km.append(d.min(1))
    return np.concatenate(out), np.concatenate(km)


def prepare():
    """Weather arrays, and for every station its weather station and federal state."""
    if not COVERED.exists():
        connect().execute(f"copy (select eva from '{DAYS}/2026-*.parquet' group by 1 having count(distinct t::date)>=10) to '{COVERED}' (format parquet)")
    z = np.load(W / "hourly.npz")
    f = around(z["temp"], z["gust"], z["rain"])
    np.save(W / "local.npy", np.stack([f[k] for k in WEATHER[:7]], -1).astype(np.float32))
    at, _ = near(np.array(POINTS), z["pos"])
    n = nationwide({k: v[at] for k, v in f.items()})
    np.save(W / "country.npy", np.stack([n[k] for k in WEATHER[7:]], -1).astype(np.float32))
    st = connect().execute(f"select eva, median(lat) lat, median(lon) lon from '{D}/stations/*.parquet' group by 1 order by 1").df()
    xy = st[["lat", "lon"]].to_numpy()
    st["ws"], st["ws_km"] = near(xy, z["pos"])
    known = [(s["lat"], s["lon"], CODES[s["ifopt"][3:5]]) for s in json.loads((ROOT / "models/stations.json").read_text()).values() if (s.get("ifopt") or "").startswith("de:") and s["ifopt"][3:5] in CODES]
    i, km = near(xy, np.array([k[:2] for k in known]))
    german = st.eva.between(8000000, 8099999) | (st.eva < 1000000)
    st["state"] = [known[j][2] if g and d < 60 else "" for j, d, g in zip(i, km, german)]
    st.loc[st.ws_km > 60, "ws"] = -1
    st.to_parquet(D / "places.parquet")
    print(len(st), "stations,", (st.state == "").sum(), "outside Germany,", (st.ws < 0).sum(), "without weather")


def one(d, folder=ROWS, known=None, window=WINDOW, more=1):
    """For a test: known = last day of the history, otherwise it varies. more = take more trains."""
    to = folder / f"{d}.parquet"
    day = date.fromisoformat(d)
    lag = (day - date.fromisoformat(known)).days if known else 1 + day.toordinal() * 7919 % 14
    past = [day - timedelta(days=lag + i) for i in range(window)]
    past = [p for p in past if p not in left_out() and (AGG / f"{p}.parquet").exists()]
    if to.exists() or day in left_out() or len(past) < MIN_DAYS:
        return 0
    c = connect()
    lst = lambda folder: "[" + ",".join(f"'{folder}/{p}.parquet'" for p in past) + "]"
    longs = tuple(sorted(LONG))
    # whole trains, so an earlier stop of the same train is there too
    c.execute(f"""create temp table e as select *, {CAT} cat, hour(t) h from '{DAYS}/{d}.parquet' semi join '{COVERED}' using(eva)
      where hash(ride, 7) % 10000 < case when line in {longs} then {800 * more} else {45 * more} end""")
    c.execute(f"""create temp table ht as select line, num, eva, is_dep, {SUMS} from read_parquet({lst(DAYS)}) semi join e using(line, num, eva, is_dep) group by all""")
    c.execute(f"""create temp table hx as select k, line, eva, is_dep, cat, h, sum(s) s, sum(l) l, sum(n) n, sum(c) c, sum(a) a from read_parquet({lst(AGG)}) group by all""")
    r = lambda t, x: f"({t}.{x}/nullif({t}.{'a' if x == 'c' else 'n'},0))::float"
    df = c.execute(f"""select a.ride, a.eva, a.t, a.y, a.canc, a.line, a.num,
        (coalesce(nullif(list_position({CATS!r},a.cat),0)-1,{len(CATS)}))::smallint "cat", a.is_dep, a.stop_no, (a.h*60+minute(a.t))::smallint "minute", isodow(a.t)::tinyint dow,
        {r('ht','s')} m_train, {r('ht','l')} l_train, coalesce(ht.n,0)::float n_train, {r('hl','s')} m_line, {r('hl','l')} l_line, coalesce(hl.n,0)::float n_line,
        {r('hh','s')} m_hour, {r('hh','l')} l_hour, coalesce(hh.n,0)::float n_hour, {r('hr','s')} m_route, {r('hr','l')} l_route,
        {r('ht','c')} c_train, {r('hl','c')} c_line, {r('hr','c')} c_route,
        p.y cur, date_diff('minute',p.t,a.t)::smallint lead, (a.stop_no-p.stop_no)::smallint stops_ahead, pl.ws, pl.state
      from e a
      left join ht on ht.line=a.line and ht.num=a.num and ht.eva=a.eva and ht.is_dep=a.is_dep
      left join hx hl on hl.k='line' and hl.line=a.line and hl.eva=a.eva and hl.is_dep=a.is_dep
      left join hx hh on hh.k='hour' and hh.cat=a.cat and hh.eva=a.eva and hh.h=a.h
      left join hx hr on hr.k='route' and hr.line=a.line
      left join (select ride, stop_no, max(y) y, max(t) t from e where is_dep=1 and y is not null group by all) p
        on p.ride=a.ride and p.stop_no=a.stop_no-(1+hash(a.ride,a.stop_no,a.is_dep)%12)
      left join '{D}/places.parquet' pl on pl.eva=a.eva""").df()
    start, _, local, country = weather()
    utc = df.t.dt.tz_localize("Europe/Berlin", ambiguous=True, nonexistent="shift_forward").dt.tz_convert("UTC").dt.tz_localize(None)
    hour = ((utc.to_numpy() - start) // np.timedelta64(1, "h")).astype(int)
    ws = df.pop("ws").fillna(-1).to_numpy().astype(int)
    seen = hour < local.shape[1]
    w = np.full((len(df), len(WEATHER)), np.nan, np.float32)
    ok = seen & (ws >= 0)
    w[ok, :7] = local[ws[ok], hour[ok]]
    w[seen, 7:] = country[hour[seen]]
    cal = Calendar()
    info = [cal.of(s, x) for s, x in zip(df.pop("state").fillna(""), df.t.dt.date)]
    df = pd.concat([df, pd.DataFrame(w, columns=WEATHER), pd.DataFrame(info, columns=CALENDAR).astype(np.float32)], axis=1)
    df.to_parquet(f"{to}.tmp")
    Path(f"{to}.tmp").replace(to)
    return len(df)


def main(workers=3):
    AGG.mkdir(exist_ok=True)
    ROWS.mkdir(exist_ok=True)
    prepare()
    days = sorted(p.stem for p in DAYS.glob("*.parquet"))
    print(len(days), "days, left out for strikes or outages:", sum(date.fromisoformat(d) in left_out() for d in days), flush=True)
    with ProcessPoolExecutor(workers) as ex:
        list(ex.map(aggregate, days, chunksize=4))
        print(len(days), "days summed", flush=True)
        n = 0
        for i, k in enumerate(ex.map(one, days, chunksize=2), 1):
            n += k
            if i % 100 == 0:
                print(f"{i}/{len(days)}  {n:,} rows", flush=True)
    print(f"{len(list(ROWS.glob('*.parquet')))} days ready, {n:,} new rows")


if __name__ == "__main__":
    sys.exit(main())
