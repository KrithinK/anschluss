"""Mobile coverage along a route. Source: Bundesnetzagentur, 100 m grid, as of June 2026.

All networks together: bundled count per cell. One network: the regulator's own map tiles, fetched only for the
squares a route passes and kept on disk.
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

from .geo import at, cumulative, utm32

log = logging.getLogger("app")
ROOT = Path(__file__).resolve().parent.parent
FILE, TILES = ROOT / "models/coverage.npz", ROOT / "data/coverage_tiles"
STEP = 250  # metres between samples
NETWORKS = {"telekom": "DT", "vodafone": "VF", "o2": "TF", "1und1": "1u1"}
URL = "https://tiles-eu1.arcgis.com/TJm8oSvOdJUQvQT5/arcgis/rest/services/{}_AllTech/MapServer/tile/5/{}/{}"
# Tile layout of that map: UTM zone 32, zoom level 5
X0, Y0, RES, SIZE = -5120900.0, 900709927374.099, 39.687579375158755, 256
KEEP = 45 * 86400
# Map colours: nothing, 2G, 4G, 5G, standalone 5G (1&1 uses the same hues, paler where it borrows another network)
COLOURS = np.array([[0, 0, 0, 0], [32, 55, 100, 191], [101, 154, 255, 191], [255, 130, 0, 191], [180, 20, 15, 191],
                    [32, 55, 100, 143], [102, 153, 255, 143], [255, 130, 0, 143]], float)
LEVELS = np.array([0, 1, 2, 3, 3, 1, 2, 3])


def smooth(lv):
    """Single-cell flickers mean nothing at train speed."""
    pad = np.pad(lv, 1, mode="edge")
    return np.median(np.c_[pad[:-2], pad[1:-1], pad[2:]], axis=1).astype(int)


class Coverage:
    def __init__(self, file=FILE, tiles=TILES):
        self.grid = self.stand = None
        self.tiles, self.gate, self.locks, self.memo = tiles, asyncio.Semaphore(6), {}, {}
        if file.exists():
            z = np.load(file)
            self.grid, self.e0, self.n0, self.stand = z["grid"], int(z["e0"]), int(z["n0"]), str(z["stand"])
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

    async def along(self, ll, network=None):
        """Samples along the line: points, distances, level (0-3, -1 abroad), 5G yes/no.
        For one network the levels are 0 nothing, 1 only 2G, 2 4G, 3 5G."""
        if self.grid is None:
            raise LookupError("no coverage map")
        cum = cumulative(ll)
        d = np.arange(0, cum[-1] + STEP, STEP).clip(max=cum[-1])
        pts = at(ll, cum, d)
        lv, five = self.level(pts)
        if network:
            mine = await self.one(network, pts)
            lv = np.where(lv < 0, -1, mine)
            five = lv == 3
        return pts, d, smooth(lv), five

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
