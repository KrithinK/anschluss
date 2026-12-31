"""Web server: station search, trip search with probabilities, and live tracking."""
import asyncio
import base64
import html
import json
import logging
import math
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .bahnde import BahnDE
from .boards import BUSY, SHORT, Boards
from .boarding import Platforms, advise
from .coverage import NETWORKS, WHY, Coverage
from .features import line_key, train_number
from .food import around, close_by, hours
from .geo import along, cumulative, decode
from .history import History
from .names import Finder
from .predictor import BERLIN, GRID, RAIL, Predictor, p_connection, summary
from .tickets import covers
from .transit import LOCAL, MODES, REGIONAL, Transitous, Upstream
from .vault import Conflict, TooLarge, Vault, valid_key
from .weather import Weather

log = logging.getLogger("app")
S: dict = {}


def settings(file=Path(__file__).resolve().parent.parent / ".env"):
    """Keys and contact address from an optional .env file (NAME=value per line)."""
    for line in file.read_text().splitlines() if file.exists() else []:
        k, eq, v = line.partition("=")
        if eq and not k.strip().startswith("#"):
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


@asynccontextmanager
async def lifespan(_):
    settings()
    S["p"], S["t"], S["h"], S["c"], S["osm"], S["db"], S["bd"], S["v"] = Predictor(), Transitous(), History(), Coverage(), Platforms(), Boards(), BahnDE(), Vault()
    S["w"] = S["p"].weather = Weather()
    first = asyncio.create_task(S["w"].load([]))
    S["find"] = Finder(S["p"].stations)
    S["by_eva"] = {s["eva"]: s for s in S["p"].stations}
    fresh = asyncio.create_task(S["h"].keep_fresh())
    yield
    fresh.cancel()
    first.cancel()
    await asyncio.gather(fresh, first, return_exceptions=True)
    S["v"].close()
    await S["w"].client.aclose()
    await S["t"].client.aclose()
    await S["osm"].client.aclose()
    await S["c"].client.aclose()
    await S["db"].client.aclose()
    await S["bd"].client.aclose()


app = FastAPI(title="DB delay app", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)


class Whole:
    """Always send complete files: a resumed download must not mix compressed and plain bytes."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "headers": [h for h in scope["headers"] if h[0] not in (b"range", b"if-range")]}
        await self.app(scope, receive, send)


app.add_middleware(Whole)


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def minutes(a, b):
    return round((a - b).total_seconds() / 60)


def point(delay):
    d = np.zeros(len(GRID))
    d[int(np.clip(delay - GRID[0], 0, len(GRID) - 1))] = 1
    return d


def not_before(dist, floor):
    """A train that has not arrived yet cannot have a delay smaller than the time already gone by."""
    d = np.where(GRID >= floor, dist, 0)
    return d / d.sum() if d.sum() > 1e-9 else point(max(floor, int(GRID[0])))


def nice(st):
    """The planner calls Stuttgart Hbf just 'Hauptbahnhof', so prefer DB's own station name."""
    evas = S["p"].official(st.get("stopId")) if "p" in S else []
    return S["p"].names[evas[0]] if evas else re.sub(r"(?<=\w) Bahnhof$", "", st["name"].replace("Hauptbahnhof", "Hbf"))


def label(track):
    """Some feeds write "Gl3" or "Fern 7" for platform 3 or 7."""
    return re.sub(r"^(Gl(eis)?\.?|Fern)\s*(?=\d)", "", track) if track else track


def bare(track):
    """'7 D-G' is a part of platform 7."""
    return re.sub(r"\s+[A-Z](\s*-\s*[A-Z])?$", "", label(track)) if track else track


def stop_view(st, dep):
    k = "departure" if dep else "arrival"
    sched, real = ts(st.get("scheduled" + k.capitalize())), ts(st.get(k))
    return {"name": nice(st), "lat": st["lat"], "lon": st["lon"], "stopId": st.get("stopId"),
            "sched": st.get("scheduled" + k.capitalize()), "real": st.get(k),
            "delay": minutes(real, sched) if sched and real else 0,
            "track": label(st.get("track")), "schedTrack": label(st.get("scheduledTrack")), "cancelled": bool(st.get("cancelled"))}


def is_rail(leg):
    return leg["mode"] in RAIL


@app.get("/api/stations")
def stations(q: str = Query(min_length=2, max_length=60)):
    return [{"id": s["eva"], "name": s["name"]} for s in S["find"](q)]


def place_kind(x):
    t = (x.get("type") or "").lower()
    if t != "stop":
        return t or "place"
    modes = set(x.get("modes") or ())
    if "BUS" in modes and not (modes & {"HIGHSPEED_RAIL", "LONG_DISTANCE", "REGIONAL_RAIL", "REGIONAL_FAST_RAIL", "SUBURBAN"}):
        return "bus"
    if "TRAM" in modes:
        return "tram"
    if "SUBWAY" in modes:
        return "subway"
    if "FERRY" in modes:
        return "ferry"
    return "stop"


def format_place_name(x):
    town = next((a["name"] for a in x.get("areas", []) if a.get("default")), "")
    name = x.get("name") or ""
    if not name and x.get("street"):
        name = f"{x['street']} {x.get('houseNumber', '')}".strip()
    return name if not town or town in name else f"{name}, {town}"


@app.get("/api/places")
async def places(q: str = Query(min_length=3, max_length=120)):
    """Bus/tram/U-Bahn stops, addresses and sights in Germany, for a trip from door to door."""
    try:
        found = await S["t"].geocode(q.strip())
    except Upstream as e:
        raise HTTPException(502, str(e))
    out = {}
    for x in found:
        if x.get("country") != "DE" or not inside(x["lat"], x["lon"]):
            continue
        town = next((a["name"] for a in x.get("areas", []) if a.get("default")), "")
        name = format_place_name(x)
        if not name:
            continue
        if name in out and near(x, out[name][2], .002):
            continue  # two entrances of one house
        if name in out and x.get("zip"):  # the same street twice in one town
            name = f"{x['name']}, {x['zip']} {town}"
        exact = bool(x.get("houseNumber")) and x["houseNumber"].lower() in q.lower().replace(",", " ").split()
        is_stop = x.get("type") == "STOP"
        rank = 0 if exact else (1 if is_stop else 2)
        out.setdefault(name, (rank, {"id": f"{x['lat']:.5f},{x['lon']:.5f}", "name": name, "kind": place_kind(x)}, x))
    return [p for _, p, _ in sorted(out.values(), key=lambda p: p[0])[:8]]


@app.get("/api/here")
async def here(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180)):
    """Turn a GPS coordinate in Germany into the current street address for door-to-door routing."""
    if not inside(lat, lon):
        raise HTTPException(400, "Your location is outside Germany.")
    name = "Current location"
    try:
        found = await S["t"].reverse_geocode(lat, lon)
        de = [x for x in found if x.get("country") == "DE" and format_place_name(x)]
        best = next((x for x in de if x.get("type") == "ADDRESS"), None) or next((x for x in de if x.get("type") == "STOP"), None) or (de[0] if de else None)
        if best:
            name = format_place_name(best)
    except Upstream:
        pass
    return {"id": f"{lat:.5f},{lon:.5f}", "name": name, "kind": "address"}


def inside(lat, lon):
    return 47.2 < lat < 55.1 and 5.8 < lon < 15.1


