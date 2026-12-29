"""DB's own live data: platforms, notices and expected occupancy without a key.

bahn.de's website API blocks Python and Chrome TLS fingerprints with OPS_BLOCKED.
The DB Navigator app backend (Vendo) serves the same data and accepts the Firefox
TLS profile. Unofficial and rate limited; if it blocks requests or has no data,
callers fall back to the other sources.
"""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from curl_cffi.requests import AsyncSession, RequestsError

from .features import train_number

log = logging.getLogger("app")
API = "https://app.services-bahn.de/mob/"
BERLIN = ZoneInfo("Europe/Berlin")
PER_MINUTE = 50
AHEAD = timedelta(hours=15)
BOARD_TTL, TRIP_TTL = 60, 45
PRODUCTS = ("HOCHGESCHWINDIGKEITSZUEGE", "INTERCITYUNDEUROCITYZUEGE", "INTERREGIOUNDSCHNELLZUEGE",
            "NAHVERKEHRSONSTIGEZUEGE", "SBAHNEN")
BOARD_TYPE = "application/x.db.vendo.mob.bahnhofstafeln.v2+json"
TRIP_TYPE = "application/x.db.vendo.mob.zuglauf.v2+json"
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


def cancelled(item, *groups):
    if any(item.get(k) for k in ("cancelled", "canceled", "journeyCancelled", "originCancelled",
                                 "destinationCancelled", "cancelledDeparture", "cancelledArrival")):
        return True
    return any("entfällt" in t or "fällt aus" in t or "cancelled" in t.lower() for t in notes(*groups))


def read_board(data):
    if not isinstance(data, dict):
        return []
    entries = (data.get("bahnhofstafelAbfahrtPositionen") or data.get("bahnhofstafelAnkunftPositionen")
               or data.get("entries") or [])
    out = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        name = e.get("mitteltext") or e.get("kurztext") or ""
        jid = e.get("zuglaufId") or e.get("journeyId")
        sched = stamp(e.get("abgangsDatum") or e.get("ankunftsDatum") or e.get("zeit"))
        if not name or not jid or not sched:
            continue
        msgs = notes(e.get("echtzeitNotizen"), e.get("himNotizen"), e.get("meldungen"))
        planned = e.get("gleis") or e.get("plattform")
        actual = e.get("ezGleis") or e.get("ezPlattform") or planned
        znum = train_number(str(e.get("zugnummer") or e.get("verkehrsmittelNummer") or ""))
        lnum = train_number(name)
        out.append({"journeyId": jid, "name": name,
                    "number": znum or lnum or "",
                    "line": lnum or "",
                    "sched": sched,
                    "real": stamp(e.get("ezAbgangsDatum") or e.get("ezAnkunftsDatum") or e.get("ezZeit")),
                    "planned": planned, "actual": actual,
                    "messages": msgs,
                    "cancelled": cancelled(e, e.get("echtzeitNotizen"), e.get("himNotizen"), e.get("meldungen"))})
    return out


def read_trip(data):
    if not isinstance(data, dict) or not data.get("halte"):
        return None
    stops = []
    for h in data["halte"]:
        if not isinstance(h, dict):
            continue
        ort = h.get("ort") or {}
        msgs = notes(h.get("echtzeitNotizen"), h.get("himNotizen"), h.get("risNotizen"), h.get("priorisierteMeldungen"))
        planned = h.get("gleis") or h.get("plattform")
        stops.append({
            "name": ort.get("name") or h.get("name") or "",
            "eva": str(ort.get("evaNr") or h.get("extId") or ""),
            "planned": planned, "actual": h.get("ezGleis") or planned,
            "cancelled": cancelled(h, h.get("echtzeitNotizen"), h.get("himNotizen"), h.get("risNotizen"),
                                   h.get("priorisierteMeldungen")),
            "depSched": stamp(h.get("abgangsDatum")), "arrSched": stamp(h.get("ankunftsDatum")),
            "depReal": stamp(h.get("ezAbgangsDatum")), "arrReal": stamp(h.get("ezAnkunftsDatum")),
            "occupancy": occupancy(h.get("auslastungsInfos") or h.get("auslastungsmeldungen")),
            "messages": msgs,
        })
    return {"name": data.get("mitteltext") or data.get("kurztext") or data.get("zugName") or "",
            "cancelled": cancelled(data, data.get("echtzeitNotizen"), data.get("himNotizen"),
                                   data.get("risNotizen"), data.get("priorisierteMeldungen")),
            "messages": notes(data.get("echtzeitNotizen"), data.get("himNotizen"),
                              data.get("risNotizen"), data.get("priorisierteMeldungen")),
            "stops": stops}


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
    """libcurl through curl_cffi with a Firefox TLS profile.

    Akamai blocks Python's and Chrome's TLS fingerprints from bahn.de with
    OPS_BLOCKED, but the DB Navigator (Vendo) API accepts the Firefox profile.
    """

    def __init__(self, headers):
        self.http, self.headers = AsyncSession(impersonate="firefox"), headers

    def _merged(self, headers):
        return {**self.headers, **(headers or {})}

    async def get(self, path, params=None, headers=None):
        return await self.http.get(API + path, params=params, headers=self._merged(headers), timeout=12)

    async def post(self, path, json=None, headers=None):
        return await self.http.post(API + path, json=json, headers=self._merged(headers), timeout=12)

    async def aclose(self):
        await self.http.close()


