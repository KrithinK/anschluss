"""Pack what phones really measured into data/signal.npz, and railway tunnels into models/tunnels.npz.

The official coverage map is a forecast for a person standing outdoors. This adds three things it misses:
places where the regulator's Funkloch app saw no signal or only 2G, slow speed tests, and tunnels.
The measurements stay on your computer (data/ is not published), because the site does not say they may be passed on. About 350 MB of downloads, a few minutes:

  uv run python -m ml.signal
"""
import re
import sys
import time
import zipfile
from pathlib import Path

import duckdb
import httpx
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RAW, OUT, TUNNELS = ROOT / "data/raw_signal", ROOT / "data/signal.npz", ROOT / "models/tunnels.npz"
SITE = "https://download.breitbandmessung.de/"
PHONES, SPEED = "fl/Funkloch_24M.zip", "bbm/GeoDaten_MOB.zip"
NETS = ["alle", "telekom", "vodafone", "o2", "1und1"]
PHONE_ID = {0: "alle", 1: "o2", 2: "telekom", 3: "vodafone", 4: "1und1"}
SPEED_ID = {"Alle": "alle", "Telefonica": "o2", "Telekom": "telekom", "Vodafone": "vodafone", "1&1": "1und1"}
UA = {"User-Agent": "db-delay-app/0.1"}
BOXES = [(47.2, 5.8, 49.0, 9.0), (47.2, 9.0, 49.0, 13.9), (49.0, 5.8, 50.2, 9.0), (49.0, 9.0, 50.2, 13.9), (50.2, 5.8, 51.5, 9.0), (50.2, 9.0, 51.5, 15.1), (51.5, 5.8, 55.1, 10.5), (51.5, 10.5, 55.1, 15.1)]


def fetch(path):
    to = RAW / Path(path).name
    if not to.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        part = to.with_suffix(".part")
        with httpx.stream("GET", SITE + path, headers=UA, timeout=60) as r, open(part, "wb") as f:
            r.raise_for_status()
            for b in r.iter_bytes(1 << 20):
                f.write(b)
        part.rename(to)
    z = zipfile.ZipFile(to)
    name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
    csv = RAW / (to.stem + ".csv")
    if not csv.exists():
        with z.open(name) as a, open(csv, "wb") as b:
            while x := a.read(1 << 22):
                b.write(x)
    return csv


def pool(a):
    """Sum over a cell and its eight neighbours: positions are only good to some 50 m."""
    p = np.pad(a, 1)
    p = p[:-2] + p[1:-1] + p[2:]
    return p[:, :-2] + p[:, 1:-1] + p[:, 2:]


def phones(c, csv, shape, n0, e0):
    """Share of readings without signal or with 2G only. 0 = nothing special, 1 = patchy (10%), 2 = weak (25%), 3 = mostly dead (half without any signal)."""
    c.execute(f"""create temp table m as select NETZBETREIBER::int net, substr(BKGID,6,5)::int n, substr(BKGID,12,4)::int e, coalesce(MESSPUNKTE_kE,0)::int k,
      coalesce(MESSPUNKTE_2G,0)::int g, MESSPUNKTE_GES::int t from read_csv('{csv}', types={{'BKGID':'VARCHAR'}}) where LOD=1""")
    out = {}
    for i, net in PHONE_ID.items():
        q = c.execute(f"select n,e,k,g,t from m where net={i} and n between {n0} and {n0 + shape[0] - 1} and e between {e0} and {e0 + shape[1] - 1}").fetchnumpy()
        at = (q["n"] - n0, q["e"] - e0)
        k, g, t = (np.zeros(shape, np.float32) for _ in range(3))
        k[at], g[at], t[at] = q["k"], q["g"], q["t"]
        k, g, t = pool(k), pool(g), pool(t)
        share = np.divide(k + g, t, out=np.zeros_like(t), where=t >= 5)
        dead = np.divide(k, t, out=np.zeros_like(t), where=t >= 5)
        out["phone_" + net] = np.where(dead >= .5, 3, np.where(share >= .25, 2, (share >= .1).astype(int))).astype(np.uint8)
    return out


