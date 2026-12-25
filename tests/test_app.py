from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main
from app.features import DELAY_EDGES, line_key, train_number
from app.predictor import GRID, class_to_minutes, p_connection, p_late, quantile, shift
from app.transit import Upstream


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def test_names():
    assert (line_key("ICE 126"), line_key("RB27 (10816)"), line_key("S 1"), line_key("FLX10")) == ("ICE", "RB27", "S1", "FLX")
    assert (train_number("ICE 107"), train_number("010955"), train_number("")) == ("107", "10955", None)


def test_distribution_math():
    p = np.full(len(DELAY_EDGES) + 1, 1 / (len(DELAY_EDGES) + 1))
    d = class_to_minutes(p, DELAY_EDGES, -3)
    assert d.sum() == pytest.approx(1) and shift(d, 400).sum() == pytest.approx(1)
    assert d[GRID <= 5].sum() == pytest.approx(p[:6].sum()) and p_late(d) == pytest.approx(p[6:].sum())
    assert quantile(main.point(7), .5) == 7


@pytest.mark.parametrize("late,wait,slack,want", [(5, 0, 5, 1), (6, 0, 5, 0), (6, 1, 5, 1), (0, 0, -1, 0)])
def test_connection(late, wait, slack, want):
    assert p_connection(main.point(late), main.point(wait), slack) == want


def test_not_before():
    d = main.not_before(class_to_minutes(np.full(16, 1 / 16), DELAY_EDGES, -3), 10)
    assert d.sum() == pytest.approx(1) and d[GRID < 10].sum() == 0


@pytest.mark.parametrize("q,first", [("Muenchen", "München Hbf"), ("köln", "Köln Hbf"), ("stuttgart", "Stuttgart Hbf"), ("frankfurt main", "Frankfurt (Main) Hbf"), ("berlin hbf", "Berlin Hauptbahnhof")])
def test_station_search(client, q, first):
    names = [s["name"] for s in client.get("/api/stations", params={"q": q}).json()]
    assert names[0].startswith(first) and len(names) == len(set(names))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def fake_trip(now, delay, done):
    """Köln -> Siegburg -> Mannheim. `done` = minutes since the planned departure."""
    start = now - timedelta(minutes=done)
    def stop(name, lat, lon, sid, at, a=True, d=True):
        s = {"name": name, "lat": lat, "lon": lon, "stopId": sid, "track": "4", "scheduledTrack": "5"}
        for k, on in (("arrival", a), ("departure", d)):
            if on:
                s[k], s["scheduled" + k.capitalize()] = iso(start + timedelta(minutes=at + delay)), iso(start + timedelta(minutes=at))
        return s
    return {"legs": [{"mode": "HIGHSPEED_RAIL", "realTime": True, "headsign": "Basel", "from": stop("Köln Hbf", 50.943, 6.958, "x_de:05315:11201", 0, a=False),
                      "intermediateStops": [stop("Siegburg", 50.794, 7.203, "x_de:05382:55115", 15)], "to": stop("Mannheim", 49.479, 8.469, "x_de:08222:2417", 90, d=False)}]}


def saved(trip):
    a, b = trip["legs"][0]["from"], trip["legs"][0]["to"]
    f = lambda s, k: {"name": s["name"], "lat": s["lat"], "lon": s["lon"], "stopId": s["stopId"], "sched": s[k]}
    return {"tripId": "T", "name": "ICE 107", "short": "ICE 107", "from": f(a, "scheduledDeparture"), "to": f(b, "scheduledArrival")}


def test_live_uses_current_delay(client, monkeypatch):
    now = datetime.now(timezone.utc)
    got = {}
    for delay in (0, 20):
        trip = fake_trip(now, delay, 60)
        async def one(_, trip=trip):
            return 1.0, trip
        monkeypatch.setattr(main.S["t"], "trip", one)
        r = client.post("/api/live", json={"legs": [saved(trip)]}).json()
        got[delay] = r["legs"][0]
    assert got[20]["position"] == {"index": 1, "delay": 20, "stop": "Siegburg/Bonn", "started": True} or got[20]["position"]["delay"] == 20
    assert got[20]["arrRisk"]["late6"] > .9 > got[0]["arrRisk"]["late6"]
    assert got[20]["from"]["track"] == "4" and got[20]["from"]["schedTrack"] == "5"


def test_missed_connection_is_zero(client, monkeypatch):
    now = datetime.now(timezone.utc)
    first, second = fake_trip(now, 30, 200), fake_trip(now, 0, 105)  # arrived 30 late, next train left on time 5 min after the planned arrival
    second["legs"][0]["from"], second["legs"][0]["to"] = dict(first["legs"][0]["to"]), dict(second["legs"][0]["to"])
    t = now - timedelta(minutes=105)
    second["legs"][0]["from"] |= {"departure": iso(t), "scheduledDeparture": iso(t)}
    second["legs"][0]["intermediateStops"] = []
    second["legs"][0]["to"] |= {"lat": 49.404, "lon": 8.675, "stopId": "x_de:08221:1160"}
    async def pick(tid):
        return 1.0, first if tid == "T" else second
    monkeypatch.setattr(main.S["t"], "trip", pick)
    r = client.post("/api/live", json={"legs": [saved(first), saved(second) | {"tripId": "U"}]}).json()
    assert r["legs"][1]["connection"]["p"] == 0 and r["ok"] == 0


def test_live_survives_outage(client, monkeypatch):
    async def down(*a, **k):
        raise Upstream("down")
    monkeypatch.setattr(main.S["t"], "trip", down)
    monkeypatch.setattr(main.S["t"], "plan", down)
    r = client.post("/api/live", json={"legs": [saved(fake_trip(datetime.now(timezone.utc), 0, -60))]})
    assert r.status_code == 200 and r.json()["problems"] == ["ICE 107"]


def test_bad_input(client):
    assert client.get("/api/search", params={"from": "1", "to": "2"}).status_code == 400
    assert client.post("/api/live", json={"legs": []}).status_code == 422
