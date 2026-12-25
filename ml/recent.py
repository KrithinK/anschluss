"""Build "how was this train on the last days" from piebro's hourly raw files.

For every finished day this keeps planned time, confirmed delay, cancellations and
DB's own quality flags (busy train, missing coaches). Run daily:  python -m ml.recent
Works in small pieces, so it also gets by on a server with 1 GB of memory.
"""
import csv
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

ROOT = Path(__file__).resolve().parent.parent
RAW, OUT = ROOT / "data/raw_recent", ROOT / "data/recent"
HF = "https://huggingface.co"
REPO = "datasets/piebro/deutsche-bahn-data"
BERLIN = ZoneInfo("Europe/Berlin")
KEEP_DAYS = 8
BUCKETS = 12
FLAGS = {"97": 1, "96": 1, "82": 2, "85": 2}  # 1 = busy ("Hohe Auslastung", boarding not guaranteed), 2 = coaches missing

def memory():
    """Bytes this machine or container may use."""
    limit = Path("/sys/fs/cgroup/memory.max")
    limit = limit.read_text().strip() if limit.exists() else "max"
    return min(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"), int(limit) if limit.isdigit() else 1 << 60)


SMALL = memory() < 6e9  # one file after the other
S = re.compile(r'<s id="([^"]+)"[^>]*>(.*?)</s>', re.S)
TL = re.compile(r"<tl ([^>]*)/>")
EV = re.compile(r"<(ar|dp)\b([^>]*?)(/>|>(.*?)</\1>)", re.S)
M = re.compile(r'<m [^>]*?t="q"[^>]*?>')
AT = re.compile(r'(\w+)="([^"]*)"')


def stamp(s):
    return datetime.strptime(s, "%y%m%d%H%M") if s else None


def parse_plan(xml):
    out = []
    for sid, body in S.findall(xml):
        tl = TL.search(body)
        a = dict(AT.findall(tl.group(1))) if tl else {}
        for kind, attrs, *_ in EV.findall(body):
            e = dict(AT.findall(attrs))
            if e.get("pt") and a.get("c") != "Bus":
                out.append((sid, kind == "dp", a.get("c", ""), a.get("n", ""), e.get("l", ""), stamp(e["pt"]), e.get("pp", "")))
    return out


def parse_change(seen, xml):
    out = []
    for sid, body in S.findall(xml):
        flags = 0
        for m in M.findall(body):
            c = dict(AT.findall(m)).get("c")
            flags |= FLAGS.get(c, 0)
        for kind, attrs, *_ in EV.findall(body):
            e = dict(AT.findall(attrs))
            if e.get("ct") or e.get("cs") or flags:
                out.append((sid, kind == "dp", seen, stamp(e.get("ct")), e.get("cs", ""), flags))
    return out


def listing(d):
    url = f"{HF}/api/{REPO}/tree/main/raw_data/year={d.year}/month={d.month}/day={d.day}"
    try:
        return [f["path"] for f in json.load(urllib.request.urlopen(url, timeout=30)) if f["type"] == "file"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return []
        raise


def fetch(path):
    to = RAW / re.sub(r"[^\w.-]", "_", path.split("raw_data/")[1])
    if not to.exists():
        part = to.with_suffix(".part")
        with urllib.request.urlopen(f"{HF}/{REPO}/resolve/main/{path}", timeout=60) as r, open(part, "wb") as f:
            while b := r.read(1 << 20):
                f.write(b)
        part.rename(to)
    return to


def database():
    c = duckdb.connect()
    c.execute(f"set memory_limit='{'200MB' if SMALL else '2GB'}'; set threads={1 if SMALL else 3}; set preserve_insertion_order=false; set temp_directory='{OUT}/tmp'")
    return c


def answers(file, api, cols):
    """The interesting responses of a raw file, a few at a time: some are megabytes long."""
    c = database()
    c.execute(f"""select {cols}, response_data from read_parquet('{file}', hive_partitioning=false)
      where api_name='timetables/v1/{api}' and status_code='200' and response_data like '%<s %'""")
    while rows := c.fetchmany(50):
        yield from rows


def table(to, rows):
    """Write rows to a text file DuckDB can read without holding them in memory."""
    with open(to, "w", newline="") as f:
        w = csv.writer(f)
        for r in rows:
            w.writerow(["\\N" if x is None else x for x in r])


def convert(file):
    """One raw file -> two small parsed files: events, and the station number of every stop id."""
    done, eva_done = OUT / "parts" / (file.stem + ".parquet"), OUT / "parts" / (file.stem + ".eva.parquet")
    if done.exists() and eva_done.exists():
        return
    tmp = {k: OUT / f"{file.stem}.{k}.tmp" for k in ("plan", "change", "eva")}

    def plans():
        with open(tmp["eva"], "w", newline="") as f:
            w = csv.writer(f)
            for url, query, x in answers(file, "plan", "url, query_params"):
                # the station is only named in the request
                if m := re.search(r"/plan/(\d+)/", url or "") or re.search(r"(\d{7,8})", query or ""):
                    w.writerows((sid, m.group(1).lstrip("0")) for sid, _ in S.findall(x))
                yield from parse_plan(x)

    def changes():
        for t, x in answers(file, "fchg", "timestamp::timestamp"):
            yield from parse_change(t.replace(tzinfo=timezone.utc).astimezone(BERLIN).replace(tzinfo=None), x)

    table(tmp["plan"], plans())
    table(tmp["change"], changes())
    c = database()
    src = lambda k, cols: f"read_csv('{tmp[k]}', header=false, auto_detect=false, delim=',', quote='\"', escape='\"', nullstr='\\N', columns={cols})"
    c.execute(f"""copy (select 'p' k, id, is_dep, type, num, line, pt, pp, null::timestamp seen, null::timestamp ct, '' cs, 0 flags
        from {src("plan", {"id": "varchar", "is_dep": "boolean", "type": "varchar", "num": "varchar", "line": "varchar", "pt": "timestamp", "pp": "varchar"})}
      union all select 'c', id, is_dep, '', '', '', null, '', seen, ct, cs, flags
        from {src("change", {"id": "varchar", "is_dep": "boolean", "seen": "timestamp", "ct": "timestamp", "cs": "varchar", "flags": "bigint"})})
      to '{done}' (format parquet, compression zstd)""")
    c.execute(f"copy (select distinct id, eva from {src('eva', {'id': 'varchar', 'eva': 'varchar'})}) to '{eva_done}' (format parquet, compression zstd)")
    for f in tmp.values():
        f.unlink()


def both(file):
    convert(file)
    file.unlink()


def merge(today):
    c = database()
    P = f"{OUT}/parts"
    lo, hi = today - timedelta(days=KEEP_DAYS), today
    files = [str(p) for p in (OUT / "parts").glob("*.parquet") if not p.name.endswith(".eva.parquet")]
    c.execute("create temp table done(eva varchar, num varchar, type varchar, line varchar, stop_no int, is_dep boolean, pt timestamp, pp varchar, flags bigint, cancelled boolean, delay bigint)")
    for b in range(BUCKETS):  # one share of the stops at a time
        share = f"hash(id) % {BUCKETS} = {b}"
        c.execute(f"""insert into done with x as (select id, is_dep,
            any_value(type) filter (k='p') t, any_value(num) filter (k='p') num, any_value(line) filter (k='p') l, any_value(pt) pt, any_value(pp) filter (k='p') pp,
            max(seen) seen, arg_max(ct, seen) filter (ct is not null) ct, arg_max(cs, seen) filter (k='c' and cs<>'') cs, bit_or(flags) flags
          from read_parquet({files!r}) where {share} group by 1, 2 having any_value(pt) is not null),
          e as (select id, any_value(eva) eva from read_parquet('{P}/*.eva.parquet') where {share} group by 1)
          select eva, ltrim(num,'0'), upper(t), l, split_part(id,'-',-1)::int, is_dep, pt, pp, flags, coalesce(cs='c', false),
          -- a delay counts only if the feed was read after the train had come and gone
          case when seen >= coalesce(ct, pt) then date_diff('minute', pt, coalesce(ct, pt)) end
          from x join e using(id) where pt::date >= '{lo}' and pt::date <= '{hi}'""")
    tmp = OUT / "recent.tmp"
    c.execute(f"copy (from done order by num, eva, pt) to '{tmp}' (format parquet, compression zstd)")
    tmp.rename(OUT / "recent.parquet")
    for r in c.execute(f"""select pt::date d, count(*) n, round(avg((delay is not null)::int),2) confirmed, round(avg(delay),1) mean, sum((flags&1)::int) busy, sum((flags&2)//2) short,
      sum(cancelled::int) cancelled from '{OUT}/recent.parquet' group by 1 order by 1""").fetchall():
        print("{} stops {} confirmed {} mean delay {} busy {} short {} cancelled {}".format(*r))


def main():
    today = datetime.now(BERLIN).date()
    RAW.mkdir(parents=True, exist_ok=True)
    (OUT / "parts").mkdir(parents=True, exist_ok=True)
    paths = [p for i in range(KEEP_DAYS + 1) for p in listing(today - timedelta(days=i))]
    stem = lambda p: Path(re.sub(r"[^\w.-]", "_", p.split("raw_data/")[1])).stem
    todo = [p for p in paths if not (OUT / "parts" / (stem(p) + ".eva.parquet")).exists()]
    print(f"{len(paths)} files, {len(todo)} new", flush=True)
    keep = {stem(p) for p in paths}
    for old in (OUT / "parts").glob("*.parquet"):
        if old.name.removesuffix(".parquet").removesuffix(".eva") not in keep:
            old.unlink()
    if SMALL:
        for i, p in enumerate(todo, 1):
            both(fetch(p))
            print(f"parsed {i}/{len(todo)}", flush=True)
    else:
        with ThreadPoolExecutor(4) as net, ProcessPoolExecutor(4) as cpu:
            jobs = [cpu.submit(both, f) for f in net.map(fetch, todo)]
            for i, j in enumerate(jobs, 1):
                j.result()
                print(f"parsed {i}/{len(jobs)}", flush=True)
    merge(today)


if __name__ == "__main__":
    sys.exit(main())
