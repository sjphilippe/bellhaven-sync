"""Offline stand-in for the Bellhaven website + CRM sandbox API, used for testing the pipeline.

Website content mirrors the real site's structure (3-page directory, one community linked
only from the homepage). CRM data is a real export of the sandbox accounts.
"""
import copy
import json
import random
import string
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIX = Path(__file__).parent / "fixtures"
SL, MS, AL = "Short-Term Rehabilitation & Nursing", "Memory Support", "Assisted Living"

# (name, street, city, state, zip, care, administrator, phone, directory page or 0 = homepage only)
SITE = [
    ("Bellhaven of Maplewood", "210 Orchard Ln", "Maplewood", "OH", "44280", [AL], "A Admin", "(614) 250-9447", 1),
    ("Bellhaven of New Carlisle", "875 Elm St", "New Carlisle", "OH", "45344", [SL], "B Admin", "(614) 900-2177", 1),
    ("Bellhaven of Wooster", "2301 Cleveland Rd", "Wooster", "OH", "44691", [SL], "C Admin", "(517) 712-7557", 1),
    ("Bellhaven Terrace of Akron", "55 Ridgewood Avenue", "Akron", "OH", "44313", [AL], "Chris Lindqvist", "(260) 899-4605", 1),
    ("Bellhaven of Saline", "980 West Michigan Avenue", "Saline", "MI", "48176", [SL], "D Admin", "(614) 868-2766", 1),
    ("Bellhaven of Goshen", "1610 College Avenue", "Goshen", "IN", "46526", [AL], "E Admin", "(517) 409-8156", 1),
    ("Bellhaven of Meadville", "341 Chestnut Street", "Meadville", "PA", "16335", [SL], "F Admin", "(419) 848-5389", 1),
    ("Bellhaven of Defiance", "700 Carpenter Road", "Defiance", "OH", "43512", [SL], "G Admin", "(231) 238-4862", 1),
    ("Bellhaven Woods of Toledo", "4850 Northwest Sylvania Avenue", "Toledo", "OH", "43623", [MS], "H Admin", "(734) 388-8242", 1),
    ("Bellhaven of Marion", "199 Barks Road West", "Marion", "OH", "43302", [SL], "I Admin", "(330) 314-3109", 1),
    ("Bellhaven of Kalamazoo", "3222 Gull Road", "Kalamazoo", "MI", "49048", [SL], "J Admin", "(231) 460-1964", 1),
    ("Bellhaven Court of Altoona", "1125 Logan Boulevard", "Altoona", "PA", "16602", [AL], "K Admin", "(517) 573-9493", 1),
    ("Bellhaven Rehabilitation & Nursing of Grove City", "3985 Broadway", "Grove City", "OH", "43123", [SL], "L Admin", "(614) 555-7729", 1),
    ("Bellhaven at Sycamore Ridge", "7420 Sycamore Ridge Dr", "Miamisburg", "OH", "45342", [AL], "M Admin", "(419) 982-7764", 1),
    ("The Arbors at Bellhaven - Dayton", "2210 Salem Ave", "Dayton", "OH", "45406", [MS], "N Admin", "(216) 659-9837", 1),
    ("Bellhaven Healthcare Centre of Ashland", "1631 Claremont Ave", "Ashland", "OH", "44805", [SL], "O Admin", "(734) 319-7813", 1),
    ("Bellhaven of Port Clinton", "1420 Harbor Point Dr", "Port Clinton", "OH", "43452", [SL], "P Admin", "(614) 512-8712", 2),
    ("Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505", [AL, MS], "Q Admin", "(419) 495-1741", 2),
    ("Bellhaven of Kettering", "3313 Wilmington Pike", "Kettering", "OH", "45429", [SL], "Priya Ashby", "(231) 269-5449", 2),
    ("Bellhaven Gardens of Monroe", "750 Stewart Rd", "Monroe", "MI", "48162", [AL], "R Admin", "(814) 291-2902", 2),
    ("Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883", [SL], "S Admin", "(614) 829-9278", 2),
    ("Bellhaven of Marietta", "805 Colegate Drive", "Marietta", "OH", "45750", [SL], "T Admin", "(419) 353-5019", 2),
    ("Bellhaven Crossings of Lima", "3115 N Cole St", "Lima", "OH", "45801", [AL], "U Admin", "(734) 872-9575", 2),
    ("Bellhaven of Zanesville", "2680 Maple Ave", "Zanesville", "OH", "43701", [SL], "Dale Amato", "(814) 599-2533", 2),
    ("Bellhaven of Chagrin Falls", "150 River St", "Chagrin Falls", "OH", "44022", [AL], "V Admin", "(517) 457-9548", 2),
    ("Bellhaven Willow Creek", "8060 Willow Creek Lane", "Portage", "MI", "49024", [MS], "W Admin", "(216) 898-7925", 2),
    ("Bellhaven of Ashtabula", "3156 W Prospect Rd", "Ashtabula", "OH", "44004", [SL], "Ned Green", "(260) 440-4975", 2),
    ("Bellhaven of Owosso", "1120 W Main St", "Owosso", "MI", "48867", [AL], "Gloria Lambert", "(734) 503-1363", 2),
    ("Bellhaven of Portsmouth", "2222 Gallia St", "Portsmouth", "OH", "45626", [SL], "X Admin", "(330) 431-2495", 2),
    ("Bellhaven of Batavia", "4000 Hospital Dr", "Batavia", "OH", "45103", [SL], "Y Admin", "(513) 555-0100", 2),
    ("Bellhaven at Union Square", "118 Union Square Dr", "New Albany", "OH", "43054", [AL], "Phil Holloway", "(330) 519-9639", 2),
    ("Bellhaven of Carlisle", "940 Walnut Bottom Rd", "Carlisle", "PA", "17015", [SL], "Z Admin", "(717) 555-0100", 2),
    ("Amberly Manor", "4390 Darrow Rd", "Hudson", "OH", "44236", [AL], "Tom Trent", "(330) 228-4392", 3),
    ("Bellhaven of Chesterton", "1250 NW Franklin Street", "Chesterton", "IN", "46304", [SL], "Karen Reyes", "(216) 551-3978", 3),
    ("Bellhaven Meadows of Findlay", "1800 N Blanchard St", "Findlay", "OH", "45840", [AL, MS], "Sam Pruitt", "(231) 533-2969", 0),
]


