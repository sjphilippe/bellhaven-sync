"""Client for the CRM sandbox API."""
import json

from . import config
from .web import HTTPError, request


def _unwrap(payload):
    """API responses may or may not wrap the record in {"data": ...}."""
    if isinstance(payload, dict) and "data" in payload and isinstance(payload["data"], dict):
        return payload["data"]
    return payload


class CRM:
    def __init__(self, token=None, api_url=None):
        self.api = (api_url or config.API_URL).rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {token or config.api_token()}",
            "Accept": "application/json",
        }

    def _call(self, method, path, params=None, body=None):
        status, text = request(
            method, self.api + path, headers=self.headers, params=params, json_body=body
        )
        return json.loads(text) if text else {}

    # ---- accounts -------------------------------------------------------
    def list_accounts(self, **filters):
        """All accounts, following pagination until `total` is reached."""
        out, page = [], 1
        while True:
            params = dict(filters, page=page, page_size=50)
            payload = self._call("GET", "/accounts", params=params)
            rows = payload.get("data", [])
            out.extend(rows)
            total = payload.get("total", len(out))
            if not rows or len(out) >= total:
                return out
            page += 1

    def get_account(self, account_id):
        return _unwrap(self._call("GET", f"/accounts/{account_id}"))

    def update_account(self, account_id, fields):
        return _unwrap(self._call("PATCH", f"/accounts/{account_id}", body=fields))

    def create_account(self, fields):
        return _unwrap(self._call("POST", "/accounts", body=fields))

    # ---- contacts -------------------------------------------------------
    def list_contacts(self, account_id):
        out, page = [], 1
        while True:
            payload = self._call(
                "GET", "/contacts", params={"account_id": account_id, "page": page, "page_size": 50}
            )
            rows = payload.get("data", [])
            out.extend(rows)
            if not rows or len(out) >= payload.get("total", len(out)):
                return out
            page += 1

    def me(self):
        return self._call("GET", "/me")


def new_account_id(created):
    """Pull the id out of a create response regardless of its exact shape."""
    for key in ("account_id", "id"):
        if isinstance(created, dict) and created.get(key):
            return created[key]
    raise ValueError(f"Could not find the new account id in the create response: {created!r}")


__all__ = ["CRM", "HTTPError", "new_account_id"]
