"""Scraper parsing across a few plausible HTML layouts.  python tests/test_parser.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bhsync.scraper import parse_detail  # noqa: E402

U = "https://x/communities/bellhaven-shores-of-erie"
cases = {
    "br-separated + badge spans": """<h1>Bellhaven Shores of Erie</h1><h4>Address</h4><p>4930 W Lake Rd<br>Erie, PA 16505</p>
        <h4>Care Offerings</h4><span>Assisted Living</span><span>Memory Support</span>
        <h4>Administrator</h4><p>Q Admin</p><h4>Phone</h4><p>(419) 495-1741</p><a>← Back to all communities</a>""",
    "inline labels, comma list": """<h1>Bellhaven Shores of Erie</h1><p><b>Address:</b> 4930 W Lake Rd, Erie, PA 16505</p>
        <p>Care Offerings: Assisted Living, Memory Support</p><p>Administrator: Q Admin</p><p>Phone: (419) 495-1741</p>""",
    "no comma after street, run-together care": """<h1>Bellhaven Shores of Erie</h1><dt>Address</dt><dd>4930 W Lake Rd Erie, PA 16505</dd>
        <dt>Care Offerings</dt><dd>Assisted LivingMemory Support</dd><dt>Phone</dt><dd>419.495.1741</dd>""",
}
ok = True
for label, html in cases.items():
    r = parse_detail(html, U)
    good = (r["name"] == "Bellhaven Shores of Erie" and r["street"] == "4930 W Lake Rd" and r["city"] == "Erie"
            and r["state"] == "PA" and r["zip"] == "16505" and r["care_offerings"] == ["Assisted Living", "Memory Support"]
            and bool(r["phone"]))
    ok &= good
    print(("PASS " if good else "FAIL ") + label, "" if good else r)
amp = parse_detail("<h1>Bellhaven Rehabilitation &amp; Nursing of Grove City</h1><h4>Address</h4><p>3985 Broadway<br>Grove City, OH 43123</p>"
                   "<h4>Care Offerings</h4><p>Short-Term Rehabilitation &amp; Nursing</p>", U)
g = amp["name"].endswith("Grove City") and "&" in amp["name"] and amp["care_offerings"] == ["Short-Term Rehabilitation & Nursing"]
ok &= g
print(("PASS " if g else "FAIL ") + "ampersands", "" if g else amp)
sys.exit(0 if ok else 1)
