"""Mobile signal along a route, as a passenger is likely to notice it.

The base is the official map (Bundesnetzagentur, 100 m grid, June 2026). All networks together: bundled count per cell.
One network: the regulator's own map tiles, fetched only for the squares a route passes and kept on disk.
That map is made for somebody standing outdoors, so four things lower it: the edge of a covered area, phones that really
had no signal there, slow speed tests (both from data/signal.npz, see ml/signal.py) and tunnels.
"""
import asyncio
import io
import logging
import os
import time
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

from . import store
from .geo import at, cumulative, utm32

log = logging.getLogger("app")
ROOT = Path(__file__).resolve().parent.parent
FILE, TILES, PHONES, TUNNELS = ROOT / "models/coverage.npz", ROOT / "data/coverage_tiles", ROOT / "data/signal.npz", ROOT / "models/tunnels.npz"
STEP = 250  # metres between samples
SLOW = 40  # percent of nearby speed tests under 10 Mbit/s that make a place count as slow
NETWORKS = {"telekom": "DT", "vodafone": "VF", "o2": "TF", "1und1": "1u1"}
URL = "https://tiles-eu1.arcgis.com/TJm8oSvOdJUQvQT5/arcgis/rest/services/{}_AllTech/MapServer/tile/5/{}/{}"
# Tile layout of that map: UTM zone 32, zoom level 5
X0, Y0, RES, SIZE = -5120900.0, 900709927374.099, 39.687579375158755, 256
KEEP = 45 * 86400
# Map colours: nothing, 2G, 4G, 5G, standalone 5G (1&1 uses the same hues, paler where it borrows another network)
COLOURS = np.array([[0, 0, 0, 0], [32, 55, 100, 191], [101, 154, 255, 191], [255, 130, 0, 191], [180, 20, 15, 191],
                    [32, 55, 100, 143], [102, 153, 255, 143], [255, 130, 0, 143]], float)
# Why a place is rated lower, weakest reason last
WHY = ["", "edge", "slow", "phones", "map", "tunnel"]
LEVELS = np.array([0, 1, 2, 3, 3, 1, 2, 3])


def smooth(lv):
    """Single-cell flickers mean nothing at train speed."""
    pad = np.pad(lv, 1, mode="edge")
    return np.median(np.c_[pad[:-2], pad[1:-1], pad[2:]], axis=1).astype(int)


