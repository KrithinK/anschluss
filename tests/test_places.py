"""Names, addresses, platforms and the signal rating. No network access."""
import asyncio
from datetime import datetime, timedelta, timezone

import duckdb
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main
from app.boards import BERLIN, Boards
from app.coverage import WHY, Coverage
from app.history import History
from tests.test_app import fake_trip, iso, saved


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.mark.parametrize("typed,want", [
    ("Munich", "München Hbf"), ("muni", "München Hbf"), ("munich east", "München Ost"), ("Cologne central station", "Köln Hbf"), ("Nuremberg", "Nürnberg Hbf"), ("Hanover", "Hannover Hbf"),
    ("Wuerzburg", "Würzburg Hbf"), ("wurzburg", "Würzburg Hbf"), ("Stuttgard", "Stuttgart Hbf"), ("Franfurt", "Frankfurt (Main) Hbf"), ("Mannhiem", "Mannheim Hbf"),
    ("hambrg altona", "Hamburg-Altona"), ("Gottingen hbf", "Göttingen"), ("Mainz", "Mainz Hbf"), ("köln", "Köln Hbf")])
def test_station_names(client, typed, want):
    assert client.get("/api/stations", params={"q": typed}).json()[0]["name"] == want


def test_nonsense_finds_nothing(client):
    assert client.get("/api/stations", params={"q": "xqzzt"}).json() == []


def test_addresses(client, monkeypatch):
    spot = lambda name, no, lat=50.93, country="DE", town="Köln", z="50674": {"type": "ADDRESS", "name": name, "houseNumber": no, "lat": lat, "lon": 6.94, "country": country, "zip": z, "areas": [{"name": town, "default": True}]}

    async def geocode(_):
        return [spot("Lindenstraße 53", "53"), spot("Lindenstraße 5", "5"), spot("Lindenstraße 5", "5", 50.9301), spot("Lindenstraße 5", "5", 51.01, z="50765"), spot("Lindenstraat 5", "5", 52.3, "NL")]
    monkeypatch.setattr(main.S["t"], "geocode", geocode)
    got = client.get("/api/places", params={"q": "Lindenstr. 5, Köln"}).json()
    assert [p["name"] for p in got] == ["Lindenstraße 5, Köln", "Lindenstraße 5, 50765 Köln", "Lindenstraße 53, Köln"]
    assert main.point_of(got[0]["id"])["door"] and main.point_of("48.85000,2.35000") is None and main.point_of("8000096")["name"] == "Stuttgart Hbf"


def test_bus_stops_and_current_address(client, monkeypatch):
    async def geocode(_):
        return [
            {"type": "STOP", "name": "OTH Regensburg", "lat": 49.0029, "lon": 12.0942, "country": "DE", "modes": ["BUS"], "areas": [{"name": "Regensburg", "default": True}]},
            {"type": "STOP", "name": "Marienplatz", "lat": 48.1372, "lon": 11.5754, "country": "DE", "modes": ["SUBWAY"], "areas": [{"name": "München", "default": True}]},
        ]

    async def reverse_geocode(lat, lon):
        return [
            {"type": "PLACE", "name": "Altstadt", "lat": lat, "lon": lon, "country": "DE", "areas": [{"name": "München", "default": True}]},
            {"type": "ADDRESS", "name": "Marienplatz 11", "lat": lat, "lon": lon, "country": "DE", "areas": [{"name": "München", "default": True}]},
        ]

    monkeypatch.setattr(main.S["t"], "geocode", geocode)
    monkeypatch.setattr(main.S["t"], "reverse_geocode", reverse_geocode)

    stops = client.get("/api/places", params={"q": "OTH"}).json()
    assert stops[0]["kind"] == "bus" and "OTH Regensburg" in stops[0]["name"]
    assert stops[1]["kind"] == "subway"

    here = client.get("/api/here", params={"lat": 48.13715, "lon": 11.57612}).json()
    assert here == {"id": "48.13715,11.57612", "name": "Marienplatz 11, München", "kind": "address"}
    assert client.get("/api/here", params={"lat": 48.85, "lon": 2.35}).status_code == 400