def point_of(q):
    """A station number or "lat,lon"."""
    if m := re.fullmatch(r"(\d{1,2}\.\d{1,7}),(\d{1,2}\.\d{1,7})", q):
        lat, lon = map(float, m.groups())
        return {"lat": lat, "lon": lon, "door": True} if inside(lat, lon) else None
    return S["by_eva"].get(q)


@app.get("/api/nearest")
def nearest(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180)):
    """Stations around you, busier ones preferred over a halt that is a little closer."""
    def far(s):
        return math.hypot((s["lat"] - lat) * 111.3, (s["lon"] - lon) * 111.3 * math.cos(math.radians(lat)))
    hits = sorted((s for s in S["p"].stations if far(s) < 40), key=lambda s: far(s) - min(1.5, s["weight"] / 40000))
    seen = {}
    for s in hits:
        seen.setdefault(s["key"], s)
    return [{"id": s["eva"], "name": s["name"], "km": round(far(s), 1)} for s in list(seen.values())[:4]]


@app.get("/api/meta")
def meta():
    return S["p"].meta | {"historyUntil": S["h"].last and S["h"].last.isoformat(), "coverage": S["c"].stand}


Ticket = Literal["any", "db", "d"]


async def plan_between(a, b, when, arrive, cursor=None, **k):
    """Official stop id first; plain coordinates if the planner does not know the id."""
    def pid(s):
        return f"de-DELFI_{s['ifopt']}" if s.get("ifopt") else f"{s['lat']},{s['lon']}"
    try:
        r = await S["t"].plan(pid(a), pid(b), when, arrive, cursor, **k)
        if r.get("itineraries"):
            return r
    except Upstream:
        pass
    return await S["t"].plan(f"{a['lat']},{a['lon']}", f"{b['lat']},{b['lon']}", when, arrive, cursor, **k)


def tickets(l):
    """Tickets that cover one train of a planner answer. Buses, trams and the U-Bahn take the Deutschland-Ticket."""
    if l["mode"] in LOCAL.split(","):
        return ["d"]
    return covers(l.get("displayName") or l.get("routeShortName") or "", train_number(l.get("tripShortName") or ""), l.get("agencyName"), *((nice(l[k]), l[k].get("stopId")) for k in ("from", "to")))


async def find(a, b, when, arrive, cursor, ticket, n=5, direct=False):
    """Trips the chosen ticket covers. The planner only filters by kind of train, so ask for more and sort out the rest."""
    local = f",{LOCAL}" if a.get("door") or b.get("door") else ""  # an address may need a bus or tram first
    more = {"direct": True} if direct else {}
    if ticket == "any":
        return await plan_between(a, b, when, arrive, cursor, modes=MODES + local, n=n, **more)
    # A search over all trains hides slow regional ones behind the ICE, so the Deutschland-Ticket needs its own.
    # The second one adds IC and ICE sections open to it, and regional trains filed under long distance.
    kinds = [REGIONAL, MODES] if ticket == "d" else [MODES]
    cursors = cursor.split("~") if cursor else [None] * len(kinds)
    if len(cursors) != len(kinds):
        raise HTTPException(400, "Please search again.")

    async def one(kind, at):
        good, first, last, back = [], None, None, at.startswith("EARLIER") if at else arrive
        for _ in range(3 if kind != MODES or ticket == "db" else 1):
            r = await plan_between(a, b, when, arrive, at, modes=kind + local, n=max(6, n), **more)
            first, last = first or r, r
            good += [i for i in r.get("itineraries", []) if all(ticket in tickets(l) or l["mode"] in LOCAL.split(",") for l in i["legs"] if l["mode"] != "WALK")]
            at = r.get("previousPageCursor" if back else "nextPageCursor")
            if len(good) >= 3 or not at:
                break
        ends = (last, first) if back else (first, last)
        return good, ends[0].get("previousPageCursor") or "", ends[1].get("nextPageCursor") or ""

    async def maybe(kind, at):
        return await one(kind, at) if at != "" else ([], "", "")
    got = await asyncio.gather(*(maybe(*x) for x in zip(kinds, cursors)))
    pool = {}
    for good, _, _ in got:
        for i in good:
            pool.setdefault(tuple(l["tripId"] for l in i["legs"] if l["mode"] != "WALK"), i)
    join = lambda k: "~".join(g[k] for g in got) if any(g[k] for g in got) else None
    return {"itineraries": best(list(pool.values())), "previousPageCursor": join(1), "nextPageCursor": join(2)}


def best(its):
    """Two searches overlap: drop trips that leave no later, arrive no earlier and change no less than another one."""
    rides = lambda i: sum(l["mode"] != "WALK" for l in i["legs"])
    rank = [(ts(i["startTime"]), ts(i["endTime"]), rides(i)) for i in its]
    beats = lambda x, y: x[0] >= y[0] and x[1] <= y[1] and x[2] <= y[2] and x != y
    return sorted((i for i, r in zip(its, rank) if not any(beats(o, r) for o in rank)), key=lambda i: i["startTime"])


@app.get("/api/search")
async def search(frm: str = Query(alias="from"), to: str = Query(), when: datetime | None = None, arrive: bool = False, cursor: str | None = None, ticket: Ticket = "any"):
    a, b = point_of(frm), point_of(to)
    if not a or not b or frm == to:
        raise HTTPException(400, "Please pick two different places from the list.")
    when = when or datetime.now(BERLIN)
    when = when if when.tzinfo else when.replace(tzinfo=BERLIN)
    try:
        r = await find(a, b, zulu(when), arrive, cursor, ticket)
    except Upstream as e:
        raise HTTPException(502, str(e))
    its = r.get("itineraries", [])
    plat_task = asyncio.create_task(prefetch_search_platforms(its))
    await S["w"].load([(l[k]["lat"], l[k]["lon"]) for i in its for l in i["legs"] if is_rail(l) for k in ("from", "to")])
    trips = await asyncio.to_thread(rate, its)
    try:
        prefetched = await asyncio.wait_for(plat_task, timeout=1.5)
    except (asyncio.TimeoutError, Exception):
        plat_task.cancel()
        prefetched = {}
    apply_search_platforms(trips, prefetched)
    return {"trips": trips, "next": r.get("nextPageCursor"), "previous": r.get("previousPageCursor")}


async def prefetch_search_platforms(itineraries):
    """Concurrently fetch missing first-leg departure platforms from DB's station board."""
    bd = S.get("bd")
    if not bd or not bd.on or not itineraries:
        return {}
    gaps = []
    for it in itineraries:
        first = next((l for l in it["legs"] if l["mode"] != "WALK"), None)
        if first and is_rail(first) and not first["from"].get("track") and first["from"].get("scheduledDeparture"):
            gaps.append(first)
    if not gaps:
        return {}

    async def one(l):
        s = l["from"]
        evas = S["p"].evas(s["lat"], s["lon"], s.get("stopId"))
        short = l.get("tripShortName") or title(l)
        got = await bd.board_platform(evas, short, ts(s["scheduledDeparture"]), True)
        return (l["tripId"], s["scheduledDeparture"]), got

    pairs = await asyncio.gather(*(one(l) for l in gaps), return_exceptions=True)
    return {p[0]: p[1] for p in pairs if not isinstance(p, Exception) and p[1]}


