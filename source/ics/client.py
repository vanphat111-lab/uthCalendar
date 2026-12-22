import hashlib
import json
import os
from urllib.parse import urlsplit

import requests

from . import config
from .errors import ICSError, ProtocolError, RateLimited, Unavailable


class Client:
    def __init__(self, external_id):
        self.user = str(external_id)
        self.base = config.api_url().rstrip("/")
        self.key = os.getenv("CALDERA_API_KEY")
        if not self.key or urlsplit(self.base).scheme not in ("https", "http"):
            raise ProtocolError("ics_unconfigured")

    def request(self, method, path, *, status=200, params=None, body=None):
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.request(
                    method, self.base + path, params=params, json=body, timeout=15, allow_redirects=False,
                    headers={"Authorization": f"Bearer {self.key}", "X-End-User-Id": self.user},
                )
        except requests.RequestException:
            raise Unavailable("caldera_unavailable") from None
        if response.status_code == 429:
            delay = response.headers.get("Retry-After", "")
            raise RateLimited("rate_limited", int(delay) if delay.isdigit() and len(delay) < 10 else None)
        if response.status_code >= 500:
            raise Unavailable("caldera_unavailable")
        if response.status_code not in (status if isinstance(status, tuple) else (status,)):
            raise ICSError(f"caldera_http_{response.status_code}")
        try:
            result = response.json()
        except ValueError:
            raise ProtocolError("invalid_response") from None
        if not isinstance(result, dict):
            raise ProtocolError("invalid_response")
        return result

    def batch(self, changes):
        changes = sorted(changes, key=lambda change: change["uid"])
        digest = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()
        receipt = self.request("PUT", f"/v1/sync/sources/uth/batches/{digest}",
                               status=202, body={"changes": changes})
        if receipt.get("batch_id") != digest:
            raise ProtocolError("invalid_receipt")


def upsert_change(row):
    properties = row["component"]["component"][1]
    props = {item[0]: item[3] for item in properties}
    event = {"title": props["summary"]}
    for name, _, kind, value, *_ in properties:
        if name in ("dtstart", "dtend"):
            field = "start" if name == "dtstart" else "end"
            event[field] = {"date": value} if kind == "date" else {
                "dateTime": value, "timeZone": "Asia/Ho_Chi_Minh",
            }
    for name, field in (("color", "color"), ("description", "description"), ("url", "sourceUrl")):
        if name in props:
            event[field] = props[name]
    if "location" in props:
        event["location"] = {"displayName": props["location"][:500]}
    if "transp" in props:
        event["transparency"] = props["transp"].lower()
    return {"operation": "upsert", "uid": str(row["uid"]), "version": row["version"], "event": event}
