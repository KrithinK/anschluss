"""Turn the Bahn-Vorhersage archive (one tar per year, one file per day) into small daily files.

  python -m ml.clean data/bv/raw/*.tar      days that are done are skipped, so it can be run again and again

Kept: the final time of every stop, and whether it was cancelled. Left out:
- buses and operational stops
- operators without live data on that day. They show exactly 0 minutes everywhere, which looks perfectly on time.
Since late 2023 a row is only written when something changes, so a last update long before the event is normal.
"""
import json
import os
import shutil
import sys
import tarfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb

from app.features import LONG
from ml import DATA

D = DATA / "bv"
DAYS = D / "days"


def shared(path, flags):
    """Windows: open a file without locking it, or the browser cannot rename its download when it is done."""
    import ctypes
    import msvcrt
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    h = k.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)  # read, share everything, must exist
    if h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return msvcrt.open_osfhandle(h, os.O_RDONLY)


def read(path):
    return open(path, "rb", opener=shared if sys.platform == "win32" else None)


def day(job):
    tar, name, offset, size = job
    d = name.removesuffix(".parquet")
    tmp, c = D / f"tmp/{os.getpid()}.parquet", None
    try:
        with read(tar) as src, open(tmp, "wb") as dst:
            src.seek(offset)
            left = size
            while left and (b := src.read(min(left, 1 << 22))):
                dst.write(b)
                left -= len(b)
        c = duckdb.connect()
        c.execute("set enable_progress_bar=false; set threads=2; set memory_limit='900MB'; set preserve_insertion_order=false; set TimeZone='Europe/Berlin'")
        c.execute(f"set temp_directory='{D}/tmp/{os.getpid()}'")
        c.execute(f"""create temp table s as select trip_id ride, stop_id::int eva, stop_sequence::smallint stop_no, ltrim(number,'0') num, coalesce(operator,'') op,
            case when upper(category) in {tuple(sorted(LONG))} or coalesce(line,'')='' then upper(category)
                 when regexp_matches(line,'^[A-Za-z]') then upper(replace(line,' ','')) else upper(category)||line end line,
            (not is_arrival)::tinyint is_dep, time_schedule::timestamp t, (delay/60)::int y, is_cancelled canc, (distance_traveled/1000)::int km
          from '{tmp}' where is_final and not is_betriebshalt and category<>'Bus' and time_schedule is not null and stop_id is not null""")
        c.execute("""create temp table dead as select op from s where not canc group by 1 having avg((y=0)::int)>.995 and count(*)>100""")
        c.execute(f"""copy (select ride, eva, stop_no, num, line, is_dep, t, (case when not canc and y between -20 and 300 then y end)::smallint y, canc, km
          from s where op not in (from dead) order by line, num, ride, stop_no, is_dep) to '{D}/tmp/{d}' (format parquet, compression zstd)""")
        # ten-minute slots of the day (5 to 23 h) in which the collector wrote nothing: outages
        gaps = c.execute(f"""select 108-count(distinct time_bucket(interval 10 minute, update_timestamp::timestamp)) from '{tmp}'
          where update_timestamp::timestamp >= '{d}'::timestamp + interval 5 hour and update_timestamp::timestamp < '{d}'::timestamp + interval 23 hour""").fetchone()[0]
        n, canc, mean, late, dead = c.execute("select count(*), avg(canc::int), avg(y) filter (not canc), avg((y>=6)::int) filter (not canc), (select count(*) from dead) from s where op not in (from dead)").fetchone()
        c.execute(f"copy (select distinct on (stop_id) stop_id::int eva, lat, lon from '{tmp}' where lat is not null) to '{D}/tmp/{d}.st' (format parquet)")
        c.close()
        (D / f"tmp/{d}.st").replace(D / f"stations/{d}.parquet")
        (D / f"stats/{d}.json").write_text(json.dumps({"d": d, "n": n, "canc": canc, "mean": mean, "late": late, "dead": dead, "gaps": gaps}))
        (D / f"tmp/{d}").replace(DAYS / name)
        return d, None
    except Exception as e:  # a broken day must not stop the other 1500
        return d, repr(e)[:300]
    finally:
        if c:
            c.close()  # Windows cannot delete a file that is still open
        tmp.unlink(missing_ok=True)


def members(tar):
    """Complete files in the archive, also while it is still being downloaded."""
    try:
        with read(tar) as f, tarfile.open(fileobj=f, mode="r:") as t:
            have = os.fstat(f.fileno()).st_size
            for m in t:
                if m.isfile() and m.offset_data + m.size <= have:
                    yield str(tar), Path(m.name).name, m.offset_data, m.size
    except tarfile.ReadError:
        return


def main(tars, workers=3):
    for x in ("days", "tmp", "stats", "stations"):
        (D / x).mkdir(parents=True, exist_ok=True)
    # by name, because the same day can be in two copies of an archive
    jobs = list({j[1]: j for t in tars for j in members(t) if j[1].endswith(".parquet") and not (DAYS / j[1]).exists()}.values())
    print(f"{len(jobs)} days to do", flush=True)
    bad = 0
    with ProcessPoolExecutor(workers) as ex:
        for i, (d, err) in enumerate(ex.map(day, jobs), 1):
            if err:
                bad += 1
                print(d, err, flush=True)
            if i % 50 == 0:
                print(f"{i}/{len(jobs)}", flush=True)
    shutil.rmtree(D / "tmp", ignore_errors=True)
    print(f"done, {len(list(DAYS.glob('*.parquet')))} days in total, {bad} failed", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
