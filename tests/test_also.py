"""The next direct trains between two stops. No network."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.test_app import saved
from tests.test_features import itinerary


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


def test_next_direct_trains(client, monkeypatch):
    at = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=3)
    mine, asked = itinerary(at, "100"), {}
    change = itinerary(at + timedelta(minutes=5), "7")
    change["legs"].append(itinerary(at + timedelta(minutes=30), "8")["legs"][0])
    elsewhere = itinerary(at + timedelta(minutes=10), "9")
    elsewhere["legs"][0]["from"] = elsewhere["legs"][0]["from"] | {"lat": 49.6}
    walk = {"mode": "WALK", "duration": 240, "from": {"name": "START"}, "to": {}}
    later = itinerary(at + timedelta(minutes=60), "104")
    later["legs"].insert(0, walk)

    async def plan(a, b, when, *x, **k):
        asked.update(k, when=when)
        return {"itineraries": [mine, change, elsewhere, itinerary(at + timedelta(minutes=30), "102"), itinerary(at + timedelta(minutes=30), "102"), later]}
    monkeypatch.setattr(main.S["t"], "plan", plan)
    leg = saved(mine) | {"short": "100", "name": "RE1 (1)"}
    r = client.post("/api/also", json={"legs": [leg]}).json()["legs"][0]["trips"]
    assert [[l["short"] for l in t["legs"]] for t in r] == [["102"], ["104"]]  # not mine, no change, not another station, nothing twice
    assert r[0]["arrival"] and r[1]["legs"][0]["walk"] == 0
    assert asked["direct"] and asked["when"] == at.strftime("%Y-%m-%dT%H:%M:%SZ")
    # already under way: only what still leaves
    client.post("/api/also", json={"legs": [saved(itinerary(at - timedelta(hours=5), "100"))]})
    assert abs(main.ts(asked["when"]) - datetime.now(timezone.utc)) < timedelta(seconds=30)


def test_buses_count_for_a_bus(client, monkeypatch):
    kinds = []

    async def plan(a, b, when, *x, modes="", **k):
        kinds.append(modes)
        return {"itineraries": []}
    monkeypatch.setattr(main.S["t"], "plan", plan)
    leg = saved(itinerary(datetime.now(timezone.utc), "1"))
    assert client.post("/api/also", json={"legs": [leg, leg | {"rail": False}]}).json()["legs"] == [{"trips": []}, {"trips": []}]
    assert any("BUS" in m for m in kinds) and any("BUS" not in m for m in kinds)
