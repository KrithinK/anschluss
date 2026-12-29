"""bahn.de's own journey API: live platforms, notices and expected occupancy without a key.

Unofficial and rate limited. If it blocks requests or has no data, callers fall back to the other sources.
"""
import asyncio
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from curl_cffi.requests import AsyncSession, RequestsError

from .features import train_number

log = logging.getLogger("app")
API = "https://int.bahn.de/web/api/"
BERLIN = ZoneInfo("Europe/Berlin")
PER_MINUTE = 50
AHEAD = timedelta(hours=15)
BOARD_TTL, TRIP_TTL = 60, 45
PRODUCTS = ("ICE", "EC_IC", "IR", "REGIONAL", "SBAHN")
OCCUPANCY = {0: "none", 1: "low", 2: "medium", 3: "high", 4: "very high"}


def stamp(s):
    """bahn.de's local ISO timestamps as aware datetimes."""
    if not s:
        return None
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=BERLIN)


def label(track):
    """'Fern 5' -> '5', as the app shows it."""
    return re.sub(r"^(Gl(eis)?\.?|Fern)\s*(?=\d)", "", track) if track else track


def notes(*groups):
    out = []
    for group in groups:
        for m in group or []:
            text = m if isinstance(m, str) else (m.get("text") or m.get("value"))
            if text and text not in out:
                out.append(text)
    return out


def occupancy(items):
    """'KLASSE_1' / 'KLASSE_2' stufe 0-4 -> {'first': 1, 'second': 2}; level 0 means no information."""
    out = {}
    for m in items or []:
        n, k = m.get("stufe"), {"KLASSE_1": "first", "KLASSE_2": "second"}.get(m.get("klasse"))
        if k and isinstance(n, int) and n > 0:
            out[k] = min(4, n)
    return out


def read_board(data):
    out = []
    for e in (data or {}).get("entries") or []:
        vm = e.get("verkehrmittel") or {}
        name = vm.get("name") or vm.get("mittelText") or ""
        if not name or not e.get("journeyId"):
            continue
        out.append({"journeyId": e["journeyId"], "name": name, "number": train_number(name) or "",
                    "sched": stamp(e.get("zeit")), "real": stamp(e.get("ezZeit")),
                    "planned": e.get("gleis"), "messages": notes(e.get("meldungen"))})
    return out


def read_trip(data):
    if not isinstance(data, dict) or not data.get("halte"):
        return None
    stops = []
    for h in data["halte"]:
        dep, arr = h.get("abfahrt") or {}, h.get("ankunft") or {}
        stops.append({
            "name": h.get("name") or "", "eva": str(h.get("extId") or ""),
            "planned": h.get("gleis"), "actual": h.get("ezGleis") or h.get("gleis"),
            "cancelled": bool(h.get("cancelled") or h.get("cancelledDeparture") or h.get("cancelledArrival")),
            "depSched": stamp(dep.get("sollzeit")), "arrSched": stamp(arr.get("sollzeit")),
            "depReal": stamp(dep.get("echtzeit")), "arrReal": stamp(arr.get("echtzeit")),
            "occupancy": occupancy(h.get("auslastungsmeldungen")),
            "messages": notes(h.get("priorisierteMeldungen"), h.get("risNotizen")),
        })
    return {"name": data.get("zugName") or "", "cancelled": bool(data.get("cancelled")),
            "messages": notes(data.get("priorisierteMeldungen"), data.get("risNotizen")), "stops": stops}


def find_halt(trip, evas, when, dep, planned=None):
    pool = [h for h in trip["stops"] if h["eva"] in evas] or trip["stops"]

    def score(h):
        t = h["depSched"] if dep else h["arrSched"]
        off = abs((t - when).total_seconds()) if t else float("inf")
        # a train can call at one station more than once, or a hub has several EVA numbers
        return off + (0 if not planned or planned in (h["planned"], h["actual"]) else 60)

    h = min(pool, key=score)
    t = h["depSched"] if dep else h["arrSched"]
    if t is None or abs((t - when).total_seconds()) > 15 * 60:
        return None
    return h


class _Session:
    """libcurl through curl_cffi, because bahn.de refuses Python's TLS fingerprint (OPS_BLOCKED)."""

    def __init__(self, headers):
        self.http, self.headers = AsyncSession(), headers

    async def get(self, path, params=None):
        return await self.http.get(API + path, params=params, headers=self.headers, timeout=12)

    async def aclose(self):
        await self.http.close()