def apply_search_platforms(trips, prefetched):
    if not prefetched:
        return
    for t in trips:
        if t.get("legs") and t["legs"][0].get("rail") and not t["legs"][0]["from"].get("track"):
            l = t["legs"][0]
            if got := prefetched.get((l["tripId"], l["from"]["sched"])):
                l["from"]["track"], l["from"]["schedTrack"] = got


def near(a, b, limit=0.006):
    return bool(a and b) and abs(a["lat"] - b["lat"]) + abs(a["lon"] - b["lon"]) < limit


def rate(itineraries, weeks=True):
    trips = []
    for t, dists in odds(itineraries):
        finish(t, dists)
        trips.append(t)
    legs = [l for t in trips for l in t["legs"]]
    if weeks:
        add_weeks(legs)
    add_platforms(legs)
    return trips


def odds(itineraries):
    """Planner itineraries -> [(trip, one pair of delay distributions per leg)]."""
    P, trips, jobs = S["p"], [], []
    for it in itineraries:
        legs, walk, metres = [], 0, 0
        for l in it["legs"]:
            if l["mode"] == "WALK":
                walk += round(l["duration"] / 60)
                metres += round(l.get("distance") or 0)
                continue
            leg = {"tripId": l["tripId"], "name": title(l), "short": l.get("tripShortName") or "",
                   "headsign": l.get("headsign"), "operator": l.get("agencyName"), "rail": is_rail(l), "cancelled": bool(l.get("cancelled")),
                   "from": stop_view(l["from"], True), "to": stop_view(l["to"], False), "walk": walk if legs or it["legs"][0]["from"]["name"] == "START" else 0, "after": 0,
                   "walkM": metres if legs or it["legs"][0]["from"]["name"] == "START" else 0, "afterM": 0,
                   "startsHere": near(l.get("tripFrom"), l["from"]), "stopCount": len(l.get("intermediateStops") or []), "tickets": tickets(l)}
            walk = metres = 0
            # A delay that is already announced beats any statistic
            announced = leg["from"]["delay"] if l.get("realTime") and leg["from"]["delay"] > 0 else None
            if leg["rail"]:
                rows = P.rows(leg["name"], leg["short"], [
                    {"evas": P.evas(leg[k]["lat"], leg[k]["lon"], leg[k]["stopId"]), "lat": leg[k]["lat"], "lon": leg[k]["lon"], "when": ts(leg[k]["sched"]), "is_dep": k == "from",
                     "stop_no": (1 if k == "from" else leg["stopCount"] + 2) if leg["startsHere"] else None,  # as in the live view
                     "cur": announced or 0, "lead": minutes(ts(leg[k]["sched"]), ts(leg["from"]["sched"]))} for k in ("from", "to")])
                leg["known"] = bool(rows[1]["n_train"] or rows[1]["n_line"])
                jobs.append((leg, rows, announced))
            legs.append(leg)
        if legs and it["legs"][-1]["mode"] == "WALK" and it["legs"][-1]["to"]["name"] == "END":
            legs[-1] |= {"after": walk, "afterM": metres}
        if legs:
            trips.append({"legs": legs})
    by_leg = {}
    for model, group in ((P.before_trip, [j for j in jobs if j[2] is None]), (P.during_trip, [j for j in jobs if j[2] is not None])):
        dist = model([r for _, rows, _ in group for r in rows])
        by_leg |= {id(leg): (dist[2 * i], dist[2 * i + 1]) for i, (leg, *_) in enumerate(group)}
    ask = [j for j in jobs if j[2] is None and not j[0]["cancelled"] and j[0]["known"]]  # no guess for trains without history, often abroad
    off = P.cancelled([r for _, rows, _ in ask for r in rows])
    for i, (leg, *_) in enumerate(ask):
        leg["cancelRisk"] = round(max(off[2 * i: 2 * i + 2]), 3)
    return [(t, [by_leg.get(id(l), (point(0), point(0))) for l in t["legs"]]) for t in trips]


def title(l):
    name = l.get("displayName") or l.get("routeShortName") or l["mode"].title()
    kind = {"BUS": "Bus", "TRAM": "Tram", "FERRY": "Ferry"}.get(l["mode"])
    return f"{kind} {name}" if kind and not name.lower().startswith(kind.lower()) else name


def add_platforms(legs):
    """Where no platform is announced yet, the one this train usually has."""
    views = [(l, v, dep) for l in legs if l["rail"] for v, dep in ((l["from"], True), (l["to"], False), *((s["dep"], True) for s in l.get("stops", [])[1:-1]))]
    gaps = [(l, v, dep) for l, v, dep in views if not v["track"] and v["sched"]]
    asks = [{"short": l["short"], "evas": S["p"].evas(v["lat"], v["lon"], v["stopId"]), "when": ts(v["sched"]).astimezone(BERLIN), "is_dep": dep} for l, v, dep in gaps]
    for (_, v, _), usual in zip(gaps, S["h"].platforms(asks)):
        v["usual"] = usual and usual | {"track": label(usual["track"])}


async def announce(legs):
    """Platforms from DB's Timetables API and bahn.de (if available), then usual ones. Keeps each source for comparison."""
    rail = [l for l in legs if l.get("rail")]
    if not rail:
        return
    before, cached_bd = {}, {}
    has_cached_bd = False
    for l in rail:
        raw = l.pop("_transitous", None) or {}
        if "_bahn" in l:
            has_cached_bd = True
            for k, v in (l.pop("_bahn") or {}).items():
                if v:
                    cached_bd[id(l), k] = v
        for k in ("from", "to"):
            s = l[k]
            s["evas"] = S["p"].evas(s["lat"], s["lon"], s.get("stopId"))
            r = raw.get(k) or s
            before[id(l), k] = {key: r.get(key) for key in ("track", "schedTrack", "sched", "real", "delay", "cancelled")}

    db, bd = S["db"], S.get("bd")

    async def grab(src, limit):
        if not src or not src.on:
            return {}
        try:
            return await asyncio.wait_for(src.fill(rail), timeout=limit)
        except asyncio.TimeoutError:
            log.warning("%s timed out", type(src).__name__)
            return {}

    if has_cached_bd:
        db_hits, bd_hits = await grab(db, 2.5), cached_bd
    else:
        db_hits, bd_hits = await asyncio.gather(grab(db, 2.5), grab(bd, 3.5))
    for l in rail:
        for k in ("from", "to"):
            s = l[k]
            s.pop("evas", None)
            if hit := bd_hits.get((id(l), k)):
                if hit.get("track"):
                    s["track"] = hit["track"]
                if hit.get("schedTrack"):
                    s["schedTrack"] = hit["schedTrack"]
                if k == "from" and hit.get("occupancy"):
                    l["occupancy"] = hit["occupancy"]

        def db_view(k):
            h = db_hits.get((id(l), k))
            return {"track": h[0], "schedTrack": h[1], "busy": bool(h[2] & BUSY), "short": bool(h[2] & SHORT)} if h else None

        def bd_view(k):
            h = bd_hits.get((id(l), k))
            return {"track": h["track"], "schedTrack": h["schedTrack"], "sched": h.get("sched"), "real": h.get("real"),
                    "delay": h.get("delay"), "occupancy": h["occupancy"], "messages": h["messages"],
                    "cancelled": h["cancelled"], "journeyId": h["journeyId"]} if h else None

        l["sources"] = {"transitous": {k: before[id(l), k] for k in ("from", "to")},
                        "db": {"on": db.on, "from": db_view("from"), "to": db_view("to")},
                        "bahn": {"on": bool(bd and bd.on), "from": bd_view("from"), "to": bd_view("to")}}
    await asyncio.to_thread(add_platforms, legs)


