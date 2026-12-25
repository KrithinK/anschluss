"""Station search that forgives typing mistakes and knows English names."""
import unicodedata

from rapidfuzz import fuzz, process

ENGLISH = {"munich": "munchen", "cologne": "koln", "nuremberg": "nurnberg", "hanover": "hannover", "brunswick": "braunschweig", "constance": "konstanz", "hamelin": "hameln",
           "ratisbon": "regensburg", "mayence": "mainz", "coblence": "koblenz", "coblenz": "koblenz", "treves": "trier", "frankfort": "frankfurt", "francfort": "frankfurt",
           "wurtzburg": "wurzburg", "airport": "flughafen", "east": "ost", "south": "sud", "north": "nord", "central": "hbf", "main": "hbf", "fair": "messe", "university": "universitat",
           "harbour": "hafen", "harbor": "hafen", "saint": "st"}
PHRASES = {"central station": "hbf", "main station": "hbf", "central train station": "hbf", "main train station": "hbf", "aix la chapelle": "aachen", "trade fair": "messe"}
IDLE = {"station", "bahnhof", "bf", "train", "railway"}


def fold(s):
    s = s.lower().replace("ß", "ss").replace("ae", "a").replace("oe", "o").replace("ue", "u").replace("hauptbahnhof", "hbf")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


# 'coblenz' and 'fair' only make sense in folded form, like everything typed
ENGLISH = {fold(k): v for k, v in ENGLISH.items()}


def variants(q):
    """The words as typed, then with English words translated ('munich east' -> 'munchen ost'), also while still typing."""
    out, k = [fold(q)], f" {fold(q)} "
    for a, b in PHRASES.items():
        k = k.replace(f" {a} ", f" {b} ")
    words = [w for w in k.split() if w not in IDLE] or k.split()
    last = words[-1] if words else ""
    done = [next((v for e, v in ENGLISH.items() if w == e or (w is last and len(w) >= 4 and e.startswith(w))), w) for w in words]
    for v in (" ".join(words), " ".join(done)):
        if v and v not in out:
            out.append(v)
    return out


class Finder:
    def __init__(self, stations):
        for s in stations:
            s["key"] = fold(s["name"])
        self.stations = stations
        self.words = sorted({w for s in stations for w in s["key"].split() if len(w) > 2})
        self.having = {}
        for s in stations:
            for w in set(s["key"].split()):
                self.having.setdefault(w, []).append(s)

    def __call__(self, q, n=8):
        best = {}
        for k in variants(q):
            for s in self.stations if k else []:
                words = s["key"].split()
                rank = 0 if s["key"].startswith(k) else 1 if all(any(w.startswith(x) for w in words) for x in k.split()) else None
                if rank is not None and rank < best.get(s["eva"], (9,))[0]:
                    best[s["eva"]] = (rank, 0, s)
        if not best and " hbf" in variants(q)[-1]:  # Göttingen's main station is just called Göttingen
            return self(variants(q)[-1].replace(" hbf", ""), n)
        if len({s["key"] for *_, s in best.values()}) < 3:
            for score, s in self.close(variants(q)[-1]):
                best.setdefault(s["eva"], (2, -score, s))
        # Main stations first, and only one entry per name (surface station before underground)
        hits = sorted(best.values(), key=lambda h: (h[0], h[1], "hbf" not in h[2]["key"].split(), h[2]["eva"].startswith(("8098", "8089")), -h[2]["weight"]))
        seen = {}
        for *_, s in hits:
            seen.setdefault(s["key"], s)
        return list(seen.values())[:n]

    def close(self, k):
        """Every typed word must resemble a word of the name, or the start of one."""
        score = None
        for x in k.split():
            near = {}
            if len(x) >= 4:
                for w, r, _ in process.extract(x, self.words, scorer=fuzz.ratio, score_cutoff=72, limit=25):
                    near[w] = r
                cut = {}
                for w in self.words:
                    cut.setdefault(w[:len(x)], []).append(w)
                for w, r, _ in process.extract(x, list(cut), scorer=fuzz.ratio, score_cutoff=75, limit=25):
                    for full in cut[w]:
                        near[full] = max(near.get(full, 0), r - 4)
            else:
                near = {w: 95 for w in self.having if w.startswith(x)}
            mine = {}
            for w, r in near.items():
                for s in self.having.get(w, []):
                    if r > mine.get(s["eva"], (0,))[0]:
                        mine[s["eva"]] = (r, s)
            score = mine if score is None else {e: (score[e][0] + mine[e][0], s) for e, (_, s) in score.items() if e in mine}
        parts = max(1, len(k.split()))
        # a few points of similarity matter less than how many trains stop there
        return [(round(r / parts / 6), s) for r, s in (score or {}).values()]
