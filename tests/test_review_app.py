"""Review-app workflow test against the mock CRM: approve/un-approve/push/push-all/reject/undo/failure/re-run.

    python tests/test_review_app.py
"""
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import mock_server  # noqa: E402

srv = mock_server.start()
os.environ.update(BELLHAVEN_SITE_URL=f"http://127.0.0.1:{srv.server_address[1]}", BELLHAVEN_TOKEN=mock_server.TOKEN,
                  BELLHAVEN_STATE_DIR=tempfile.mkdtemp(), BELLHAVEN_CRAWL_DELAY="0", BELLHAVEN_REVIEW_PORT="8781")
from bhsync import pipeline, review_app, store  # noqa: E402

pipeline.run(log=lambda *a: None)
threading.Thread(target=review_app.serve, daemon=True).start()
time.sleep(0.5)
B = "http://127.0.0.1:8781"
A = mock_server.STATE.accounts
checks = []


def get(path):
    return urllib.request.urlopen(B + path).read().decode()


def post(path, data=None):
    req = urllib.request.Request(B + path, data=urllib.parse.urlencode(data or {}).encode(), method="POST")
    return urllib.request.urlopen(req).read().decode()


def banner(h):
    m = re.search(r'class="msg (\w+)">([^<]+)', h)
    return m.groups() if m else (None, None)


def check(desc, cond):
    checks.append((desc, bool(cond)))


P = lambda: store.load()["proposals"]  # noqa: E731
find = lambda kind, txt: next(p for p in P().values() if p["kind"] == kind and txt in p["title"])  # noqa: E731

# --- queue page layout
q = get("/")
check("queue grid has Facility/CRM record/Type/Issue/Confidence/Status columns",
      all(f"<th>{h}</th>" in q for h in ("Facility", "CRM record", "Type", "Issue", "Confidence", "Status")))
check("group-by is a dropdown with every column", "<select" in q and all(f'value="{k}"' in q for k in ("facility", "record", "type", "issue", "confidence", "status")))
for g in ("facility", "record", "type", "issue", "confidence", "status"):
    gq = get(f"/?status=pending&group={g}")
    check(f"group by {g}: grouped column comes first", re.search(r'<table class="grid"><tr><th>([^<]+)</th>', gq).group(1) == {"facility": "Facility", "record": "CRM record", "type": "Type", "issue": "Issue", "confidence": "Confidence", "status": "Status"}[g])
check("empty Superseded / Push failed tabs hidden", "Superseded (0)" not in q and "Push failed (0)" not in q)
check("no confirm() pop-ups anywhere", "confirm(" not in q)
check("short issue text", "Name differs" in q and "Not in CRM yet" in q)

# --- approve does NOT write; un-approve returns to pending
mar = find("chow", "Marietta")
old_id = "001A34WFSUYHCRBLFT"
r = post(f"/p/{mar['id']}/decide", {"action": "approve", "comment": "SOP case"})
check("approve -> Ready to push", P()[mar["id"]]["status"] == "approved" and banner(r)[1].startswith("Approved"))
check("approve did NOT touch the CRM", A[old_id]["chow_current_account"] == "" and len(A) == 121)
check("item page shows Un-approve + Push, no confirm", "Un-approve" in r and "Push this to CRM" in r and "confirm(" not in r)
check("queue shows push bar", "1 approved · ready to push" in get("/"))
r = post(f"/p/{mar['id']}/unapprove")
check("un-approve -> pending", P()[mar["id"]]["status"] == "pending" and "Moved back to pending" in r)

# --- approve + push one -> writes
post(f"/p/{mar['id']}/decide", {"action": "approve"})
r = post(f"/p/{mar['id']}/push")
new_id = A[old_id]["chow_current_account"]
check("push writes CHOW (new account + link)", P()[mar["id"]]["status"] == "applied" and new_id and A[new_id]["parent_id"] == "0015QAPLGS3FVYEEEM")
check("pushed page shows after-state", "CRM after push" in r and "st-applied" in r)

# --- reject wording + undo
gos = next(p for p in P().values() if p["kind"] == "update")
r = post(f"/p/{gos['id']}/decide", {"action": "reject", "comment": "confirm phone"})
check("reject message says undo is available", banner(r)[1] == "Rejected. Undo is available on this page.")
check("rejected row styled grey/struck", " r-rejected" in get("/?status=all"))
r = post(f"/p/{gos['id']}/undo")
check("undo -> pending", P()[gos["id"]]["status"] == "pending")
post(f"/p/{gos['id']}/decide", {"action": "reject", "comment": "confirm phone"})

