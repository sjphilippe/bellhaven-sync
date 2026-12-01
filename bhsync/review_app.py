"""Local review app (stdlib only). Run: python bellhaven.py serve  ->  http://127.0.0.1:8000

Workflow:  Pending -> Approve -> Ready to push (holding area, reversible) -> Push to CRM.
Only the Push step writes to the CRM.
"""
import datetime as dt
import html
import io
import json
import re
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, executor, pipeline, store
from .crm import CRM, HTTPError
from .matcher import KIND_LABELS, KIND_ORDER, money


def e(s):
    return html.escape("" if s is None else str(s))


def when(ts):
    """'2026-11-30 19:33:15Z' (stored in UTC) -> 'Nov 30, 2:33:15 PM' in this computer's time zone."""
    try:
        t = dt.datetime.strptime(ts, "%Y-%m-%d %H:%M:%SZ").replace(tzinfo=dt.timezone.utc).astimezone()
        return t.strftime("%b %d, %I:%M:%S %p").replace(" 0", " ")
    except (TypeError, ValueError):
        return ts or ""


RUN_LOCK = threading.Lock()
PUSH_LOCK = threading.Lock()
ACCOUNT_ID_RE = re.compile(r"001[A-Z0-9]{15}")

STATUS = {  # key: (label, css class)
    "pending": ("Pending", "pending"),
    "approved": ("Ready to push", "approved"),
    "applied": ("Pushed to CRM", "applied"),
    "rejected": ("Rejected", "rejected"),
    "failed": ("Push failed", "failed"),
    "superseded": ("Superseded", "superseded"),
}
TABS = [("pending", "Pending"), ("approved", "Ready to push"), ("applied", "Pushed to CRM"),
        ("rejected", "Rejected"), ("failed", "Push failed"), ("superseded", "Superseded"), ("all", "All")]

FIELD_LABELS = {
    "name": "name", "billing_street": "street address", "billing_city": "city", "billing_state": "state",
    "billing_zip": "ZIP", "phone": "phone", "care_type": "care type", "status": "status",
    "parent_id": "parent company", "duplicate_of_account": "duplicate of", "chow_current_account": "CHOW successor",
}

