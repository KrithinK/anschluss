"""Weather of the past years (DWD, hourly) and holiday dates (OpenHolidays).

  python -m ml.outside      about 700 MB of downloads, then data/weather/hourly.npz and models/holidays.json
"""
import io
import json
import re
import ssl
import sys
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import certifi
import numpy as np

from app.outside import FILE, POINTS
from ml import DATA

W = DATA / "weather"
DWD = "https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly"
KINDS = {"temp": ("air_temperature", "TU", "TT_TU", 1), "gust": ("extreme_wind", "FX", "FX_911", 3.6), "rain": ("precipitation", "RR", "R1", 1)}
START, COUNT = np.datetime64("2021-09-01T00"), 170
TRUST = ssl.create_default_context(cafile=certifi.where())  # Windows does not know every issuer


def get(url, tries=4):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "anschluss (open source train app)"}), timeout=60, context=TRUST).read()
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(2 ** i)


def listing(kind):
    folder, code, *_ = KINDS[kind]
    names = {when: re.findall(rf'href="(stundenwerte_{code}_(\d{{5}})_[^"]*zip)"', get(f"{DWD}/{folder}/{when}/").decode()) for when in ("historical", "recent")}
    names["historical"] = [(f, s) for f, s in names["historical"] if re.search(r"_(\d{8})_hist", f).group(1) >= "20251231"]
    return {s: [f"{DWD}/{folder}/historical/{f}", f"{DWD}/{folder}/recent/{dict((b, a) for a, b in names['recent'])[s]}"]
            for f, s in names["historical"] if s in {b for _, b in names["recent"]}}


def places():
    out = {}
    for ln in get(f"{DWD}/extreme_wind/recent/FX_Stundenwerte_Beschreibung_Stationen.txt").decode("latin1").splitlines()[2:]:
        p = ln.split()
        if len(p) > 6 and float(p[3]) < 900 and p[1] < "20210901":
            out[p[0]] = float(p[4]), float(p[5])
    return out


def spread(where, n):
    """n stations far apart from each other, starting with those closest to POINTS."""
    ids = list(where)
    xy = np.array([(a, b * .64) for a, b in where.values()])
    chosen = list(dict.fromkeys(int(np.hypot(*(xy - (a, b * .64)).T).argmin()) for a, b in POINTS))
    while len(chosen) < min(n, len(ids)):
        d = np.min([np.hypot(*(xy - xy[c]).T) for c in chosen], 0)
        chosen.append(int(d.argmax()))
    return [ids[i] for i in chosen]


def series(kind, urls, hours):
    *_, column, factor = KINDS[kind]
    out = np.full(hours, np.nan, np.float32)
    for url in urls:
        keep = W / "raw" / f"{url.split('/')[-2]}_{url.split('/')[-1]}.npy"
        if not keep.exists():
            z = zipfile.ZipFile(io.BytesIO(get(url)))
            lines = z.read(next(n for n in z.namelist() if n.startswith("produkt"))).decode("latin1").splitlines()
            col = [c.strip() for c in lines[0].split(";")].index(column)
            rows = [(p[1], float(p[col])) for p in (ln.split(";") for ln in lines[1:]) if p[1] >= "2021090100"]
            t = np.array([f"{a[:4]}-{a[4:6]}-{a[6:8]}T{a[8:10]}" for a, _ in rows], "datetime64[h]")
            np.save(keep, np.stack([(t - START).astype(np.float64), np.array([v for _, v in rows], np.float64)]) if rows else np.zeros((2, 0)))
        i, v = np.load(keep)
        ok = (v > -900) & (i < hours)
        out[i[ok].astype(int)] = v[ok] * factor
    return out


def weather():
    (W / "raw").mkdir(parents=True, exist_ok=True)
    files = {k: listing(k) for k in KINDS}
    where = {s: p for s, p in places().items() if all(s in f for f in files.values())}
    ids = spread(where, COUNT)
    hours = int((np.datetime64(date.today().isoformat()) - START.astype("datetime64[D]")).astype(int)) * 24
    print(f"{len(where)} stations measure everything, using {len(ids)}, {hours} hours", flush=True)
    out = {}
    with ThreadPoolExecutor(5) as ex:
        for k in KINDS:
            out[k] = np.stack(list(ex.map(lambda s: series(k, files[k][s], hours), ids)))
            print(k, f"missing {np.isnan(out[k]).mean():.1%}", flush=True)
    out["gust"][out["gust"] > 150] = np.nan  # single spikes of broken sensors, up to 302 km/h
    xy = np.array([where[s] for s in ids])
    for k, a in out.items():  # holes: take the nearest station that has a value
        for i in range(len(ids)):
            for j in np.argsort(np.hypot(*((xy - xy[i]) * (1, .64)).T))[1:8]:
                hole = np.isnan(a[i])
                if not hole.any():
                    break
                a[i][hole] = a[j][hole]
        print(k, f"still missing {np.isnan(a).mean():.2%}, range {np.nanmin(a):.1f} to {np.nanmax(a):.1f}")
    np.savez_compressed(W / "hourly.npz", start=str(START), pos=xy, **out)


def holidays():
    out = {"public": [], "school": [], "source": "OpenHolidays API, ODbL 1.0, openholidaysapi.org"}
    for y in range(2021, date.today().year + 3):
        for kind in ("public", "school"):
            url = f"https://openholidaysapi.org/{kind.capitalize()}Holidays?countryIsoCode=DE&languageIsoCode=EN&validFrom={y}-01-01&validTo={y}-12-31"
            for h in json.loads(get(url)):
                if h.get("temporalScope", "FullDay") == "FullDay":
                    states = None if h["nationwide"] else sorted({s["code"].split("-")[1] for s in h.get("subdivisions", [])})
                    e = [h["startDate"], h["endDate"], states]
                    if e not in out[kind]:
                        out[kind].append(e)
    FILE.write_text(json.dumps(out, separators=(",", ":")))
    print({k: len(v) for k, v in out.items() if k != "source"}, "holidays until", max(e[1] for e in out["school"]))


if __name__ == "__main__":
    for step in sys.argv[1:] or ["holidays", "weather"]:
        {"holidays": holidays, "weather": weather}[step]()
