"""Loads the trained models and answers probability questions."""
import json
import math
import re
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import lightgbm as lgb
import numpy as np

from . import store
from .features import CHANGE_EDGES, DELAY_EDGES, cat_code, line_key, train_number
from .outside import CODES, Calendar

BERLIN = ZoneInfo("Europe/Berlin")
MODELS = Path(__file__).resolve().parent.parent / "models"
RAIL = {"HIGHSPEED_RAIL", "LONG_DISTANCE", "NIGHT_RAIL", "REGIONAL_FAST_RAIL", "REGIONAL_RAIL", "SUBURBAN"}
GRID = np.arange(-30, 301)  # minutes


def class_to_minutes(p, edges, low):
    """Spread class probabilities over whole minutes. Returns P(delay = GRID[i])."""
    out = np.zeros(len(GRID))
    bounds = [low, *edges, edges[-1] + 60]
    for prob, a, b in zip(p, bounds[:-1], bounds[1:]):
        if a == low:  # lowest class: nearly always the edge itself
            out[b - GRID[0]] += prob
        else:
            out[a + 1 - GRID[0]: b + 1 - GRID[0]] += prob / (b - a)
    return out


def shift(dist, minutes):
    """Distribution of (X + minutes), clipped to the grid."""
    out = np.zeros_like(dist)
    idx = np.clip(np.arange(len(dist)) + int(minutes), 0, len(dist) - 1)
    np.add.at(out, idx, dist)
    return out


def quantile(dist, q):
    return int(GRID[np.searchsorted(np.cumsum(dist), q * dist.sum())])


def p_late(dist, minutes=6):
    return float(dist[GRID >= minutes].sum())


def p_connection(arrival, departure, slack):
    """P(arrival delay <= departure delay + slack). Assumes the two trains are independent."""
    arr_cdf = np.cumsum(arrival)
    idx = np.arange(len(GRID)) + int(math.floor(slack))
    ok = np.where(idx < 0, 0.0, arr_cdf[np.clip(idx, 0, len(GRID) - 1)])
    return float((departure * ok).sum())


def summary(dist):
    return {"late6": round(p_late(dist), 3), "median": max(0, quantile(dist, .5)), "p90": max(0, quantile(dist, .9))}