class BahnDE:
    def __init__(self):
        self.on = os.getenv("BAHN_DE", "1") != "0"
        # bahn.de's edge blocks a User-Agent with a parenthesised contact URL as a bot.
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "User-Agent": "db-delay-app/0.1",
                   "Origin": "https://www.bahn.de", "Referer": "https://www.bahn.de/"}
        self.client = _Session(headers)
        self.cache, self.locks, self.sent, self.quiet_until = {}, {}, [], 0.0

    async def _get(self, path, ttl, read, params):
        key = (path, tuple(params))
        async with self.locks.setdefault(key, asyncio.Lock()):
            hit, now = self.cache.get(key), time.time()
            if hit and now < hit[0]:
                return hit[1]
            self.sent = [t for t in self.sent if now - t < 60]
            if len(self.sent) >= PER_MINUTE or now < self.quiet_until:
                return hit[1] if hit else None
            self.sent.append(now)
            try:
                r = await self.client.get(path, params=params)
                if r.status_code in (403, 429):
                    self.quiet_until = now + 120
                    log.warning("bahn.de declined requests (%s); pausing for two minutes", r.status_code)
                r.raise_for_status()
                data = read(r.json())
            except (httpx.HTTPError, RequestsError, ValueError, KeyError, TypeError) as e:
                response = getattr(e, "response", None)
                log.warning("bahn.de: %s", getattr(response, "status_code", type(e).__name__))
                data, ttl = hit[1] if hit else None, 60
            if len(self.cache) > 400:
                self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
            self.cache[key] = (now + ttl, data)
            return data

    async def board(self, eva, when, dep=True):
        """Entries leaving from (or arriving at) a station around the given time."""
        local = when.astimezone(BERLIN)
        at = local - timedelta(minutes=5)  # the board starts a little before the query to include early entries
        params = [("ortExtId", str(eva)), ("ortId", f"A=1@L={eva}@"), ("datum", at.strftime("%Y-%m-%d")), ("zeit", at.strftime("%H:%M:%S"))]
        params += [("verkehrsmittel[]", m) for m in PRODUCTS]
        data = await self._get("reiseloesung/" + ("abfahrten" if dep else "ankuenfte"), BOARD_TTL, read_board, params)
        return data or []

    async def trip(self, journey_id):
        return await self._get("reiseloesung/fahrt", TRIP_TTL, read_trip, [("journeyId", journey_id), ("poly", "false")])

    async def stop(self, evas, short, when, dep):
        """Platforms, occupancy and notices of a train at a station, or None."""
        if not self.on or not short or not evas:
            return None
        when = when if when.tzinfo else when.replace(tzinfo=BERLIN)
        now = datetime.now(timezone.utc)
        if not now - timedelta(hours=2) < when < now + AHEAD:
            return None
        num = train_number(short)
        if not num:
            return None
        found = None
        for eva in evas[:2]:
            hits = [e for e in await self.board(eva, when, dep)
                    if e["number"] == num and e["sched"] and abs((e["sched"] - when).total_seconds()) <= 10 * 60]
            if hits:
                found = min(hits, key=lambda e: abs((e["sched"] - when).total_seconds()))
                break
        if not found:
            return None
        trip = await self.trip(found["journeyId"])
        if not trip:
            return None
        h = find_halt(trip, evas, when, dep, found.get("planned"))
        if not h:
            return None
        planned = h["planned"] or found.get("planned")
        actual = h["actual"] or planned
        sched = h["depSched"] if dep else h["arrSched"]
        real = (h["depReal"] if dep else h["arrReal"]) or (found.get("real") if sched else None)
        return {"journeyId": found["journeyId"], "name": found["name"] or trip.get("name") or short,
                "track": label(actual), "schedTrack": label(planned), "sched": sched, "real": real,
                "delay": round((real - sched).total_seconds() / 60) if real and sched else None,
                "occupancy": h["occupancy"], "stops": trip["stops"],
                "messages": notes(h["messages"], trip.get("messages"), found.get("messages")), "cancelled": bool(trip.get("cancelled") or h["cancelled"])}

    async def fill(self, legs):
        """Look up rail leg ends. Returns the matches by (leg id, end); does not change the legs."""
        if not self.on:
            return {}

        async def one(leg, k):
            s = leg[k]
            when = datetime.fromisoformat(s["sched"].replace("Z", "+00:00"))
            return (id(leg), k), await self.stop(s.get("evas") or [], leg["short"], when, k == "from")

        pairs = await asyncio.gather(*(one(l, k) for l in legs if l.get("rail") for k in ("from", "to")))
        return {key: hit for key, hit in pairs if hit}