# --- failure path: CRM changes after approval -> push refused, nothing written
lima = find("reparent", "Lima")
post(f"/p/{lima['id']}/decide", {"action": "approve"})
A["001LGFPBJY4N9MB6KL"]["parent_id"] = "00139TNDS8HNLUZ5A6"   # someone else edits the account meanwhile
r = post(f"/p/{lima['id']}/push")
check("stale push -> Push failed, not written", P()[lima["id"]]["status"] == "failed" and A["001LGFPBJY4N9MB6KL"]["parent_id"] == "00139TNDS8HNLUZ5A6")
check("failed page offers retry + move back", "Retry push" in r and "Move back to pending" in r)
A["001LGFPBJY4N9MB6KL"]["parent_id"] = "001FJZYHR7MLFMNPLL"   # restore
r = post(f"/p/{lima['id']}/push")
check("retry succeeds once CRM is back", P()[lima["id"]]["status"] == "applied" and A["001LGFPBJY4N9MB6KL"]["parent_id"] == "0015QAPLGS3FVYEEEM")

# --- re-run while items wait in Ready to push: they stay, nothing re-proposed
dups = [p for p in P().values() if p["kind"] == "duplicate"][:3]
for p in dups:
    post(f"/p/{p['id']}/decide", {"action": "approve"})
counts = pipeline.run(log=lambda *a: None)
check("re-run keeps staged items staged", all(P()[p["id"]]["status"] == "approved" for p in dups))
check("re-run proposes nothing new", counts["new"] == 0)

# --- push all
r = post("/push-all")
check("push-all pushes every staged item", "Pushed 3 of 3" in r and all(P()[p["id"]]["status"] == "applied" for p in dups))
check("push-all wrote duplicates", all(A[p["account"]["account_id"]]["status"] == "Inactive" for p in dups))

# --- item page: comparison table with 'changing' tags only
ket = find("reparent", "Kettering")
d = get(f"/p/{ket['id']}")
check("comparison table present", "Website vs CRM now" in d and "CRM only" in d)
check("changing tags on name/phone/parent", d.count('<span class="chg">changing</span>') == 3)
chow_page = get(f"/p/{find('chow', 'Tiffin')['id']}")
check("CHOW: only the CHOW row is tagged changing", chow_page.count('<span class="chg">changing</span>') == 1
      and re.search(r'CHOW current<span class="chg">changing', chow_page))

# --- activity log
acts = [ev["action"] for ev in store.activity()]
runs_logged = [ev.get("run_id") for ev in store.activity() if ev["action"] == "run"]
check("each pipeline run logged exactly once", len(runs_logged) == len(set(runs_logged)) == 2)
for a in ("run", "approve", "unapprove", "push", "reject", "undo_reject", "push_failed"):
    check(f"activity log records '{a}'", a in acts)
act_page = get("/activity")
check("activity page lists events newest first with times", "Activity log" in act_page and act_page.count("<tr>") > 10)
check("activity filter (pushes) works", "Pushed to CRM" in get("/activity?f=pushes") and "Rejection undone" not in get("/activity?f=pushes"))
check("item page shows its own history", "<h2>History</h2>" in get(f"/p/{mar['id']}") and "Un-approved" in get(f"/p/{mar['id']}"))
check("Marietta history order: approve, un-approve, approve, push",
      [ev["action"] for ev in store.activity() if ev.get("pid") == mar["id"]] == ["approve", "unapprove", "approve", "push"])
# old state files (no log yet) get a reconstructed log
st = store.load(); st.pop("log"); store.save(st)
rebuilt = store.activity()
check("log rebuilt for older state files", any(ev.get("reconstructed") for ev in rebuilt) and any(ev["action"] == "push" for ev in rebuilt))

print()
fails = 0
for desc, ok in checks:
    print(("PASS " if ok else "FAIL ") + desc)
    fails += not ok
print(f"\n{len(checks) - fails}/{len(checks)} checks passed")
srv.shutdown()
sys.exit(1 if fails else 0)
