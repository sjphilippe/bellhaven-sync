# Bellhaven website → CRM sync

A daily pipeline that keeps Bellhaven Senior Living's facility accounts in the CRM in line with its website. It:

1. **Scrapes** every community from the website (name, address, city, state, ZIP, care offerings, administrator, phone).
2. **Matches** each one to the CRM and classifies it: confident match, needs a fix, missing from the CRM, duplicate, or a Bellhaven account that is no longer on the website. Before any parent change it applies the billing CHOW SOP.
3. **Queues proposals** in a local review app with the evidence for each one. **Nothing is written to the CRM until a reviewer clicks Approve.**
4. **Runs daily** and is **safe to re-run**: anything already approved or rejected is never proposed again.

It uses only the Python standard library (Python 3.8+), so there is nothing to `pip install`.

See **[WRITEUP.md](WRITEUP.md)** for the matching rules and the reasoning behind each decision.

## Run it

```bash
# 1. Give it the API token (or put the token alone in a file called token.txt next to bellhaven.py)
export BELLHAVEN_TOKEN=your-token                 # macOS / Linux
$env:BELLHAVEN_TOKEN="your-token"                 # Windows PowerShell

# 2. Scrape + match + build the review queue (read-only against the CRM)
python bellhaven.py run

# 3. Review: open http://127.0.0.1:8000
python bellhaven.py serve

# Queue counts at any time
python bellhaven.py status
```

The review app also has a **Run pipeline now** button.

## Layout

| Path | What it is |
|---|---|
| `bhsync/scraper.py` | Same-site crawl (directory pages, homepage and about page), detail-page parser, slug probe |
| `bhsync/crm.py` | CRM API client (pagination, create, update, contacts) |
| `bhsync/normalize.py` | Address, name, phone and care-type normalisation |
| `bhsync/matcher.py` | Matching, survivor selection, CHOW SOP, and proposal building |
| `bhsync/store.py` | Proposal state (`state/proposals.json`) and the re-run safety logic |
| `bhsync/executor.py` | Applies one approved proposal: precondition check, then API calls, then read-back |
| `bhsync/review_app.py` | Local review UI |
| `bhsync/pipeline.py` | One daily run |
| `.github/workflows/daily-sync.yml`, `crontab.txt` | Schedule configuration |
| `tests/` | Mock website + CRM built from a real export of the sandbox accounts; end-to-end and parser tests |

## Tests

```bash
python tests/test_parser.py
python tests/test_end_to_end.py   # run, approve, re-run (expects 0 new proposals), then check the CRM end state
```
