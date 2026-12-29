"""Official platforms and notices from DB's Timetables API, the data behind the station displays.

Optional: needs a free key, see README. Without it the app shows the platform a train usually had in the last week.
"""
import asyncio
import logging
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from .features import train_number

log = logging.getLogger("app")
API = "https://apis.deutschebahn.com/db-api-marketplace/apis/timetables/v1/"
BERLIN = ZoneInfo("Europe/Berlin")
PER_MINUTE = 50  # the free plan allows 60
BUSY, SHORT = {"96", "97"}, {"82", "85"}  # DB's notices: very busy / coaches missing
AHEAD = timedelta(hours=15)


def stamp(s):
    return datetime.strptime(s, "%y%m%d%H%M").replace(tzinfo=BERLIN) if s else None


def read_plan(xml):
    """{(stop id, is departure): (train number, planned time, platform)}"""
    out = {}
    for s in ET.fromstring(xml).iter("s"):
        tl = s.find("tl")
        for tag in ("ar", "dp"):
            e = s.find(tag)
            if tl is not None and e is not None and e.get("pt"):
                out[s.get("id"), tag == "dp"] = (tl.get("n", "").lstrip("0"), stamp(e.get("pt")), e.get("pp"))
    return out


def read_changes(xml):
    """{(stop id, is departure): (new platform or None, notice codes)}"""
    out = {}
    for s in ET.fromstring(xml).iter("s"):
        codes = {m.get("c") for m in s.iter("m") if m.get("t") == "q"}
        for tag in ("ar", "dp"):
            e = s.find(tag)
            if e is not None or codes:
                out[s.get("id"), tag == "dp"] = (e.get("cp") if e is not None else None, codes)
    return out


class Boards:
    def __init__(self):
        key = {"DB-Client-Id": os.getenv("DB_CLIENT_ID", "").strip(), "DB-Api-Key": os.getenv("DB_API_KEY", "").strip()}
        self.on = all(key.values())
        self.client = httpx.AsyncClient(base_url=API, timeout=12, headers={"Accept": "application/xml", **(key if self.on else {})})
        self.cache, self.locks, self.sent = {}, {}, []

    async def _get(self, path, ttl, read):
        async with self.locks.setdefault(path, asyncio.Lock()):
            hit, now = self.cache.get(path), time.time()  # (good until, data)
            if hit and now < hit[0]:
                return hit[1]
            self.sent = [t for t in self.sent if now - t < 60]
            if len(self.sent) >= PER_MINUTE:
                return hit[1] if hit else {}
            self.sent.append(now)
            try:
                r = await self.client.get(path)
                r.raise_for_status()
                data = read(r.text)
            except (httpx.HTTPError, ET.ParseError, ValueError) as e:
                log.warning("DB timetable: %s", type(e).__name__ if not isinstance(e, httpx.HTTPStatusError) else e.response.status_code)
                data, ttl = hit[1] if hit else {}, 60  # try again in a minute
            if len(self.cache) > 400:
                self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
            self.cache[path] = (now + ttl, data)
            return data

    async def stop(self, evas, short, when, dep):
        """(platform now, planned platform, notice codes) of a train at a station, or None."""
        num, local = train_number(short), when.astimezone(BERLIN)
        now = datetime.now(timezone.utc)
        if not self.on or not num or not now - timedelta(hours=1) < when < now + AHEAD:
            return None
        for eva in evas[:2]:
            plan = await self._get(f"plan/{eva}/{local:%y%m%d}/{local:%H}", 6 * 3600, read_plan)
            for (sid, d), (n, pt, pp) in plan.items():
                if d == dep and n == num and abs(pt - when) <= timedelta(minutes=3):
                    cp, codes = (await self._get(f"fchg/{eva}", 55, read_changes)).get((sid, d), (None, set()))
                    return cp or pp, pp, codes
        return None

    async def fill(self, legs):
        """Put official platforms and notices into the legs of a trip. Returns the matches by (leg id, end)."""
        out = {}

        async def one(leg, k):
            s = leg[k]
            hit = await self.stop(s.get("evas") or [], leg["short"], datetime.fromisoformat(s["sched"].replace("Z", "+00:00")), k == "from")
            if hit:
                out[id(leg), k] = hit
                s["track"], s["schedTrack"] = hit[0] or s["track"], hit[1] or s["schedTrack"]
                leg["busyNow"] = leg.get("busyNow") or bool(hit[2] & BUSY)
                leg["shortNow"] = leg.get("shortNow") or bool(hit[2] & SHORT)
        if self.on:
            await asyncio.gather(*(one(l, k) for l in legs if l["rail"] for k in ("from", "to")))
        return out