def speed(c, csv, shape, n0, e0):
    """Per square kilometre: percent of nearby speed tests under 10 Mbit/s. 255 = fewer than four tests."""
    c.execute(f"""create temp table s as select Netzbetreiber net, regexp_extract(BKGID,'N(\\d+)E',1)::int n, regexp_extract(BKGID,'E(\\d+)$',1)::int e,
      "Download in Mbit/s"::double d, least("Anzahl Messungen Download"::int, 10) w from read_csv('{csv}', all_varchar=true) where Zeitraum='24 Monate' and BKGID like '1kmN%'""")
    hi, wi, n1, e1 = shape[0] // 10 + 2, shape[1] // 10 + 2, n0 // 10, e0 // 10
    out = {"n1": n1, "e1": e1}
    for name, net in SPEED_ID.items():
        q = c.execute(f"select n,e,d,w from s where net='{name}' and d is not null and n between {n1} and {n1 + hi - 1} and e between {e1} and {e1 + wi - 1}").fetchnumpy()
        slow, all_ = np.zeros((hi, wi), np.float32), np.zeros((hi, wi), np.float32)
        slow[q["n"] - n1, q["e"] - e1] = q["w"] * (q["d"] < 10)
        all_[q["n"] - n1, q["e"] - e1] = q["w"]
        slow, all_ = pool(slow), pool(all_)
        out["slow_" + net] = np.where(all_ >= 4, 100 * slow / np.maximum(all_, 1), 255).astype(np.uint8)
    return out


def find_tunnels():
    ways = {}
    for b in BOXES:
        q = f'[out:json][timeout:60];way({",".join(map(str, b))})["railway"="rail"]["tunnel"="yes"]["service"!~"."];out tags geom;'
        for wait in (5, 15, 30, 60, None):
            try:
                r = httpx.post("https://overpass-api.de/api/interpreter", data={"data": q}, headers=UA, timeout=90)
                r.raise_for_status()
                ways |= {w["id"]: w for w in r.json()["elements"]}
                break
            except (httpx.HTTPError, ValueError):
                if wait is None:
                    raise
                time.sleep(wait)
    return ways


def pack_tunnels(ways):
    """Points every 50 m or less inside railway tunnels, and whether trains do 200 km/h there. From OpenStreetMap."""
    from app.geo import at, cumulative
    out = []
    for w in ways:
        ll = np.array([(p["lat"], p["lon"]) for p in w["geometry"]])
        kmh = re.match(r"\d+", w["tags"].get("maxspeed", ""))
        fast = w["tags"].get("highspeed") == "yes" or bool(kmh) and int(kmh.group(0)) >= 200
        cum = cumulative(ll)
        p = at(ll, cum, np.arange(0, cum[-1] + 1, 50).clip(max=cum[-1]))
        out.append(np.c_[p, np.full(len(p), fast)])
    return np.concatenate(out).astype(np.float32)


def main(keep=False):
    z = np.load(ROOT / "models/coverage.npz")
    shape, n0, e0 = z["grid"].shape, int(z["n0"]), int(z["e0"])
    c = duckdb.connect()
    c.execute("set memory_limit='6GB'; set threads=8")
    out = phones(c, fetch(PHONES), shape, n0, e0) | speed(c, fetch(SPEED), shape, n0, e0)
    tmp = OUT.with_name("signal.tmp.npz")
    np.savez_compressed(tmp, n0=n0, e0=e0, **out)
    tmp.rename(OUT)
    print(f"{OUT.stat().st_size / 1e6:.1f} MB", {k: np.bincount(v.ravel(), minlength=4)[1:4].tolist() for k, v in out.items() if k.startswith("phone")})
    if "--tunnels" in sys.argv or not TUNNELS.exists():
        np.savez_compressed(TUNNELS, points=pack_tunnels(find_tunnels().values()))
    if not keep:
        for f in RAW.iterdir():
            f.unlink()
        RAW.rmdir()


if __name__ == "__main__":
    main("--keep" in sys.argv)
