"""Normalisation helpers so that '1120 W Main St' == '1120 West Main Street'."""
import re
from difflib import SequenceMatcher

STREET_ABBREV = {
    "street": "st", "str": "st",
    "avenue": "ave", "av": "ave",
    "road": "rd",
    "drive": "dr",
    "boulevard": "blvd", "boul": "blvd",
    "lane": "ln",
    "court": "ct",
    "place": "pl",
    "parkway": "pkwy",
    "highway": "hwy",
    "pike": "pike", "pk": "pike", "pke": "pike",
    "circle": "cir",
    "terrace": "ter",
    "square": "sq",
    "trail": "trl",
    "suite": "ste",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}

NAME_SUBS = [
    (r"&", " and "),
    (r"\brehab\b", "rehabilitation"),
    (r"\bcentre\b", "center"),
    (r"\bhealth care\b", "healthcare"),
    (r"\bsr\b", "senior"),
]
NAME_STOPWORDS = {"the", "of", "at", "and"}

# Website care offerings -> CRM care_type picklist values
CARE_MAP = {
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "short term rehabilitation & nursing": "Skilled Nursing",
    "skilled nursing": "Skilled Nursing",
    "memory support": "Memory Care",
    "memory care": "Memory Care",
    "assisted living": "Assisted Living",
    "independent living": "Independent Living",
}


def _clean(s):
    return re.sub(r"\s+", " ", (s or "").strip())


def norm_street(street):
    s = (street or "").lower()
    s = re.sub(r"[.,#]", " ", s)
    toks = [STREET_ABBREV.get(t, t) for t in s.split()]
    return " ".join(toks)


def is_po_box(street):
    return bool(re.search(r"\bp\.?\s*o\.?\s*box\b", (street or "").lower()))


def house_number(street):
    m = re.match(r"\s*(\d+)", street or "")
    return m.group(1) if m else ""


def norm_zip(z):
    m = re.match(r"\s*(\d{5})", z or "")
    return m.group(1) if m else ""


def norm_phone(p):
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else d


def norm_city(c):
    return _clean(c).lower()


def norm_name(name):
    s = (name or "").lower()
    for pat, rep in NAME_SUBS:
        s = re.sub(pat, rep, s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    toks = [t for t in s.split() if t not in NAME_STOPWORDS]
    return " ".join(toks)


def name_similarity(a, b):
    """0..1 — max of character similarity and token overlap on normalised names."""
    na, nb = norm_name(a), norm_name(b)
    if not na or not nb:
        return 0.0
    seq = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / len(ta | tb)
    return round(max(seq, jac), 3)


def street_similarity(a, b):
    return round(SequenceMatcher(None, norm_street(a), norm_street(b)).ratio(), 3)


def map_care(offerings):
    """Website offerings list -> ordered list of CRM care_type values."""
    out = []
    for o in offerings:
        v = CARE_MAP.get(_clean(o).lower())
        if v and v not in out:
            out.append(v)
    return out


def slugify(name):
    s = (name or "").lower().replace("&", "")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")
