"""Geometry helpers in plain numpy: polylines, UTM grid cells, directions along a route."""
import math

import numpy as np


def decode(points, precision=6):
    """Encoded polyline -> array of (lat, lon)."""
    out, lat, lon, i = [], 0, 0, 0
    while i < len(points):
        for k in range(2):
            shift = value = 0
            while True:
                b = ord(points[i]) - 63
                i += 1
                value |= (b & 31) << shift
                shift += 5
                if b < 32:
                    break
            d = ~(value >> 1) if value & 1 else value >> 1
            if k == 0:
                lat += d
            else:
                lon += d
        out.append((lat, lon))
    return np.array(out, dtype=float).reshape(-1, 2) / 10 ** precision


def local(ll, origin):
    """(lat, lon) -> metres east/north of origin. Fine for a few kilometres."""
    ll = np.atleast_2d(np.asarray(ll, dtype=float))
    k = 111_320.0
    return np.c_[(ll[:, 1] - origin[1]) * k * math.cos(math.radians(origin[0])), (ll[:, 0] - origin[0]) * k]


def cumulative(ll):
    """Distance in metres from the first point to each point."""
    a = np.radians(ll)
    dlat, dlon = np.diff(a[:, 0]), np.diff(a[:, 1])
    h = np.sin(dlat / 2) ** 2 + np.cos(a[:-1, 0]) * np.cos(a[1:, 0]) * np.sin(dlon / 2) ** 2
    return np.r_[0, np.cumsum(2 * 6371000 * np.arcsin(np.sqrt(np.clip(h, 0, 1))))]


def at(ll, cum, d):
    """Points at the given distances along the line."""
    return np.c_[np.interp(d, cum, ll[:, 0]), np.interp(d, cum, ll[:, 1])]


def along(ll, cum, stops):
    """Distance along the line for each stop, always moving forward."""
    out, start = [], 0
    for lat, lon in stops:
        xy = local(ll[start:], (lat, lon))
        d = np.hypot(xy[:, 0], xy[:, 1])
        near = np.flatnonzero(d <= d.min() + 60)  # the first pass by the station, not a later return
        i = start + int(near[0] + d[near[0]:near[0] + 40].argmin())
        out.append(float(cum[i]))
        start = i
    return out


def heading(ll, cum, a, b):
    """Unit vector (east, north) from distance a to distance b."""
    p = at(ll, cum, np.clip([a, b], 0, cum[-1]))
    v = local(p[1:], p[0])[0]
    n = math.hypot(*v)
    return v / n if n > 5 else None


def reverses(ll, cum, d, span=450):
    """Does the train leave this stop the way it came in?"""
    if d < span or cum[-1] - d < span:
        return False
    a, b = heading(ll, cum, d - span, d - 40), heading(ll, cum, d + 40, d + span)
    return a is not None and b is not None and float(a @ b) < -0.7


def utm32(ll):
    """WGS84 -> UTM zone 32N easting, northing (transverse Mercator series, sub-metre)."""
    lat, lon = np.radians(ll[:, 0]), np.radians(ll[:, 1] - 9.0)
    a, f = 6378137.0, 1 / 298.257222101
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    n = a / np.sqrt(1 - e2 * np.sin(lat) ** 2)
    t, c, aa = np.tan(lat) ** 2, ep2 * np.cos(lat) ** 2, lon * np.cos(lat)
    m = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * lat - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * np.sin(2 * lat)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * np.sin(4 * lat) - 35 * e2 ** 3 / 3072 * np.sin(6 * lat))
    east = 500000 + 0.9996 * n * (aa + (1 - t + c) * aa ** 3 / 6 + (5 - 18 * t + t ** 2 + 72 * c - 58 * ep2) * aa ** 5 / 120)
    north = 0.9996 * (m + n * np.tan(lat) * (aa ** 2 / 2 + (5 - t + 9 * c + 4 * c ** 2) * aa ** 4 / 24 + (61 - 58 * t + t ** 2 + 600 * c - 330 * ep2) * aa ** 6 / 720))
    return np.c_[east, north]