def test_door_to_door(client, monkeypatch):
    t = datetime.now(timezone.utc) + timedelta(hours=2)
    at = lambda n, m, lat=50.943, lon=6.958: {"name": n, "lat": lat, "lon": lon, "stopId": None, "track": None, **{k: iso(t + timedelta(minutes=m)) for k in ("departure", "scheduledDeparture", "arrival", "scheduledArrival")}}
    walk = lambda a, b, s: {"mode": "WALK", "duration": s, "distance": s * 1.2, "from": {"name": a}, "to": {"name": b}}
    trip = {"startTime": iso(t), "endTime": iso(t), "legs": [
        walk("START", "Stop", 300), {"mode": "BUS", "tripId": "b", "displayName": "100", "from": at("Stop", 5), "to": at("Köln Hbf", 15)},
        walk("Köln Hbf", "Köln Hbf", 120), {"mode": "HIGHSPEED_RAIL", "tripId": "i", "displayName": "ICE 9", "tripShortName": "9", "from": at("Köln Hbf", 25), "to": at("Mannheim", 90, 49.479, 8.469)}, walk("Mannheim", "END", 480)]}
    asked = {}

    async def plan(a, b, when, arrive, cursor, modes="", n=5):
        asked.update(a=a, modes=modes)
        return {"itineraries": [trip]}
    monkeypatch.setattr(main.S["t"], "plan", plan)
    for ticket in ("any", "db"):  # the bus does not count against a DB ticket
        [x] = client.get("/api/search", params={"from": "50.93000,6.94000", "to": "8000244", "ticket": ticket}).json()["trips"]
        assert [l["name"] for l in x["legs"]] == ["Bus 100", "ICE 9"] and (x["legs"][0]["walk"], x["legs"][1]["walk"], x["legs"][1]["after"]) == (5, 2, 8)
        assert (x["legs"][0]["walkM"], x["legs"][1]["walkM"], x["legs"][1]["afterM"]) == (360, 144, 576)
        assert asked["a"] == "50.93,6.94" and "BUS" in asked["modes"]


def test_platform_sections():
    assert [main.bare(t) for t in ("7 D-G", "Gl3", "7", "12 A", None)] == ["7", "3", "7", "12", None]


# --- platforms ------------------------------------------------------------

def week(tmp_path, tracks, num="4711"):
    f, t = tmp_path / "r.parquet", datetime(2026, 12, 24, 12, 0)
    c = duckdb.connect()
    c.execute("create table r(eva varchar, num varchar, type varchar, line varchar, stop_no int, is_dep bool, pt timestamp, pp varchar, flags int, cancelled bool, delay int)")
    for i, p in enumerate(tracks):
        c.execute("insert into r values ('8000207', ?, 'RE', 'RE9', 1, true, ?, ?, 0, false, 0)", [num, t - timedelta(days=i), p])
    c.execute(f"copy r to '{f}' (format parquet)")
    return History(f)


def usual(h, when=datetime(2026, 12, 28, 12, 0, tzinfo=BERLIN), num="4711"):
    return h.platforms([{"short": num, "evas": ["8000207"], "when": when, "is_dep": True}])[0]


def test_usual_platform(tmp_path):
    assert usual(week(tmp_path, "77777")) == {"track": "7", "n": 5, "of": 5, "plan": False}
    assert usual(week(tmp_path, "7787")) == {"track": "7", "n": 3, "of": 4, "plan": False}
    assert usual(week(tmp_path, "7878")) is None and usual(week(tmp_path, "7")) is None
    assert usual(week(tmp_path, "777"), num="1") is None
    assert usual(week(tmp_path, "777"), when=datetime(2026, 12, 28, 18, 0, tzinfo=BERLIN)) is None  # same number, other time of day
    assert usual(week(tmp_path, "877"), when=datetime(2026, 12, 24, 12, 0, tzinfo=BERLIN)) == {"track": "8", "n": 3, "of": 3, "plan": True}


def test_live_marks_usual_platform(client, monkeypatch):
    trip = fake_trip(datetime.now(timezone.utc), 0, -30)
    for s in (trip["legs"][0]["from"], trip["legs"][0]["to"], *trip["legs"][0]["intermediateStops"]):
        s["track"] = s["scheduledTrack"] = None
    before = repr(trip)

    async def one(_):
        return 1.0, trip
    monkeypatch.setattr(main.S["t"], "trip", one)
    monkeypatch.setattr(main.S["h"], "platforms", lambda asks: [{"track": "Gl7", "n": 6, "of": 6, "plan": False} for _ in asks])
    leg = client.post("/api/live", json={"legs": [saved(trip)]}).json()["legs"][0]
    assert leg["from"]["track"] is None and leg["from"]["usual"]["track"] == "7"
    mid = leg["stops"][1]
    assert mid["dep"]["usual"]["track"] == "7" and mid["arr"]["sched"] and mid["dep"]["sched"]  # stops on the way too
    s, guess = asyncio.run(main.with_track("9", trip["legs"][0]["from"], True))
    assert (s["track"], guess) == ("Gl7", True) and repr(trip) == before  # the shared copy never gets the guess


