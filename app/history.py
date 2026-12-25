"""How a train did on each of the last seven days, incl. "busy" and "coaches missing" notices."""
import asyncio
import logging
import os
import statistics
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import duckdb

from .features import line_key, train_number

log = logging.getLogger("app")
FILE = Path(__file__).resolve().parent.parent / "data/recent/recent.parquet"
DAYS = 7


class History:
    def __init__(self, file=FILE):
        self.file, self.stamp, self.db, self.last, self.lock = file, 0, None, None, threading.Lock()
        self._load()

    def _load(self):
        """Pick up a new file without a restart."""
        with self.lock:
            now = self.file.stat().st_mtime if self.file.exists() else 0
            if now and now != self.stamp:
                db = duckdb.connect()
                db.execute("set threads=2; set memory_limit='250MB'")
                db.execute(f"create view r as select * from read_parquet('{self.file}')")
                # the newest date is still under way, so the last full day is the one before
                self.last = db.execute("select max(pt)::date from r").fetchone()[0] - timedelta(days=1)
                self.db, self.stamp = db, now

    def weeks(self, asks):
        """asks: list of dict(name, short, evas, when (local datetime), is_dep). One answer (or None) per ask."""
        self._load()
        if not self.db:
            return [None] * len(asks)
        nums = {train_number(a["short"]) for a in asks} - {None}
        rows, notes = {}, {}
        if nums:
            marks = ",".join("?" * len(nums))
            for num, eva, dep, pt, delay, off in self.db.cursor().execute(f"select num, eva, is_dep, pt, delay, cancelled from r where num in ({marks})", list(nums)).fetchall():
                rows.setdefault((num, eva, dep), []).append((pt, delay, off))
            for num, line, typ, d, flags in self.db.cursor().execute(f"select num, line, type, pt::date, bit_or(flags) from r where num in ({marks}) and flags > 0 group by all", list(nums)).fetchall():
                notes.setdefault((num, d), []).append((line, typ, flags))
        return [self._one(a, rows, notes) for a in asks]

    def platforms(self, asks):
        """Platform each train usually has at a stop, same asks as weeks(). In a test on 830 000 stops the platforms of
        the days before matched the next day's plan in 99 of 100 cases."""
        self._load()
        nums = {train_number(a["short"]) for a in asks} - {None}
        if not self.db or not nums:
            return [None] * len(asks)
        rows = {}
        for num, eva, dep, pt, pp in self.db.cursor().execute(f"select num, eva, is_dep, pt, pp from r where pp <> '' and num in ({','.join('?' * len(nums))})", list(nums)).fetchall():
            rows.setdefault((num, eva, dep), []).append((pt, pp))
        out = []
        for a in asks:
            when = a["when"].replace(tzinfo=None)
            seen = {}
            for eva in a["evas"]:
                for pt, pp in rows.get((train_number(a["short"]), eva, a["is_dep"]), []):
                    x = abs(pt.hour * 60 + pt.minute - when.hour * 60 - when.minute)
                    if min(x, 1440 - x) <= 45:
                        seen.setdefault(pt.date(), pp)
            if when.date() in seen:  # today's plan itself
                out.append({"track": seen[when.date()], "of": len(seen), "n": len(seen), "plan": True})
                continue
            top = statistics.mode([seen[d] for d in sorted(seen, reverse=True)]) if seen else None
            n = sum(v == top for v in seen.values())
            out.append({"track": top, "n": n, "of": len(seen), "plan": False} if n >= 2 and n >= .75 * len(seen) else None)
        return out

    def _one(self, a, rows, notes):
        num, line, when = train_number(a["short"]), line_key(a["name"]), a["when"].replace(tzinfo=None)
        mins = when.hour * 60 + when.minute
        gap = lambda pt: min(x := abs(pt.hour * 60 + pt.minute - mins), 1440 - x)
        found, similar = {}, False
        for eva in a["evas"]:
            for r in rows.get((num, eva, a["is_dep"]), []):
                if gap(r[0]) <= 75:
                    found.setdefault(r[0].date(), r)
        if len(found) < 2 and a["evas"]:  # new or renumbered train: the same line at about the same time
            q = f"select pt, delay, cancelled from r where (line=? or (line='' and type=?)) and is_dep=? and eva in ({','.join('?' * len(a['evas']))})"
            near = {}
            for r in self.db.cursor().execute(q, [line, line, a["is_dep"], *a["evas"]]).fetchall():
                if gap(r[0]) <= 25 and gap(r[0]) < gap(near.get(r[0].date(), (r[0].replace(hour=(when.hour + 12) % 24),))[0]):
                    near[r[0].date()] = r
            if len(near) > len(found):
                found, similar = near, True
        days = []
        for i in range(DAYS - 1, -1, -1):
            d = self.last - timedelta(days=i)
            r = found.get(d)
            flags = 0
            for ln, typ, f in notes.get((num, d), []) if r and not similar else []:
                if line in (ln, typ):
                    flags |= f
            days.append({"date": d.isoformat(), "state": "none" if not r else "cancelled" if r[2] else "unknown" if r[1] is None else "ran",
                         "delay": r[1] if r and not r[2] else None, "planned": r[0].strftime("%H:%M") if r else None, "busy": bool(flags & 1), "short": bool(flags & 2)})
        ran = [d["delay"] for d in days if d["state"] == "ran"]
        runs = [d for d in days if d["state"] != "none"]
        if not runs:
            return None
        return {"days": days, "similar": similar, "runs": len(runs), "ran": len(ran), "onTime": sum(x < 6 for x in ran), "typical": round(statistics.median(ran)) if ran else None,
                "worst": max(ran) if ran else None, "cancelled": sum(d["state"] == "cancelled" for d in days), "busy": sum(d["busy"] for d in days), "short": sum(d["short"] for d in days)}

    async def keep_fresh(self):
        """Fetch new days in the background (about 170 MB a day). Only once the first import was done by hand."""
        if os.getenv("HISTORY_UPDATE", "1") == "0":
            return
        if not self.file.exists():
            return log.warning("No history yet. Run once: uv run python -m ml.recent")
        while True:
            if time.time() - self.file.stat().st_mtime > 20 * 3600:
                log.warning("Updating the last week's history in the background")
                p = await asyncio.create_subprocess_exec("nice", "-n", "15", sys.executable, "-m", "ml.recent", cwd=self.file.parents[2],
                                                         stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                try:
                    code = await p.wait()
                except asyncio.CancelledError:
                    p.terminate()
                    raise
                if code:
                    log.warning("History update failed, trying again later")
            await asyncio.sleep(3 * 3600)
