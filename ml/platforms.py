"""Fetch platform maps of the busiest stations once, so the app does not have to wait for OpenStreetMap.

  python -m ml.platforms 150
"""
import gzip
import json
import sys
import time

import httpx
import numpy as np

from app.boarding import BUNDLED, SERVERS, compact, query
from app.geo import local
from app.predictor import Predictor

SIZE = 5


def main(n):
    P = Predictor()
    # station groups share one planner id, so key by that id
    seen = {}
    for s in sorted(P.stations, key=lambda s: -s["weight"]):
        if s.get("ifopt"):
            seen.setdefault(s["ifopt"], s)
    hub = lambda s: ("Hbf" in s["name"] or "Hauptbahnhof" in s["name"] or "Flughafen" in s["name"])
    todo = sorted(seen.values(), key=lambda s: (not hub(s), -s["weight"]))[:n]
    known = json.loads(gzip.open(BUNDLED).read()) if BUNDLED.exists() else {}
    todo = [s for s in todo if s["ifopt"] not in known]
    c = httpx.Client(timeout=120, headers={"User-Agent": "db-delay-app/0.1"})
    for i in range(0, len(todo), SIZE):
        group = todo[i:i + SIZE]
        for attempt in range(4):
            try:
                r = c.post(SERVERS[attempt % 2], data={"data": query([(s["lat"], s["lon"]) for s in group])})
                r.raise_for_status()
                els = compact(r.json()["elements"])
                break
            except (httpx.HTTPError, ValueError) as e:
                print("retry", type(e).__name__, flush=True)
                time.sleep(8 * (attempt + 1))
        else:
            continue
        for s in group:
            near = [e for e in els if min(np.hypot(*local(r, (s["lat"], s["lon"])).T).min() for r in e["pts"]) < 700]
            known[s["ifopt"]] = near
        with gzip.open(BUNDLED, "wt") as f:
            json.dump(known, f, separators=(",", ":"))
        print(len(known), [s["name"] for s in group], flush=True)
        time.sleep(1)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 150)