def test_official_platform(monkeypatch):
    when = (datetime.now(BERLIN) + timedelta(hours=1)).replace(second=0, microsecond=0)
    plan = f'<timetable station="Köln Hbf"><s id="a-1"><tl c="RE" n="4711"/><dp pt="{when:%y%m%d%H%M}" pp="7" l="9"/></s><s id="b-1"><tl c="RE" n="12"/><dp pt="{when:%y%m%d%H%M}" pp="1"/></s></timetable>'
    change = '<timetable><s id="a-1" eva="8000207"><dp cp="3"><m id="r1" t="q" c="97"/></dp></s></timetable>'
    asked = []

    def reply(r):
        asked.append(r.url.path)
        return httpx.Response(200, text=plan if "/plan/" in r.url.path else change)

    async def go(on=True):
        monkeypatch.setenv("DB_CLIENT_ID", "x" if on else "")
        monkeypatch.setenv("DB_API_KEY", "y")
        b = Boards()
        await b.client.aclose()
        b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(reply))
        leg = {"short": "RE 4711", "rail": True, **{k: {"evas": ["8000207"], "sched": when.astimezone(timezone.utc).isoformat(), "track": None, "schedTrack": None} for k in ("from", "to")}}
        await b.fill([leg])
        assert await b.stop(["8000207"], "4711", when + timedelta(days=3), True) is None  # too far ahead to ask
        return leg
    leg = asyncio.run(go())
    assert (leg["from"]["track"], leg["from"]["schedTrack"], leg["busyNow"], leg["shortNow"]) == ("3", "7", True, False)
    assert leg["to"]["track"] is None and len(asked) == 2  # one plan and one list of changes, shared by both ends
    asked.clear()
    assert asyncio.run(go(on=False))["from"]["track"] is None and not asked


def test_official_source_down(monkeypatch):
    monkeypatch.setenv("DB_CLIENT_ID", "x")
    monkeypatch.setenv("DB_API_KEY", "y")
    calls = []

    async def go():
        b = Boards()
        await b.client.aclose()
        b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(503)))
        when = datetime.now(timezone.utc) + timedelta(hours=1)
        return [await b.stop(["1"], "5", when, True) for _ in range(3)]
    assert asyncio.run(go()) == [None] * 3 and len(calls) == 1  # waits a minute before it asks again


# --- signal ---------------------------------------------------------------

def test_signal_is_lowered_where_it_matters(tmp_path):
    base = Coverage(tiles=tmp_path, phones=None, tunnels=None)
    way = np.array([[50.11, 8.60], [50.11, 8.74]])  # through Frankfurt, all networks everywhere
    pts, _, lv, why = asyncio.run(base.along(way))
    assert (lv == 3).all() and not why.any()
    inner = pts[10:20]
    base.tunnels = np.c_[np.repeat(inner, 6, 0) + np.tile(np.linspace(0, .003, 6), 10)[:, None] * [0, 1], np.zeros(60)]
    lv, why = asyncio.run(base.along(way))[2:]
    assert lv[12] == 1 and WHY[why[12]] == "tunnel" and lv[30] == 3
    base.tunnels[:, 2] = 1  # fast lines: often equipped
    assert asyncio.run(base.along(way))[2][12] == 2
    assert (asyncio.run(base.along(way, tunnels=False))[2] == 3).all()
    base.tunnels = np.empty((0, 3))
    phone, slow = np.zeros(base.grid.shape, np.uint8), np.full((base.grid.shape[0] // 10 + 2, base.grid.shape[1] // 10 + 2), 255, np.uint8)
    base.phones = {"phone_alle": phone, "slow_alle": slow, "n0": base.n0, "e0": base.e0, "n1": base.n0 // 10, "e1": base.e0 // 10}
    assert (asyncio.run(base.along(way))[2] == 3).all()
    for code, level in ((1, 2), (2, 1), (3, 0)):
        phone[:] = code
        lv, why = asyncio.run(base.along(way))[2:]
        assert set(lv.tolist()) == {level} and {WHY[w] for w in why} == {"phones"}
    phone[:], slow[:] = 0, 60
    lv, why = asyncio.run(base.along(way))[2:]
    assert set(lv.tolist()) == {2} and {WHY[w] for w in why} == {"slow"}
