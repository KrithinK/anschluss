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
CACHE_MAX = 2048


class History:
    def __init__(self, file=FILE):
        self.file, self.stamp, self.db, self.last, self.lock = file, 0, None, None, threading.Lock()
        self._num_cache, self._line_cache = {}, {}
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
                self._num_cache.clear()
                self._line_cache.clear()

    def _trim(self, cache):
        if len(cache) > CACHE_MAX:
            drop = list(cache.keys())[:len(cache) // 2]
            for k in drop:
                cache.pop(k, None)

    def _fetch_nums(self, nums):
        """Fetch and cache rows, flags and platforms for a batch of train numbers in one Parquet scan."""
        nums = set(nums) - {None}
        if not nums or not self.db:
            return
        with self.lock:
            miss = [n for n in nums if n not in self._num_cache]
        if not miss:
            return
        marks = ",".join("?" * len(miss))
        got = {n: ({}, {}, {}) for n in miss}  # num -> (rows_by_key, notes_by_date, plats_by_key)
        q = f"select num, eva, is_dep, pt, delay, cancelled, pp, flags, line, type from r where num in ({marks})"
        for num, eva, dep, pt, delay, off, pp, flags, line, typ in self.db.cursor().execute(q, miss).fetchall():
            rows, notes, plats = got[num]
            rows.setdefault((eva, dep), []).append((pt, delay, off))
            if pp:
                plats.setdefault((eva, dep), []).append((pt, pp))
            if flags and flags > 0:
                d = pt.date()
                by_lt = notes.setdefault(d, {})
                by_lt[(line, typ)] = by_lt.get((line, typ), 0) | int(flags)
        packed = {
            n: (rows, {d: [(ln, tp, fl) for (ln, tp), fl in by_lt.items()] for d, by_lt in notes.items()}, plats)
            for n, (rows, notes, plats) in got.items()
        }
        with self.lock:
            self._num_cache.update(packed)
            self._trim(self._num_cache)

    def _fetch_lines(self, wants):
        """Batch-fetch line fallback rows in a single Parquet scan and cache every (line, is_dep, eva) key."""
        if not wants or not self.db:
            return
        with self.lock:
            miss = [k for k in wants if k not in self._line_cache]
        if not miss:
            return
        lines = sorted({k[0] for k in miss})
        evas = sorted({k[2] for k in miss})
        want_set = set(miss)
        found = {k: [] for k in miss}
        lm, em = ",".join("?" * len(lines)), ",".join("?" * len(evas))
        q = (
            f"select eva, is_dep, line, type, pt, delay, cancelled from r "
            f"where eva in ({em}) and (line in ({lm}) or (type || line) in ({lm}) or (line = '' and type in ({lm})))"
        )
        for eva, dep, ln, typ, pt, delay, off in self.db.cursor().execute(q, evas + lines + lines + lines).fetchall():
            keys = set()
            if ln:
                keys.add(ln)
                if typ:
                    keys.add(typ + ln)
            elif typ:
                keys.add(typ)
            for k in keys:
                slot = (k, dep, eva)
                if slot in want_set:
                    found[slot].append((pt, delay, off))
        with self.lock:
            self._line_cache.update(found)
            self._trim(self._line_cache)

    @staticmethod
    def _match_stop(rows_by_key, evas, when, is_dep, window=75):
        mins = when.hour * 60 + when.minute
        gap = lambda pt: min(x := abs(pt.hour * 60 + pt.minute - mins), 1440 - x)
        found = {}
        for eva in evas:
            for r in rows_by_key.get((eva, is_dep), ()):
                if gap(r[0]) <= window:
                    found.setdefault(r[0].date(), r)
        return found

    def weeks(self, asks):
        """asks: list of dict(name, short, evas, when (local datetime), is_dep, optional alt). One answer (or None) per ask."""
        self._load()
        if not self.db:
            return [None] * len(asks)
        self._fetch_nums(train_number(a["short"]) for a in asks)
        with self.lock:
            num_snap = {n: self._num_cache.get(n) for n in {train_number(a["short"]) for a in asks} - {None}}

        # Pass 1: exact train number at primary stop; collect any legs needing a same-line fallback
        primaries, line_wants = [], set()
        for a in asks:
            num = train_number(a["short"])
            line = line_key(a["name"])
            when = a["when"].replace(tzinfo=None)
            entry = num_snap.get(num)
            rows_by_key = entry[0] if entry else {}
            found = self._match_stop(rows_by_key, a["evas"], when, a["is_dep"], 75) if num else {}
            primaries.append((num, line, when, entry, found))
            if len(found) < 2 and a["evas"] and line:
                for eva in a["evas"]:
                    line_wants.add((line, a["is_dep"], eva))

        if line_wants:
            self._fetch_lines(line_wants)
        with self.lock:
            line_snap = {k: self._line_cache.get(k, ()) for k in line_wants}

        return [self._finish(a, *p, line_snap) for a, p in zip(asks, primaries)]

    def _finish(self, a, num, line, when, entry, found, line_snap):
        similar = False
        mins = when.hour * 60 + when.minute
        gap = lambda pt: min(x := abs(pt.hour * 60 + pt.minute - mins), 1440 - x)

        # Fallback 1: same line at the destination stop within +-25 min
        if len(found) < 2 and a["evas"] and line:
            near = {}
            for eva in a["evas"]:
                for r in line_snap.get((line, a["is_dep"], eva), ()):
                    if gap(r[0]) <= 25 and gap(r[0]) < gap(near.get(r[0].date(), (r[0].replace(hour=(when.hour + 12) % 24),))[0]):
                        near[r[0].date()] = r
            if len(near) > len(found):
                found, similar = near, True

        # Fallback 2: through-train whose train number ended at an earlier stop (e.g. RB17 continuing as RB15)
        if not found and entry and a.get("alt"):
            rows_by_key = entry[0]
            for alt in a["alt"]:
                alt_found = self._match_stop(rows_by_key, alt["evas"], alt["when"].replace(tzinfo=None), alt["is_dep"], 75)
                if alt_found:
                    found, similar = alt_found, False
                    break

        notes_by_date = entry[1] if entry else {}
        days = []
        for i in range(DAYS - 1, -1, -1):
            d = self.last - timedelta(days=i)
            r = found.get(d)
            flags = 0
            for ln, typ, f in notes_by_date.get(d, ()) if r and not similar else ():
                if line in (ln, typ) or (typ and ln and line == typ + ln):
                    flags |= f
            days.append({"date": d.isoformat(), "state": "none" if not r else "cancelled" if r[2] else "unknown" if r[1] is None else "ran",
                         "delay": r[1] if r and not r[2] else None, "planned": r[0].strftime("%H:%M") if r else None, "busy": bool(flags & 1), "short": bool(flags & 2)})
        ran = [d["delay"] for d in days if d["state"] == "ran"]
        runs = [d for d in days if d["state"] != "none"]
        if not runs:
            return None
        return {"days": days, "similar": similar, "runs": len(runs), "ran": len(ran), "onTime": sum(x < 6 for x in ran), "typical": round(statistics.median(ran)) if ran else None,
                "worst": max(ran) if ran else None, "cancelled": sum(d["state"] == "cancelled" for d in days), "busy": sum(d["busy"] for d in days), "short": sum(d["short"] for d in days)}

    def platforms(self, asks):
        """Platform each train usually has at a stop, same asks as weeks(). In a test on 830 000 stops the platforms of
        the days before matched the next day's plan in 99 of 100 cases."""
        self._load()
        nums = {train_number(a["short"]) for a in asks} - {None}
        if not self.db or not nums:
            return [None] * len(asks)
        self._fetch_nums(nums)
        with self.lock:
            num_snap = {n: self._num_cache.get(n) for n in nums}
        out = []
        for a in asks:
            when = a["when"].replace(tzinfo=None)
            entry = num_snap.get(train_number(a["short"]))
            plats = entry[2] if entry else {}
            seen = {}
            for eva in a["evas"]:
                for pt, pp in plats.get((eva, a["is_dep"]), ()):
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
