"""Runtime configuration. Everything can be overridden with environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SITE_URL = os.environ.get(
    "BELLHAVEN_SITE_URL", "https://analyst-assessment-production.up.railway.app"
).rstrip("/")
API_URL = os.environ.get("BELLHAVEN_API_URL", SITE_URL + "/api/v1").rstrip("/")

# Name of the parent company account in the CRM. Its id is looked up at runtime.
PARENT_ACCOUNT_NAME = os.environ.get(
    "BELLHAVEN_PARENT_NAME", "Bellhaven Senior Living (Parent Account)"
)

STATE_DIR = Path(os.environ.get("BELLHAVEN_STATE_DIR", ROOT / "state"))
PROPOSALS_FILE = STATE_DIR / "proposals.json"
RUNS_DIR = STATE_DIR / "runs"

REVIEW_HOST = os.environ.get("BELLHAVEN_REVIEW_HOST", "127.0.0.1")
REVIEW_PORT = int(os.environ.get("BELLHAVEN_REVIEW_PORT", "8000"))

# Polite crawling
REQUEST_TIMEOUT = 30
CRAWL_DELAY_SECONDS = float(os.environ.get("BELLHAVEN_CRAWL_DELAY", "0.2"))
MAX_CRAWL_PAGES = 200


def api_token() -> str:
    """Token comes from the BELLHAVEN_TOKEN env var, or a local token.txt (git-ignored)."""
    tok = os.environ.get("BELLHAVEN_TOKEN", "").strip()
    if tok:
        return tok
    f = ROOT / "token.txt"
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    raise SystemExit(
        "No API token found. Set BELLHAVEN_TOKEN or put the token in token.txt "
        "next to bellhaven.py."
    )


def crm_browser_template():
    """Address of any one account in the CRM browser, pasted into crm_browser.txt (git-ignored,
    because the address may contain your token). The app swaps in each account's id."""
    tpl = os.environ.get("BELLHAVEN_CRM_BROWSER_URL", "").strip()
    f = ROOT / "crm_browser.txt"
    if not tpl and f.exists():
        lines = [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
        tpl = lines[0] if lines else ""
    return tpl or None
