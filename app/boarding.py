"""Which part of the train to board, so that you get off next to the right stairs.

Platform outlines, stairs and lifts come from OpenStreetMap; the walk to the next train comes from the planner.
"""
import asyncio
import gzip
import json
import logging
import math
import os
import re
import time
from pathlib import Path

import httpx
import numpy as np

from .geo import along, cumulative, decode, heading, local, reverses

log = logging.getLogger("app")
ROOT = Path(__file__).resolve().parent.parent
BUNDLED, CACHE = ROOT / "models/platforms.json.gz", ROOT / "data/platforms"
SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter")
KEEP = 60 * 86400
LENGTH = {"ICE": 300, "IC": 260, "EC": 260, "RE": 150, "RB": 110, "S": 140}  # typical train, metres
COMPASS = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"]


def query(spots, radius=380):
    parts = "".join(f"""way(around:{radius},{a},{b})[railway=platform_edge];
way(around:{radius},{a},{b})[railway=platform][tram!=yes][subway!=yes];rel(around:{radius},{a},{b})[railway=platform][tram!=yes][subway!=yes];
way(around:{radius},{a},{b})[highway~"^(steps|elevator)$"];node(around:{radius},{a},{b})[highway=elevator];""" for a, b in spots)
    return f"[out:json][timeout:90];({parts});out geom;"


def compact(elements):
    """Keep only what the advice needs."""
    out = []
    for e in elements:
        t = e.get("tags", {})
        if e["type"] == "node":
            rings = [[(e["lat"], e["lon"])]]
        elif e["type"] == "way":
            rings = [[(p["lat"], p["lon"]) for p in e.get("geometry", []) if p]]
        else:
            rings = [[(p["lat"], p["lon"]) for p in m["geometry"] if p] for m in e.get("members", []) if m.get("role") != "inner" and m.get("geometry")]
        kind = "edge" if t.get("railway") == "platform_edge" else "platform" if t.get("railway") == "platform" else \
            "lift" if t.get("highway") == "elevator" else "escalator" if t.get("conveying") not in (None, "no") else "stairs"
        rings = [[(round(a, 6), round(b, 6)) for a, b in r] for r in rings if r]
        if rings:
            out.append({"k": kind, "ref": ";".join(filter(None, (t.get("ref"), t.get("local_ref")))), "lv": t.get("level", ""), "pts": rings})
    return out


class Platforms:
    def __init__(self):
        self.known = json.loads(gzip.open(BUNDLED).read()) if BUNDLED.exists() else {}
        self.locks: dict = {}
        contact = os.getenv("CONTACT", "").strip()
        self.client = httpx.AsyncClient(timeout=60, headers={"User-Agent": "db-delay-app/0.1" + (f" ({contact})" if contact else "")})

    async def station(self, key, lat, lon):
        """Platform map of one station: bundled, then disk, then OpenStreetMap (slow, up to a minute)."""
        async with self.locks.setdefault(key, asyncio.Lock()):
            file = CACHE / f"{re.sub(r'[^0-9a-zA-Z.-]', '_', key)}.json"
            if key not in self.known and file.exists() and time.time() - file.stat().st_mtime < KEEP:
                self.known[key] = json.loads(file.read_text())
            if key not in self.known:
                got = await self._fetch(query([(lat, lon)]))
                if got is None:
                    return None
                self.known[key] = got
                CACHE.mkdir(parents=True, exist_ok=True)
                file.write_text(json.dumps(got))
            return self.known[key]

    async def _fetch(self, q):
        for url in SERVERS:
            try:
                r = await self.client.post(url, data={"data": q})
                r.raise_for_status()
                return compact(r.json()["elements"])
            except (httpx.HTTPError, ValueError, KeyError) as e:
                log.warning("platform map from %s failed: %s", url, type(e).__name__)
        return None


def numbers(s):
    return {int(x) for x in re.findall(r"\d+", s or "")}


def levels(s):
    return {x.strip() for x in s.split(";") if x.strip()}


def stitch(rings):
    """OpenStreetMap may split one outline into several lines; join them where they touch."""
    todo, out = [[tuple(p) for p in r] for r in rings], []
    while todo:
        r = todo.pop(0)
        while r[0] != r[-1]:
            i = next((i for i, x in enumerate(todo) if r[-1] in (x[0], x[-1])), None)
            if i is None:
                break
            x = todo.pop(i)
            r += x[1:] if x[0] == r[-1] else x[-2::-1]
        out.append(r)
    return out


