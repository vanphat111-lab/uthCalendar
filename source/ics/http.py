from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import os
from urllib.parse import urlsplit

import requests

from .errors import ProtocolError, Unavailable, management_error


MAX_REVISION = 9007199254740991


@dataclass(frozen=True)
class Response:
    data: dict = field(repr=False)
    revision: int | None


def retry_after_seconds(value):
    if not value:
        return None
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, int((parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            return None


class Transport:
    def __init__(self, base_url, producer_key, timeout):
        try:
            parsed = urlsplit(base_url)
            valid = (parsed.scheme in ("http", "https") and parsed.hostname
                     and not parsed.username and not parsed.password
                     and parsed.path in ("", "/") and not parsed.query and not parsed.fragment)
            timeout = float(timeout)
            if not valid or not producer_key or not 0 < timeout <= 30:
                raise ValueError
        except (ValueError, TypeError):
            raise ProtocolError("ics_config_invalid") from None
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({
            "Authorization": f"Bearer {producer_key}",
            "Accept": "application/json, application/problem+json",
        })

    def close(self):
        self.session.close()

    def request(self, method, path, *, status, revision=None, scoped=True, body=None, params=None):
        headers = {}
        if revision is not None:
            if type(revision) is not int or not 1 <= revision <= MAX_REVISION:
                raise ProtocolError("invalid_local_revision")
            headers["If-Calendar-Revision"] = str(revision)
        try:
            with self.session.request(
                method, self.base_url + path, headers=headers, params=params,
                json=body, timeout=self.timeout, allow_redirects=False,
            ) as response:
                return self._decode(response, status, scoped)
        except requests.RequestException:
            raise Unavailable("ics_transport_unavailable") from None

    @staticmethod
    def _decode(response, status, scoped):
        if response.status_code != status:
            try:
                problem = response.json()
            except ValueError:
                problem = {}
            code = problem.get("code") if isinstance(problem, dict) else None
            raise management_error(
                response.status_code, code, retry_after_seconds(response.headers.get("Retry-After")),
            )
        revision = None
        if scoped:
            raw = response.headers.get("Calendar-Revision", "")
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 16:
                raise ProtocolError("invalid_response_revision")
            revision = int(raw)
            if not 1 <= revision <= MAX_REVISION or raw != str(revision):
                raise ProtocolError("invalid_response_revision")
        if status == 204:
            return Response({}, revision)
        try:
            data = response.json()
        except ValueError:
            raise ProtocolError("invalid_response_body") from None
        if not isinstance(data, dict):
            raise ProtocolError("invalid_response_body")
        if scoped and "revision" in data and (
            type(data["revision"]) is not int or data["revision"] != revision
        ):
            raise ProtocolError("invalid_response_revision")
        return Response(data, revision)


_transport = None
_pid = None


def get_transport():
    global _transport, _pid
    pid = os.getpid()
    if _transport is None or _pid != pid:
        from .config import api_url

        if _transport is not None:
            _transport.close()
        _transport = Transport(api_url(), os.getenv("ICS_PRODUCER_KEY"), os.getenv("ICS_REQUEST_TIMEOUT", "15"))
        _pid = pid
    return _transport