CSS = """
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d2327;--mute:#646970;--line:#e3e1dc;--accent:#2f5d50;
--ok:#1e7a46;--okbg:#e7f4ec;--bad:#b3261e;--badbg:#fbeaea;--warn:#8a5a00;--warnbg:#fff4dc;--info:#24518c;--infobg:#e8f0fb;--grey:#6b6b6b;--greybg:#efefed}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{background:var(--accent);color:#fff;padding:14px 28px;display:flex;align-items:center;gap:24px}
header a{color:#fff;text-decoration:none;opacity:.85}header a:hover{opacity:1}header b{font-size:17px;margin-right:auto}
main{max-width:1200px;margin:0 auto;padding:22px 28px 60px}
h1{font-size:22px;margin:4px 0 4px}h2{font-size:13px;margin:0 0 8px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:12px}
.mute{color:var(--mute)}a{color:var(--info)}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.c-high{background:var(--okbg);color:var(--ok)}.c-medium{background:var(--warnbg);color:var(--warn)}.c-low{background:var(--badbg);color:var(--bad)}
.c-sop{background:#ffe7b0;color:var(--warn)}
.s-pending{background:var(--infobg);color:var(--info)}.s-approved{background:#ffe7b0;color:var(--warn)}
.s-applied{background:var(--okbg);color:var(--ok)}.s-rejected,.s-superseded{background:var(--greybg);color:var(--grey)}
.s-failed{background:var(--badbg);color:var(--bad)}
.tabs{display:flex;gap:6px;margin:8px 0;flex-wrap:wrap;align-items:center}.tabs a{padding:6px 12px;border-radius:8px;text-decoration:none;color:var(--ink);border:1px solid var(--line);background:#fff;font-size:14px}
.tabs a.on{background:var(--accent);color:#fff;border-color:var(--accent)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.04em}
td.old{color:var(--bad);text-decoration:line-through;text-decoration-thickness:1px}td.new{color:var(--ok);font-weight:600}
button{font:inherit;font-weight:600;border:0;border-radius:8px;padding:8px 18px;cursor:pointer;font-size:14px}
button:disabled{opacity:.6;cursor:default}
.b-approve{background:var(--ok);color:#fff}.b-reject{background:#fff;color:var(--bad);border:1px solid var(--bad)}
.b-push{background:var(--warn);color:#fff}.b-plain{background:#fff;color:var(--ink);border:1px solid #bdbab3}.b-run{background:var(--accent);color:#fff}
.msg{padding:11px 16px;border-radius:8px;margin-bottom:12px}.msg.ok{background:var(--okbg);color:var(--ok)}.msg.bad{background:var(--badbg);color:var(--bad)}
pre{font:13px ui-monospace,Menlo,Consolas,monospace;background:#f1efe9;padding:10px;border-radius:8px;overflow:auto;white-space:pre-wrap;margin:0}
code{font:12px ui-monospace,Menlo,Consolas,monospace}
.progress{height:8px;background:var(--line);border-radius:99px;overflow:hidden}.progress div{height:100%;background:var(--ok)}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:12px 0}.stat{font-size:26px;font-weight:700}
.pushbar{display:flex;align-items:center;gap:14px;background:var(--warnbg);border:1px solid #f0d9a8;border-radius:10px;padding:12px 16px;margin:12px 0}
.pushbar b{color:var(--warn)}
.fac{background:var(--card);border:1px solid var(--line);border-radius:10px;margin-bottom:12px;overflow:hidden}
.fh{padding:12px 16px 8px}.fh h3{margin:0;font-size:16px}.keep{font-size:13px;color:var(--ok)}
.items th{border-top:1px solid var(--line);background:#faf9f6;padding:6px 12px}.items td{padding:9px 12px;vertical-align:middle}
.items tr.row{cursor:pointer}.items tr.row:hover td{filter:brightness(.98)}
.items .c1{width:32%}.items .c2{width:38%}.items .c3{width:12%}.items .c4{width:18%}
.items a.rec{font-weight:600;color:var(--ink);text-decoration:none}
.tag{font-size:11px;font-weight:700;color:var(--mute);text-transform:uppercase;letter-spacing:.03em;margin-right:6px}
.strip{display:flex;align-items:center;gap:12px;padding:12px 16px;margin:12px 0;border-left:6px solid;flex-wrap:wrap}
.strip form{display:flex;gap:8px;align-items:center;margin:0}.strip .grow{margin-left:auto}
.st-pending{border-color:#5b8fd6;background:#f3f7fd}.st-approved{border-color:#e0a53a;background:#fffaf0}
.st-applied{border-color:#3aa26a;background:#f4faf6}.st-rejected,.st-superseded{border-color:#b9b9b4;background:#f6f6f4}
.st-failed{border-color:#d9534f;background:#fdf4f3}
.strip input[type=text]{padding:7px 10px;border:1px solid var(--line);border-radius:8px;font:inherit;font-size:14px;width:300px}
.sop{border-left:5px solid var(--warn);background:var(--warnbg);padding:10px 14px;margin-bottom:12px;font-size:14px}
.sop.no{border-left-color:var(--ok);background:var(--okbg)}
.cmp td.f{color:var(--mute);width:180px}.cmp .w{width:41%}
.sec td{background:#faf9f6;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--mute)}
.chg{font-size:11px;font-weight:700;color:var(--warn);background:#ffe7b0;border-radius:99px;padding:1px 7px;margin-left:6px}
ul.ev{margin:0;padding-left:20px}ul.ev li{margin:4px 0}
dl{display:grid;grid-template-columns:150px 1fr;gap:4px 10px;margin:0;font-size:14px}dt{color:var(--mute)}dd{margin:0;word-break:break-word}
.nav{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}
.next{background:var(--accent);color:#fff;padding:8px 16px;border-radius:8px;text-decoration:none;font-weight:600}
a.crm{font-size:12px;margin-left:6px;text-transform:none;letter-spacing:0;font-weight:400}
button.copy{font-size:11px;font-weight:600;padding:2px 8px;border-radius:6px;background:#fff;border:1px solid var(--line);color:var(--mute);margin-left:6px}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:10px 0;flex-wrap:wrap}
select{font:inherit;font-size:14px;padding:6px 10px;border:1px solid #bdbab3;border-radius:8px;background:#fff;margin-left:6px}
table.grid{border-collapse:collapse;width:100%;background:#fff;font-size:14px}
table.grid th,table.grid td{border:1px solid #d4d4d4;padding:7px 10px;vertical-align:top}
table.grid th{background:#e4e4e4;font-size:13px;color:#333;text-transform:none;letter-spacing:0;position:sticky;top:0}
table.grid tr{cursor:pointer}table.grid tr.b2 td{background:#ebebeb}
table.grid tr.first td{border-top:2px solid #9e9e9e}
table.grid tr:not(.first) td.g{border-top-color:transparent}table.grid td.g{border-bottom-color:transparent}
table.grid tr:last-child td.g{border-bottom-color:#d4d4d4}
table.grid .city{font-weight:400;color:var(--mute);font-size:12px}
table.grid td.nw{white-space:nowrap}
table.grid td.rec a{color:var(--ink);text-decoration:none}table.grid tr:hover td{filter:brightness(.97)}
table.grid tr.r-rejected td:not(.g){color:#8a8a86}table.grid tr.r-rejected td.rec a{text-decoration:line-through;color:#8a8a86}
.sx{font-weight:600}.sx-pending{color:var(--info)}.sx-approved{color:var(--warn)}.sx-applied{color:var(--ok)}
.sx-rejected,.sx-superseded{color:#8a8a86}.sx-failed{color:var(--bad)}
details summary{cursor:pointer;color:var(--mute);font-size:13px;font-weight:600;text-transform:uppercase;letter-spacing:.04em}
"""


# --------------------------------------------------------------------------- helpers
def page(title, body, msg=None, ok=True):
    banner = f'<div class="msg {"ok" if ok else "bad"}">{e(msg)}</div>' if msg else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(title)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>{CSS}</style></head>