def slugify(n):
    import re
    return re.sub(r"[^a-z0-9]+", "-", n.lower().replace("&", "")).strip("-")


NAV = '<nav><a href="/">Bellhaven <b>Senior Living</b></a> <a href="/">Home</a> <a href="/communities">Our Communities</a> <a href="/about">About Us</a></nav>'
FOOT = "<footer>© 2026 Bellhaven Senior Living. All rights reserved. · Corporate Office: 400 Bellhaven Way, Columbus, OH</footer>"


def html_page(body):
    return f"<!doctype html><html><head><title>Bellhaven</title><style>.x{{}}</style></head><body>{NAV}<main>{body}</main>{FOOT}<script>var a='Address';</script></body></html>"


def site_response(path, query):
    if path == "/":
        f = SITE[-1]
        return html_page(f'<h1>Welcome</h1><p>Proudly serving 35 communities.</p><a href="/communities/{slugify(f[0])}">Featured: {f[0]}</a> <a href="/communities">Find a community near you</a>')
    if path == "/about":
        return html_page("<h1>About</h1><p>2025: Harborview Care Group joined. 2026: select Cedar Trail communities joined.</p>")
    if path in ("/communities", "/communities/"):
        pg = int(query.get("page", ["1"])[0])
        rows = [s for s in SITE if s[8] == pg]
        cards = "".join(f'<div class="card"><a href="/communities/{slugify(s[0])}"><h3>{s[0]}</h3></a><p>{s[2]}, {s[3]}</p>'
                        + "".join(f'<span class="tag">{c}</span>' for c in s[5]) + "</div>" for s in rows)
        nav = (f'<a href="/communities?page={pg-1}">← Prev</a>' if pg > 1 else "") + (f'<a href="/communities?page={pg+1}">Next →</a>' if pg < 3 else "")
        return html_page(f"<h1>Our Communities</h1><p>Page {pg} of 3 · 34 communities listed</p>{cards}{nav}")
    if path.startswith("/communities/"):
        slug = path.split("/")[2]
        for s in SITE:
            if slugify(s[0]) == slug:
                tags = "".join(f'<span class="tag">{c}</span>' for c in s[5])
                return html_page(f'<h1>{s[0].replace("&", "&amp;")}</h1><section><h4>Address</h4><p>{s[1]}<br>{s[2]}, {s[3]} {s[4]}</p></section>'
                                 f'<section><h4>Care Offerings</h4><div>{tags.replace("&", "&amp;")}</div></section>'
                                 f'<section><h4>Administrator</h4><p>{s[6]}</p></section><section><h4>Phone</h4><p>{s[7]}</p></section>'
                                 '<a href="/communities">← Back to all communities</a>')
    return None


