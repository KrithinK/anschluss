"""Fetch piebro's monthly files (deutsche-bahn-data, CC BY 4.0), the only public source for the months after the Bahn-Vorhersage archive.

  python -m ml.piebro 2025-10 2026-11      about 900 MB per month into data/stops and data/change, then daily files like
                                           those of ml.clean into data/bv/days. Finished files are skipped.
Months the archive has too go into data/pb instead, to compare both sources.

A delay counts only if the feed was read again after the train had left. Otherwise it is an old forecast, common from mid-2026.
"""
import json
import shutil
import sys
import time

import duckdb
import httpx

from app.features import LONG
from ml import DATA

SITE = "https://huggingface.co/datasets/piebro/deutsche-bahn-data/resolve/main/"
ARCHIVE_END = "2025-12"
FOLDERS = {"stops": "monthly_processed_data", "change": "monthly_processed_data_change"}


def months(a, b):
    y, m = map(int, a.split("-"))
    while f"{y}-{m:02d}" <= b:
        yield f"{y}-{m:02d}"
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def fetch(c, url, to, tries=6):
    """Goes on where it stopped when the connection breaks."""
    part = to.with_suffix(".part")
    for i in range(tries):
        have = part.stat().st_size if part.exists() else 0
        try:
            with c.stream("GET", url, headers={"Range": f"bytes={have}-"} if have else {}) as r:
                r.raise_for_status()
                left = int(r.headers["content-length"])
                have = have if r.status_code == 206 else 0
                with open(part, "ab" if have else "wb") as f:
                    for b in r.iter_bytes(1 << 20):
                        f.write(b)
            if part.stat().st_size == have + left:
                part.replace(to)
                return
        except httpx.HTTPError as e:
            print(to.name, "try", i + 1, type(e).__name__, flush=True)
            time.sleep(2 ** i)
    raise SystemExit(f"{to} could not be downloaded")


def convert(m):
    """One month into daily files with the columns of ml.clean, and the same statistics per day."""
    done, tmp = DATA / f"pb/{m}.done", DATA / f"pb/tmp-{m}"
    if done.exists():
        return
    out = DATA / ("bv" if m > ARCHIVE_END else "pb")
    for x in (out / "days", out / "stats", tmp):
        x.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect()
    c.execute(f"set enable_progress_bar=false; set threads=3; set memory_limit='3GB'; set preserve_insertion_order=false; set TimeZone='UTC'; set temp_directory='{tmp}'")
    c.execute(f"""create temp table seen as select id, max(timezone('Europe/Berlin', snapshot_timestamp::timestamp at time zone 'UTC')) seen
      from '{DATA}/change/data-{m}.parquet' group by 1""")
    c.execute(f"""create temp table s as select distinct on (p.id) (hash(train_line_ride_id, split_part(p.id,'-',-2))>>1)::bigint ride, eva::int eva, train_line_station_num::smallint stop_no,
        ltrim(train_number,'0') num, case when upper(train_type) in {tuple(sorted(LONG))} or coalesce(line_number,'')='' then upper(train_type)
          when regexp_matches(line_number,'^[A-Za-z]') then upper(replace(line_number,' ','')) else upper(train_type)||line_number end line,
        arrival_planned_time::timestamp ap, departure_planned_time::timestamp dp, arrival_change_time::timestamp ac, departure_change_time::timestamp dc,
        coalesce(arrival_is_canceled,false) ax, coalesce(departure_is_canceled,false) dx, seen
      from '{DATA}/stops/data-{m}.parquet' p join seen using(id) where train_type<>'Bus' and not is_additional_stop""")
    c.execute("""create temp table e as select *, t::date d from (
        select ride, eva, stop_no, num, line, 0::tinyint is_dep, ap t, case when not ax and seen>=ac then date_diff('minute',ap,ac) end y, ax canc from s where ap is not null
        union all select ride, eva, stop_no, num, line, 1::tinyint, dp, case when not dx and seen>=dc then date_diff('minute',dp,dc) end, dx from s where dp is not null)""")
    total = dict(c.execute("select d, count(*) from e group by 1").fetchall())
    c.execute("delete from e where not canc and (y is null or y not between -20 and 300)")
    for d, n, canc, mean, late in c.execute("select d, count(*), avg(canc::int), avg(y), avg((y>=6)::int) from e group by 1 order by 1").fetchall():
        if str(d)[:7] != m:
            continue
        c.execute(f"""copy (select ride, eva, stop_no, num, line, is_dep, t, y::smallint y, canc, null::int km from e where d='{d}' order by line, num, ride, stop_no, is_dep)
          to '{out}/days/{d}.parquet' (format parquet, compression zstd)""")
        (out / f"stats/{d}.json").write_text(json.dumps({"d": str(d), "n": n, "canc": canc, "mean": mean, "late": late, "confirmed": n / total[d], "gaps": 0 if n / total[d] > .75 else 108}))
    c.close()
    shutil.rmtree(tmp, ignore_errors=True)
    done.touch()


def main(first, last):
    with httpx.Client(follow_redirects=True, timeout=60, headers={"Accept-Encoding": "identity"}) as c:
        for m in months(first, last):
            for folder, source in FOLDERS.items():
                to = DATA / folder / f"data-{m}.parquet"
                to.parent.mkdir(parents=True, exist_ok=True)
                if not to.exists():
                    fetch(c, f"{SITE}{source}/data-{m}.parquet", to)
            convert(m)
            print(m, "ready", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:3])
