"""Food places near a stop. No network."""
import asyncio
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app import food, main
from app.predictor import BERLIN
from app.transit import Upstream

AT = {"name": "München Hbf", "lat": 48.1414, "lon": 11.5562}
SHOPS = [{"type": "node", "lat": 48.1410, "lon": 11.5570, "tags": {"shop": "bakery", "name": "Brot", "opening_hours": "Mo-Fr 06:00-18:00"}},
         {"type": "way", "center": {"lat": 48.14101, "lon": 11.55701}, "tags": {"amenity": "cafe", "name": "Brot"}},
         {"type": "node", "lat": 48.1420, "lon": 11.5600, "tags": {"amenity": "fast_food", "name": "Döner", "opening_hours": "Mo-Su,PH 10:00-24:00"}},
         {"type": "node", "lat": 48.1450, "lon": 11.5650, "tags": {"shop": "supermarket", "name": "Far away"}}]


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(food, "CACHE", tmp_path)
    with TestClient(main.app) as c:
        yield c


def at(*t):
    return datetime(*t, tzinfo=BERLIN)


def test_opening_hours():
    assert food.hours("Mo-Fr 06:00-18:00", at(2026, 12, 28, 17)) == {"open": True, "until": "2026-12-28T18:00:00+01:00", "opens": None, "holiday": False}
    shut = food.hours("Mo-Fr 06:00-18:00", at(2026, 12, 28, 20))
    assert shut["open"] is False and shut["opens"].startswith("2026-12-29T06:00")
    assert food.hours("Mo-Su 09:00-24:00, Mo-Su 00:00-02:00", at(2026, 12, 28, 23))["open"]
    assert food.hours("24/7", at(2026, 12, 26, 3))["open"] is True
    assert food.hours(None, at(2026, 12, 28, 9))["open"] is None and food.hours("ask inside :)", at(2026, 12, 28, 9))["open"] is None


def test_holidays_are_not_guessed():
    """'Mo-Sa' says nothing about Boxing Day, when most shops in Germany are closed."""
    day = at(2026, 12, 26, 12)
    assert food.hours("Mo-Sa 08:00-20:00", day) == {"open": None, "until": None, "opens": None, "holiday": True}
    assert food.hours("Mo-Sa 08:00-20:00; PH off", day)["open"] is False
    assert food.hours("Mo-Sa,PH 08:00-20:00", day)["open"] is True
    assert food.easter(2027) == date(2027, 3, 28) and food.holiday(date(2027, 5, 27)) and not food.holiday(date(2026, 12, 28))


def test_food_near_a_stop(client, monkeypatch):
    asked = []

    async def post(url, **k):
        asked.append(url)
        if len(asked) == 1:
            raise httpx.ReadTimeout("busy")
        return httpx.Response(200, json={"elements": SHOPS}, request=httpx.Request("POST", url))

    async def reach(one, many, back=False):
        return [(400 if back else 120), 200, None][:len(many)]

    async def plan(a, b, when, *x, **k):
        assert when == "2026-12-28T16:36:00Z"  # nothing before your own train
        leg = {"mode": "REGIONAL_RAIL", "displayName": "RE 5", "startTime": "2026-12-28T17:00:00Z", "from": {"track": "Gl. 12"}}
        return {"itineraries": [{"startTime": "2026-12-28T16:58:00Z", "endTime": "2026-12-28T18:00:00Z", "legs": [{"mode": "WALK"}, leg]},
                                {"startTime": "2026-12-28T16:40:00Z", "endTime": "2026-12-28T17:30:00Z", "legs": [leg | {"cancelled": True}]}]}
    monkeypatch.setattr(main.S["osm"].client, "post", post)
    monkeypatch.setattr(main.S["t"], "reach", reach)
    monkeypatch.setattr(main.S["t"], "plan", plan)
    body = {"at": AT, "when": "2026-12-28T16:30:00Z", "after": "2026-12-28T16:36:00Z", "goal": {"name": "x", "lat": 49, "lon": 12}}
    r = client.post("/api/food", json=body).json()
    assert [(p["name"], p["kind"], p["out"], p["back"], p["open"]) for p in r["places"]] == [("Brot", "bakery", 120, 400, True), ("Döner", "meal", 200, 200, True)] or \
        [p["name"] for p in r["places"]] == ["Döner", "Brot"]
    assert r["later"] == [{"leave": "2026-12-28T16:58:00Z", "dep": "2026-12-28T17:00:00Z", "arr": "2026-12-28T18:00:00Z", "names": ["RE 5"], "track": "12"}]
    client.post("/api/food", json=body)
    assert len(asked) == 2  # first server was busy, the second one answered, then it comes from disk


def test_food_says_when_it_cannot_look(client, monkeypatch):
    async def down(*a, **k):
        raise httpx.ConnectError("down")

    async def lost(*a, **k):
        raise Upstream("The journey service did not answer.")
    monkeypatch.setattr(main.S["osm"].client, "post", down)
    body = {"at": AT, "when": "2026-12-28T16:30:00Z"}
    assert client.post("/api/food", json=body).status_code == 502
    assert client.post("/api/food", json=body | {"when": "2026-12-28T16:30:00"}).status_code == 422
    assert asyncio.run(food.around(main.S["osm"].client, 1, 1)) is None
    (food.CACHE / "48.141_11.556.json").write_text("[]")
    assert client.post("/api/food", json=body).json() == {"places": [], "later": []}
    (food.CACHE / "48.141_11.556.json").write_text('[{"name": "A", "kind": "shop", "lat": 48.141, "lon": 11.556, "hours": null}]')
    monkeypatch.setattr(main.S["t"], "reach", lost)
    assert client.post("/api/food", json=body).status_code == 502