class Predictor:
    def __init__(self):
        self.trip = lgb.Booster(model_file=str(MODELS / "trip.txt"))
        self.live = lgb.Booster(model_file=str(MODELS / "live.txt"))
        self.cancel = lgb.Booster(model_file=str(MODELS / "cancel.txt"))
        self.calendar, self.weather = Calendar(), None  # weather: app.weather.Weather, set by the server
        self.meta = json.loads((MODELS / "meta.json").read_text())
        st = json.loads((MODELS / "stations.json").read_text())
        self.stations = [{"eva": k, **v} for k, v in st.items()]
        self._ll = np.radians([[s["lat"], s["lon"]] for s in self.stations])
        self._ifopt = {}
        for s in self.stations:
            if s.get("ifopt"):
                self._ifopt.setdefault(s["ifopt"], []).append(s["eva"])
        self.names = {s["eva"]: s["name"] for s in self.stations}
        self.states = {s["eva"]: CODES.get((s.get("ifopt") or "")[3:5], "") for s in self.stations}
        self.db, self.lock = store.delays(), threading.Lock()
        weight = dict(self.db.execute("select eva, sum(n) from hist_hour group by 1").fetchall())
        for s in self.stations:
            s["weight"] = float(weight.get(s["eva"], 0))

    def official(self, stop_id):
        parts = (stop_id or "").split("_")[-1].split(":")
        return self._ifopt.get(":".join(parts[:3]), []) if len(parts) >= 3 else []

    def evas(self, lat, lon, stop_id=""):
        """DB station numbers for a journey planner stop. Big stations have several (e.g. main hall and
        underground), so return all candidates and let rows() pick the one this train really uses."""
        a, b = math.radians(lat), math.radians(lon)
        d = 6371000 * np.hypot(self._ll[:, 0] - a, (self._ll[:, 1] - b) * math.cos(a))
        near = [self.stations[i]["eva"] for i in np.argsort(d)[:4] if d[i] < 500]
        return list(dict.fromkeys([*self.official(stop_id), *near]))

    def _pick(self, evas, line, num, dep):
        def score(e):
            return self._hist("train", line=line, num=num, eva=e, is_dep=dep)[2], self._hist("line", line=line, eva=e, is_dep=dep)[2]
        return max(evas, key=score) if evas else ""

    def _one(self, q, values):
        """First row. Requests run in several threads, and sharing the connection without the lock mixes up their answers."""
        with self.lock:
            return self.db.execute(q, values).fetchone()

    def _hist(self, table, **keys):
        q = f"select m, l, n{', c' if table != 'hour' else ''} from hist_{table} where " + " and ".join(f"{k}=?" for k in keys)
        return self._one(q, list(keys.values())) or (math.nan, math.nan, 0, math.nan)

    def _stop_no(self, num, line, eva):
        r = self._one("select max(stop_no) from hist_train where num=? and line=? and eva=?", [num, line, eva])
        return r[0] if r and r[0] else math.nan

    def rows(self, name, short_name, stops):
        """stops: list of dict(evas, stop_no, when (aware datetime), is_dep), for the weather also lat and lon."""
        line, num = line_key(name), train_number(short_name) or ""
        if line == "IC" and re.fullmatch(r"5\d{4}", num):
            num = str(int(num) - 50000)  # open to regional tickets, so listed twice: 50185 is IC 185
        cat = m.group(0) if (m := re.match(r"[A-Z]+", line)) else "?"
        route, out = self._hist("route", line=line), []
        for s in stops:
            t: datetime = s["when"].astimezone(BERLIN)
            dep = int(s["is_dep"])
            eva = self._pick(s["evas"], line, num, dep)
            mt, lt, nt, ct = self._hist("train", line=line, num=num, eva=eva, is_dep=dep)
            ml, ll, nl, cl = self._hist("line", line=line, eva=eva, is_dep=dep)
            mh, lh, nh = self._hist("hour", cat=cat, eva=eva, h=t.hour)[:3]
            f = {"cat": cat_code(line), "is_dep": dep, "stop_no": s.get("stop_no") or self._stop_no(num, line, eva), "minute": t.hour * 60 + t.minute, "dow": t.isoweekday(),
                 "m_train": mt, "l_train": lt, "n_train": nt, "c_train": ct, "c_line": cl, "c_route": route[3], "m_line": ml, "l_line": ll, "n_line": nl,
                 "m_hour": mh, "l_hour": lh, "n_hour": nh, "m_route": route[0], "l_route": route[1],
                 "cur": s.get("cur", 0), "lead": s.get("lead", 0), "stops_ahead": s.get("stops_ahead", 1),
                 **self.calendar.of(self.states.get(eva, ""), t.date())}
            if self.weather and "lat" in s:
                f |= self.weather.at(s["lat"], s["lon"], t)
            out.append(f)
        return out

    def _ask(self, model, rows):
        """Each model knows by name what it wants. Missing values, like the weather without a forecast, are fine."""
        return model.predict(np.array([[r.get(f, math.nan) for f in model.feature_name()] for r in rows], dtype=np.float32), num_threads=2)

    def cancelled(self, rows):
        """Chance that a train skips each of these stops, as far as nothing is announced."""
        return [float(p) for p in self._ask(self.cancel, rows)] if rows else []

    def before_trip(self, rows):
        if not rows:
            return []
        p = self._ask(self.trip, rows)
        return [class_to_minutes(x, DELAY_EDGES, -3) for x in p]

    def during_trip(self, rows):
        if not rows:
            return []
        p = self._ask(self.live, rows)
        return [shift(class_to_minutes(x, CHANGE_EDGES, -14), r["cur"]) for x, r in zip(p, rows)]
