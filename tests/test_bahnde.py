"""The bahn.de adapter, its fallbacks and the source comparison. All HTTP is mocked."""
import asyncio
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.bahnde import BERLIN, PRODUCTS, BahnDE, occupancy
from tests.test_app import fake_trip, saved


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def local(s):
    t = s if isinstance(s, datetime) else datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t.astimezone(BERLIN).strftime("%Y-%m-%dT%H:%M:%S")


def entry(eva, when, dep=True, **more):
    at = "abgangsDatum" if dep else "ankunftsDatum"
    ez = "ezAbgangsDatum" if dep else "ezAnkunftsDatum"
    return {"abfrageOrt": {"evaNr": str(eva), "name": "Köln Hbf"},
            at: local(when), ez: local(when), "gleis": "1", "zuglaufId": "J1",
            "mitteltext": "ICE 107", "zugnummer": "107", "echtzeitNotizen": [], **more}


def body_of(r):
    return json.loads(r.content.decode("utf-8"))


def test_bahn_de_reads_platform_occupancy_and_notices(monkeypatch):
    monkeypatch.setenv("BAHN_DE", "1")
    when = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(second=0, microsecond=0)
    seen = []

    def reply(r):
        seen.append((r.method, r.url.path))
        if r.url.path.endswith("/bahnhofstafel/abfahrt"):
            assert r.headers["Content-Type"].startswith("application/x.db.vendo.mob.bahnhofstafeln")
            assert r.headers["X-Correlation-ID"]
            body = body_of(r)
            assert body["ursprungsBahnhofId"] == "A=1@L=8000207@"
            assert body["verkehrsmittel"] == list(PRODUCTS)
            assert body["anfragezeit"] and body["datum"]
            return httpx.Response(200, json={"bahnhofstafelAbfahrtPositionen": [
                entry("8000207", when, gleis="Fern 5", zuglaufId="J1",
                      echtzeitNotizen=[{"text": "board note"}]),
                entry("8000207", when, zuglaufId="other", mitteltext="ICE 999", zugnummer="999"),
                {"abfrageOrt": {"evaNr": "8000207"}, "abgangsDatum": local(when),
                 "zuglaufId": "broken"},  # no train name
            ]})
        if "/zuglauf/" in r.url.path:
            assert r.method == "GET"
            assert unquote(r.url.path.rsplit("/", 1)[-1]) == "J1"
            assert r.headers["Content-Type"].startswith("application/x.db.vendo.mob.zuglauf")
            return httpx.Response(200, json={"mitteltext": "ICE 107", "cancelled": False, "halte": [
                {"ort": {"evaNr": "8000207", "name": "Köln Hbf"}, "gleis": "Fern 5", "ezGleis": "7",
                 "cancelled": False, "abgangsDatum": local(when), "ezAbgangsDatum": local(when),
                 "auslastungsInfos": [{"klasse": "KLASSE_1", "stufe": 1}, {"klasse": "KLASSE_2", "stufe": 3}],
                 "echtzeitNotizen": [{"text": "Vorfahrt eines anderen Zuges"}]},
            ]})
        return httpx.Response(404)

    async def go():
        b = BahnDE()
        await b.client.aclose()
        b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(reply))
        try:
            return await b.stop(["8000207"], "ICE 107", when, True)
        finally:
            await b.client.aclose()

    got = asyncio.run(go())
    assert got["track"] == "7" and got["schedTrack"] == "5" and got["journeyId"] == "J1"
    assert got["occupancy"] == {"first": 1, "second": 3} and got["name"] == "ICE 107"
    assert got["messages"] == ["Vorfahrt eines anderen Zuges", "board note"] and not got["cancelled"]
    assert seen[0] == ("POST", "/bahnhofstafel/abfahrt")
    assert seen[1][0] == "GET" and "/zuglauf/" in seen[1][1]


