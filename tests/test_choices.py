"""Ticket filter and own mobile network. No network access."""
import asyncio
import io
from datetime import datetime, timezone

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main
from app.coverage import NETWORKS, SIZE, WHY, Coverage
from app.geo import utm32
from app.predictor import Predictor
from app.tickets import covers, plain
from app.transit import MODES, Transitous, Upstream


def at(name, country="de"):
    return name, f"de-DELFI_{country}:1:1"


@pytest.mark.parametrize("name,number,operator,start,end,want", [
    ("RE1 SÜWEX (4111)", "4111", "DB Regio", "Koblenz Hbf", "Trier Hbf", "db d"),
    ("S 1", "1", "S-Bahn Hamburg", "Hamburg Hbf", "Hamburg-Altona", "db d"),
    ("ICE 585", "585", "DB Fernverkehr AG", "Hamburg Hbf", "Hannover Hbf", "db"),
    ("FLX 1240", "1240", "FlixTrain", "Hamburg Hbf", "Köln Hbf", ""),
    ("IC87 (52083)", "52083", "DB Fernverkehr (Codesharing)", "Stuttgart Hbf", "Konstanz Bahnhof", "db d"),
    ("IC 2085", "2085", "DB Fernverkehr AG", "Horb", "Singen (Hohentwiel)", "db d"),
    ("ICE 1536", "1536", "DB Fernverkehr AG", "Rostock Hbf", "Stralsund Hbf", "db d"),
    ("ICE 1536", "1536", "DB Fernverkehr AG", "Rostock Hbf", "Hamburg Hbf", "db"),     # only 1030 and 1031 here
    ("ICE 1030", "1030", "DB Fernverkehr AG", "Rostock Hbf", "Hamburg Hbf", "db d"),
    ("ICE 1030", "1030", "DB Fernverkehr AG", "Rostock Hbf", "Berlin Hbf", "db"),      # leaves the open section
    ("ICE 1557", "1557", "DB Fernverkehr AG", "Dresden Hbf", "Chemnitz Hbf", "db"),    # IC only
    ("IC 2442", "2442", "DB Fernverkehr AG", "Bremen Hbf", "Norddeich Mole", "db d"),
    ("IC 2442", "2442", "DB Fernverkehr AG", "Hannover Hbf", "Oldenburg (Oldb) Hbf", "db"),
    ("HSB 8925", "8925", "Harzer Schmalspurbahnen", "Wernigerode", "Brocken", ""),
])
def test_tickets(name, number, operator, start, end, want):
    assert " ".join(covers(name, number, operator, at(start), at(end))) == want


def test_tickets_abroad():
    ride = lambda end, c: covers("RB 5", "5", "DB Regio", at("Weil am Rhein"), at(end, c))
    assert ride("Zürich HB", "ch") == ["db"] and ride("Salzburg Hbf", "at") == ["db", "d"]
    assert plain("Oldenburg (Oldb) Hbf") == plain("Oldenburg(Oldb)Hbf") == "oldenburg"


def it(name, start, end, trip=None, op="DB"):
    place = lambda n: {"name": n, "lat": 50.0, "lon": 9.0}
    return {"startTime": f"2030-01-07T{start}:00Z", "endTime": f"2030-01-07T{end}:00Z", "legs": [
        {"mode": "WALK", "duration": 60, "from": place("A"), "to": place("A")},
        {"mode": "RAIL", "tripId": trip or name + start, "displayName": name, "tripShortName": "7", "agencyName": op, "from": place("A"), "to": place("B")}]}


def run_find(monkeypatch, answers, ticket, cursor=None, arrive=False):
    asked = []

    class Planner:
        async def plan(self, a, b, when, arrive_by, cursor, modes=MODES, n=5):
            asked.append((modes == MODES, cursor))
            its, prev, nxt = answers[modes == MODES, cursor]
            return {"itineraries": its, "previousPageCursor": prev, "nextPageCursor": nxt}
    monkeypatch.setitem(main.S, "t", Planner())
    s = {"lat": 50.0, "lon": 9.0}
    return asyncio.run(main.find(s, s, "x", arrive, cursor, ticket)), asked


def names(r):
    return [i["legs"][1]["displayName"] + i["startTime"][11:13] for i in r["itineraries"]]


def test_find_pages_until_enough(monkeypatch):
    r, asked = run_find(monkeypatch, {
        (True, None): ([it("FLX 1", "08:00", "10:00"), it("ICE 1", "09:00", "10:30")], "p0", "n1"),
        (True, "n1"): ([it("ICE 2", "11:00", "12:30"), it("RE 5", "12:00", "14:30")], "p1", "n2")}, "db")
    assert names(r) == ["ICE 109", "ICE 211", "RE 512"]
    assert (r["previousPageCursor"], r["nextPageCursor"]) == ("p0", "n2") and len(asked) == 2