<body><header><b>Bellhaven CRM sync · Review</b><a href="/">Queue</a><a href="/activity">Activity log</a><a href="/confirmed">Confirmed matches</a><a href="/runs">Runs</a></header>
<main>{banner}{body}</main></body></html>"""


def friendly(text):
    return re.sub(r"\b(" + "|".join(k for k in FIELD_LABELS if "_" in k) + r")\b",
                  lambda m: FIELD_LABELS[m.group(1)], text or "")


def short_parent(name):
    return re.sub(r"\s*\(parent account\)\s*$", "", name or "", flags=re.I) or "no parent"


def bellhaven_name():
    return short_parent(config.PARENT_ACCOUNT_NAME)


def status_pill(p):
    label, css = STATUS.get(p["status"], (p["status"], "pending"))
    return f'<span class="pill s-{css}">{e(label)}</span>'


def conf_pill(p):
    c = p.get("confidence", "medium")
    return f'<span class="pill c-{e(c)}">{e(c.capitalize())}</span>'


def sop_pill(p):
    return '<span class="pill c-sop">billing SOP</span>' if p.get("sop") and p["sop"].get("applies") else ""


def record_name(p):
    a = p.get("account")
    return a["name"] if a else (p.get("location") or {}).get("name", p["title"])


def changed_heads(p):
    """Fields that change on the existing CRM account (not fields of a brand-new account)."""
    return [c["field"].split(" ")[0] for c in p["changes"] if c.get("current") != "(new account)"]


TYPE = {"update": "Fix fields", "reparent": "Move to Bellhaven", "chow": "Change of ownership",
        "create": "New account", "duplicate": "Duplicate", "not_on_site": "Not on website",
        "sold_chow": "Sold", "sold_duplicate": "Sold"}


def issue_text(p):
    """Short issue for the Issue column (the Type column carries the category)."""
    k = p["kind"]
    a = p.get("account") or {}
    heads = changed_heads(p)
    if k == "update":
        if "billing_street" in heads and re.search(r"p\.?\s*o\.?\s*box", str(a.get("billing_street", "")), re.I):
            rest = [FIELD_LABELS[h] for h in heads if h != "billing_street"]
            return "PO box instead of street address" + (f"; {', '.join(rest)} differ" if rest else "")
        if heads == ["status"]:
            return "Inactive in CRM, live on website"
        labels = [FIELD_LABELS.get(h, h) for h in heads]
        text = ", ".join(labels)
        return text[:1].upper() + text[1:] + (" differs" if len(labels) == 1 else " differ")
    if k == "reparent":
        extra = {"name": "rename", "phone": "new phone", "billing_street": "fix address", "billing_city": "fix address",
                 "billing_state": "fix address", "billing_zip": "fix address", "care_type": "care type", "status": "reactivate"}
        bits = []
        for h in heads:
            if h in extra and extra[h] not in bits:
                bits.append(extra[h])
        return f"From {short_parent(a.get('parent_name'))}" + ("; " + "; ".join(bits) if bits else "")
    if k == "chow":
        return f"From {short_parent(a.get('parent_name'))}; billing SOP"
    if k == "create":
        return "Not in CRM yet"
    if k == "duplicate":
        return "Keep " + (p.get("related") or [{}])[0].get("name", "survivor")
    if k == "not_on_site":
        return "Missing from website"
    owner = short_parent((p.get("related") or [{}])[0].get("parent_name"))
    if k == "sold_chow":
        return f"Now {owner}; billing SOP"
    if k == "sold_duplicate":
        return f"Now {owner}; duplicate"
    return friendly(p["title"])


def issue_html(p):
    return f'{e(TYPE.get(p["kind"], p["kind"]))} · {e(issue_text(p))}'


def facility_of(p):
    """(group key, display name, place, website url): one group per physical facility."""
    loc = p.get("location")
    if loc:
        return ("loc:" + loc["slug"], loc["name"], f'{loc.get("city")}, {loc.get("state")}', loc.get("url"))
    a = p.get("account") or {}
    return ("acct:" + a.get("account_id", p["id"]), a.get("name", p["title"]),
            f'{a.get("billing_city")}, {a.get("billing_state")} · not on website', None)


def _kind_index(p):
    return KIND_ORDER.index(p["kind"]) if p["kind"] in KIND_ORDER else 99


def facility_groups(props):
    groups = {}
    for p in props:
        key, name, place, url = facility_of(p)
        g = groups.setdefault(key, {"key": key, "name": name, "place": place, "url": url, "items": []})
        g["items"].append(p)
    for g in groups.values():
        g["items"].sort(key=lambda p: (_kind_index(p), p["title"]))
    return sorted(groups.values(), key=lambda g: re.sub(r"^the ", "", g["name"].lower()))


def review_order(state=None):
    state = state or store.load()
    live = [p for p in state["proposals"].values() if p["status"] != "superseded"]
    return [p for g in facility_groups(live) for p in g["items"]]


def keeper_line(facility_key):
    """'Keeping X · retiring N duplicates', computed from every live item for the facility."""
    items = [q for q in review_order() if facility_of(q)[0] == facility_key]
    dups = [q for q in items if q["kind"] == "duplicate"]
    if not dups or not dups[0].get("related"):
        return ""
    k = dups[0]["related"][0]
    return f'Keeping: {k.get("name")} ({k.get("account_id")}) · retiring {len(dups)} duplicate{"s" if len(dups) > 1 else ""}'


def next_pending(pid):
    order = review_order()
    ids = [p["id"] for p in order]
    start = ids.index(pid) + 1 if pid in ids else 0
    for p in order[start:] + order[:start]:
        if p["status"] == "pending" and p["id"] != pid:
            return p
    return None


def progress_html():
    order = review_order()
    done = sum(1 for p in order if p["status"] in ("approved", "applied", "rejected", "failed"))
    pct = round(100 * done / (len(order) or 1))
    return (f'<div class="progress"><div style="width:{pct}%"></div></div>'
            f'<div class="mute" style="font-size:13px;margin:4px 0 10px">{done} of {len(order)} reviewed</div>')


def crm_link(account_id):
    """'open in CRM browser' if crm_browser.txt is set up, otherwise a copy-id button."""
    if not account_id:
        return ""
    tpl = config.crm_browser_template()
    if tpl:
        url = None
        if "{account_id}" in tpl:
            url = tpl.replace("{account_id}", account_id)
        elif ACCOUNT_ID_RE.search(tpl):
            url = ACCOUNT_ID_RE.sub(account_id, tpl, count=1)
        if url:
            return f' <a class="crm" href="{e(url)}" target="_blank">open in CRM browser ↗</a>'
    js = f"navigator.clipboard.writeText('{e(account_id)}');this.textContent='copied'"
    return f' <button type="button" class="copy" onclick="{js}">copy id</button>'


def disable_on_submit(text):
    return ("var b=this.querySelector('button[data-busy]');if(b){b.disabled=true;b.textContent='" + text + "';}")


# --------------------------------------------------------------------------- queue page
STATUS_ORDER = ["pending", "approved", "failed", "applied", "rejected", "superseded"]
COLUMNS = [  # key, header, cell html, sort key
    ("facility", "Facility",
     lambda p: f'<b>{e(facility_of(p)[1])}</b><div class="city">{e(facility_of(p)[2])}</div>',
     lambda p: re.sub(r"^the ", "", facility_of(p)[1].lower())),
    ("record", "CRM record", lambda p: e(record_name(p)), lambda p: record_name(p).lower()),
    ("type", "Type", lambda p: e(TYPE.get(p["kind"], p["kind"])), lambda p: _kind_index(p)),
    ("issue", "Issue", lambda p: e(issue_text(p)), lambda p: issue_text(p).lower()),
    ("confidence", "Confidence", lambda p: e(p.get("confidence", "").capitalize()),
     lambda p: {"high": 0, "medium": 1, "low": 2}.get(p.get("confidence"), 3)),
    ("status", "Status",
     lambda p: f'<span class="sx sx-{e(p["status"])}">{e(STATUS.get(p["status"], (p["status"],))[0])}</span>',
     lambda p: STATUS_ORDER.index(p["status"]) if p["status"] in STATUS_ORDER else 99),
]
COL = {c[0]: c for c in COLUMNS}
GROUP_LABEL = {"facility": "Facility", "record": "CRM record", "type": "Type", "issue": "Issue",
               "confidence": "Confidence", "status": "Status"}


def grid(items, group="facility", hide=()):
    """Spreadsheet-style table. Rows are sorted by the group column; its value shows once per group,
    and groups alternate white / grey."""
    group = group if group in COL else "facility"
    cols = [COL[group]] + [c for c in COLUMNS if c[0] != group and c[0] not in hide]
    fac_sort = COL["facility"][3]
    items = sorted(items, key=lambda p: (COL[group][3](p), fac_sort(p), _kind_index(p), record_name(p)))
    head = "".join(f"<th>{e(c[1])}</th>" for c in cols)
    rows, last, band = [], object(), 0
    for p in items:
        gkey = COL[group][3](p) if group != "facility" else facility_of(p)[0]
        first = gkey != last
        if first:
            band ^= 1
            last = gkey
        href = f"/p/{e(p['id'])}"
        cells = []
        for i, c in enumerate(cols):
            if i == 0:
                cells.append(f'<td class="g">{c[2](p) if first else ""}</td>')
            elif c[0] == "record":
                cells.append(f'<td class="rec"><a href="{href}">{c[2](p)}</a></td>')
            else:
                nw = ' class="nw"' if c[0] in ("type", "confidence", "status") else ""
                cells.append(f"<td{nw}>{c[2](p)}</td>")
        cls = f'{"b2" if band == 0 else "b1"}{" first" if first else ""} r-{e(p["status"])}'
        rows.append(f'<tr class="{cls}" onclick="location.href=\'{href}\'">{"".join(cells)}</tr>')
    return f'<table class="grid"><tr>{head}</tr>{"".join(rows)}</table>'


def queue_view(status, group="facility", msg=None, ok=True):
    state = store.load()
    props = list(state["proposals"].values())
    count = {s: sum(1 for p in props if p["status"] == s) for s in STATUS}
    count["all"] = sum(1 for p in props if p["status"] != "superseded")
    latest = state.get("latest", {})

    tabs = "".join(f'<a class="{"on" if s == status else ""}" href="/?status={s}&group={group}">{label} ({count[s]})</a>'
                   for s, label in TABS if count[s] or s not in ("failed", "superseded") or s == status)
    options = "".join(f'<option value="{k}"{" selected" if k == group else ""}>{v}</option>' for k, v in GROUP_LABEL.items())
    picker = (f'<label class="mute" style="font-size:14px">Group by '
              f'<select onchange="location.href=\'/?status={e(status)}&group=\'+this.value">{options}</select></label>')
    stats = "".join(f'<div class="card" style="margin:0"><div class="stat">{v}</div><div class="mute">{label}</div></div>' for v, label in [
        (latest.get("location_count", "–"), "website locations"), (len(latest.get("confirmed", [])), "confirmed, no change"),
        (count["pending"], "awaiting review"), (count["approved"], "ready to push"), (count["applied"], "pushed to CRM")])

    body = [f"<h1>Review queue</h1><p class='mute' style='margin:0'>Last run: {e(latest.get('run_id', 'never'))}</p>",
            f'<div class="stats">{stats}</div>']
    if count["approved"]:
        n = count["approved"]
        body.append(f'<form class="pushbar" method="post" action="/push-all" onsubmit="{disable_on_submit("Pushing…")}">'
                    f'<b>{n} approved · ready to push</b><span style="margin-left:auto"></span>'
                    f'<button class="b-push" data-busy>Push {n} to CRM</button></form>')
    body.append(f'<form method="post" action="/run" style="margin:10px 0" onsubmit="{disable_on_submit("Running… about a minute, please do not refresh")}">'
                '<button class="b-run" data-busy>Run pipeline now</button></form>')
    body += [progress_html(),
             f'<div class="toolbar"><div class="tabs" style="margin:0">{tabs}</div>{picker}</div>']
    if status == "pending":
        for line in latest.get("info", []):
            body.append(f'<div class="card mute" style="font-size:14px">FYI: {e(line)}</div>')

    sel = [p for p in props if (p["status"] != "superseded" if status == "all" else p["status"] == status)]
    if not sel:
        body.append("<p class='mute'>Nothing here.</p>")
    else:
        body.append(grid(sel, group))
    return page("Review queue", "".join(body), msg, ok)


# --------------------------------------------------------------------------- item page
def status_strip(p):
    pid, s = e(p["id"]), p["status"]
    d = p.get("decision") or {}
    comment = f' · “{e(d["comment"])}”' if d.get("comment") else ""
    if s == "pending":
        return (f'<div class="strip st-pending">{status_pill(p)}'
                f'<form method="post" action="/p/{pid}/decide" class="grow">'
                f'<input type="text" name="comment" placeholder="Comment (optional)">'
                f'<button class="b-approve" name="action" value="approve">Approve</button>'
                f'<button class="b-reject" name="action" value="reject">Reject</button></form></div>')
    if s == "approved":
        return (f'<div class="strip st-approved">{status_pill(p)}<span>Approved {e(when(d.get("at")))}{comment}</span>'
                f'<span class="grow"></span>'
                f'<form method="post" action="/p/{pid}/unapprove"><button class="b-plain">Un-approve</button></form>'
                f'<form method="post" action="/p/{pid}/push" onsubmit="{disable_on_submit("Pushing…")}">'
                f'<button class="b-push" data-busy>Push this to CRM</button></form></div>')
    if s == "applied":
        pushed = p.get("pushed_at") or d.get("at")  # items approved under the old one-step flow have no pushed_at
        return (f'<div class="strip st-applied">{status_pill(p)}<span>Pushed {e(when(pushed))}{comment}</span></div>')
    if s == "rejected":
        return (f'<div class="strip st-rejected">{status_pill(p)}<span>Rejected {e(when(d.get("at")))}{comment}</span>'
                f'<span class="grow"></span>'
                f'<form method="post" action="/p/{pid}/undo"><button class="b-plain">Undo rejection</button></form></div>')
    if s == "failed":
        partial = bool((p.get("result") or {}).get("done_ops"))
        back = "" if partial else (f'<form method="post" action="/p/{pid}/unapprove">'
                                   f'<button class="b-plain">Move back to pending</button></form>')
        note = "Part of this change reached the CRM; retry to finish it." if partial else "See the error below."
        return (f'<div class="strip st-failed">{status_pill(p)}<span>{note}</span><span class="grow"></span>{back}'
                f'<form method="post" action="/p/{pid}/push" onsubmit="{disable_on_submit("Pushing…")}">'
                f'<button class="b-push" data-busy>Retry push</button></form></div>')
    return f'<div class="strip st-superseded">{status_pill(p)}<span>No longer proposed by the latest pipeline run.</span></div>'


def parent_display(v):
    """'001ABC (Harborview Care Group (Parent Account))' or a bare parent id -> 'Harborview Care Group'."""
    v = str(v or "")
    m = re.match(r"^\s*\S+\s+\((.*)\)\s*$", v)
    if m:
        return short_parent(m.group(1))
    if v and v == store.load().get("latest", {}).get("parent_id"):
        return bellhaven_name()
    return short_parent(v) if v else v


def proposed_change_table(p):
    def show(field, v):
        return parent_display(v) if field.split(" ")[0] == "parent_id" and v != "(new account)" else v

    def cur(v):
        if v in ("", None):
            return '<td class="mute">(empty)</td>'
        return f'<td class="mute">{e(v)}</td>' if v == "(new account)" else f'<td class="old">{e(v)}</td>'

    def label(f):
        head, _, rest = f.partition(" ")
        return f'<b>{e(FIELD_LABELS.get(head, head))}</b>' + (f" {e(rest)}" if rest else "")

    rows = "".join(f'<tr><td>{label(c["field"])}</td>{cur(show(c["field"], c["current"]))}'
                   f'<td class="new">{e(show(c["field"], c["proposed"]))}</td>'
                   f'<td class="mute">{e(c["reason"])}</td></tr>' for c in p["changes"])
    return ('<div class="card"><h2>Proposed change</h2><table><tr><th style="width:190px">Field</th><th>CRM now</th>'
            f'<th>Proposed</th><th>Why</th></tr>{rows}</table></div>')


ROW_OF_FIELD = {"name": "name", "billing_street": "address", "billing_city": "address", "billing_state": "address",
                "billing_zip": "address", "phone": "phone", "care_type": "care", "parent_id": "parent",
                "status": "status", "duplicate_of_account": "dup", "chow_current_account": "chow"}


def comparison_table(p):
    loc, a = p.get("location"), p.get("account")
    changing = {ROW_OF_FIELD[h] for h in changed_heads(p) if h in ROW_OF_FIELD} if a else set()
    dash = '<span class="mute">–</span>'

    def web(v):
        return e(v) if (loc and v) else dash

    def crm(v):
        return e(v) if (a and v not in (None, "")) else dash

    rows = [
        ("name", "Name", web(loc and loc.get("name")), crm(a and a.get("name"))),
        ("address", "Address",
         web(loc and f'{loc.get("street")}, {loc.get("city")}, {loc.get("state")} {loc.get("zip")}'),
         crm(a and f'{a.get("billing_street")}, {a.get("billing_city")}, {a.get("billing_state")} {a.get("billing_zip")}')),
        ("phone", "Phone", web(loc and loc.get("phone")), crm(a and a.get("phone"))),
        ("care", "Care", web(loc and ", ".join(loc.get("care_offerings", []))), crm(a and a.get("care_type"))),
        ("parent", "Parent", web(loc and bellhaven_name()), crm(a and short_parent(a.get("parent_name")))),
        ("admin", "Administrator", web(loc and loc.get("administrator")), dash),
    ]
    crm_only = [
        ("status", "Status", crm(a and a.get("status"))),
        ("rev", "Revenue / AR", crm(a and f'{money(a.get("lifetime_revenue"))} / {money(a.get("outstanding_ar"))}')),
        ("chow", "CHOW current", crm(a and a.get("chow_current_account"))),
        ("dup", "Duplicate of", crm(a and a.get("duplicate_of_account"))),
        ("note", "Note", crm(a and a.get("note"))),
    ]

    def lab(key, text):
        return e(text) + ('<span class="chg">changing</span>' if key in changing else "")

    web_head = "Website" + ("" if loc else " · not listed")
    if loc:
        web_head += f' <a class="crm" href="{e(loc.get("url"))}" target="_blank">open page ↗</a>'
    crm_head = (f'CRM now · {e(a["account_id"])}{crm_link(a["account_id"])}' if a else "CRM now · no account yet")
    html_rows = "".join(f'<tr><td class="f">{lab(k, t)}</td><td>{w}</td><td>{c}</td></tr>' for k, t, w, c in rows)
    html_rows += '<tr class="sec"><td colspan="3">CRM only</td></tr>'
    html_rows += "".join(f'<tr><td class="f">{lab(k, t)}</td><td>{dash}</td><td>{c}</td></tr>' for k, t, c in crm_only)
    return (f'<div class="card"><h2>Website vs CRM now</h2><table class="cmp"><colgroup><col><col class="w"><col class="w"></colgroup>'
            f'<tr><th>Field</th><th>{web_head}</th><th>{crm_head}</th></tr>{html_rows}</table></div>')


def acct_dl(a, title):
    if not a:
        return ""
    rows = [("Account id", a.get("account_id")), ("Name", a.get("name")),
            ("Parent", short_parent(a.get("parent_name"))),
            ("Address", f'{a.get("billing_street")}, {a.get("billing_city")}, {a.get("billing_state")} {a.get("billing_zip")}'),
            ("Phone", a.get("phone")), ("Care type", a.get("care_type")), ("Status", a.get("status")),
            ("Revenue / AR", f'{money(a.get("lifetime_revenue"))} / {money(a.get("outstanding_ar"))}'),
            ("CHOW current", a.get("chow_current_account") or "–"), ("Duplicate of", a.get("duplicate_of_account") or "–"),
            ("Note", a.get("note") or "–")]
    cells = "".join(f"<dt>{e(k)}</dt><dd>{e(v)}{crm_link(v) if k == 'Account id' else ''}</dd>" for k, v in rows)
    return f'<div class="card"><h2>{e(title)}</h2><dl>{cells}</dl></div>'


def ops_text(p):
    out = []
    for op in p["ops"]:
        if op["op"] == "create":
            out.append(f"POST /accounts  {json.dumps(op['fields'])}" + ("  + note" if op.get("note") else ""))
        else:
            out.append(f"PATCH /accounts/{op['account_id']}  {json.dumps(op['fields'])}" + ("  + appended note" if op.get("note") else ""))
    return "\n".join(out)


def detail_view(pid, msg=None, ok=True):
    p = store.get(pid)
    if not p:
        return None
    nxt = next_pending(pid)
    nxt_html = (f'<a class="next" href="/p/{e(nxt["id"])}">Next item →</a>' if nxt
                else '<span class="pill s-applied">Nothing left to review</span>')
    parts = [f'<div class="nav"><a href="/">← back to queue</a>{nxt_html}</div>', progress_html(),
             f'<h1>{e(record_name(p))}</h1>',
             f'<div class="mute">{issue_html(p)} · {conf_pill(p)} {sop_pill(p)}</div>',
             status_strip(p)]
    if p.get("sop"):
        s = p["sop"]
        parts.append(f'<div class="sop {"" if s["applies"] else "no"}"><b>Billing SOP:</b> {e(s["decision"])}</div>')
    parts.append(proposed_change_table(p))
    parts.append(comparison_table(p))
    parts.append('<div class="card"><h2>Evidence</h2><ul class="ev">' + "".join(f"<li>{e(x)}</li>" for x in p["evidence"]) + "</ul></div>")
    for r in p.get("related", []):
        parts.append(acct_dl(r, "Related CRM account"))

    key = facility_of(p)[0]
    sibs = [q for q in review_order() if facility_of(q)[0] == key and q["id"] != p["id"]]
    if sibs:
        keep = keeper_line(key)
        parts.append('<div class="card"><h2>Other items for this facility</h2>'
                     + (f'<div class="keep" style="margin-bottom:6px">{e(keep)}</div>' if keep else "")
                     + grid(sibs, "record", hide=("facility",)) + "</div>")

    res = p.get("result") or {}
    if res.get("error") and p["status"] == "failed":
        parts.append(f'<div class="card"><h2>Error from the last push</h2><pre>{e(res["error"])}</pre></div>')
    if res.get("log"):
        parts.append(f'<div class="card"><h2>API calls made</h2><pre>{e(chr(10).join(res["log"]))}</pre></div>')
    for aid, acct in (res.get("after") or {}).items():
        parts.append(acct_dl(acct, f"CRM after push · {aid}"))
    events = [ev for ev in store.activity() if ev.get("pid") == p["id"]]
    if events:
        parts.append(f'<div class="card"><h2>History</h2>{log_table(reversed(events), show_record=False)}</div>')
    parts.append(f'<div class="card"><details><summary>Technical details: API calls a push will make</summary>'
                 f'<pre style="margin-top:10px">{e(ops_text(p))}</pre></details></div>')
    return page(record_name(p), "".join(parts), msg, ok)


# --------------------------------------------------------------------------- actions
def decide(pid, action, comment):
    p = store.get(pid)
    if not p or p["status"] != "pending":
        return False, "This item is not pending."
    decision = {"action": action, "comment": comment, "at": store.now()}
    if action == "approve":
        store.update(pid, status="approved", decision=decision)
        store.log_event("approve", p, comment)
        return True, "Approved. It's in Ready to push."
    if action == "reject":
        store.update(pid, status="rejected", decision=decision)
        store.log_event("reject", p, comment)
        return True, "Rejected. Undo is available on this page."
    return False, "Unknown action."


def reopen(pid, allowed, msg):
    p = store.get(pid)
    if not p or p["status"] not in allowed:
        return False, "This item can't be moved back to pending."
    if p["status"] == "failed" and (p.get("result") or {}).get("done_ops"):
        return False, "Part of this change already reached the CRM; retry the push to finish it."
    history = list(p.get("history", []))
    history.append(dict(p.get("decision") or {"action": "approve"}, reopened_at=store.now()))
    store.update(pid, status="pending", decision=None, history=history, result=None)
    store.log_event("undo_reject" if p["status"] == "rejected" else "unapprove", p)
    return True, msg


def push(pid):
    """The only place that writes to the CRM."""
    with PUSH_LOCK:
        p = store.get(pid)
        if not p or p["status"] not in ("approved", "failed"):
            return False, "Only approved items can be pushed."
        try:
            result = executor.apply(p, CRM())
            store.update(pid, status="applied", result=result, pushed_at=store.now())
            store.log_event("push", p, detail="; ".join(result.get("log", [])))
            return True, "Pushed to the CRM."
        except Exception as ex:  # surface everything to the reviewer
            res = dict((store.get(pid) or {}).get("result") or {})
            res["error"] = f"{type(ex).__name__}: {ex}"
            if not isinstance(ex, (executor.StaleProposal, HTTPError)):
                res["error"] += "\n" + traceback.format_exc()
            store.update(pid, status="failed", result=res)
            store.log_event("push_failed", p, detail=str(ex)[:300])
            return False, f"Push failed: {ex}"


def push_all():
    todo = [p for p in review_order() if p["status"] == "approved"]
    return [(p, *push(p["id"])) for p in todo]


LOG_CSS = {"approve": "approved", "push": "applied", "reject": "rejected", "unapprove": "pending",
           "undo_reject": "pending", "push_failed": "failed", "run": "superseded"}
LOG_FILTERS = [("all", "All", None), ("decisions", "Approvals & rejections", {"approve", "reject"}),
               ("pushes", "Pushes", {"push", "push_failed"}), ("undos", "Undos", {"unapprove", "undo_reject"}),
               ("runs", "Pipeline runs", {"run"})]


def log_table(events, show_record=True):
    rows = []
    for ev in events:
        label = store.LOG_LABELS.get(ev["action"], ev["action"])
        pill = f'<span class="pill s-{LOG_CSS.get(ev["action"], "pending")}">{e(label)}</span>'
        rec = ""
        if show_record:
            rec = (f'<td><a href="/p/{e(ev["pid"])}">{e(ev.get("record"))}</a></td>' if ev.get("pid")
                   else '<td class="mute">–</td>')
        note = " <span class=\"mute\">(rebuilt from saved decisions)</span>" if ev.get("reconstructed") else ""
        rows.append(f'<tr><td style="white-space:nowrap">{e(when(ev["ts"]))}</td><td>{pill}</td>{rec}'
                    f'<td>{("“" + e(ev["comment"]) + "”") if ev.get("comment") else ""}</td>'
                    f'<td class="mute" style="font-size:13px">{e(ev.get("detail"))}{note}</td></tr>')
    head = ("<tr><th>Time</th><th>Action</th>" + ("<th>Record</th>" if show_record else "")
            + "<th>Comment</th><th>Details</th></tr>")
    return f"<table>{head}{''.join(rows)}</table>"


def activity_view(flt):
    events = list(reversed(store.activity()))
    tabs = []
    for key, label, actions in LOG_FILTERS:
        n = sum(1 for ev in events if actions is None or ev["action"] in actions)
        tabs.append(f'<a class="{"on" if key == flt else ""}" href="/activity?f={key}">{label} ({n})</a>')
    actions = dict((k, a) for k, _, a in LOG_FILTERS).get(flt)
    sel = [ev for ev in events if actions is None or ev["action"] in actions]
    body = (f'<h1>Activity log</h1><div class="tabs">{"".join(tabs)}</div>'
            + (f'<div class="card">{log_table(sel)}</div>' if sel else "<p class='mute'>Nothing yet.</p>"))
    return page("Activity log", body)


def confirmed_view():
    latest = store.load().get("latest", {})
    rows = "".join(
        f'<tr><td><a href="{e(c["location"]["url"])}" target="_blank">{e(c["location"]["name"])}</a></td>'
        f'<td>{e(c["account"]["account_id"])}{crm_link(c["account"]["account_id"])}</td>'
        f'<td>{e(c["location"]["city"])}, {e(c["location"]["state"])}</td><td class="mute">{e(c["match"])}</td></tr>'
        for c in sorted(latest.get("confirmed", []), key=lambda c: c["location"]["name"]))
    body = (f"<h1>Confirmed matches</h1><p class='mute'>Run {e(latest.get('run_id'))}</p><div class='card'><table><tr><th>Website</th>"
            f"<th>Account</th><th>City</th><th>Matched by</th></tr>{rows}</table></div>")
    return page("Confirmed matches", body)


def runs_view():
    state = store.load()
    rows = "".join(f"<tr><td>{e(r['run_id'])}</td><td>{e(r.get('locations'))}</td><td>{e(r.get('accounts'))}</td>"
                   f"<td>{e(json.dumps(r.get('counts')))}</td></tr>" for r in reversed(state.get("runs", [])))
    return page("Runs", f"<h1>Pipeline runs</h1><div class='card'><table><tr><th>Run</th><th>Locations</th>"
                        f"<th>Accounts</th><th>Queue changes</th></tr>{rows}</table></div>")


# --------------------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def _send(self, body, code=200):
        data = body.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass  # the browser left (refresh / second click); the work itself already finished

    def _redirect(self, url):
        try:
            self.send_response(303)
            self.send_header("Location", url)
            self.end_headers()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    def _back(self, pid, ok, msg):
        return self._redirect(f"/p/{pid}?" + urllib.parse.urlencode({"msg": msg, "ok": "1" if ok else "0"}))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/":
            return self._send(queue_view(q.get("status", ["pending"])[0], q.get("group", ["facility"])[0],
                                         q.get("msg", [None])[0], q.get("ok", ["1"])[0] == "1"))
        if u.path == "/activity":
            return self._send(activity_view(q.get("f", ["all"])[0]))
        if u.path == "/confirmed":
            return self._send(confirmed_view())
        if u.path == "/runs":
            return self._send(runs_view())
        if u.path.startswith("/p/"):
            body = detail_view(u.path[3:], q.get("msg", [None])[0], q.get("ok", ["1"])[0] == "1")
            return self._send(body) if body else self._send(page("Not found", "<h1>Not found</h1>"), 404)
        self._send(page("Not found", "<h1>Not found</h1>"), 404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        path = u.path

        if path == "/run":
            if not RUN_LOCK.acquire(blocking=False):
                return self._send(page("Run", "<h1>A run is already in progress</h1><p>Wait about a minute, then "
                                              "<a href='/runs'>check the Runs page</a> or <a href='/'>go to the queue</a>.</p>"))
            buf = io.StringIO()
            try:
                pipeline.run(log=lambda *a: buf.write(" ".join(str(x) for x in a) + "\n"))
                ok = True
            except SystemExit as ex:
                buf.write(f"\nStopped: {ex}")
                ok = False
            except Exception:
                buf.write("\n" + traceback.format_exc())
                ok = False
            finally:
                RUN_LOCK.release()
            return self._send(page("Run", f"<h1>Pipeline run {'finished' if ok else 'failed'}</h1><pre>{e(buf.getvalue())}</pre>"
                                          "<p><a href='/'>Go to the queue →</a></p>"))

        if path == "/push-all":
            results = push_all()
            good = sum(1 for _, ok, _ in results if ok)
            pushed, failed = '<span class="pill s-applied">Pushed</span>', '<span class="pill s-failed">Failed</span>'
            rows = "".join(f'<tr><td><a href="/p/{e(p["id"])}">{e(record_name(p))}</a></td><td>{issue_html(p)}</td>'
                           f'<td>{pushed if ok else failed}</td><td class="mute">{e(msg)}</td></tr>'
                           for p, ok, msg in results) if results else ""
            body = (f"<h1>Pushed {good} of {len(results)} to the CRM</h1>"
                    + (f'<div class="card"><table><tr><th>Record</th><th>Issue</th><th>Result</th><th></th></tr>{rows}</table></div>'
                       if results else "<p class='mute'>Nothing was waiting in Ready to push.</p>")
                    + "<p><a href='/?status=applied'>See everything pushed →</a> · <a href='/'>Back to the queue</a></p>")
            return self._send(page("Push", body))

        m = re.match(r"^/p/([^/]+)/(decide|unapprove|undo|push)$", path)
        if m:
            pid, action = m.groups()
            if action == "decide":
                ok, msg = decide(pid, form.get("action", [""])[0], form.get("comment", [""])[0].strip())
            elif action == "unapprove":
                ok, msg = reopen(pid, ("approved", "failed"), "Moved back to pending.")
            elif action == "undo":
                ok, msg = reopen(pid, ("rejected",), "Rejection undone. This item is pending again.")
            else:
                ok, msg = push(pid)
            return self._back(pid, ok, msg)
        self._send(page("Not found", "<h1>Not found</h1>"), 404)

    def log_message(self, fmt, *args):
        pass


def serve():
    srv = ThreadingHTTPServer((config.REVIEW_HOST, config.REVIEW_PORT), Handler)
    print(f"Review app running at http://{config.REVIEW_HOST}:{config.REVIEW_PORT}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
