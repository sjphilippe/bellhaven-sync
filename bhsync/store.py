"""Proposal state, kept in one JSON file so it is easy to read, diff and back up.

Re-run safety: every proposal has a stable `key` built from what it would change.
Once a key is decided (approved/waiting to push, pushed, or rejected) the pipeline never proposes it again.
Pending proposals are refreshed in place (same id), and pending proposals that a
new run no longer produces are marked `superseded`.
"""
import datetime as dt
import json
import os
import tempfile
import threading

from . import config

_LOCK = threading.Lock()
DECIDED = {"applied", "rejected", "approved"}  # approved = waiting in Ready to push


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def load():
    if not config.PROPOSALS_FILE.exists():
        return {"proposals": {}, "runs": []}
    with open(config.PROPOSALS_FILE, encoding="utf-8") as f:
        return json.load(f)


def save(state):
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=config.STATE_DIR, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)
    os.replace(tmp, config.PROPOSALS_FILE)


def merge(new_proposals, run_meta):
    """Fold a run's proposals into state. Returns counts for the run log."""
    with _LOCK:
        state = load()
        props = state["proposals"]
        by_key = {p["key"]: p for p in props.values()}
        counts = {"new": 0, "refreshed": 0, "skipped_already_decided": 0, "superseded": 0}
        produced = set()
        for p in new_proposals:
            produced.add(p["key"])
            old = by_key.get(p["key"])
            if old and old["status"] in DECIDED:
                counts["skipped_already_decided"] += 1
                continue
            if old:
                keep = {k: old[k] for k in ("id", "status", "created_at", "decision", "result") if k in old}
                old.clear()
                old.update(p, **keep)
                old["status"] = "pending" if keep["status"] == "superseded" else keep["status"]
                old["last_seen_run"] = run_meta["run_id"]
                counts["refreshed"] += 1
            else:
                p.update(status="pending", created_at=now(), last_seen_run=run_meta["run_id"])
                props[p["id"]] = p
                counts["new"] += 1
        for p in props.values():
            if p["status"] == "pending" and p["key"] not in produced:
                p["status"] = "superseded"
                p["superseded_at"] = now()
                counts["superseded"] += 1
        state["runs"].append(dict(run_meta, counts=counts))
        state["runs"] = state["runs"][-60:]
        save(state)
        return counts


def get(pid):
    return load()["proposals"].get(pid)


def update(pid, **fields):
    with _LOCK:
        state = load()
        state["proposals"][pid].update(fields)
        save(state)
        return state["proposals"][pid]
