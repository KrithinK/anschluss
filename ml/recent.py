"""Build "how was this train on the last days" from piebro's hourly raw files.

For every finished day this keeps planned time, confirmed delay, cancellations and
DB's own quality flags (busy train, missing coaches). Run daily:  python -m ml.recent
"""
import json
import re
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW, OUT = ROOT / "data/raw_recent", ROOT / "data/recent"
HF = "https://huggingface.co"
REPO = "datasets/piebro/deutsche-bahn-data"
BERLIN = ZoneInfo("Europe/Berlin")
KEEP_DAYS = 8
FLAGS = {"97": 1, "96": 1, "82": 2, "85": 2}  # 1 = busy ("Hohe Auslastung", boarding not guaranteed), 2 = coaches missing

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


def parse_change(arg):
    seen, eva, xml = arg
    out = []
    for sid, body in S.findall(xml):
        flags = 0
        for m in M.findall(body):
            c = dict(AT.findall(m)).get("c")
            flags |= FLAGS.get(c, 0)
        for kind, attrs, *_ in EV.findall(body):
            e = dict(AT.findall(attrs))
            if e.get("ct") or e.get("cs") or flags:
                out.append((sid, kind == "dp", seen, eva, stamp(e.get("ct")), e.get("cs", ""), flags))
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


def convert(file):
    """One raw file -> small parsed file. Raw files are deleted afterwards."""
    done = OUT / "parts" / (file.stem + ".parquet")
    if done.exists():
        return
    c = duckdb.connect()
    plan, change = [], []
    q = f"select response_data from read_parquet('{file}', hive_partitioning=false) where api_name='timetables/v1/plan' and status_code='200' and response_data like '%<s %'"
    for (x,) in c.execute(q).fetchall():
        plan += parse_plan(x)
    q = f"select timestamp::timestamp, url, response_data from read_parquet('{file}', hive_partitioning=false) where api_name='timetables/v1/fchg' and status_code='200' and response_data like '%<s %'"
    for t, u, x in c.execute(q).fetchall():
        seen = t.replace(tzinfo=timezone.utc).astimezone(BERLIN).replace(tzinfo=None)
        change += parse_change((seen, "", x))
    a = pd.DataFrame(plan, columns=["id", "is_dep", "type", "num", "line", "pt", "pp"])
    b = pd.DataFrame(change, columns=["id", "is_dep", "seen", "eva", "ct", "cs", "flags"]).drop(columns="eva")
    # eva is only known from the plan request, so read it from there
    c.register("a", a), c.register("b", b)
    done.parent.mkdir(parents=True, exist_ok=True)
    c.execute(f"""copy (select 'p' k, id, is_dep, type, num, line, pt, pp, null::timestamp seen, null::timestamp ct, '' cs, 0 flags from a
      union all select 'c', id, is_dep, '', '', '', null, '', seen, ct::timestamp, cs, flags from b) to '{done}' (format parquet, compression zstd)""")


def convert_eva(file):
    """Station number per stop id, taken from the plan request url."""
    c = duckdb.connect()
    done = OUT / "parts" / (file.stem + ".eva.parquet")
    if done.exists():
        return
    rows = c.execute(f"select url, query_params, response_data from read_parquet('{file}', hive_partitioning=false) where api_name='timetables/v1/plan' and status_code='200' and response_data like '%<s %'").fetchall()
    out = []
    for u, q, x in rows:
        m = re.search(r"/plan/(\d+)/", u or "") or re.search(r"(\d{7,8})", q or "")
        if m:
            out += [(sid, m.group(1).lstrip("0")) for sid, _ in S.findall(x)]
    c.register("e", pd.DataFrame(out, columns=["id", "eva"]))
    done.parent.mkdir(parents=True, exist_ok=True)
    c.execute(f"copy (select distinct id, eva from e) to '{done}' (format parquet, compression zstd)")


def both(file):
    convert(file)
    convert_eva(file)
    file.unlink()


def merge(today):
    c = duckdb.connect()
    c.execute("set memory_limit='6GB'; set preserve_insertion_order=false")
    P = f"{OUT}/parts"
    lo, hi = today - timedelta(days=KEEP_DAYS), today
    files = [str(p) for p in (OUT / "parts").glob("*.parquet") if not p.name.endswith(".eva.parquet")]
    c.execute(f"""create temp table x as select id, is_dep,
        any_value(type) filter (k='p') t, any_value(num) filter (k='p') num, any_value(line) filter (k='p') l, any_value(pt) pt, any_value(pp) filter (k='p') pp,
        max(seen) seen, arg_max(ct, seen) filter (ct is not null) ct, arg_max(cs, seen) filter (k='c' and cs<>'') cs, bit_or(flags) flags
      from read_parquet({files!r}) group by 1, 2 having any_value(pt) is not null""")
    c.execute(f"create temp table e as select id, any_value(eva) eva from read_parquet('{P}/*.eva.parquet') group by 1")
    tmp = OUT / "recent.tmp"
    c.execute(f"""copy (select eva, ltrim(num,'0') num, upper(t) type, l line, split_part(id,'-',-1)::int stop_no, is_dep, pt, pp, flags,
          coalesce(cs='c', false) cancelled,
          -- a delay counts only if the feed was read after the train had come and gone
          case when seen >= coalesce(ct, pt) then date_diff('minute', pt, coalesce(ct, pt)) end delay
        from x join e using(id) where pt::date >= '{lo}' and pt::date <= '{hi}' order by num, eva, pt) to '{tmp}' (format parquet, compression zstd)""")
    tmp.rename(OUT / "recent.parquet")
    print(c.execute(f"""select pt::date d, count(*) n, round(avg((delay is not null)::int),2) confirmed, round(avg(delay),1) mean, sum((flags&1)::int) busy, sum((flags&2)//2) short,
      sum(cancelled::int) cancelled from '{OUT}/recent.parquet' group by 1 order by 1""").df().to_string(index=False))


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
    with ThreadPoolExecutor(4) as net, ProcessPoolExecutor(5) as cpu:
        jobs = [cpu.submit(both, f) for f in net.map(fetch, todo)]
        for i, j in enumerate(jobs, 1):
            j.result()
            print(f"parsed {i}/{len(jobs)}", flush=True)
    merge(today)


if __name__ == "__main__":
    sys.exit(main())
