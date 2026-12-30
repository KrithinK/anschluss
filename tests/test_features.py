"""History, coverage, boarding advice, incoming trains and swaps. No network."""
from datetime import datetime, timedelta, timezone

import duckdb
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import boarding, geo, main
from app.coverage import Coverage
from app.history import History
from tests.test_app import fake_trip, iso, saved


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def encode(ll, precision=6):
    out, last = "", [0, 0]
    for p in ll:
        for k in (0, 1):
            v = round(p[k] * 10 ** precision)
            d, last[k] = v - last[k], v
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 32:
                out += chr((32 | d & 31) + 63)
                d >>= 5
            out += chr(d + 63)
    return {"points": out, "precision": precision}


# --- geometry -------------------------------------------------------------

def test_decode_and_utm():
    ll = [(50.943, 6.958), (49.479, 8.469)]
    assert np.allclose(geo.decode(encode(ll)["points"]), ll)
    # zone 32 has its centre at 9 degrees east
    e, n = geo.utm32(np.array([[50.0, 9.0]]))[0]
    assert e == pytest.approx(500000) and n == pytest.approx(5538630.7, abs=1)


def line(*pts, step=20):
    """Metres (east, north) around 50N 9E -> dense lat/lon line."""
    out = []
    for a, b in zip(pts, pts[1:]):
        n = max(2, int(np.hypot(b[0] - a[0], b[1] - a[1]) / step))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
    out.append(pts[-1])
    return [ll(*p) for p in out]


def ll(e, n):
    return 50 + n / 111320, 9 + e / (111320 * np.cos(np.radians(50)))


def test_reversal():
    there_and_back = np.array(line((0, 0), (3000, 0), (0, 200)))
    straight = np.array(line((0, 0), (6000, 0)))
    c1, c2 = geo.cumulative(there_and_back), geo.cumulative(straight)
    assert geo.reverses(there_and_back, c1, 3000) and not geo.reverses(straight, c2, 3000)


# --- boarding -------------------------------------------------------------

def platform_map(split=False):
    ring = [ll(4600, 3), ll(5000, 3), ll(5000, 11), ll(4600, 11), ll(4600, 3)]
    return [{"k": "platform", "ref": "1;2", "lv": "0", "pts": [ring[2:], ring[:3]] if split else [ring]}, {"k": "edge", "ref": "1", "lv": "", "pts": [[ring[0], ring[1]]]},
            {"k": "stairs", "ref": "", "lv": "-1;0", "pts": [[ll(4950, 7), ll(4960, 7)]]}, {"k": "stairs", "ref": "", "lv": "2;3", "pts": [[ll(4700, 7), ll(4710, 7)]]}]


def stop(name, e, n):
    a, b = ll(e, n)
    return {"name": name, "lat": a, "lon": b}


def walk(e, n):
    return [{"relativeDirection": "CONTINUE", "polyline": encode([ll(4800, 5), ll(e, n)])}, {"relativeDirection": "STAIRS", "polyline": encode([ll(e, n), ll(e + 8, n)])}]


@pytest.mark.parametrize("split", [False, True])
def test_front_of_the_train(split):
    stops = [stop("A", 0, 0), stop("B", 4800, 0)]
    a = boarding.advise(platform_map(split), stops, 0, 1, encode(line((0, 0), (4800, 0))), "RE", "1", walk(4950, 7), "9")
    assert (a["part"], a["off"], a["end"], a["turns"]) == ("front", "front", "east", [])
    assert [e["kinds"] for e in a["exits"]] == [["stairs"]]  # the one on level 2 belongs to another platform


def test_part_flips_when_the_train_turns_round():
    stops = [stop("A", 6000, 900), stop("Terminus", 0, 0), stop("B", 4800, 0)]
    a = boarding.advise(platform_map(), stops, 0, 2, encode(line((6000, 900), (0, 0), (4800, 0))), "ICE", "1", walk(4990, 7))
    assert (a["off"], a["part"], a["turns"]) == ("front", "rear", ["Terminus"])


def test_same_platform_and_unknown_track():
    stops, shape = [stop("A", 0, 0), stop("B", 4800, 0)], encode(line((0, 0), (4800, 0)))
    assert boarding.advise(platform_map(), stops, 0, 1, shape, "RE", "1", None, "2")["same"]
    with pytest.raises(LookupError):
        boarding.advise(platform_map(), stops, 0, 1, shape, "RE", "77", None, None)


# --- history --------------------------------------------------------------

@pytest.fixture
def week(tmp_path):
    f = tmp_path / "recent.parquet"
    c = duckdb.connect()
    c.execute("create table r(eva varchar, num varchar, type varchar, line varchar, stop_no int, is_dep bool, pt timestamp, pp varchar, flags int, cancelled bool, delay int)")
    for d in range(1, 9):  # 1 to 8 Dec, so the last full day is the 7th
        c.execute("insert into r values ('1','5','ICE','',3,false,?,'4',?,?,?)", [datetime(2026, 12, d, 14, 0), 1 if d == 3 else 0, d == 4, None if d == 5 else d * 2])
        c.execute("insert into r values ('9','5','ICE','',2,false,?,'4',2,false,0)", [datetime(2026, 12, d, 12, 0)] if d == 6 else [datetime(2020, 1, 1)])
    c.execute(f"copy r to '{f}' (format parquet)")
    return History(f)


