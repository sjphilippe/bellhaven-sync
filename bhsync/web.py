"""Tiny stdlib HTTP helper with retries (no third-party packages needed)."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

USER_AGENT = "bellhaven-sync/1.0 (CRM hygiene pipeline)"


class HTTPError(Exception):
    def __init__(self, status, url, body):
        super().__init__(f"HTTP {status} for {url}: {body[:300]}")
        self.status = status
        self.url = url
        self.body = body


def request(method, url, *, headers=None, params=None, json_body=None, retries=3):
    """Returns (status, text). Raises HTTPError for 4xx/5xx after retries on 5xx/network errors."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    data = None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    hdrs.update(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    last_exc = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=config.REQUEST_TIMEOUT) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            if e.code >= 500 and attempt < retries - 1:
                last_exc = HTTPError(e.code, url, body)
                time.sleep(1.5 * (attempt + 1))
                continue
            raise HTTPError(e.code, url, body)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_exc = e
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise last_exc  # pragma: no cover
