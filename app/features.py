"""Feature definitions shared by training and the web app, so both always agree."""
import re

# Upper edges (minutes) of the delay classes. Class i covers (edge[i-1], edge[i]].
DELAY_EDGES = [0, 1, 2, 3, 4, 5, 7, 9, 12, 15, 20, 30, 45, 60, 120]
# Same for the change between the delay now and the delay at a later stop.
CHANGE_EDGES = [-11, -6, -4, -3, -2, -1, 0, 1, 2, 3, 5, 8, 12, 20, 40, 90]

CATS = ["ICE", "IC", "EC", "ECE", "RJ", "RJX", "NJ", "EN", "TGV", "FLX", "RE", "RB", "S", "MEX", "IRE", "FEX"]
LONG = {"ICE", "IC", "EC", "ECE", "RJ", "RJX", "NJ", "EN", "TGV", "FLX"}

BASE = ["cat", "is_dep", "stop_no", "minute", "dow",
        "m_train", "n_train", "m_line", "l_line", "n_line", "m_hour", "l_hour", "n_hour", "m_route", "l_route"]
LIVE = BASE + ["cur", "lead", "stops_ahead"]


def cat_code(line_key: str) -> int:
    m = re.match(r"[A-Z]+", line_key or "")
    c = m.group(0) if m else ""
    return CATS.index(c) if c in CATS else len(CATS)


def line_key(name: str) -> str:
    """'ICE 126' -> 'ICE', 'RB27 (10816)' -> 'RB27', 'S 1' -> 'S1'."""
    name = re.sub(r"\(.*?\)", "", name or "").upper().replace(" ", "")
    m = re.match(r"([A-Z]+)(.*)", name)
    if not m:
        return name
    return m.group(1) if m.group(1) in LONG else name


def train_number(short_name: str) -> str | None:
    """Journey planner tripShortName: 'ICE 107' -> '107', '010955' -> '10955'."""
    m = re.search(r"(\d+)\s*$", short_name or "")
    return m.group(1).lstrip("0") if m else None
