"""Weather forecast, cancellation odds and the inputs of the models. No network."""
import asyncio
import math
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np
import pytest

from app.outside import WEATHER
from app.predictor import Predictor
from app.weather import HOURS, Weather

NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
PLACE = (50.943, 6.958)


def forecast(handler):
    w = Weather()
    w.on, w.client = True, httpx.AsyncClient(base_url="https://weather.test/", transport=httpx.MockTransport(handler))
    return w


def snow(request):
    start = datetime.fromisoformat(request.url.params["date"])
    return httpx.Response(200, json={"weather": [{"timestamp": (start + timedelta(hours=i)).isoformat(), "temperature": -2, "wind_gust_speed": 70 if i == 40 else 20, "precipitation": 1} for i in range(HOURS - 48)]})


def test_forecast_becomes_inputs():
    calls = []
    w = forecast(lambda r: calls.append(r) or snow(r))
    asyncio.run(w.load([PLACE]))
    x = w.at(*PLACE, NOW + timedelta(days=2))
    assert set(x) == set(WEATHER)
    assert x["temp"] == -2 and x["frozen24"] == pytest.approx(24) and x["de_frozen"] == pytest.approx(24)
    n = len(calls)
    asyncio.run(w.load([(PLACE[0] + .001, PLACE[1])]))
    assert len(calls) == n  # same square, still fresh
    ended = w.at(*PLACE, NOW.replace(hour=0) + timedelta(hours=HOURS - 48))
    assert ended and all(math.isnan(v) for v in ended.values())
    late = w.at(*PLACE, NOW + timedelta(days=60))
    assert late == {}
    assert all(len(r.url.params["lat"].split(".")[-1]) <= 2 for r in calls)


def test_no_forecast_is_no_problem():
    w = forecast(lambda r: httpx.Response(503))
    asyncio.run(w.load([PLACE]))
    assert w.at(*PLACE, NOW) == {} and not w.tasks


@pytest.fixture(scope="module")
def p():
    return Predictor()


def stops(p):
    k = next(s for s in p.stations if s["name"] == "Köln Hbf")
    return [{"evas": [k["eva"]], "lat": k["lat"], "lon": k["lon"], "stop_no": 5, "when": NOW + timedelta(days=2), "is_dep": True}]


def test_models_know_their_inputs(p):
    rows = p.rows("RE 5", "", stops(p))
    known = set(rows[0]) | set(WEATHER)
    for m in (p.trip, p.live, p.cancel):
        assert set(m.feature_name()) <= known
    assert rows[0]["n_line"] > 100 and 0 <= rows[0]["c_line"] <= 1 and p.states[stops(p)[0]["evas"][0]] == "NW"


def test_odds_with_and_without_weather(p):
    calm = p.rows("RE 5", "", stops(p))
    storm = [calm[0] | dict(temp=-3, gust=90, gust6=95, rain=2, rain24=30, frozen24=25, cold24=-6, de_temp=-2, de_gust=75, de_frozen=15)]
    mild = [calm[0] | dict(temp=12, gust=15, gust6=20, rain=0, rain24=0, frozen24=0, cold24=8, de_temp=11, de_gust=20, de_frozen=0)]
    a, b, c = (p.cancelled(x)[0] for x in (calm, mild, storm))
    assert all(0 < x < 1 for x in (a, b, c)) and c > b
    for d in p.before_trip(calm + storm) + p.during_trip(calm):
        assert np.sum(d) == pytest.approx(1, abs=1e-3)


def test_unknown_train(p):
    r = p.rows("XX 1", "99999", stops(p))
    assert math.isnan(r[0]["m_train"]) and 0 < p.cancelled(r)[0] < 1