def test_bahn_de_arrivals_match_the_arrival_stop(monkeypatch):
    monkeypatch.setenv("BAHN_DE", "1")
    when = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(second=0, microsecond=0)
    paths = []

    def reply(r):
        paths.append(r.url.path)
        if r.url.path.endswith("/bahnhofstafel/ankunft"):
            return httpx.Response(200, json={"bahnhofstafelAnkunftPositionen": [
                entry("8000207", when, dep=False, gleis="Fern 5"),
            ]})
        return httpx.Response(200, json={"mitteltext": "ICE 107", "halte": [
            {"ort": {"evaNr": "8000207", "name": "Köln Hbf"}, "gleis": "3",
             "ankunftsDatum": local(when),
             "auslastungsInfos": [{"klasse": "KLASSE_2", "stufe": 0}]},
        ]})

    async def go():
        b = BahnDE()
        await b.client.aclose()
        b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(reply))
        try:
            return await b.stop(["8000207"], "ICE 107", when, False)
        finally:
            await b.client.aclose()

    got = asyncio.run(go())
    assert got["track"] == "3" and got["schedTrack"] == "3" and got["occupancy"] == {}
    assert paths[0].endswith("/bahnhofstafel/ankunft")


def test_bahn_de_blocked_backs_off(monkeypatch):
    monkeypatch.setenv("BAHN_DE", "1")
    calls = []

    async def go():
        b = BahnDE()
        await b.client.aclose()
        b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(452, json={"code": "OPS_BLOCKED"})))
        when = datetime.now(timezone.utc) + timedelta(hours=1)
        try:
            return [await b.stop(["8000207"], "ICE 107", when, True) for _ in range(3)]
        finally:
            await b.client.aclose()

    assert asyncio.run(go()) == [None, None, None] and len(calls) == 1


def test_occupancy_levels():
    assert occupancy([{"klasse": "KLASSE_1", "stufe": 1}, {"klasse": "KLASSE_2", "stufe": 4}]) == {"first": 1, "second": 4}
    assert occupancy([{"klasse": "KLASSE_2", "stufe": 0}, {"klasse": "KLASSE_1", "stufe": 99}]) == {"first": 4}
    assert occupancy([]) == {}


@contextmanager
def mocked_bahn(handler):
    b = main.S["bd"]
    old, old_on = b.client, b.on
    b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(handler))
    b.on, b.quiet_until = True, 0
    b.cache.clear(), b.locks.clear(), b.sent.clear()
    try:
        yield b
    finally:
        c = b.client
        b.client, b.on = old, old_on
        asyncio.run(c.aclose())