class BahnDE:
    def __init__(self):
        self.on = os.getenv("BAHN_DE", "1") != "0"
        # bahn.de's edge blocks a User-Agent with a parenthesised contact URL as a bot.
        headers = {"Accept-Language": "de-DE", "User-Agent": "db-delay-app/0.1",
                   "Origin": "https://www.bahn.de", "Referer": "https://www.bahn.de/"}
        self.client = _Session(headers)
        self.cache, self.locks, self.sent, self.quiet_until = {}, {}, [], 0.0

    @staticmethod
    def _headers(content_type):
        return {"Accept": content_type, "Content-Type": content_type,
                "X-Correlation-ID": f"{uuid.uuid4()}_{uuid.uuid4()}"}

    async def _request(self, method, path, ttl, read, *, params=None, body=None, headers=None):
        key = (path, json.dumps(body, sort_keys=True, ensure_ascii=False) if body is not None else tuple(params or ()))
        async with self.locks.setdefault(key, asyncio.Lock()):
            hit, now = self.cache.get(key), time.time()
            if hit and now < hit[0]:
                return hit[1]
            self.sent = [t for t in self.sent if now - t < 60]
            if len(self.sent) >= PER_MINUTE or now < self.quiet_until:
                return hit[1] if hit else None
            self.sent.append(now)
            try:
                if method == "POST":
                    r = await self.client.post(path, json=body, headers=headers)
                else:
                    r = await self.client.get(path, params=params, headers=headers)
                if r.status_code in (403, 429, 452):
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
        body = {"anfragezeit": at.strftime("%H:%M"), "datum": at.strftime("%Y-%m-%d"),
                "ursprungsBahnhofId": f"A=1@L={eva}@", "verkehrsmittel": list(PRODUCTS)}
        data = await self._request("POST", "bahnhofstafel/" + ("abfahrt" if dep else "ankunft"),
                                   BOARD_TTL, read_board, body=body, headers=self._headers(BOARD_TYPE))
        return data or []

    async def trip(self, journey_id):
        return await self._request("GET", "zuglauf/" + quote(journey_id, safe=""), TRIP_TTL, read_trip,
                                   headers=self._headers(TRIP_TYPE))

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
        found = await self._match_board(evas, num, when, dep)
        if not found:
            return None
        trip = await self.trip(found["journeyId"])
        h = find_halt(trip, evas, when, dep, found.get("planned")) if trip else None
        if not h:
            planned = found.get("planned")
            actual = found.get("actual") or planned
            if not actual:
                return None
            sched, real = found["sched"], found.get("real")
            return {"journeyId": found["journeyId"], "name": found["name"] or short,
                    "track": label(actual), "schedTrack": label(planned), "sched": sched, "real": real,
                    "delay": round((real - sched).total_seconds() / 60) if real and sched else None,
                    "occupancy": {}, "stops": [], "messages": found.get("messages") or [],
                    "cancelled": bool(found.get("cancelled"))}
        planned = h["planned"] or found.get("planned")
        actual = h["actual"] or found.get("actual") or planned
        sched = h["depSched"] if dep else h["arrSched"]
        real = (h["depReal"] if dep else h["arrReal"]) or (found.get("real") if sched else None)
        return {"journeyId": found["journeyId"], "name": found["name"] or trip.get("name") or short,
                "track": label(actual), "schedTrack": label(planned), "sched": sched, "real": real,
                "delay": round((real - sched).total_seconds() / 60) if real and sched else None,
                "occupancy": h["occupancy"], "stops": trip["stops"],
                "messages": notes(h["messages"], trip.get("messages"), found.get("messages")),
                "cancelled": bool(trip.get("cancelled") or h["cancelled"] or found.get("cancelled"))}

    async def _match_board(self, evas, num, when, dep):
        for eva in evas[:2]:
            entries = await self.board(eva, when, dep)
            hits = [e for e in entries
                    if e["number"] == num and e["sched"] and abs((e["sched"] - when).total_seconds()) <= 10 * 60]
            if not hits:
                hits = [e for e in entries
                        if e.get("line") == num and e["sched"] and abs((e["sched"] - when).total_seconds()) <= 2 * 60]
            if hits:
                return min(hits, key=lambda e: abs((e["sched"] - when).total_seconds()))
        return None

    async def board_platform(self, evas, short, when, dep=True):
        """Fast board-only platform lookup (no zuglauf request) for search results."""
        if not self.on or not short or not evas:
            return None
        when = when if when.tzinfo else when.replace(tzinfo=BERLIN)
        now = datetime.now(timezone.utc)
        if not now - timedelta(hours=2) < when < now + AHEAD:
            return None
        num = train_number(short)
        if not num:
            return None
        # Bucket to 10-min board window so multiple search results from the same station share one call.
        local = when.astimezone(BERLIN)
        bucket = local.replace(minute=(local.minute // 10) * 10, second=0, microsecond=0)
        for eva in evas[:2]:
            entries = await self.board(eva, bucket, dep)
            hits = [e for e in entries
                    if e["number"] == num and e["sched"] and abs((e["sched"] - when).total_seconds()) <= 10 * 60]
            if not hits:
                hits = [e for e in entries
                        if e.get("line") == num and e["sched"] and abs((e["sched"] - when).total_seconds()) <= 2 * 60]
            if hits:
                best = min(hits, key=lambda e: abs((e["sched"] - when).total_seconds()))
                actual = best.get("actual") or best.get("planned")
                if actual:
                    return label(actual), label(best.get("planned"))
        return None

    async def fill(self, legs):
        """Look up rail leg ends. Returns the matches by (leg id, end); does not change the legs."""
        if not self.on:
            return {}

        async def one(leg, k):
            s = leg[k]
            when = datetime.fromisoformat(s["sched"].replace("Z", "+00:00"))
            return (id(leg), k), await self.stop(s.get("evas") or [], leg["short"] or leg.get("name", ""), when, k == "from")

        pairs = await asyncio.gather(*(one(l, k) for l in legs if l.get("rail") for k in ("from", "to")))
        return {key: hit for key, hit in pairs if hit}
