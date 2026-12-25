"""Which tickets cover a train: a normal DB ticket, or the Deutschland-Ticket."""
import re

from .features import line_key

# Long-distance trains (and foreign or tourist trains) need more than a Deutschland-Ticket.
FAR = {"ICE", "IC", "EC", "ECE", "RJ", "RJX", "NJ", "EN", "ES", "TGV", "FLX", "WB", "EST", "EUR", "THA", "D", "IR", "UEX", "TLK", "DPF"}
NOT_DB = {"FLX", "WB", "ES", "UEX", "EST", "EUR", "D"}  # sold by other companies
# Steam and mountain railways with their own fares. Some accept the ticket in part, so better leave them out.
OWN_FARES = re.compile(r"schmalspur|b(ä|ae)derbahn|zugspitz|dampf|museum|pressnitztal|sylt.?shuttle", re.I)
OWN_LINES = {"HSB", "SDG", "MBB", "PRE", "BZB"}

# IC and ICE sections open to regional tickets, https://www.bahn.de/service/individuelle-reise/fahrrad/nahverkehrsfreigabe (Dec 2026)
OPEN = [
    ({"IC"}, None, ["Dresden Hbf", "Freiberg (Sachs)", "Chemnitz Hbf"]),
    ({"IC"}, None, ["Bremen Hbf", "Delmenhorst", "Hude", "Oldenburg (Oldb) Hbf", "Bad Zwischenahn", "Westerstede-Ocholt", "Augustfehn", "Leer (Ostfriesl)", "Emden Hbf",
                    "Emden Außenhafen", "Marienhafe", "Norden", "Norddeich", "Norddeich Mole"]),
    ({"IC", "ICE"}, None, ["Rostock Hbf", "Ribnitz-Damgarten West", "Velgast", "Stralsund Hbf"]),
    ({"ICE"}, {"1030", "1031"}, ["Rostock Hbf", "Bützow", "Bad Kleinen", "Schwerin Hbf", "Ludwigslust", "Hagenow Land", "Büchen", "Hamburg Hbf"]),
    ({"IC"}, None, ["Stuttgart Hbf", "Stuttgart-Vaihingen", "Böblingen", "Herrenberg", "Horb", "Sulz (Neckar)", "Oberndorf (Neckar)", "Rottweil", "Spaichingen", "Tuttlingen", "Engen",
                    "Singen (Hohentwiel)", "Radolfzell", "Allensbach", "Konstanz"]),
]


# Stations abroad that the Deutschland-Ticket reaches; other foreign ones are left out to be safe
BORDER = {"salzburg", "kufstein", "schaffhausen", "basel bad"}


def plain(station):
    """'Konstanz Bahnhof' and 'Oldenburg(Oldb)Hbf' -> 'konstanz', 'oldenburg'."""
    s = re.sub(r"\(.*?\)", " ", station.lower())
    return " ".join(re.sub(r"\b(hauptbahnhof|bahnhof|hbf|bf)\b", " ", re.sub(r"[-/.]", " ", s)).split())


OPEN = [(cats, nums, {plain(s) for s in stops}) for cats, nums, stops in OPEN]


def category(name):
    line = line_key(name)
    return re.match(r"[A-Z]*", line).group(0), line


def covers(name, number, operator, start, end):
    """start, end: (station name, stop id). Returns the tickets that are fine for this ride."""
    ends = {plain(s) for s, _ in (start, end)}
    cat, line = category(name)
    if cat in OWN_LINES or OWN_FARES.search(operator or ""):
        return []
    out = [] if cat in NOT_DB or "flix" in (operator or "").lower() else ["db"]
    if any(re.match(r"de-DELFI_(?!de:)[a-z]{2}:", i or "") and plain(s) not in BORDER for s, i in (start, end)):
        return out
    if cat not in FAR and out:
        out.append("d")
    elif any(cat in cats and (nums is None or number in nums) and ends <= stops for cats, nums, stops in OPEN):
        out.append("d")
    return out