class Coverage:
    def __init__(self, file=FILE, tiles=TILES, phones=PHONES, tunnels=TUNNELS):
        self.grid = self.stand = None
        self.tiles, self.gate, self.locks, self.memo = tiles, asyncio.Semaphore(6), {}, {}
        if file.exists():
            z = store.grids(file)
            self.grid, self.e0, self.n0, self.stand = z["grid"], int(z["e0"]), int(z["n0"]), str(z["stand"])
        self.phones = store.grids(phones) if phones and phones.exists() else None
        self.tunnels = np.load(tunnels)["points"].astype(float) if tunnels and tunnels.exists() else np.empty((0, 3))
        contact = os.getenv("CONTACT", "").strip()
        self.client = httpx.AsyncClient(timeout=15, headers={"User-Agent": "db-delay-app/0.1" + (f" ({contact})" if contact else "")})

    def level(self, ll):
        """Networks (0-3) offering 4G or 5G, and whether any 5G is there. -1 = outside Germany."""
        en = np.floor(utm32(ll) / 100).astype(int)
        r, c = en[:, 1] - self.n0, en[:, 0] - self.e0
        inside = (r >= 0) & (c >= 0) & (r < self.grid.shape[0]) & (c < self.grid.shape[1])
        v = np.full(len(ll), 255)
        v[inside] = self.grid[r[inside], c[inside]]
        return np.where(v == 255, -1, v & 3), (v != 255) & ((v & 4) > 0)

    async def along(self, ll, network=None, tunnels=True):
        """Samples along the line: points, distances, level, reason (index into WHY).
        Levels: 0 no signal, 1 weak, 2 patchy or slow, 3 good, -1 abroad. Without a network, 1 and 2 can also mean
        that only one or two of the three big networks work there."""
        if self.grid is None:
            raise LookupError("no coverage map")
        cum = cumulative(ll)
        d = np.arange(0, cum[-1] + STEP, STEP).clip(max=cum[-1])
        pts = at(ll, cum, d)
        base = self.level(pts)[0]
        near = pts[:, None] + np.array([(x / 111320, y / 70000) for x in (-150, 0, 150) for y in (-150, 0, 150)])  # about 150 m around
        if network:
            tech = (await self.one(network, near.reshape(-1, 2))).reshape(len(pts), 9)
            rate = np.array([0, 1, 3, 3])
            lv, edge = np.where(base < 0, -1, rate[tech[:, 4]]), tech.min(1) < 2
        else:
            lv, edge = base.copy(), (self.level(near.reshape(-1, 2))[0].reshape(len(pts), 9) == 0).any(1)
        why = np.where((lv >= 0) & (lv < 3), WHY.index("map"), 0)

        def cap(where, top, reason):
            hit = where & (lv > top)
            lv[hit], why[hit] = top, WHY.index(reason)
        cap(edge, 2, "edge")
        if self.phones:
            phone, slow = self.measured(network or "alle", pts)
            cap((slow >= SLOW) & (slow < 255), 2, "slow")
            for code, top in ((1, 2), (2, 1), (3, 0)):
                cap(phone == code, top, "phones")
        if tunnels:
            fast, slow_line = self.inside(pts)
            cap(fast, 2, "tunnel")  # tunnels of the newer fast lines often have aerials
            cap(slow_line, 1, "tunnel")
        lv = smooth(lv)
        return pts, d, lv, np.where((lv < 0) | (lv == 3), 0, why)

    def measured(self, network, pts):
        """What the regulator's app saw there: 0 fine or unknown, 1 patchy, 2 weak, 3 dead; and percent of slow speed tests, 255 = too few."""
        P, en = self.phones, utm32(pts)

        def look(grid, size, n0, e0):
            r, c = (en[:, 1] // size).astype(int) - int(n0), (en[:, 0] // size).astype(int) - int(e0)
            ok = (r >= 0) & (c >= 0) & (r < grid.shape[0]) & (c < grid.shape[1])
            out = np.full(len(pts), 0 if size == 100 else 255)
            out[ok] = grid[r[ok], c[ok]]
            return out
        return look(P["phone_" + network], 100, P["n0"], P["e0"]), look(P["slow_" + network], 1000, P["n1"], P["e1"])

    def inside(self, pts):
        """Samples inside a railway tunnel of at least 250 m: on fast lines, on other lines. Only crossing above one does not count."""
        lo, hi = pts.min(0) - .001, pts.max(0) + .001
        T = self.tunnels[((self.tunnels[:, :2] >= lo) & (self.tunnels[:, :2] <= hi)).all(1)]
        if not len(T):
            return np.zeros(len(pts), bool), np.zeros(len(pts), bool)
        scale = np.array([111320, 111320 * np.cos(np.radians(pts[:, 0].mean()))])
        hit, fast = np.zeros(len(pts), bool), np.zeros(len(pts), bool)
        for i in range(0, len(pts), 500):
            by = np.abs((pts[i:i + 500, None] - T[None, :, :2]) * scale).max(2) < 40
            hit[i:i + 500], fast[i:i + 500] = by.any(1), (by & (T[:, 2] > 0)).any(1)
        hit &= np.r_[False, hit[:-1]] | np.r_[hit[1:], False]
        return hit & fast, hit & ~fast

    async def one(self, network, pts):
        # The centre of the 100 m cell is the only place where the map colours are not blended
        cell = np.floor(utm32(pts) / 100) * 100 + 50
        x, y = (cell[:, 0] - X0) / RES, (Y0 - cell[:, 1]) / RES
        col, row = (x // SIZE).astype(int), (y // SIZE).astype(int)
        px, py = (x - col * SIZE).astype(int), (y - row * SIZE).astype(int)
        need = sorted(set(zip(row.tolist(), col.tolist())))
        got = dict(zip(need, await asyncio.gather(*(self.tile(network, *k) for k in need))))
        out = np.zeros(len(pts), int)
        for k, img in got.items():
            if img is not None:
                m = (row == k[0]) & (col == k[1])
                out[m] = img[py[m], px[m]]
        return out

    async def tile(self, network, row, col):
        """Levels of one map square, or None where the network has nothing at all."""
        key = (network, row, col)
        async with self.locks.setdefault(key, asyncio.Lock()):
            if key in self.memo:
                return self.memo[key]
            file = self.tiles / network / f"{row}_{col}.png"
            if file.exists() and time.time() - file.stat().st_mtime < KEEP:
                raw = file.read_bytes()
            else:
                try:
                    async with self.gate:
                        r = await self.client.get(URL.format(NETWORKS[network], row, col))
                    if r.status_code != 404:
                        r.raise_for_status()
                    raw = b"" if r.status_code == 404 else r.content
                    img = self.read(raw)
                except (httpx.HTTPError, OSError, ValueError) as e:
                    log.warning("coverage square failed: %s", type(e).__name__)
                    raise LookupError("The coverage map of this network is not available right now.") from e
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(raw)
            if len(self.memo) > 1500:
                self.memo.clear()
            self.memo[key] = self.read(raw)
            return self.memo[key]

    @staticmethod
    def read(raw):
        if not raw:
            return None
        img = np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA"), dtype=float)
        if img.shape != (SIZE, SIZE, 4):
            raise ValueError("unexpected map square")
        return LEVELS[((img[:, :, None] - COLOURS) ** 2).sum(-1).argmin(-1)].astype(np.int8)