def ask(**k):
    return {"name": "ICE 5", "short": "ICE 5", "evas": ["1"], "when": datetime(2026, 12, 9, 14, 5), "is_dep": False} | k


def test_week(week):
    w = week.weeks([ask()])[0]
    assert [d["date"][-1] for d in w["days"]] == list("1234567")
    assert [d["state"] for d in w["days"]] == ["ran", "ran", "ran", "cancelled", "unknown", "ran", "ran"]
    assert (w["onTime"], w["ran"], w["cancelled"], w["worst"], w["similar"]) == (2, 5, 1, 14, False)
    assert (w["busy"], w["short"]) == (1, 1)  # a notice at another station counts for the whole run


def test_week_falls_back_to_the_line_and_admits_it(week):
    w = week.weeks([ask(name="ICE 999", short="ICE 999")])[0]
    assert w["similar"] and w["runs"] == 7
    assert week.weeks([ask(when=datetime(2026, 12, 9, 3, 0), short="ICE 999")]) == [None]


def test_week_falls_back_along_stops_for_through_trains(tmp_path):
    """Through-trains (e.g. agilis RB17 -> RB15) keep their train number only up to the split station."""
    f = tmp_path / "recent.parquet"
    c = duckdb.connect()
    c.execute("create table r(eva varchar, num varchar, type varchar, line varchar, stop_no int, is_dep bool, pt timestamp, pp varchar, flags int, cancelled bool, delay int)")
    for d in range(1, 9):
        if d in (3, 4, 5, 6):
            c.execute("insert into r values ('8000183','84122','AG','RB17',12,false,?,'5',0,false,?)", [datetime(2026, 12, d, 9, 53), d - 3])
            c.execute("insert into r values ('8000309','84122','AG','RB17',1,true,?,'5',0,false,0)", [datetime(2026, 12, d, 8, 53)])
        # Also test type || line matching (e.g. type='RB', line='17')
        c.execute("insert into r values ('8000999','77777','RB','17',5,false,?,'2',0,false,2)", [datetime(2026, 12, d, 11, 0)])
    c.execute(f"copy r to '{f}' (format parquet)")
    h = History(f)

    # Destination Ulm Hbf (8000170) has no 84122 rows; alt Ingolstadt Hbf (8000183) has 4 exact runs
    w = h.weeks([{
        "name": "RB17 (84122)", "short": "084122", "evas": ["8000170"], "when": datetime(2026, 12, 9, 12, 9), "is_dep": False,
        "alt": [
            {"evas": ["8000183"], "when": datetime(2026, 12, 9, 9, 53), "is_dep": False},
            {"evas": ["8000309"], "when": datetime(2026, 12, 9, 8, 53), "is_dep": True},
        ],
    }])[0]
    assert w is not None and not w["similar"] and w["ran"] == 4 and w["worst"] == 3

    # Line fallback matches when Parquet stores type='RB' and line='17'
    w2 = h.weeks([{"name": "RB17 (99999)", "short": "099999", "evas": ["8000999"], "when": datetime(2026, 12, 9, 11, 5), "is_dep": False}])[0]
    assert w2 is not None and w2["similar"] and w2["ran"] == 7


def test_no_history_file(tmp_path):
    assert History(tmp_path / "none.parquet").weeks([ask()]) == [None]


# --- coverage -------------------------------------------------------------

def test_coverage_levels():
    c = Coverage()
    lv, _ = c.level(np.array([[50.1109, 8.6821], [48.8566, 2.3522]]))  # Frankfurt, Paris
    assert list(lv) == [3, -1]


# --- endpoints ------------------------------------------------------------

def answer(monkeypatch, trip, **more):
    async def one(_):
        return 1.0, trip
    monkeypatch.setattr(main.S["t"], "trip", one)
    for k, v in more.items():
        async def f(*a, _v=v, **kw):
            return _v(*a, **kw) if callable(_v) else _v
        monkeypatch.setattr(main.S["t"], k, f)


def arrival(at, late, track="4", ends=True):
    here = {"lat": 50.943, "lon": 6.958, "name": "Köln Hbf"}
    return {"place": {"scheduledArrival": iso(at), "arrival": iso(at + timedelta(minutes=late)), "track": track}, "displayName": "ICE 9",
            "tripFrom": {"name": "Aachen", "lat": 50.768, "lon": 6.091}, "tripTo": here if ends else {"name": "X", "lat": 51.5, "lon": 7.4}}


