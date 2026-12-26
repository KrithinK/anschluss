"""Bakeries, takeaways, cafés and small shops around a station, from OpenStreetMap."""
import json
import logging
import time
from datetime import date, datetime, timedelta

import httpx
import numpy as np
from opening_hours import OpeningHours

from .boarding import ROOT, SERVERS
from .geo import local
from .predictor import BERLIN

log = logging.getLogger("app")
CACHE, KEEP = ROOT / "data/food", 14 * 86400
RADIUS, NEAREST = 800, 80  # metres around the platform; how many places get a walking time
KIND = {"bakery": "bakery", "pastry": "bakery", "cafe": "cafe", "fast_food": "meal", "food_court": "meal", "restaurant": "meal",
        "supermarket": "shop", "convenience": "shop", "kiosk": "shop", "deli": "shop"}


def query(lat, lon):
    at = f"(around:{RADIUS},{lat:.5f},{lon:.5f})"
    return f"""[out:json][timeout:12];(nwr{at}[shop~"^(bakery|pastry|supermarket|convenience|kiosk|deli)$"];
nwr{at}[amenity~"^(cafe|fast_food|food_court)$"];nwr{at}[amenity=restaurant][takeaway~"^(yes|only)$"];);out center tags;"""


def compact(elements):
    out = []
    for e in elements:
        t, p = e.get("tags", {}), e.get("center") or e
        kind = KIND.get(t.get("shop")) or KIND.get(t.get("amenity"))
        if kind and "lat" in p:
            out.append({"name": t.get("name") or t.get("brand") or "", "kind": kind, "lat": round(p["lat"], 6), "lon": round(p["lon"], 6), "hours": t.get("opening_hours")})
    return out


async def around(client, lat, lon):
    """Everything near one spot: from disk for two weeks, then from OpenStreetMap again. None if nobody answers."""
    file = CACHE / f"{lat:.3f}_{lon:.3f}.json"
    old = json.loads(file.read_text()) if file.exists() else None
    if old is not None and time.time() - file.stat().st_mtime < KEEP:
        return old
    for url in SERVERS:
        try:
            r = await client.post(url, data={"data": query(lat, lon)}, timeout=14)
            r.raise_for_status()
            data = r.json()
            if data.get("remark"):  # they stopped half way, so the list is not complete
                raise ValueError(data["remark"])
            got = compact(data["elements"])
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("food places from %s failed: %s", url, type(e).__name__)
            continue
        CACHE.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(got))
        return got
    return old


def close_by(places, lat, lon):
    """The closest ones as the crow flies, each shop once (a bakery with a café is often on the map twice)."""
    if not places:
        return []
    xy = local([(p["lat"], p["lon"]) for p in places], (lat, lon))
    out = []
    for i in np.argsort(np.hypot(*np.asarray(xy).T)):
        p = places[i]
        if any(p["name"] and p["name"] == q["name"] and np.hypot(*(np.asarray(xy[i]) - xy[j])) < 40 for j, q in out):
            continue
        out.append((i, p))
        if len(out) == NEAREST:
            break
    return [p for _, p in out]


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    return date(y, (h + k - 7 * m + 114) // 31, (h + k - 7 * m + 114) % 31 + 1)


def holiday(day):
    """Nationwide holidays, and days that are a holiday in some states only."""
    return OpeningHours("PH", country="DE").is_open(datetime(day.year, day.month, day.day, 12)) \
        or (day.month, day.day) in {(1, 6), (3, 8), (8, 15), (9, 20), (10, 31), (11, 1)} or day == easter(day.year) + timedelta(days=60)


def hours(text, when):
    """Is it open at this moment? None means we don't know: no hours on the map, or a holiday they say nothing about."""
    when = when.astimezone(BERLIN)
    out = {"open": None, "until": None, "opens": None, "holiday": False}
    if not text:
        return out
    try:
        h = OpeningHours(text, timezone=BERLIN, country="DE", auto_country=False)
        if h.is_unknown(when):
            return out
        opened, change = h.is_open(when), h.next_change(when)
        for _ in range(3):  # 09:00-24:00 and 00:00-02:00 are one evening
            if not (change and opened and h.is_open(change)):
                break
            change = h.next_change(change)
    except Exception as e:  # free text written by people
        log.info("opening hours %r: %s", text, type(e).__name__)
        return out
    if opened and "PH" not in text and text.strip() != "24/7" and holiday(when.date()):
        return out | {"holiday": True}
    soon = change.isoformat() if change and change - when < timedelta(hours=20) else None
    return out | {"open": opened, "until" if opened else "opens": soon}