def test_live_and_compare_show_all_sources(client, monkeypatch):
    now = datetime.now(timezone.utc)
    trip = fake_trip(now, 0, -60)
    leg = trip["legs"][0]
    from_evas = main.S["p"].evas(leg["from"]["lat"], leg["from"]["lon"], leg["from"]["stopId"])
    to_evas = main.S["p"].evas(leg["to"]["lat"], leg["to"]["lon"], leg["to"]["stopId"])
    calls = []

    async def one(_):
        return 1.0, trip
    monkeypatch.setattr(main.S["t"], "trip", one)
    monkeypatch.setattr(main.S["db"], "on", False)

    def reply(r):
        if r.url.path.endswith(("bahnhofstafel/abfahrt", "bahnhofstafel/ankunft")):
            dep = r.url.path.endswith("abfahrt")
            calls.append("abfahrt" if dep else "ankunft")
            eva = body_of(r)["ursprungsBahnhofId"].split("L=")[1].split("@")[0]
            sched = leg["from"]["scheduledDeparture"] if dep else leg["to"]["scheduledArrival"]
            return httpx.Response(200, json={
                "bahnhofstafelAbfahrtPositionen" if dep else "bahnhofstafelAnkunftPositionen": [
                    entry(eva, sched, dep=dep, zuglaufId="J1"),
                ],
            })
        if "/zuglauf/" in r.url.path:
            calls.append("zuglauf")
            return httpx.Response(200, json={"mitteltext": "ICE 107", "halte": [
                {"ort": {"evaNr": from_evas[0], "name": leg["from"]["name"]}, "gleis": "8", "ezGleis": "9",
                 "abgangsDatum": local(leg["from"]["scheduledDeparture"]),
                 "auslastungsInfos": [{"klasse": "KLASSE_1", "stufe": 1}, {"klasse": "KLASSE_2", "stufe": 2}],
                 "echtzeitNotizen": [{"text": "Vorfahrt eines anderen Zuges"}]},
                {"ort": {"evaNr": to_evas[0], "name": leg["to"]["name"]}, "gleis": "3",
                 "ankunftsDatum": local(leg["to"]["scheduledArrival"]), "auslastungsInfos": []},
            ]})
        return httpx.Response(404)

    with mocked_bahn(reply):
        live = client.post("/api/live", json={"legs": [saved(trip)]}).json()["legs"][0]
        assert (live["from"]["track"], live["from"]["schedTrack"]) == ("9", "8")
        assert (live["to"]["track"], live["to"]["schedTrack"]) == ("3", "3")
        assert live["occupancy"] == {"first": 1, "second": 2}
        s = live["sources"]
        assert (s["transitous"]["from"]["track"], s["transitous"]["from"]["schedTrack"]) == ("4", "5")
        assert s["db"] == {"on": False, "from": None, "to": None}
        assert s["bahn"]["on"] and s["bahn"]["from"]["track"] == "9" and s["bahn"]["from"]["schedTrack"] == "8"
        assert s["bahn"]["from"]["occupancy"] == {"first": 1, "second": 2}
        assert s["bahn"]["from"]["messages"] == ["Vorfahrt eines anderen Zuges"]
        assert s["bahn"]["to"]["track"] == "3" and s["bahn"]["to"]["occupancy"] == {}

        cmp = client.post("/api/compare", json={"legs": [saved(trip)]})
        assert cmp.status_code == 200
        out = cmp.json()["legs"][0]
        assert out["occupancy"] == {"first": 1, "second": 2} and out["sources"]["bahn"]["from"]["track"] == "9"
        assert out["sources"]["transitous"]["from"]["track"] == "4"
    assert "abfahrt" in calls and "ankunft" in calls and "zuglauf" in calls


