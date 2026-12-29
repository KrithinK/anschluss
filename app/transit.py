"""Small client for Transitous (https://transitous.org/api/), with a shared cache."""
import asyncio
import os
import time

import httpx

API = "https://api.transitous.org/api/"
MODES = "RAIL"  # all rail, incl. S-Bahn
LOCAL = "SUBWAY,TRAM,BUS,FERRY"
REGIONAL = "REGIONAL_RAIL,REGIONAL_FAST_RAIL,SUBURBAN"


class Upstream(Exception):
    pass


class Transitous:
    def __init__(self):
        contact = os.getenv("CONTACT", "").strip()
        self.client = httpx.AsyncClient(base_url=API, timeout=25, headers={"User-Agent": "db-delay-app/0.1" + (f" ({contact})" if contact else "")})
        self.cache: dict = {}
        self.locks: dict = {}
        self.gate = asyncio.Semaphore(3)  # they answer 429 to bursts

    async def _get(self, path, ttl, **params):
        key = (path, tuple(sorted(params.items())))
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:  # friends watching the same train share one request
            hit = self.cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit
            try:
                for wait in (1, 2.5, None):
                    async with self.gate:
                        r = await self.client.get(path, params=params)
                    if r.status_code != 429 or wait is None:
                        break
                    await asyncio.sleep(wait)
                r.raise_for_status()
                hit = (time.time(), r.json())
            except (httpx.HTTPError, ValueError) as e:
                raise Upstream(f"The journey service did not answer ({type(e).__name__}).") from e
            self.cache[key] = hit
            if len(self.cache) > 500:
                now = time.time()
                self.cache = {k: v for k, v in self.cache.items() if now - v[0] < 600}
                self.locks = {k: v for k, v in self.locks.items() if k in self.cache or v.locked()}
            return hit

    async def plan(self, a, b, when, arrive_by=False, cursor=None, modes=MODES, n=5, direct=False):
        p = dict(fromPlace=a, toPlace=b, time=when, arriveBy=str(arrive_by).lower(), numItineraries=n, transitModes=modes)
        if direct:
            p["maxTransfers"] = 0
        if cursor:
            p["pageCursor"] = cursor
        return (await self._get("v5/plan", 60, **p))[1]

    async def geocode(self, text):
        """Addresses and places, best match first."""
        return (await self._get("v1/geocode", 86400, text=text, place="51.0,10.0", placeBias=5))[1]

    async def reverse_geocode(self, lat, lon):
        """Nearest street address or place for a GPS position."""
        return (await self._get("v1/reverse-geocode", 3600, place=f"{lat:.5f},{lon:.5f}"))[1]

    async def trip(self, trip_id):
        """Returns (fetched_at, trip). Their feeds refresh about once a minute."""
        return await self._get("v5/trip", 45, tripId=trip_id)

    async def walk(self, a, b):
        """Walking route between two platforms: (minutes, metres, steps) or None."""
        p = dict(fromPlace=a, toPlace=b, directModes="WALK", transitModes="", maxDirectTime=1800, detailedLegs="true")
        r = (await self._get("v5/plan", 86400, **p))[1]
        for it in r.get("direct", []):
            leg = it["legs"][0]
            return leg["duration"] / 60, leg.get("distance", 0), leg.get("steps", [])
        return None

    async def reach(self, one, many, back=False):
        """Seconds on foot from one spot to many others (or back from them); None where there is no way."""
        spot = lambda p: f"{p[0]:.6f};{p[1]:.6f}"
        r = (await self._get("v1/one-to-many", 86400, one=spot(one), many=",".join(map(spot, many)), mode="WALK", max=1200, maxMatchingDistance=100, arriveBy=str(back).lower()))[1]
        return [x.get("duration") for x in r]

    async def board(self, stop, when, arrivals, n=40):
        """Trains arriving at (or leaving from) a station before the given time."""
        p = dict(stopId=stop, time=when, n=n, arriveBy=str(arrivals).lower(), direction="EARLIER", radius=200, mode="RAIL")
        return (await self._get("v5/stoptimes", 60, **p))[1].get("stopTimes", [])