def test_find_deutschland_ticket(monkeypatch):
    shared = it("RE 1", "08:00", "12:00", "same")
    r, asked = run_find(monkeypatch, {
        (False, None): ([shared, it("RE 2", "09:00", "13:00"), it("RB 3", "08:30", "13:30")], "p", "n"),
        (True, None): ([shared, it("ICE 1", "09:00", "10:30")], "P", None)}, "d")
    assert names(r) == ["RE 108", "RE 209"]  # no ICE, nothing twice, RB 3 leaves earlier and arrives later than RE 2
    assert (r["previousPageCursor"], r["nextPageCursor"]) == ("p~P", "n~")
    # one of the two searches has reached its end: only the other goes on
    r, asked = run_find(monkeypatch, {(False, "n"): ([it("RE 4", f"1{k}:00", "20:00") for k in range(3)], "a", "b")}, "d", "n~")
    assert asked == [(False, "n")] and names(r) == ["RE 412"]


def test_bad_ticket_and_network():
    with TestClient(main.app) as c:
        assert c.get("/api/search", params={"from": "8000096", "to": "8003400", "ticket": "x"}).status_code == 422
        assert c.post("/api/route", json={"legs": [], "network": "../x"}).status_code == 422


def test_waits_when_told_to_slow_down(monkeypatch):
    left, naps = [429, 429, 200], []

    async def nap(s):
        naps.append(s)
    monkeypatch.setattr("app.transit.asyncio.sleep", nap)

    async def go(codes):
        t = Transitous()
        await t.client.aclose()
        t.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(lambda r: httpx.Response(codes.pop(0), json={"itineraries": []})))
        return await t.plan("a", "b", "2030-01-01T00:00:00Z")
    asyncio.run(go(left))
    assert not left and len(naps) == 2
    with pytest.raises(Upstream):
        asyncio.run(go([429, 429, 429]))


def test_renumbered_ic_uses_its_history():
    p = Predictor()
    n, s = (p.rows(name, short, [{"evas": ["8000096"], "when": datetime(2026, 12, 28, 9, tzinfo=timezone.utc), "is_dep": True, "stop_no": 1}])[0]["n_train"]
            for name, short in (("IC87 (50185)", "050185"), ("IC 185", "185")))
    assert n == s > 0


# --- own network ------------------------------------------------------------

LINE = np.array([[50.0, 9.0], [50.0, 9.06]])


def square(colour):
    out = io.BytesIO()
    Image.new("RGBA", (SIZE, SIZE), colour).save(out, "PNG")
    return out.getvalue()


def ask(tmp_path, answer, network="o2", asked=None):
    async def go():
        c = Coverage(tiles=tmp_path, phones=None, tunnels=None)
        await c.client.aclose()

        def reply(r):
            if asked is not None:
                asked.append(str(r.url))
            return answer
        c.client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        return await c.along(LINE, network)
    return asyncio.run(go())


@pytest.mark.parametrize("colour,level", [((255, 130, 0, 191), 3), ((180, 20, 15, 191), 3), ((101, 154, 255, 191), 3), ((102, 153, 255, 143), 3), ((32, 55, 100, 191), 1), ((0, 0, 0, 0), 0)])
def test_network_colours(tmp_path, colour, level):
    _, _, lv, why = ask(tmp_path, httpx.Response(200, content=square(colour)))
    assert set(lv.tolist()) == {level} and set(why.tolist()) == {0 if level == 3 else WHY.index("map")}


def test_network_squares_are_kept(tmp_path):
    asked = []
    ask(tmp_path, httpx.Response(404), asked=asked)
    assert asked and all("/TF_AllTech/" in u for u in asked) and len(asked) <= 3
    n = len(asked)
    lv = ask(tmp_path, httpx.Response(500), asked=asked)[2]
    assert len(asked) == n and set(lv.tolist()) == {0}


@pytest.mark.parametrize("answer", [httpx.Response(500), httpx.Response(200, content=b"<html>sorry</html>")])
def test_network_map_down(tmp_path, answer):
    with pytest.raises(LookupError):
        ask(tmp_path, answer)
    assert not list(tmp_path.rglob("*.png"))  # a broken answer is not kept


def test_abroad_stays_unknown(tmp_path):
    async def go():
        c = Coverage(tiles=tmp_path, phones=None, tunnels=None)
        c.one = lambda *_: asyncio.sleep(0, np.full(1000, 3))
        return c.level(np.array([[48.2, 16.37]]))[0]
    assert asyncio.run(go())[0] == -1
    assert set(NETWORKS) == {"telekom", "vodafone", "o2", "1und1"} and utm32(LINE).shape == (2, 2)
