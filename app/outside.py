"""What happens around the railway: weather, public holidays, school holidays. Shared by training and the web app."""
import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np

FILE = Path(__file__).resolve().parent.parent / "models/holidays.json"
WEATHER = ["temp", "gust", "gust6", "rain", "rain24", "frozen24", "cold24", "de_temp", "de_gust", "de_frozen"]
CALENDAR = ["holiday", "school", "school_share", "free_before", "free_after", "season"]
# population in millions, for "how much of Germany is on holiday"
STATES = {"SH": 3.0, "HH": 1.9, "NI": 8.1, "HB": .7, "NW": 18.1, "HE": 6.4, "RP": 4.2, "BW": 11.3, "BY": 13.4, "SL": 1.0, "BE": 3.8, "BB": 2.6, "MV": 1.6, "SN": 4.1, "ST": 2.2, "TH": 2.1}
CODES = dict(zip([f"{i:02d}" for i in range(1, 17)], ["SH", "HH", "NI", "HB", "NW", "HE", "RP", "BW", "BY", "SL", "BE", "BB", "MV", "SN", "ST", "TH"]))
# One point per region. Together they stand for "the weather in Germany": storms and frost far away also delay long-distance trains.
POINTS = [(54.3, 10.1), (53.55, 10.0), (53.1, 8.8), (52.4, 9.7), (54.1, 12.1), (52.5, 13.4), (52.1, 11.6), (51.5, 7.2), (50.9, 7.0),
          (51.3, 9.5), (51.3, 12.4), (51.05, 13.75), (50.1, 8.65), (49.0, 8.4), (49.45, 11.1), (48.75, 9.2), (48.15, 11.55), (48.0, 7.85)]


def around(temp, gust, rain):
    """Features for every hour from hourly series (last axis is time, oldest first): °C, km/h, mm.
    gust6 = strongest gust of the last 6 hours, frozen24 = precipitation at 0.5 °C or colder in the last 24 hours."""
    def roll(x, n, how):
        pad = np.concatenate([np.full(x.shape[:-1] + (n - 1,), np.nan), x], -1)
        with np.errstate(all="ignore"):
            return how(np.lib.stride_tricks.sliding_window_view(pad, n, axis=-1), -1)
    high = lambda x, a: np.where(np.isnan(x).all(a), np.nan, np.nan_to_num(x, nan=-99).max(a))
    low = lambda x, a: -high(-x, a)
    frozen = np.where(np.isnan(rain) | np.isnan(temp), 0, rain * (temp <= .5))
    return {"temp": temp, "gust": gust, "gust6": roll(gust, 6, high), "rain": rain, "rain24": roll(rain, 24, np.nansum),
            "frozen24": roll(frozen, 24, np.nansum), "cold24": roll(temp, 24, low)}


def nationwide(local):
    """The same features for POINTS (first axis) -> the country as a whole."""
    return {"de_temp": np.nanmean(local["temp"], 0), "de_gust": np.nanmean(local["gust6"], 0), "de_frozen": np.nanmean(local["frozen24"], 0)}


class Calendar:
    def __init__(self, file=FILE):
        raw = json.loads(file.read_text())
        self.days = {k: {s: set() for s in STATES} for k in ("public", "school")}
        for kind, all_ in raw.items():
            if kind in self.days:
                for start, end, states in all_:
                    a, b = date.fromisoformat(start), date.fromisoformat(end)
                    for s in states or STATES:
                        self.days[kind][s].update(a + timedelta(days=i) for i in range((b - a).days + 1))
        self.total = sum(STATES.values())
        self.of = lru_cache(20000)(self._of)

    def _of(self, state, d):
        """state: 'BY', 'NW', ... or None if unknown."""
        public = self.days["public"].get(state, set())
        free = lambda x: x.weekday() >= 5 or x in public

        def run(step):
            n = 0
            while n < 5 and free(d + timedelta(days=step * (n + 1))):
                n += 1
            return n
        return {"holiday": int(d in public), "school": int(d in self.days["school"].get(state, ())),
                "school_share": sum(p for s, p in STATES.items() if d in self.days["school"][s]) / self.total,
                "free_before": run(-1), "free_after": run(1), "season": d.timetuple().tm_yday}