def add_weeks(legs):
    """Attach the last seven days at the station where you get off, falling back along the same train's earlier stops for through-trains."""
    legs = [l for l in legs if l["rail"]]
    P = S["p"]
    ask = []
    for l in legs:
        alt = []
        stops = l.get("stops") or []
        if len(stops) >= 2:
            for st in reversed(stops[1:-1]):
                v = st.get("arr") or {}
                if v.get("sched"):
                    alt.append({"evas": P.evas(v["lat"], v["lon"], v.get("stopId")), "when": ts(v["sched"]).astimezone(BERLIN), "is_dep": False})
        if l["from"].get("sched"):
            alt.append({"evas": P.evas(l["from"]["lat"], l["from"]["lon"], l["from"].get("stopId")), "when": ts(l["from"]["sched"]).astimezone(BERLIN), "is_dep": True})
        ask.append({"name": l["name"], "short": l["short"], "evas": P.evas(l["to"]["lat"], l["to"]["lon"], l["to"]["stopId"]),
                    "when": ts(l["to"]["sched"]).astimezone(BERLIN), "is_dep": False, "alt": alt})
    for leg, week in zip(legs, S["h"].weeks(ask)):
        leg["week"] = week


def finish(trip, dists):
    legs, ok = trip["legs"], 1.0
    for i, (leg, (dep, arr)) in enumerate(zip(legs, dists)):
        leg["depRisk"], leg["arrRisk"] = summary(dep), summary(arr)
        if i:
            prev = legs[i - 1]
            gap = minutes(ts(leg["from"]["sched"]), ts(prev["to"]["sched"]))
            dead = leg["cancelled"] or prev["cancelled"] or leg["from"]["cancelled"] or prev["to"]["cancelled"]
            p = 0.0 if dead else p_connection(dists[i - 1][1], dep, gap - leg["walk"])
            leg["connection"] = {"p": round(p, 3), "gap": gap, "walk": leg["walk"]}
            ok *= p
    trip["ok"] = round(0.0 if any(l["cancelled"] for l in legs) else ok, 3)
    trip["arrival"] = summary(dists[-1][1])


class Stop(BaseModel):
    name: str
    lat: float
    lon: float
    stopId: str | None = None
    sched: str


class Leg(BaseModel):
    tripId: str = Field(max_length=200)
    name: str
    short: str = ""
    rail: bool = True
    walk: int = 0
    after: int = 0  # minutes on foot from the last station to the door
    walkM: int = 0  # the same in metres, 0 if unknown
    afterM: int = 0
    frm: Stop = Field(alias="from")
    to: Stop


class Saved(BaseModel):
    legs: list[Leg] = Field(min_length=1, max_length=8)