def inside(p, ring):
    x, y = p
    a, b = ring, np.roll(ring, -1, axis=0)
    hit = (a[:, 1] > y) != (b[:, 1] > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        cross = x < (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / (b[:, 1] - a[:, 1]) + a[:, 0]
    return bool((hit & cross).sum() % 2)


def off(p, line):
    """Distance in metres from a point to a line of points."""
    p = np.asarray(p)
    if len(line) == 1:
        return float(np.hypot(*(line[0] - p)))
    a, d = line[:-1], np.diff(line, axis=0)
    t = np.clip(((p - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    return float(np.hypot(*(a + d * t[:, None] - p).T).min())


class Platform:
    """One platform in metres around `origin`, measured along the way the train travels."""

    def __init__(self, osm, track, origin, axis):
        want = numbers(track)
        if not want:
            raise LookupError("no track number")
        want = {min(want)} if len(want) > 1 else want
        rings = lambda e: [local(r, origin) for r in (stitch(e["pts"]) if e["k"] == "platform" else e["pts"])]
        near = lambda rs: min(off((0, 0), r) for r in rs) < 330
        edges = [r for e in osm if e["k"] == "edge" and numbers(e["ref"]) & want for r in rings(e) if near([r])]
        bodies = [(e, rings(e)) for e in osm if e["k"] == "platform"]
        self.body = next(((e, rs) for e, rs in bodies if numbers(e["ref"]) & want and near(rs)), None)
        if self.body is None and edges:  # platform without a number: take the one the edge runs along
            mid = edges[0][len(edges[0]) // 2]
            self.body = min(((e, rs) for e, rs in bodies if min(off(mid, r) for r in rs) < 2), key=lambda b: min(off(mid, r) for r in b[1]), default=None)
        line = np.vstack(edges) if edges else np.vstack(self.body[1]) if self.body else None
        if line is None:
            raise LookupError("platform not mapped")
        far = line - line.mean(0)
        main = np.linalg.svd(far, full_matrices=False)[2][0]
        self.axis = main if axis is None or main @ axis >= 0 else -main
        s = line @ self.axis
        self.lo, self.hi, self.origin, self.line, self.sure = float(s.min()), float(s.max()), origin, line, axis is not None and abs(float(main @ axis)) > .75
        self.exits = []
        lv = levels(self.body[0]["lv"]) if self.body else set()
        for e in osm:
            if e["k"] not in ("stairs", "escalator", "lift") or (lv and levels(e["lv"]) and not lv & levels(e["lv"])):
                continue
            pts = np.vstack(rings(e))
            hit = [p for p in (pts[0], pts[-1]) if self.touches(p)]
            if hit:
                self.exits.append((float(np.mean(hit, axis=0) @ self.axis), e["k"]))
        self.exits.sort()

    @property
    def length(self):
        return self.hi - self.lo

    def touches(self, p, slack=2.5):
        if self.body:
            return any(off(p, r) < slack or (len(r) > 2 and inside(p, r)) for r in self.body[1])
        return off(p, self.line) < 7

    def leaves(self, steps):
        """Where the walk to the next train leaves this platform, or None."""
        for s in steps:
            pts = local(decode(s["polyline"]["points"], s["polyline"].get("precision", 6)), self.origin)
            if not len(pts):
                continue
            if s.get("relativeDirection") in ("STAIRS", "ELEVATOR", "ESCALATOR"):
                return self._at(pts[0])
            for p in pts:
                if not self.touches(p, 9):
                    return self._at(p)
        return None

    def _at(self, p):
        return float(p @ self.axis) if min(off(p, r) for r in (self.body[1] if self.body else [self.line])) < 60 else None


def part(f):
    return "rear" if f < .36 else "front" if f > .64 else "middle"


def compass(v):
    return COMPASS[round(math.atan2(v[1], v[0]) / (math.pi / 4)) % 8]


def advise(osm, stops, a, b, geometry, category, track, steps=None, next_track=None):
    """stops[a] = where you get on, stops[b] = where you get off."""
    ll = decode(geometry["points"], geometry.get("precision", 6))
    cum = cumulative(ll)
    ds = along(ll, cum, [(s["lat"], s["lon"]) for s in stops])
    origin = (stops[b]["lat"], stops[b]["lon"])
    axis = heading(ll, cum, ds[b] - 350, ds[b] - 5)
    pf = Platform(osm, track, origin, axis)
    if pf.length < 50:
        raise LookupError("platform too short on the map")
    train = min(LENGTH.get(category, 150), pf.length)
    mid = (pf.lo + pf.hi) / 2
    share = lambda s: float(np.clip((s - (mid - train / 2)) / train, 0, 1))
    place = lambda s: round(float(np.clip((s - pf.lo) / pf.length, 0, 1)), 3)
    exits, last = [], None
    for s, kind in pf.exits:
        if last is None or s - last > 14:
            exits.append({"at": place(s), "kinds": [kind]})
        elif kind not in exits[-1]["kinds"]:
            exits[-1]["kinds"].append(kind)
        last = s
    out = {"track": track, "length": round(pf.length), "train": [place(mid - train / 2), place(mid + train / 2)], "exits": exits, "part": None, "same": False}
    if next_track and pf.body and numbers(next_track) and numbers(next_track) <= numbers(pf.body[0]["ref"]):
        return out | {"same": True}
    spot = pf.leaves(steps) if steps else None
    if spot is None or not pf.sure:
        return out
    turns = [i for i in range(a + 1, b) if reverses(ll, cum, ds[i])]
    f = share(spot)
    get_off, get_on = part(f), part(1 - f if len(turns) % 2 else f)
    v = heading(ll, cum, ds[a] + 5, ds[a] + 400)
    end = None if v is None or get_on == "middle" else compass(v if get_on == "front" else -v)
    return out | {"part": get_on, "off": get_off, "exit": place(spot), "saves": int(round(train * max(f, 1 - f), -1)), "turns": [stops[i]["name"] for i in turns], "end": end}