class CRMState:
    def __init__(self):
        self.accounts = {a["account_id"]: a for a in json.loads((FIX / "crm_accounts.json").read_text())}

    def name(self, aid):
        return self.accounts.get(aid, {}).get("name", "")

    def refresh(self, a):
        a["parent_name"] = self.name(a.get("parent_id")) if a.get("parent_id") else ""
        return a


STATE = CRMState()
TOKEN = "test-token"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _out(self, code, body, ctype="application/json"):
        data = (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _authed(self):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._out(401, {"detail": "bad token"})
            return False
        return True

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path.startswith("/api/v1"):
            if not self._authed():
                return
            parts = u.path[len("/api/v1"):].strip("/").split("/")
            if parts == ["accounts"]:
                rows = sorted(STATE.accounts.values(), key=lambda a: a["name"])
                page, size = int(q.get("page", ["1"])[0]), int(q.get("page_size", ["50"])[0])
                return self._out(200, {"data": [copy.deepcopy(r) for r in rows[(page-1)*size: page*size]],
                                       "page": page, "page_size": size, "total": len(rows)})
            if parts[0] == "accounts" and len(parts) == 2:
                a = STATE.accounts.get(parts[1])
                return self._out(200, copy.deepcopy(a)) if a else self._out(404, {"detail": "not found"})
            if parts == ["contacts"]:
                return self._out(200, {"data": [], "page": 1, "page_size": 50, "total": 0})
            return self._out(404, {"detail": "nope"})
        html = site_response(u.path, q)
        return self._out(200, html, "text/html") if html else self._out(404, "<h1>Not found</h1>", "text/html")

    def do_PATCH(self):
        if not self._authed():
            return
        aid = self.path.rstrip("/").split("/")[-1]
        a = STATE.accounts.get(aid)
        if not a:
            return self._out(404, {"detail": "not found"})
        body = self._body()
        bad = set(body) - set(a) - {"note"}
        if bad:
            return self._out(422, {"detail": f"unknown fields {sorted(bad)}"})
        if "status" in body and body["status"] not in ("Active", "Inactive", "Needs Review"):
            return self._out(422, {"detail": "bad status"})
        a.update(body)
        a["updated_at"] = "now"
        return self._out(200, copy.deepcopy(STATE.refresh(a)))

    def do_POST(self):
        if not self._authed():
            return
        body = self._body()
        aid = "001" + "".join(random.choices(string.ascii_uppercase + string.digits, k=15))
        a = {k: "" for k in next(iter(STATE.accounts.values()))}
        a.update(lifetime_revenue=0, outstanding_ar=0, status="Active")
        a.update(body, account_id=aid, created_by_candidate=True)
        STATE.accounts[aid] = STATE.refresh(a)
        return self._out(201, copy.deepcopy(a))


def start(port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
