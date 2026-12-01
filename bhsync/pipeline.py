"""One daily run: scrape -> pull CRM -> match -> merge proposals into the review queue. Never writes to the CRM."""
import collections
import datetime as dt
import json

from . import config, scraper, store
from .crm import CRM
from .matcher import KIND_LABELS, Matcher


def find_parent_id(accounts):
    want = config.PARENT_ACCOUNT_NAME.strip().lower()
    for a in accounts:
        if a.get("name", "").strip().lower() == want and not a.get("parent_id"):
            return a["account_id"]
    for a in accounts:
        n = a.get("name", "").lower()
        if "bellhaven" in n and "parent account" in n:
            return a["account_id"]
    raise SystemExit(f"Could not find the parent account '{config.PARENT_ACCOUNT_NAME}' in the CRM.")


def run(log=print, crm=None):
    crm = crm or CRM()
    started = dt.datetime.now(dt.timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ")
    log(f"Run {run_id}")

    log("1/4 Scraping website ...")
    site = scraper.crawl(log=log)
    locations = site["locations"]

    # Safety valve for unattended runs: a broken scrape must not turn into
    # "every Bellhaven account is gone from the website" proposals.
    prev = store.load().get("latest", {})
    prev_n = prev.get("location_count") or 0
    if not locations or (prev_n and len(locations) < 0.6 * prev_n):
        raise SystemExit(f"Scrape returned {len(locations)} locations (previous run: {prev_n}). "
                         "Aborting without proposing anything.")
    bad = [l["slug"] for l in locations if l.get("parse_warnings")]
    if bad:
        log(f"  ! parse warnings on: {', '.join(bad)}")

    log("2/4 Pulling CRM accounts ...")
    accounts = crm.list_accounts()
    parent_id = find_parent_id(accounts)
    log(f"  {len(accounts)} accounts; Bellhaven parent = {parent_id}")

    log("3/4 Matching ...")
    matcher = Matcher(accounts, parent_id, contacts_fn=crm.list_contacts, probe_fn=scraper.probe_slug,
                      today=started.date().isoformat())
    proposals, confirmed, info = matcher.run(locations)

    run_dir = config.RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "website.json").write_text(json.dumps(site, indent=2), encoding="utf-8")
    (run_dir / "crm_accounts.json").write_text(json.dumps(accounts, indent=2), encoding="utf-8")
    (run_dir / "proposals.json").write_text(json.dumps(proposals, indent=2), encoding="utf-8")

    log("4/4 Updating review queue ...")
    meta = {"run_id": run_id, "started": started.isoformat(), "locations": len(locations),
            "accounts": len(accounts), "parent_id": parent_id}
    counts = store.merge(proposals, meta)
    state = store.load()
    state["latest"] = {"run_id": run_id, "location_count": len(locations), "parent_id": parent_id,
                       "confirmed": confirmed, "info": info, "site_claims": site["listing_count_claims"],
                       "hidden_locations": [l["url"] for l in locations if not l.get("in_directory")]}
    store.save(state)

    by_kind = collections.Counter(p["kind"] for p in proposals)
    log(f"\n{len(locations)} website locations | {len(confirmed)} confirmed matches (no change needed)")
    for k, label in KIND_LABELS.items():
        if by_kind.get(k):
            log(f"  {by_kind[k]:>3}  {label}")
    for line in info:
        log(f"  FYI: {line}")
    log(f"\nQueue: {counts['new']} new, {counts['refreshed']} refreshed, "
        f"{counts['skipped_already_decided']} skipped (already decided), {counts['superseded']} superseded")
    return counts