def test_live_uses_bahn_de_delays_and_platforms(client, monkeypatch):
    now = datetime.now(timezone.utc)
    trip = fake_trip(now, 0, 60)  # Transitous has no delays
    leg = trip["legs"][0]
    small = leg["intermediateStops"][0]
    saved_leg = saved(trip)
    evas = lambda s: main.S["p"].evas(s["lat"], s["lon"], s.get("stopId"))[0]
    calls = []

    def halt(s, a, d, track="9", sched_track="5"):
        out = {"ort": {"evaNr": evas(s), "name": s["name"]},
               "gleis": sched_track, "ezGleis": track, "cancelled": False}
        for key, tag, ez, offset in (("departure", "abgangsDatum", "ezAbgangsDatum", d),
                                     ("arrival", "ankunftsDatum", "ezAnkunftsDatum", a)):
            if s.get("scheduled" + ("Departure" if key == "departure" else "Arrival")):
                sched = s["scheduled" + ("Departure" if key == "departure" else "Arrival")]
                at = datetime.fromisoformat(sched.replace("Z", "+00:00")) + timedelta(minutes=offset)
                out[tag] = local(sched)
                out[ez] = local(at)
        return out

    def reply(r):
        if r.url.path.endswith(("bahnhofstafel/abfahrt", "bahnhofstafel/ankunft")):
            dep = r.url.path.endswith("abfahrt")
            calls.append("abfahrt" if dep else "ankunft")
            eva = body_of(r)["ursprungsBahnhofId"].split("L=")[1].split("@")[0]
            sched = leg["from"]["scheduledDeparture"] if dep else leg["to"]["scheduledArrival"]
            return httpx.Response(200, json={
                "bahnhofstafelAbfahrtPositionen" if dep else "bahnhofstafelAnkunftPositionen": [
                    entry(eva, sched, dep=dep, zuglaufId="J1", gleis="5"),
                ],
            })
        if "/zuglauf/" in r.url.path:
            calls.append("zuglauf")
            return httpx.Response(200, json={"mitteltext": "ICE 107", "cancelled": False, "halte": [
                halt(leg["from"], 0, 11),
                halt(small, 12, 12),
                halt(leg["to"], 8, 0),
            ]})
        return httpx.Response(404)

    async def one(_):
        return 1.0, trip
    monkeypatch.setattr(main.S["t"], "trip", one)
    monkeypatch.setattr(main.S["db"], "on", False)

    with mocked_bahn(reply):
        live = client.post("/api/live", json={"legs": [saved_leg]}).json()["legs"][0]
        assert live["from"]["delay"] == 11 and live["to"]["delay"] == 8
        assert ts_iso(live["from"]["real"]) == ts_iso(leg["from"]["scheduledDeparture"]) + timedelta(minutes=11)
        assert live["from"]["track"] == "9" and live["from"]["schedTrack"] == "5"
        assert live["to"]["track"] == "9" and live["to"]["delay"] == 8
        assert live["position"] == {"index": 1, "delay": 12, "stop": "Siegburg", "started": True}
        assert live["sources"]["transitous"]["from"]["delay"] == 0
        assert live["sources"]["transitous"]["from"]["track"] == "4"
        assert "_transitous" not in live
    assert calls.count("zuglauf") == 1


def ts_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def test_bahn_de_keeps_contact_out_of_user_agent(monkeypatch):
    monkeypatch.setenv("CONTACT", "https://github.com/KrithinK/anschluss")
    b = BahnDE()
    try:
        assert b.client.headers["User-Agent"] == "db-delay-app/0.1"
    finally:
        asyncio.run(b.client.aclose())


def test_bahn_de_matches_regional_train_by_zugnummer(monkeypatch):
    monkeypatch.setenv("BAHN_DE", "1")
    when = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(second=0, microsecond=0)

    def reply(r):
        if r.url.path.endswith("/bahnhofstafel/abfahrt"):
            return httpx.Response(200, json={"bahnhofstafelAbfahrtPositionen": [
                entry("8000309", when, gleis="5", zuglaufId="RB17J", mitteltext="RB17", zugnummer="84334"),
            ]})
        if "/zuglauf/" in r.url.path:
            return httpx.Response(200, json={"mitteltext": "RB17", "halte": [
                {"ort": {"evaNr": "8000309", "name": "Regensburg Hbf"}, "gleis": "5", "abgangsDatum": local(when)},
                {"ort": {"evaNr": "8000183", "name": "Ingolstadt Hbf"}, "gleis": "5", "ankunftsDatum": local(when + timedelta(hours=1))},
            ]})
        return httpx.Response(404)

    async def go():
        b = BahnDE()
        await b.client.aclose()
        b.client = httpx.AsyncClient(base_url="https://x.test/", transport=httpx.MockTransport(reply))
        try:
            hit = await b.stop(["8000309"], "084334", when, True)
            bp = await b.board_platform(["8000309"], "084334", when, True)
            return hit, bp
        finally:
            await b.client.aclose()

    hit, bp = asyncio.run(go())
    assert hit and hit["track"] == "5" and hit["schedTrack"] == "5"
    assert bp == ("5", "5")


def test_bahn_de_can_be_disabled(monkeypatch):
    monkeypatch.setenv("BAHN_DE", "0")
    b = BahnDE()
    assert not b.on
    asyncio.run(b.client.aclose())
