"""Scrape every Bellhaven community from the public website.

Discovery is a small same-site crawl, not just the directory: the directory says
"34 communities" while the homepage says 35, and at least one community is only
linked from the homepage. Any page on the site that links to /communities/<slug>
counts, and we record where each community was found as evidence.
"""
import re
import time
import urllib.parse
from html.parser import HTMLParser

from . import config
from .normalize import CARE_MAP
from .web import HTTPError, request

DETAIL_RE = re.compile(r"^/communities/([a-z0-9][a-z0-9-]*)/?$")
LISTING_RE = re.compile(r"^/communities/?$")
LABELS = {"address", "care offerings", "administrator", "phone"}
STOP_TOKENS = ("← back", "back to all communities", "©")
ADDRESS_RE = re.compile(
    r"^(?P<street>.+?),\s*(?P<city>[A-Za-z .'\-]+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?\s*$"
)
PHONE_RE = re.compile(r"\(?\d{3}\)?[\s.\-]*\d{3}[\s.\-]*\d{4}")
CARE_TERMS_RE = re.compile(
    "|".join(sorted((re.escape(k) for k in CARE_MAP), key=len, reverse=True)), re.I
)


class _PageParser(HTMLParser):
    """Collects visible text nodes (one per node, so adjacent badges stay separate), links, and <h1>."""

    BLOCK_SKIP = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens, self.links, self.h1 = [], [], []
        self._skip = 0
        self._in_h1 = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK_SKIP:
            self._skip += 1
        if tag == "h1":
            self._in_h1 += 1
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in self.BLOCK_SKIP and self._skip:
            self._skip -= 1
        if tag == "h1" and self._in_h1:
            self._in_h1 -= 1

    def handle_data(self, data):
        if self._skip:
            return
        text = re.sub(r"\s+", " ", data).strip()
        if not text:
            return
        if self._in_h1:
            self.h1.append(text)
        self.tokens.append(text)


def parse_page(html):
    p = _PageParser()
    p.feed(html)
    return p


def _split_care(values):
    out = []
    for v in values:
        hits = [m.group(0) for m in CARE_TERMS_RE.finditer(v)]
        parts = hits or [x.strip() for x in re.split(r"[,|·;/]", v) if x.strip()]
        for h in parts:
            label = re.sub(r"\s+", " ", h).strip()
            if label not in out:
                out.append(label)
    return out


SUFFIX_RE = re.compile(
    r"^(.*\b(?:st|street|ave|avenue|rd|road|dr|drive|blvd|boulevard|ln|lane|pike|pk|way|ct|court|pl|place|"
    r"pkwy|parkway|hwy|highway|cir|circle|ter|terrace|trl|trail|broadway)\.?(?:\s+(?:n|s|e|w|north|south|east|west))?)"
    r"\s+([A-Za-z .'\-]+)$", re.I)


def _fallback_address(text):
    """'55 Ridgewood Avenue Akron, OH 44313' (no comma after the street) -> parts."""
    m = re.match(r"^(?P<rest>.+?),?\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?\s*$", text.replace(" ,", ","))
    if not m:
        return None
    rest = m.group("rest").rstrip(",").strip()
    sm = SUFFIX_RE.match(rest)
    if not sm:
        return None
    return sm.group(1).strip(), sm.group(2).strip(), m.group("state"), m.group("zip")