async def fetch_leg(leg: Leg):
    """Trip ids change when the timetable is re-imported, so look the train up again if needed."""
    try:
        return leg.tripId, *await S["t"].trip(leg.tripId)
    except Upstream as first:
        when = (ts(leg.frm.sched) - timedelta(minutes=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            r = await S["t"].plan(f"{leg.frm.lat},{leg.frm.lon}", f"{leg.to.lat},{leg.to.lon}", when)
            for it in r.get("itineraries", []):
                for l in it["legs"]:
                    if l.get("tripId") and l.get("tripShortName") == leg.short and leg.short:
                        return l["tripId"], *await S["t"].trip(l["tripId"])
        except Upstream:
            pass
        raise first


def locate(stops, want: Stop, dep, start=0):
    """Same scheduled time and closest position."""
    key, best = "scheduledDeparture" if dep else "scheduledArrival", None
    for i in range(start, len(stops)):
        s = stops[i]
        dist = abs(s["lat"] - want.lat) + abs(s["lon"] - want.lon)
        if dist < 0.02:
            off = abs(minutes(ts(s[key]), ts(want.sched))) if s.get(key) else 999
            if best is None or (off, dist) < best[0]:
                best = ((off, dist), i)
    return best[1] if best else None


def merge_bahn(stops, hits):
    """Use bahn.de's actual times and platforms for the stops of the same journey."""
    halts = next((h["stops"] for h in (hits or {}).values() if h and h.get("stops")), None)
    if not halts:
        return stops

    def close(a, b):
        return a and b and abs((a - b).total_seconds()) <= 120

    out = []
    for s in stops:
        s = dict(s)
        sd, sa = ts(s.get("scheduledDeparture")), ts(s.get("scheduledArrival"))
        h = (next((h for h in halts if close(sd, h.get("depSched"))), None) if sd else None) or (next((h for h in halts if close(sa, h.get("arrSched"))), None) if sa else None)
        if h:
            if h.get("depReal"):
                s["departure"] = h["depReal"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if h.get("arrReal"):
                s["arrival"] = h["arrReal"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if h.get("actual"):
                s["track"] = label(h["actual"])
            if h.get("planned"):
                s["scheduledTrack"] = label(h["planned"])
            if h.get("cancelled"):
                s["cancelled"] = True
        out.append(s)
    return out


def track(leg: Leg, trip_id, fetched, trip, now, hits=None):
    P, t = S["p"], trip["legs"][0]
    stops = [t["from"], *(t.get("intermediateStops") or []), t["to"]]
    a = locate(stops, leg.frm, True)
    b = locate(stops, leg.to, False, (a or 0) + 1)
    if a is None or b is None:
        raise ValueError("stop not found in trip")
    raw = {"from": stop_view(stops[a], True), "to": stop_view(stops[b], False)}
    stops = merge_bahn(stops, hits)
    live = bool(t.get("realTime")) or any(h and h.get("real") is not None for h in (hits or {}).values())
    out = {"tripId": trip_id, "name": leg.name, "short": leg.short, "rail": leg.rail, "walk": leg.walk, "after": leg.after, "walkM": leg.walkM, "afterM": leg.afterM, "live": live, "fetched": fetched,
           "cancelled": bool(t.get("cancelled")), "headsign": t.get("headsign"), "operator": t.get("agencyName"), "startsHere": a == 0,
           "tickets": covers(leg.name, train_number(leg.short), t.get("agencyName"), *((nice(s), s.get("stopId")) for s in (stops[a], stops[b]))), "from": stop_view(stops[a], True), "to": stop_view(stops[b], False),
           "alerts": [x.get("headerText") for x in t.get("alerts") or [] if x.get("headerText")][:3], "_transitous": raw, "_bahn": hits or {}}
    # Last thing we know for sure: the latest stop the train has already left or reached
    passed, cur, origin = None, None, None
    for i, s in enumerate(stops):
        for k in ("arrival", "departure"):
            if live and not s.get("cancelled") and s.get(k) and s.get("scheduled" + k.capitalize()) and ts(s[k]) <= now:
                passed, cur, origin = i, minutes(ts(s[k]), ts(s["scheduled" + k.capitalize()])), ts(s["scheduled" + k.capitalize()])
    if live and passed is None and stop_view(stops[0], True)["delay"] > 0:  # not started, but already announced late
        passed, cur, origin = 0, stop_view(stops[0], True)["delay"], ts(stops[0]["scheduledDeparture"])
    out["position"] = {"index": passed, "delay": cur, "stop": nice(stops[passed]), "started": ts(stops[passed].get("departure") or stops[passed]["arrival"]) <= now} if passed is not None else None
    out["stops"] = [{"name": nice(s), "arr": stop_view(s, False), "dep": stop_view(s, True), "cancelled": bool(s.get("cancelled")),
                     "passed": live and ts(s.get("departure") or s.get("arrival")) <= now} for s in stops[a:b + 1]]
    result, rows, slot = [None, None], [], []
    for j, (i, k) in enumerate(((a, "from"), (b, "to"))):
        v = out[k]
        if live and ts(v["real"]) <= now:
            result[j] = point(v["delay"])
        elif not leg.rail:
            result[j] = point(v["delay"])
        else:
            rows.append({"evas": P.evas(v["lat"], v["lon"], v["stopId"]), "lat": v["lat"], "lon": v["lon"], "when": ts(v["sched"]), "is_dep": k == "from", "stop_no": i + 1,
                         "cur": cur or 0, "lead": max(0, minutes(ts(v["sched"]), origin)) if origin else 0, "stops_ahead": max(1, i - (passed or 0))})
            slot.append((j, v))
    if rows:
        feats = P.rows(leg.name, leg.short, rows)
        ds = P.before_trip(feats) if cur is None else P.during_trip(feats)
        if cur is None and not out["cancelled"] and len(feats) == 2 and (feats[1]["n_train"] or feats[1]["n_line"]):
            out["cancelRisk"] = round(max(P.cancelled(feats)), 3)
        for d, (j, v) in zip(ds, slot):
            result[j] = not_before(d, minutes(now, ts(v["sched"]))) if now > ts(v["sched"]) else d
    return out, tuple(result)


async def bahn_hits(legs):
    """bahn.de matches by (leg index, end) for live times, platforms and occupancy."""
    bd = S.get("bd")
    if not bd or not bd.on:
        return {}

    async def one(i, leg, k):
        s = leg.frm if k == "from" else leg.to
        evas = S["p"].evas(s.lat, s.lon, s.stopId)
        return (i, k), await bd.stop(evas, leg.short or leg.name, ts(s.sched), k == "from")

    try:
        pairs = await asyncio.wait_for(
            asyncio.gather(*(one(i, l, k) for i, l in enumerate(legs) if l.rail for k in ("from", "to")), return_exceptions=True),
            timeout=3.5,
        )
    except asyncio.TimeoutError:
        log.warning("bahn.de timed out")
        return {}
    out = {}
    for pair in pairs:
        if isinstance(pair, Exception):
            log.warning("bahn.de: %s", type(pair).__name__)
        elif pair[1]:
            out[pair[0]] = pair[1]
    return out


async def status(legs):
    """Live view and delay distributions for each leg."""
    now = datetime.now(timezone.utc)
    got, hits, _ = await asyncio.gather(
        asyncio.gather(*(fetch_leg(l) for l in legs), return_exceptions=True),
        bahn_hits(legs),
        S["w"].load([(s.lat, s.lon) for l in legs if l.rail for s in (l.frm, l.to)]),
    )
    return await asyncio.to_thread(_status, legs, got, now, hits)


def _status(saved, got, now, hits=None):
    legs, dists, problems = [], [], []
    for i, (leg, g) in enumerate(zip(saved, got)):
        try:
            if isinstance(g, Exception):
                raise g
            o, d = track(leg, *g, now, {k: (hits or {}).get((i, k)) for k in ("from", "to")})
        except (Upstream, ValueError, KeyError) as e:
            log.warning("no live data for %s: %s", leg.name, e)
            problems.append(leg.name)
            v = lambda s: {**s.model_dump(), "real": s.sched, "delay": 0, "track": None, "schedTrack": None, "cancelled": False}
            o = {"tripId": leg.tripId, "name": leg.name, "short": leg.short, "rail": leg.rail, "walk": leg.walk, "after": leg.after, "walkM": leg.walkM, "afterM": leg.afterM, "live": False, "cancelled": False,
                 "from": v(leg.frm), "to": v(leg.to), "stops": [], "position": None, "alerts": [], "missing": True}
            if leg.rail:
                P = S["p"]
                d = tuple(P.before_trip(P.rows(leg.name, leg.short, [{"evas": P.evas(s.lat, s.lon, s.stopId), "lat": s.lat, "lon": s.lon, "when": ts(s.sched), "is_dep": x} for s, x in ((leg.frm, True), (leg.to, False))])))
            else:
                d = (point(0), point(0))
        legs.append(o)
        dists.append(d)
    return legs, dists, problems


@app.post("/api/live")
async def live(saved: Saved):
    legs, dists, problems = await status(saved.legs)
    trip = {"legs": legs}
    finish(trip, dists)
    await asyncio.gather(asyncio.to_thread(add_weeks, legs), announce(legs))
    return {**trip, "now": time.time(), "problems": problems}


@app.post("/api/compare")
async def compare(saved: Saved):
    """The same trip with platform and crowding data from each source, side by side."""
    legs, _, problems = await status(saved.legs)
    await announce(legs)
    return {"legs": [{"tripId": l["tripId"], "name": l["name"], "short": l["short"], "cancelled": l["cancelled"],
                      "from": l["from"], "to": l["to"], "sources": l.get("sources"), "busyNow": l.get("busyNow", False),
                      "shortNow": l.get("shortNow", False), "occupancy": l.get("occupancy", {})} for l in legs], "problems": problems}


class Swap(Saved):
    at: int = Field(ge=0, le=8)  # the change before leg number `at`; 0 = start, len(legs) = end of the trip
    dir: Literal["earlier", "later"]
    ticket: Ticket = "any"


def place(stop: Stop):
    """Station-level place for the planner (a saved stop may point to one platform)."""
    evas = S["p"].official(stop.stopId)
    s = S["by_eva"].get(evas[0]) if evas else None
    return {"lat": stop.lat, "lon": stop.lon, "ifopt": s["ifopt"] if s else None, "door": not s}


def zulu(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@app.post("/api/swap")
async def swap(q: Swap):
    """Other trains for one side of a change: earlier ones into it, or later ones out of it."""
    legs, at, n = q.legs, q.at, len(q.legs)
    if at > n or (q.dir == "earlier" and at == 0) or (q.dir == "later" and at == n):
        raise HTTPException(400, "There is no train on that side.")
    now = datetime.now(timezone.utc)
    early = q.dir == "earlier"
    old = legs[:at] if early else legs[at:]
    keep = legs[at:] if early else legs[:at]
    a, b = place(old[0].frm), place(old[-1].to)
    edge = ts(old[-1].to.sched) - timedelta(minutes=1) if early else ts(old[0].frm.sched) + timedelta(minutes=1)
    try:
        (kept, kd, _), r = await asyncio.gather(status(keep), find(a, b, zulu(edge), early, None, q.ticket))
    except Upstream as e:
        raise HTTPException(502, str(e))
    same = tuple(l.short or l.name for l in old)
    options = []
    for t, d in await asyncio.to_thread(odds, r.get("itineraries", [])):
        first, final = t["legs"][0], t["legs"][-1]
        if tuple(l["short"] or l["name"] for l in t["legs"]) == same or any(l["cancelled"] for l in t["legs"]):
            continue
        if ts(first["from"]["real"]) < now or (early and ts(final["to"]["sched"]) > edge) or (not early and ts(first["from"]["sched"]) < edge):
            continue
        options.append((t["legs"], d))
    options.sort(key=lambda o: ts(o[0][-1]["to"]["sched"]) if not early else -ts(o[0][0]["from"]["sched"]).timestamp())
    options = options[:4]

    async def join(new, nd):
        full, dists = (new + [dict(l) for l in kept], nd + kd) if early else ([dict(l) for l in kept] + new, kd + nd)
        if 0 < (i := len(new) if early else at) < len(full):
            full[i]["walk"], full[i]["walkM"] = await walk_between(full[i - 1]["to"], full[i]["from"], legs[at])
        if early or at == 0:
            full[0] |= {"walk": legs[0].walk, "walkM": legs[0].walkM}
        if not early or at == n:
            full[-1] |= {"after": legs[-1].after, "afterM": legs[-1].afterM}
        trip = {"legs": full}
        for l in full:
            l.pop("_transitous", None)
            l.pop("_bahn", None)
        finish(trip, dists)
        return trip | {"changed": [0, len(new)] if early else [at, len(full)], "earlier": minutes(ts(legs[0].frm.sched), ts(full[0]["from"]["sched"])),
                       "later": minutes(ts(full[-1]["to"]["sched"]), ts(legs[-1].to.sched))}

    trips = await asyncio.gather(*(join(*o) for o in options))
    every = [l for t in trips for l in t["legs"]]
    await asyncio.to_thread(add_weeks, every)
    await asyncio.to_thread(add_platforms, every)
    return {"options": trips}


async def walk_between(a, b, usual):
    """Minutes and metres between two platforms, never less than the planner's usual two minutes."""
    try:
        w = await S["t"].walk(a["stopId"], b["stopId"]) if a.get("stopId") and b.get("stopId") else None
    except Upstream:
        w = None
    return (max(2, math.ceil(w[0])), round(w[1])) if w and w[1] > 5 else (max(2, usual.walk), usual.walkM)


async def ride(leg: Leg):
    """The full run of a train plus where you get on and off."""
    _, _, trip = await fetch_leg(leg)
    t = trip["legs"][0]
    stops = [t["from"], *(t.get("intermediateStops") or []), t["to"]]
    a = locate(stops, leg.frm, True)
    b = locate(stops, leg.to, False, (a or 0) + 1)
    if a is None or b is None:
        raise ValueError("stop not found in trip")
    return t, stops, a, b


async def per_leg(legs, work):
    """Run one job per leg; a leg without an answer becomes None instead of failing the whole page."""
    out = await asyncio.gather(*(work(i, l) for i, l in enumerate(legs)), return_exceptions=True)
    for l, o in zip(legs, out):
        if isinstance(o, Exception):
            log.info("%s: %s %s", l.name, type(o).__name__, o)
            if not isinstance(o, (Upstream, ValueError, KeyError, LookupError)):
                log.error("detail failed", exc_info=o)
    return {"legs": [None if isinstance(o, Exception) else o for o in out]}


class Route(Saved):
    network: Literal[tuple(NETWORKS)] | None = None


@app.post("/api/route")
async def route(q: Route):
    """Line on the map with mobile coverage, and the stretches with weak signal in minutes of the trip."""
    async def work(_, leg):
        parts = await ride(leg)
        try:
            return await signal(*parts, q.network, leg.name)
        except LookupError:
            if not q.network:
                raise
            return await signal(*parts, None, leg.name)  # the map of this one network is down
    return await per_leg(q.legs, work) | {"stand": S["c"].stand}


async def signal(t, stops, a, b, network=None, name=""):
    ll = decode(t["legGeometry"]["points"], t["legGeometry"].get("precision", 6))
    cum = cumulative(ll)
    ds = along(ll, cum, [(s["lat"], s["lon"]) for s in stops])
    keep = (cum >= ds[a]) & (cum <= ds[b])
    if keep.sum() < 2:
        raise ValueError("no route shape")
    pts, d, lv, why = await S["c"].along(ll[keep], network, tunnels=not line_key(name).startswith("S"))  # S-Bahn tunnels have aerials
    d = d + cum[keep][0]
    # time at every point: straight line between the planned times of the stops
    knots, times = [], []
    for i in range(a, b + 1):
        for k in ("arrival", "departure"):
            v = stops[i].get(k)
            if v and not (i == a and k == "arrival") and not (i == b and k == "departure"):
                knots.append(ds[i])
                times.append(ts(v).timestamp())
    knots, times = np.maximum.accumulate(knots) + np.arange(len(knots)) * 1e-3, np.maximum.accumulate(times)
    when = np.interp(d, knots, times)
    cut = np.flatnonzero(np.diff(lv) | np.diff(why)) + 1
    parts = []
    for i, j in zip(np.r_[0, cut], np.r_[cut, len(lv)]):
        end = min(j, len(lv) - 1)  # share the border point so the line has no gaps
        parts.append({"level": int(lv[i]), "why": WHY[why[i]], "from": round(when[i]), "to": round(when[end]), "points": [[round(float(y), 5), round(float(x), 5)] for x, y in pts[i:end + 1]]})
    known = lv >= 0
    mid = (when[1:] + when[:-1]) / 2
    span = np.diff(when)
    share = lambda m: round(float(span[m[:-1]].sum() / max(span.sum(), 1)), 3)
    weak = []
    for p in parts:
        if p["level"] not in (0, 1) or p["why"] == "tunnel":
            continue
        if weak and p["from"] - weak[-1]["to"] < 45:
            weak[-1]["to"] = p["to"]
            weak[-1]["none"] |= p["level"] == 0
        else:
            weak.append({"from": p["from"], "to": p["to"], "none": p["level"] == 0})
    for w in weak:
        at = int(np.abs(mid - (w["from"] + w["to"]) / 2).argmin())
        i = min(range(a, b + 1), key=lambda i: abs(ds[i] - d[at]))
        w["near"] = nice(stops[i])
    weak = [w for w in weak if w["to"] - w["from"] >= 45]
    return {"network": network, "km": round((ds[b] - ds[a]) / 1000), "parts": parts, "weak": weak, "good": share(lv >= 3), "ok": share(lv == 2), "poor": share((lv == 0) | (lv == 1)),
            "abroad": share(~known), "tunnel": share(why == WHY.index("tunnel")), "measured": bool(S["c"].phones), "stops": [{"name": nice(s), "lat": s["lat"], "lon": s["lon"], "arr": s.get("arrival"), "at": s.get("departure") or s.get("arrival")} for s in stops[a:b + 1]]}


class Also(Saved):
    ticket: Ticket = "any"


@app.post("/api/also")
async def also(q: Also):
    """The next direct trains between the two stops of each leg."""
    now = datetime.now(timezone.utc)

    async def work(_, leg):
        a, b, planned = place(leg.frm), place(leg.to), ts(leg.frm.sched)
        if not leg.rail:
            a["door"] = True  # so that buses, trams and the U-Bahn count
        r = await find(a, b, zulu(max(now, planned)), False, None, q.ticket, 10, True)
        good = {}
        for it in r.get("itineraries", []):
            rides = [l for l in it["legs"] if l["mode"] != "WALK"]
            if len(rides) != 1 or not near(rides[0]["from"], a, .01) or not near(rides[0]["to"], b, .01):
                continue
            l = rides[0]
            mine = leg.name == title(l) or leg.tripId == l["tripId"] or (leg.short and leg.short == l.get("tripShortName"))
            if not (mine and ts(l["from"]["scheduledDeparture"]) == planned):
                good.setdefault((l["from"]["scheduledDeparture"], l.get("tripShortName") or l["tripId"]), it | {"legs": [l]})
        return {"trips": (await asyncio.to_thread(rate, list(good.values()), False))[:8]}
    return await per_leg(q.legs, work)


class Spot(BaseModel):
    name: str = ""
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    stopId: str | None = None


class Food(BaseModel):
    at: Spot  # where you get off, or wait
    back: Spot | None = None  # where the next train leaves, if that is another platform
    when: datetime  # when you can start walking
    goal: Spot | None = None  # end of the trip, to look for trains after the break
    after: datetime | None = None  # only trains after this moment are of use
    ticket: Ticket = "any"


@app.post("/api/food")
async def food(q: Food):
    """Places to eat near a stop with the way there and back, and the trains you could take afterwards."""
    if q.when.tzinfo is None or (q.after and q.after.tzinfo is None):
        raise HTTPException(422, "The time needs a time zone.")
    found = await around(S["osm"].client, q.at.lat, q.at.lon)
    if found is None:
        raise HTTPException(502, "The map with food places did not answer. Please try again in a moment.")
    near, here, there = close_by(found, q.at.lat, q.at.lon), (q.at.lat, q.at.lon), (q.back or q.at)
    spots = [(p["lat"], p["lon"]) for p in near]

    async def later():
        if not q.goal:
            return []
        try:
            r = await find(place(q.at), place(q.goal), zulu(max(q.when + timedelta(minutes=4), q.after or q.when)), False, None, q.ticket, 10)
        except Upstream:
            return []
        out = []
        for it in r.get("itineraries", []):
            legs = [l for l in it["legs"] if l["mode"] != "WALK"]
            if legs and not any(l.get("cancelled") for l in legs):
                out.append({"leave": it["startTime"], "dep": legs[0]["startTime"], "arr": it["endTime"], "names": [title(l) for l in legs], "track": label(legs[0]["from"].get("track"))})
        return sorted(out, key=lambda o: ts(o["arr"]))
    try:
        out, back, trains = await asyncio.gather(S["t"].reach(here, spots), S["t"].reach((there.lat, there.lon), spots, True), later()) if spots else ([], [], [])
    except Upstream as e:
        raise HTTPException(502, str(e))

    def view():
        rows = []
        for p, a, b in zip(near, out, back):
            if a is not None and b is not None and a <= 900:
                rows.append({k: p[k] for k in ("name", "kind", "lat", "lon")} | {"out": round(a), "back": round(b)} | hours(p["hours"], q.when + timedelta(seconds=a)))
        return sorted(rows, key=lambda r: r["out"] + r["back"])
    return {"places": await asyncio.to_thread(view), "later": trains}


@app.post("/api/platform")
async def platform(q: Saved):
    """When can I get on? Arrival of the train at your station, or the train it is made from."""
    async def work(_, leg):
        t, stops, a, _ = await ride(leg)
        s, guess = await with_track(leg.short, stops[a], True)
        dep, sched = ts(s["departure"]), ts(s["scheduledDeparture"])
        out = {"startsHere": a == 0, "track": s.get("track"), "guess": guess, "departure": s["departure"], "comesFrom": nice(stops[0]) if a else None}
        if a:
            arr = ts(s.get("arrival"))
            return out | {"arrival": s.get("arrival"), "schedArrival": s.get("scheduledArrival"), "wait": max(0, minutes(dep, arr)) if arr else None}
        return out | {"inbound": await inbound(s, sched)}
    return await per_leg(q.legs, work)


async def inbound(s, sched):
    """Last train that ended on this track before ours leaves from it. A guess, so the page says "probably"."""
    if not s.get("track") or not s.get("stopId"):
        return None
    root = lambda x: (x or "").split("_")[-1].split(":")[:3]
    arr, dep = await asyncio.gather(*(S["t"].board(s["stopId"], zulu(sched), k) for k in (True, False)))
    here = lambda x: x["place"].get("track") == s["track"] and not x.get("cancelled")
    best = None
    for x in arr:
        at = ts(x["place"].get("scheduledArrival"))
        if at and here(x) and x.get("tripTo") and near(x["tripTo"], s) and timedelta(minutes=2) <= sched - at <= timedelta(minutes=100) and (best is None or at > best[0]):
            best = (at, x)
    if not best or any(here(x) and best[0] < ts(x["place"].get("scheduledDeparture") or x["place"]["scheduledArrival"]) < sched and near(x.get("tripFrom"), s) for x in dep):
        return None  # nothing found, or another train left from this track in between
    x = best[1]
    real = ts(x["place"].get("arrival")) or best[0]
    return {"name": x.get("displayName") or x.get("routeShortName"), "from": nice(x["tripFrom"]) if x.get("tripFrom") else None, "sched": x["place"]["scheduledArrival"],
            "real": real.isoformat(), "delay": minutes(real, best[0]), "tight": minutes(sched, real) < 5}


async def with_track(short, stop, dep):
    """A planner stop with a platform if one can be found, and whether it is only the usual one. The original stays untouched (it is cached)."""
    if stop.get("track"):
        return stop, False
    v = stop_view(stop, dep)
    evas = S["p"].evas(v["lat"], v["lon"], v["stopId"])
    bd = S.get("bd")
    if bd and bd.on:
        b = await bd.stop(evas, short, ts(v["sched"]), dep)
        if b and b.get("track"):
            return stop | {"track": b["track"]}, False
    hit = await S["db"].stop(evas, short, ts(v["sched"]), dep)
    if hit and hit[0]:
        return stop | {"track": hit[0]}, False
    usual = (await asyncio.to_thread(S["h"].platforms, [{"short": short, "evas": evas, "when": ts(v["sched"]).astimezone(BERLIN), "is_dep": dep}]))[0]
    return stop | {"track": usual["track"] if usual else None}, bool(usual)


@app.post("/api/boarding")
async def boarding(q: Saved):
    """Front, middle or rear: where to sit so that the way to the next train (or the exit) is short."""
    async def work(i, leg):
        t, stops, a, b = await ride(leg)
        nxt = q.legs[i + 1] if i + 1 < len(q.legs) else None
        s, guess = await with_track(leg.short, stops[b], False)
        if not s.get("track"):
            return {"waiting": True, "station": nice(s)}
        evas = S["p"].official(s.get("stopId"))
        st = S["by_eva"].get(evas[0]) if evas else None
        goal = next_track = None
        if nxt:
            _, nstops, na, _ = await ride(nxt)
            to, unsure = await with_track(nxt.short, nstops[na], True)
            goal, next_track, guess = to.get("stopId"), to.get("track"), guess or unsure
        elif st:
            goal = f"{st['lat']},{st['lon']}"

        async def steps():
            try:
                w = await S["t"].walk(s["stopId"], goal) if goal and s.get("stopId") else None
            except Upstream:
                w = None
            return w[2] if w and w[1] > 5 else None
        osm, way = await asyncio.gather(S["osm"].station((st or {}).get("ifopt") or f"{s['lat']:.4f},{s['lon']:.4f}", s["lat"], s["lon"]), steps())
        if not osm:
            raise LookupError("no platform map")
        cat = re.match(r"[A-Z]*", line_key(leg.name)).group(0)
        out = await asyncio.to_thread(advise, osm, stops, a, b, t["legGeometry"], cat, bare(s.get("track")), way, bare(next_track))
        return out | {"goal": "change" if nxt else "exit", "next": label(next_track), "station": nice(s), "guess": guess}
    return await per_leg(q.legs, work)


class SyncPlace(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    kind: str | None = Field(default=None, max_length=40)
    label: str | None = Field(default=None, max_length=40)
    addedAt: int = Field(default=0, ge=0)


class SyncRoute(BaseModel):
    frm: SyncPlace = Field(alias="from")
    to: SyncPlace
    label: str | None = Field(default=None, max_length=60)
    addedAt: int = Field(default=0, ge=0)
    model_config = ConfigDict(populate_by_name=True)


class SyncTrip(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    legs: list[Leg] = Field(min_length=1, max_length=8)
    updatedAt: int = Field(default=0, ge=0)


class SyncPrefs(BaseModel):
    ticket: Ticket = "any"
    network: Literal[tuple(NETWORKS)] | None = None
    theme: Literal["light", "dark"] | None = None
    sort: Literal["time", "safe", "fast"] = "time"
    updatedAt: int = Field(default=0, ge=0)


class SyncData(BaseModel):
    trips: list[SyncTrip] = Field(default_factory=list, max_length=100)
    places: list[SyncPlace] = Field(default_factory=list, max_length=60)
    routes: list[SyncRoute] = Field(default_factory=list, max_length=40)
    recent: list[SyncRoute] = Field(default_factory=list, max_length=10)
    prefs: SyncPrefs = Field(default_factory=SyncPrefs)
    removed: dict[str, int] = Field(default_factory=dict, max_length=200)


class SyncUpdate(BaseModel):
    rev: int = Field(ge=1)
    data: SyncData
    force: bool = False


NO_STORE = {"Cache-Control": "no-store"}


def sync_key_or_400(key: str | None) -> str:
    if not valid_key(key):
        raise HTTPException(400, "Invalid sync key.")
    return key


@app.post("/api/sync")
def sync_create(q: SyncData):
    """Create a new anonymous sync vault and return its secret key."""
    try:
        out = S["v"].create(q.model_dump(by_alias=True))
    except TooLarge as e:
        raise HTTPException(413, str(e))
    return JSONResponse(out, status_code=201, headers=NO_STORE)


@app.get("/api/sync")
def sync_get(x_sync_key: str | None = Header(default=None, alias="X-Sync-Key")):
    """Read the synced trips, starred places, routes and settings for this key."""
    out = S["v"].get(sync_key_or_400(x_sync_key))
    if not out:
        raise HTTPException(404, "Sync key not found. It may have been deleted.")
    return JSONResponse(out, headers=NO_STORE)


@app.put("/api/sync")
def sync_put(q: SyncUpdate, x_sync_key: str | None = Header(default=None, alias="X-Sync-Key")):
    """Save an updated snapshot. Returns 409 with the server copy if another device wrote first."""
    key = sync_key_or_400(x_sync_key)
    try:
        out = S["v"].put(key, q.rev, q.data.model_dump(by_alias=True), force=q.force)
    except TooLarge as e:
        raise HTTPException(413, str(e))
    except Conflict as c:
        return JSONResponse({"detail": str(c), "rev": c.rev, "data": c.data, "updatedAt": c.updated_at}, status_code=409, headers=NO_STORE)
    if not out:
        raise HTTPException(404, "Sync key not found. It may have been deleted.")
    return JSONResponse(out, headers=NO_STORE)


@app.delete("/api/sync")
def sync_delete(x_sync_key: str | None = Header(default=None, alias="X-Sync-Key")):
    """Delete the server copy for this key."""
    if not S["v"].delete(sync_key_or_400(x_sync_key)):
        raise HTTPException(404, "Sync key not found.")
    return JSONResponse({"deleted": True}, headers=NO_STORE)


def decode_share_trip(packed: str):
    """Decode a URL-safe base64 packed trip into (title, description) for link previews, or None."""
    if not packed or len(packed) > 8192 or not re.fullmatch(r"[A-Za-z0-9_-]+", packed):
        return None
    try:
        pad = "=" * (-len(packed) % 4)
        legs = json.loads(base64.urlsafe_b64decode(packed + pad).decode("utf-8"))
        if not isinstance(legs, list) or not legs or len(legs) > 8:
            return None
        origin, dest = str(legs[0][5][0]), str(legs[-1][6][0])
        dep_t, arr_t = ts(str(legs[0][5][4])), ts(str(legs[-1][6][4]))
        trains = [re.sub(r"\s*\(.*?\)", "", str(l[1])).strip() or str(l[1]) for l in legs]
        title_txt = f"{origin} → {dest}"
        bits = []
        if dep_t and arr_t:
            d0, d1 = dep_t.astimezone(BERLIN), arr_t.astimezone(BERLIN)
            bits.append(f"{d0.strftime('%a %d %b').replace(' 0', ' ')} · {d0.strftime('%H:%M')} – {d1.strftime('%H:%M')}")
        if trains:
            bits.append(" → ".join(trains))
        bits.append("Live times & connection odds on Anschluss")
        return title_txt, " · ".join(bits)
    except Exception:
        return None


@app.get("/t/{packed}")
def share_preview(packed: str, request: Request):
    """Serve Open Graph metadata for shared trip links (WhatsApp/Telegram/iMessage) and redirect to the SPA."""
    decoded = decode_share_trip(packed)
    safe_packed = packed if decoded else ""
    target = f"/#/trip/{safe_packed}" if safe_packed else "/#/"
    title_txt, desc_txt = decoded or ("Anschluss", "Live German trains, connection odds and trackside signal.")
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    base = f"{proto}://{host}".rstrip("/")
    page_url = f"{base}/t/{safe_packed}" if safe_packed else f"{base}/"
    img_url = f"{base}/icon-512.png"
    e = html.escape
    body = (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{e(title_txt)} · Anschluss</title>'
        f'<meta name="description" content="{e(desc_txt)}">'
        f'<meta property="og:type" content="website">'
        f'<meta property="og:site_name" content="Anschluss">'
        f'<meta property="og:title" content="{e(title_txt)}">'
        f'<meta property="og:description" content="{e(desc_txt)}">'
        f'<meta property="og:url" content="{e(page_url)}">'
        f'<meta property="og:image" content="{e(img_url)}">'
        f'<meta name="twitter:card" content="summary">'
        f'<meta name="twitter:title" content="{e(title_txt)}">'
        f'<meta name="twitter:description" content="{e(desc_txt)}">'
        f'<meta http-equiv="refresh" content="0;url={e(target)}">'
        f'<script>location.replace({json.dumps(target)});</script>'
        f'</head><body><p><a href="{e(target)}">{e(title_txt)}</a></p></body></html>'
    )
    return HTMLResponse(body, headers={"Cache-Control": "no-cache"})


class Site(StaticFiles):
    """Browsers must ask for a newer page every time (a short "not changed" is the usual answer). Fonts and the map library stay saved."""
    def file_response(self, full_path, *args, **kw):
        r = super().file_response(full_path, *args, **kw)
        if not {"fonts", "vendor"} & set(Path(full_path).parts):
            r.headers["Cache-Control"] = "no-cache"
        return r


app.mount("/", Site(directory=Path(__file__).parent / "static", html=True))
