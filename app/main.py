"""Web server: station search, trip search with probabilities, and live tracking."""
import asyncio
import json
import logging
import time
import unicodedata
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .predictor import BERLIN, GRID, RAIL, Predictor, p_connection, summary
from .transit import Transitous, Upstream

log = logging.getLogger("app")
S: dict = {}


@asynccontextmanager
async def lifespan(_):
    S["p"], S["t"] = Predictor(), Transitous()
    for s in S["p"].stations:
        s["key"] = fold(s["name"])
    S["by_eva"] = {s["eva"]: s for s in S["p"].stations}
    yield
    await S["t"].client.aclose()


app = FastAPI(title="DB delay app", lifespan=lifespan)


def fold(s):
    s = s.lower().replace("ß", "ss").replace("ae", "a").replace("oe", "o").replace("ue", "u").replace("hauptbahnhof", "hbf")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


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
    return S["p"].names[evas[0]] if evas else st["name"].replace("Hauptbahnhof", "Hbf")


def stop_view(st, dep):
    k = "departure" if dep else "arrival"
    sched, real = ts(st.get("scheduled" + k.capitalize())), ts(st.get(k))
    return {"name": nice(st), "lat": st["lat"], "lon": st["lon"], "stopId": st.get("stopId"),
            "sched": st.get("scheduled" + k.capitalize()), "real": st.get(k),
            "delay": minutes(real, sched) if sched and real else 0,
            "track": st.get("track"), "schedTrack": st.get("scheduledTrack"), "cancelled": bool(st.get("cancelled"))}


def is_rail(leg):
    return leg["mode"] in RAIL


@app.get("/api/stations")
def stations(q: str = Query(min_length=2, max_length=60)):
    k, hits = fold(q), []
    if not k:
        return []
    for s in S["p"].stations:
        if s["key"].startswith(k):
            hits.append((0, -s["weight"], s))
        elif all(any(w.startswith(x) for w in s["key"].split()) for x in k.split()):
            hits.append((1, -s["weight"], s))
    # Main stations first, and only one entry per name (surface station before underground)
    hits.sort(key=lambda h: (h[0], "hbf" not in h[2]["key"].split(), h[2]["eva"].startswith(("8098", "8089")), h[1]))
    seen = {}
    for _, _, s in hits:
        seen.setdefault(s["key"], s)
    return [{"id": s["eva"], "name": s["name"]} for s in list(seen.values())[:8]]


@app.get("/api/meta")
def meta():
    return S["p"].meta


async def plan_between(a, b, when, arrive, cursor=None):
    """Official stop id first; plain coordinates if the planner does not know the id."""
    def pid(s):
        return f"de-DELFI_{s['ifopt']}" if s.get("ifopt") else f"{s['lat']},{s['lon']}"
    try:
        r = await S["t"].plan(pid(a), pid(b), when, arrive, cursor)
        if r.get("itineraries"):
            return r
    except Upstream:
        pass
    return await S["t"].plan(f"{a['lat']},{a['lon']}", f"{b['lat']},{b['lon']}", when, arrive, cursor)


@app.get("/api/search")
async def search(frm: str = Query(alias="from"), to: str = Query(), when: datetime | None = None, arrive: bool = False, cursor: str | None = None):
    a, b = S["by_eva"].get(frm), S["by_eva"].get(to)
    if not a or not b or frm == to:
        raise HTTPException(400, "Please pick two different stations from the list.")
    when = when or datetime.now(BERLIN)
    when = when if when.tzinfo else when.replace(tzinfo=BERLIN)
    try:
        r = await plan_between(a, b, when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), arrive, cursor)
    except Upstream as e:
        raise HTTPException(502, str(e))
    return {"trips": await asyncio.to_thread(rate, r.get("itineraries", [])), "next": r.get("nextPageCursor"), "previous": r.get("previousPageCursor")}


