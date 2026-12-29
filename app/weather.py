"""Weather forecast for the prediction models, from Bright Sky (brightsky.dev, free, data: Deutscher Wetterdienst).

Only rounded coordinates of stations are sent. Without an answer the models work with "unknown weather", which they know from training.
"""
import asyncio
import logging
import os
import time
import warnings
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np

from .outside import POINTS, WEATHER, around, nationwide

log = logging.getLogger("app")
API = "https://api.brightsky.dev/"
KEEP, WAIT, HOURS = 3 * 3600, 2.5, 12 * 24
FIELDS = {"temp": "temperature", "gust": "wind_gust_speed", "rain": "precipitation"}


def key(lat, lon):
    """Squares of about 20 km, so trips share their forecasts."""
    return round(lat * 5) / 5, round(lon * 3) / 3


class Weather:
    def __init__(self):
        self.on = os.getenv("WEATHER", "1") != "0"
        self.client = httpx.AsyncClient(base_url=API, timeout=20, headers={"User-Agent": "anschluss (open source train app)"})
        self.cache, self.tasks, self.failed, self.gate = {}, {}, {}, asyncio.Semaphore(6)
        self.country = None

    async def _fetch(self, k):
        start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        try:
            async with self.gate:
                r = await self.client.get("weather", params={"lat": round(k[0], 2), "lon": round(k[1], 2), "date": start.isoformat(), "last_date": (start + timedelta(hours=HOURS)).isoformat()})
            r.raise_for_status()
            raw = {n: np.full(HOURS, np.nan) for n in FIELDS}
            for w in r.json()["weather"]:
                i = int((datetime.fromisoformat(w["timestamp"]) - start).total_seconds() // 3600)
                if 0 <= i < HOURS:
                    for n, f in FIELDS.items():
                        raw[n][i] = np.nan if w.get(f) is None else w[f]
            end = np.isnan(raw["temp"])  # after the forecast ends nothing is known, that is not the same as "no snow"
            self.cache[k] = (time.time(), start, {n: np.where(end, np.nan, x) for n, x in around(raw["temp"], raw["gust"], raw["rain"]).items()})
        except (httpx.HTTPError, ValueError, KeyError) as e:
            self.failed[k] = time.time()
            log.warning("no weather forecast: %s", type(e).__name__)
        finally:
            self.tasks.pop(k, None)

    async def load(self, places):
        """Forecasts for these (lat, lon) and for the whole country. Slow answers are not waited for, they help the next search."""
        if not self.on:
            return
        now = time.time()
        for k in {key(*p) for p in [*POINTS, *places]}:
            if k not in self.tasks and now - self.cache.get(k, (0,))[0] > KEEP and now - self.failed.get(k, 0) > 300:
                self.tasks[k] = asyncio.create_task(self._fetch(k))
        if self.tasks:
            await asyncio.wait(list(self.tasks.values()), timeout=WAIT)
        if len(self.cache) > 600:
            self.cache = {k: v for k, v in self.cache.items() if now - v[0] < KEEP}
        got = [self.cache.get(key(*p)) for p in POINTS]
        if all(got) and len({g[1] for g in got}) == 1:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)  # hours after the forecast ends
                self.country = got[0][1], nationwide({n: np.stack([g[2][n] for g in got]) for n in got[0][2]})

    def at(self, lat, lon, when):
        """Inputs for the models at this place and time, unknown ones are missing."""
        out = {}
        for start, f in filter(None, ((self.cache.get(key(lat, lon)) or (0, 0, None))[1:], self.country)):
            if f:
                i = int((when - start).total_seconds() // 3600)
                if 0 <= i < HOURS:
                    out |= {n: float(v[i]) for n, v in f.items() if n in WEATHER}
        return out