def test_incoming_train(client, monkeypatch):
    now = datetime.now(timezone.utc)
    trip, dep = fake_trip(now, 0, -60), now + timedelta(minutes=60)
    arrivals = [arrival(dep - timedelta(minutes=50), 0), arrival(dep - timedelta(minutes=20), 18), arrival(dep - timedelta(minutes=10), 0, ends=False), arrival(dep - timedelta(minutes=5), 0, track="7")]
    answer(monkeypatch, trip, board=lambda stop, when, arr, n=40: arrivals if arr else [])
    leg = client.post("/api/platform", json={"legs": [saved(trip)]}).json()["legs"][0]
    assert leg["startsHere"] and leg["inbound"]["delay"] == 18 and leg["inbound"]["tight"]
    # another train left from that track in between, so the incoming one was not ours
    gone = {"place": {"scheduledDeparture": iso(dep - timedelta(minutes=8)), "scheduledArrival": None, "track": "4"}, "tripFrom": {"lat": 50.943, "lon": 6.958}}
    answer(monkeypatch, trip, board=lambda stop, when, arr, n=40: arrivals if arr else [gone])
    assert client.post("/api/platform", json={"legs": [saved(trip)]}).json()["legs"][0]["inbound"] is None


def test_route_signal(client, monkeypatch):
    trip = fake_trip(datetime.now(timezone.utc), 0, -10)
    trip["legs"][0]["legGeometry"] = encode([(50.943, 6.958), (50.794, 7.203), (49.479, 8.469)])
    answer(monkeypatch, trip)
    r = client.post("/api/route", json={"legs": [saved(trip)]}).json()["legs"][0]
    assert r["parts"][0]["points"][0] == [6.958, 50.943] and r["parts"][-1]["to"] - r["parts"][0]["from"] == pytest.approx(90 * 60, abs=2)
    assert all(a["to"] == b["from"] and a["points"][-1] == b["points"][0] for a, b in zip(r["parts"], r["parts"][1:]))
    assert r["good"] + r["ok"] + r["poor"] + r["abroad"] == pytest.approx(1, abs=.01)
    assert r["stops"][-1]["arr"] and r["stops"][0]["at"]  # the page moves the chart along with the live times of the stops


def test_boarding_waits_for_the_platform(client, monkeypatch):
    trip = fake_trip(datetime.now(timezone.utc), 0, -10)
    trip["legs"][0]["to"].pop("track")
    answer(monkeypatch, trip)
    assert client.post("/api/boarding", json={"legs": [saved(trip)]}).json()["legs"][0]["waiting"]


def itinerary(start, short, minutes=20):
    a, b = fake_trip(start, 0, 0)["legs"][0]["to"], {"name": "Heidelberg", "lat": 49.404, "lon": 8.675, "stopId": "x_de:08221:1160"}
    t0, t1 = iso(start), iso(start + timedelta(minutes=minutes))
    return {"legs": [{"mode": "REGIONAL_RAIL", "tripId": short, "displayName": "RE1 (1)", "tripShortName": short, "duration": minutes * 60, "from": a | {"departure": t0, "scheduledDeparture": t0}, "to": b | {"arrival": t1, "scheduledArrival": t1}}]}


def test_swap_onward_train(client, monkeypatch):
    now = datetime.now(timezone.utc)
    first = fake_trip(now, 0, -30)  # reaches Mannheim in 120 min
    at = now + timedelta(minutes=125)
    onward = itinerary(at, "100")
    second = saved(onward | {}) | {"tripId": "U", "name": "RE1 (1)", "short": "100"}
    async def pick(tid):
        return 1.0, first if tid == "T" else onward
    answer(monkeypatch, first, walk=None, plan={"itineraries": [onward, itinerary(at + timedelta(minutes=30), "102"), itinerary(at - timedelta(minutes=30), "98")]})
    monkeypatch.setattr(main.S["t"], "trip", pick)
    body = {"legs": [saved(first), second], "at": 1}
    o = client.post("/api/swap", json=body | {"dir": "later"}).json()["options"]
    assert [[l["short"] for l in x["legs"]] for x in o] == [["ICE 107", "102"]]  # not the current train, and none before it
    assert o[0]["later"] == 30 and o[0]["changed"] == [1, 2] and o[0]["legs"][1]["connection"]["gap"] == 35
    before = client.post("/api/live", json={"legs": body["legs"]}).json()["ok"]
    assert o[0]["ok"] > before
    assert client.post("/api/swap", json=body | {"dir": "earlier", "at": 0}).status_code == 400
    assert client.post("/api/swap", json=body | {"dir": "sideways"}).status_code == 422


def test_nearest(client):
    names = [s["name"] for s in client.get("/api/nearest", params={"lat": 50.942, "lon": 6.957}).json()]
    assert names[0] == "Köln Hbf"
    assert client.get("/api/nearest", params={"lat": 0, "lon": 0}).json() == []


def test_platform_label():
    assert [main.label(x) for x in ("Gl3", "Fern 7", "Gl. 12", "5 D-G", None)] == ["3", "7", "12", "5 D-G", None]
