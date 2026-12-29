from datetime import date

import numpy as np

from app.outside import Calendar, around, nationwide

C = Calendar()


def test_holidays_differ_between_states():
    d = date(2026, 1, 6)  # Epiphany
    assert C.of("BY", d)["holiday"] == 1 and C.of("NW", d)["holiday"] == 0
    assert all(C.of(s, date(2026, 10, 3))["holiday"] for s in ("BY", "NW", "BE"))


def test_long_weekend():
    thursday = C.of("BY", date(2026, 5, 13))  # the day before Ascension
    assert thursday["free_after"] == 1 and thursday["free_before"] == 0
    friday = C.of("BY", date(2026, 4, 2))  # before Good Friday to Easter Monday
    assert friday["free_after"] == 4


def test_school_holidays_and_unknown_state():
    assert C.of("BY", date(2026, 12, 28))["school"] == 1
    assert C.of("BY", date(2026, 12, 28))["school_share"] > .9
    assert C.of("BY", date(2026, 11, 25))["school_share"] == 0
    abroad = C.of("", date(2026, 12, 25))
    assert abroad["holiday"] == 0 and abroad["season"] == 359


def test_weather_looks_back_only():
    t = np.array([[5., 0, 0, 3] + [4] * 30])
    g = np.array([[10., 90, 20, 20] + [15] * 30])
    r = np.array([[2., 1, 3, 1] + [0] * 30])
    f = around(t, g, r)
    assert f["gust6"][0, 0] == 10 and f["gust6"][0, 6] == 90 and f["gust6"][0, 7] == 20
    assert f["rain24"][0, 3] == 7 and f["frozen24"][0, 3] == 4 and f["frozen24"][0, 30] == 0
    assert f["cold24"][0, 0] == 5 and f["cold24"][0, 10] == 0


def test_weather_gaps_stay_unknown():
    x = np.full((2, 5), np.nan)
    x[1] = 7
    f = around(x, x, x)
    assert np.isnan(f["gust6"][0]).all() and f["gust6"][1, 4] == 7
    assert nationwide(f)["de_temp"][2] == 7