def rate(itineraries):
    P, trips, jobs = S["p"], [], []
    for it in itineraries:
        legs, walk = [], 0
        for l in it["legs"]:
            if l["mode"] == "WALK":
                walk += round(l["duration"] / 60)
                continue
            leg = {"tripId": l["tripId"], "name": l.get("displayName") or l.get("routeShortName") or l["mode"], "short": l.get("tripShortName") or "",
                   "headsign": l.get("headsign"), "operator": l.get("agencyName"), "rail": is_rail(l), "cancelled": bool(l.get("cancelled")),
                   "from": stop_view(l["from"], True), "to": stop_view(l["to"], False), "walk": walk if legs else 0}
            walk = 0
            # A delay that is already announced beats any statistic
            announced = leg["from"]["delay"] if l.get("realTime") and leg["from"]["delay"] > 0 else None
            if leg["rail"]:
                rows = P.rows(leg["name"], leg["short"], [
                    {"evas": P.evas(leg[k]["lat"], leg[k]["lon"], leg[k]["stopId"]), "when": ts(leg[k]["sched"]), "is_dep": k == "from",
                     "cur": announced or 0, "lead": minutes(ts(leg[k]["sched"]), ts(leg["from"]["sched"]))} for k in ("from", "to")])
                leg["known"] = bool(rows[1]["n_train"] or rows[1]["n_line"])
                jobs.append((leg, rows, announced))
            legs.append(leg)
        if legs:
            trips.append({"legs": legs})
    by_leg = {}
    for model, group in ((P.before_trip, [j for j in jobs if j[2] is None]), (P.during_trip, [j for j in jobs if j[2] is not None])):
        dist = model([r for _, rows, _ in group for r in rows])
        by_leg |= {id(leg): (dist[2 * i], dist[2 * i + 1]) for i, (leg, *_) in enumerate(group)}
    for t in trips:
        finish(t, [by_leg.get(id(l), (point(0), point(0))) for l in t["legs"]])
    return trips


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


def track(leg: Leg, trip_id, fetched, trip, now):
    P, t = S["p"], trip["legs"][0]
    stops = [t["from"], *(t.get("intermediateStops") or []), t["to"]]
    a = locate(stops, leg.frm, True)
    b = locate(stops, leg.to, False, (a or 0) + 1)
    if a is None or b is None:
        raise ValueError("stop not found in trip")
    live = bool(t.get("realTime"))
    out = {"tripId": trip_id, "name": leg.name, "short": leg.short, "rail": leg.rail, "walk": leg.walk, "live": live, "fetched": fetched,
           "cancelled": bool(t.get("cancelled")), "headsign": t.get("headsign"), "from": stop_view(stops[a], True), "to": stop_view(stops[b], False),
           "alerts": [x.get("headerText") for x in t.get("alerts") or [] if x.get("headerText")][:3]}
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
            rows.append({"evas": P.evas(v["lat"], v["lon"], v["stopId"]), "when": ts(v["sched"]), "is_dep": k == "from", "stop_no": i + 1,
                         "cur": cur or 0, "lead": max(0, minutes(ts(v["sched"]), origin)) if origin else 0, "stops_ahead": max(1, i - (passed or 0))})
            slot.append((j, v))
    if rows:
        feats = P.rows(leg.name, leg.short, rows)
        ds = P.before_trip(feats) if cur is None else P.during_trip(feats)
        for d, (j, v) in zip(ds, slot):
            result[j] = not_before(d, minutes(now, ts(v["sched"]))) if now > ts(v["sched"]) else d
    return out, tuple(result)


@app.post("/api/live")
async def live(saved: Saved):
    now = datetime.now(timezone.utc)
    got = await asyncio.gather(*(fetch_leg(l) for l in saved.legs), return_exceptions=True)
    legs, dists, problems = [], [], []
    for leg, g in zip(saved.legs, got):
        try:
            if isinstance(g, Exception):
                raise g
            o, d = track(leg, *g, now)
        except (Upstream, ValueError, KeyError) as e:
            log.warning("no live data for %s: %s", leg.name, e)
            problems.append(leg.name)
            v = lambda s: {**s.model_dump(), "real": s.sched, "delay": 0, "track": None, "schedTrack": None, "cancelled": False}
            o = {"tripId": leg.tripId, "name": leg.name, "short": leg.short, "rail": leg.rail, "walk": leg.walk, "live": False, "cancelled": False,
                 "from": v(leg.frm), "to": v(leg.to), "stops": [], "position": None, "alerts": [], "missing": True}
            if leg.rail:
                P = S["p"]
                d = tuple(P.before_trip(P.rows(leg.name, leg.short, [{"evas": P.evas(s.lat, s.lon, s.stopId), "when": ts(s.sched), "is_dep": x} for s, x in ((leg.frm, True), (leg.to, False))])))
            else:
                d = (point(0), point(0))
        legs.append(o)
        dists.append(d)
    trip = {"legs": legs}
    finish(trip, dists)
    return {**trip, "now": time.time(), "problems": problems}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
