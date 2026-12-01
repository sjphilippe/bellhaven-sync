"""End-to-end test against the mock: run, approve everything, re-run, and check the CRM end state.

    python tests/test_end_to_end.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_server  # noqa: E402

srv = mock_server.start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ.update(BELLHAVEN_SITE_URL=base, BELLHAVEN_TOKEN=mock_server.TOKEN,
                  BELLHAVEN_STATE_DIR=tempfile.mkdtemp(), BELLHAVEN_CRAWL_DELAY="0")

from bhsync import executor, pipeline, store  # noqa: E402
from bhsync.crm import CRM  # noqa: E402

quiet = os.environ.get("VERBOSE") != "1"
log = (lambda *a: None) if quiet else print

print("== Run 1")
c1 = pipeline.run()
props = [p for p in store.load()["proposals"].values() if p["status"] == "pending"]
for p in sorted(props, key=lambda p: (p["kind"], p["title"])):
    print(f"  [{p['kind']:<14}] {p['title']}")

# Reject one, approve the rest (mirrors a real review session).
crm = CRM()
reject_title = next(p["title"] for p in props if p["kind"] == "not_on_site")
for p in props:
    if p["title"] == reject_title:
        store.update(p["id"], status="rejected", decision={"action": "reject", "comment": "test", "at": store.now()})
        continue
    res = executor.apply(p, crm)
    store.update(p["id"], status="applied", result=res)

print("\n== Run 2 (should propose nothing new)")
c2 = pipeline.run()
assert c2["new"] == 0, f"re-run produced new proposals: {c2}"
pending = [p for p in store.load()["proposals"].values() if p["status"] == "pending"]
assert not pending, [p["title"] for p in pending]

# ---- End-state checks on the mock CRM
A = mock_server.STATE.accounts
BH = "0015QAPLGS3FVYEEEM"
by_name = lambda n: [a for a in A.values() if a["name"] == n]  # noqa: E731
checks = []

def check(desc, cond):
    checks.append((desc, cond))

# CHOW SOP: Marietta & Tiffin keep their old parent, new accounts exist, linked
for name, old_id in (("Bellhaven of Marietta", "001A34WFSUYHCRBLFT"), ("Bellhaven of Tiffin", "001U6RW32TY0WSXZZB")):
    old = A[old_id]
    new = A.get(old["chow_current_account"])
    check(f"{name}: old account parent untouched", old["parent_id"] == "001FWSQ30SFW6S7604")
    check(f"{name}: chow_current_account -> new Bellhaven account", bool(new) and new["parent_id"] == BH)
# Direct re-parents (no AR)
check("Lima re-parented directly (LTR>0 but AR=0)", A["001LGFPBJY4N9MB6KL"]["parent_id"] == BH)
check("Findlay re-parented directly", A["001UKEFGADQ8YCZ4YM"]["parent_id"] == BH)
check("Cedar Trail of Zanesville re-parented + renamed", A["001H1JMVZWP46D5VUF"]["parent_id"] == BH
      and A["001H1JMVZWP46D5VUF"]["name"] == "Bellhaven of Zanesville")
# Duplicates
for loser, survivor in (("001QU150PM4Z15UA71", "001EGU7BMJ942ZTRE6"),  # Owosso
                        ("001BLYF02K97SZLZHH", "001CVBBCSDM7YHN220"),  # Erie
                        ("001JD2MWRA74LTSN24", "001UELXDAKFRKB8932"),  # Port Clinton
                        ("0011AB44D05WLA9HTX", "001U1750VLVJAGG1S5"),  # Monroe (Cedar Trail)
                        ("00159PL81N38KM4FHM", "001U1750VLVJAGG1S5")):  # Monroe (Harborview)
    check(f"{A[loser]['name']} -> duplicate of {A[survivor]['name']}",
          A[loser]["duplicate_of_account"] == survivor and A[loser]["status"] == "Inactive")
ket = [a for a in A.values() if a["billing_street"].startswith("3313 Wilmington")]
check("Kettering: exactly one live account, under Bellhaven",
      sum(1 for a in ket if not a["duplicate_of_account"] and a["parent_id"] == BH) == 1)
# Sold: Sandusky protected -> chow link to Millstone, parent untouched
s = A["001SXSF4ELF0Z2LGDM"]
check("Sandusky: parent untouched, chow -> Millstone account",
      s["parent_id"] == BH and s["chow_current_account"] == "0017JP8Z1UQ763BVK3")
# Not matched by name-only traps
check("Amberly Manor (CO, Juniper Point) untouched", A["0015D74ZLRY810RGY5"]["parent_id"] == "001DAAUWV2J3SHQJ34")
check("Union Square Senior Living (240 Market St) untouched", A["001GNU41AVXZRLLJ9P"]["parent_id"] == "001DAAUWV2J3SHQJ34")
check("Maplewood Senior Care Center untouched", A["0019M1Z45PGV2DJ971"]["parent_id"] == "00139TNDS8HNLUZ5A6")
for n in ("Amberly Manor", "Bellhaven at Union Square", "Bellhaven of Batavia", "Bellhaven of Carlisle"):
    check(f"created: {n} under Bellhaven", any(a["parent_id"] == BH and a["created_by_candidate"] for a in by_name(n)))
check("Ashtabula PO box replaced", A["001NXP9X46CWEPSLSV"]["billing_street"] == "3156 W Prospect Rd")
# Renames
for aid, n in (("001RJ0D7Z5MAZN5HX5", "Bellhaven Healthcare Centre of Ashland"), ("0013NUZQHQUEZ8DXEG", "Bellhaven of Chesterton"),
               ("001RJU1X4NBWC1Q0G7", "Bellhaven of Chagrin Falls"), ("0017MN2JYAJBDS8WQZ", "Bellhaven Willow Creek")):
    check(f"renamed -> {n}", A[aid]["name"] == n)
# Every website location now maps to exactly one live Bellhaven account
live_bh = [a for a in A.values() if a["parent_id"] == BH and not a["duplicate_of_account"] and not a["chow_current_account"]
           and a["status"] == "Active" and a["account_id"] not in ("00116ETS45BL7DTQP7", "0016PVXH4B25HWR7QE")]
check(f"35 live Active Bellhaven facility accounts (got {len(live_bh)})", len(live_bh) == 35)
# Not-on-site
check("Alliance / Coldwater flagged (one approved -> Needs Review, one rejected)",
      sorted(A[x]["status"] for x in ("00116ETS45BL7DTQP7", "0016PVXH4B25HWR7QE")) == ["Active", "Needs Review"])

print()
fails = 0
for desc, ok in checks:
    print(("PASS " if ok else "FAIL ") + desc)
    fails += not ok
print(f"\n{len(checks) - fails}/{len(checks)} checks passed")
srv.shutdown()
sys.exit(1 if fails else 0)