def parse_detail(html, url):
    """Turn a community detail page into a structured location record."""
    p = parse_page(html)
    sections, current = {}, None
    for tok in p.tokens:
        low = tok.lower().rstrip(":").strip()
        if any(low.startswith(s) for s in STOP_TOKENS):
            current = None
            continue
        if low in LABELS:
            current = low
            sections.setdefault(current, [])
            continue
        # "Address: 55 Ridgewood Ave" style (label and value in one node)
        m = re.match(r"^(address|care offerings|administrator|phone)\s*:\s*(.+)$", tok, re.I)
        if m:
            current = m.group(1).lower()
            sections.setdefault(current, []).append(m.group(2).strip())
            continue
        if current:
            sections[current].append(tok)

    warnings = []
    name = " ".join(p.h1).strip()
    if not name:
        warnings.append("No <h1> found for the community name")

    street = city = state = zip_ = ""
    addr_tokens = sections.get("address", [])
    joined = ", ".join(addr_tokens)
    m = ADDRESS_RE.match(joined)
    if m:
        street, city, state, zip_ = (m.group(k).strip() for k in ("street", "city", "state", "zip"))
    else:
        parsed = _fallback_address(joined)
        if parsed:
            street, city, state, zip_ = parsed
            warnings.append(f"Address split heuristically from {joined!r}; please eyeball street/city")
        else:
            warnings.append(f"Could not parse address from {addr_tokens!r}")

    phone = ""
    for t in sections.get("phone", []):
        pm = PHONE_RE.search(t)
        if pm:
            phone = pm.group(0)
            break

    care = _split_care(sections.get("care offerings", []))
    if not care:
        warnings.append("No care offerings found")

    slug_m = DETAIL_RE.match(urllib.parse.urlparse(url).path)
    return {
        "slug": slug_m.group(1) if slug_m else url,
        "url": url,
        "name": name,
        "street": street,
        "city": city,
        "state": state,
        "zip": zip_,
        "care_offerings": care,
        "administrator": " ".join(sections.get("administrator", [])).strip(),
        "phone": phone,
        "parse_warnings": warnings,
    }


def _same_site(href, base):
    absu = urllib.parse.urljoin(base, href)
    pu, pb = urllib.parse.urlparse(absu), urllib.parse.urlparse(config.SITE_URL)
    if pu.netloc != pb.netloc or pu.scheme not in ("http", "https"):
        return None
    return urllib.parse.urlunparse((pu.scheme, pu.netloc, pu.path or "/", "", pu.query, ""))


def fetch(url):
    status, text = request("GET", url, headers={"Accept": "text/html"})
    time.sleep(config.CRAWL_DELAY_SECONDS)
    return text


def crawl(log=print):
    """Returns {"locations": [...], "pages_crawled": [...], "listing_count_claims": [...]}."""
    start = [config.SITE_URL + "/", config.SITE_URL + "/communities", config.SITE_URL + "/about"]
    queue, seen = list(start), set()
    found_on = {}  # slug -> set of pages that link to it
    claims = []
    while queue and len(seen) < config.MAX_CRAWL_PAGES:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        path = urllib.parse.urlparse(url).path
        if DETAIL_RE.match(path) or path.startswith("/api"):
            continue  # detail pages are fetched below
        try:
            html = fetch(url)
        except HTTPError as e:
            log(f"  ! {url} -> HTTP {e.status}")
            continue
        page = parse_page(html)
        for tok in page.tokens:
            m = re.search(r"(\d+)\s+communities", tok, re.I)
            if m:
                claims.append({"page": url, "text": tok})
        for href in page.links:
            absu = _same_site(href, url)
            if not absu:
                continue
            p = urllib.parse.urlparse(absu).path
            dm = DETAIL_RE.match(p)
            if dm:
                found_on.setdefault(dm.group(1), set()).add(url)
            elif absu not in seen and not p.startswith("/api") and not re.search(r"\.(css|js|png|jpe?g|svg|ico)$", p):
                queue.append(absu)

    locations = []
    for slug in sorted(found_on):
        url = f"{config.SITE_URL}/communities/{slug}"
        try:
            loc = parse_detail(fetch(url), url)
        except HTTPError as e:
            log(f"  ! detail {url} -> HTTP {e.status}")
            continue
        loc["found_on"] = sorted(found_on[slug])
        loc["in_directory"] = any(LISTING_RE.match(urllib.parse.urlparse(u).path) for u in found_on[slug])
        locations.append(loc)
    log(f"  crawled {len(seen)} pages, found {len(locations)} communities")
    return {"locations": locations, "pages_crawled": sorted(seen), "listing_count_claims": claims}


def probe_slug(slug):
    """Used as evidence for accounts that are missing from the site: does a detail page still exist?"""
    url = f"{config.SITE_URL}/communities/{slug}"
    try:
        loc = parse_detail(fetch(url), url)
        return {"url": url, "status": 200, "location": loc}
    except HTTPError as e:
        return {"url": url, "status": e.status}
    except Exception as e:  # network trouble shouldn't kill the run
        return {"url": url, "status": None, "error": str(e)}
