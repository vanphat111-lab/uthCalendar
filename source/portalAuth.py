"""Private client for the Portal Chromium worker."""

import json
import logging
import os
import time
from email.utils import parsedate_to_datetime
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from cryptography.fernet import Fernet, InvalidToken


LOGGER = logging.getLogger(__name__)
FORM_UNAVAILABLE = "Không tìm thấy form đăng nhập trên Portal UTH."
CHALLENGE = "Portal yêu cầu xác minh bảo mật qua luồng do UTH hỗ trợ."
UNAVAILABLE = "Không thể kết nối đến dịch vụ đăng nhập Portal. Vui lòng thử lại sau."
LIMITED = "Portal đang giới hạn yêu cầu. Vui lòng thử lại sau."
INVALID = "Sai thông tin đăng nhập Portal."
UNEXPECTED = "Portal chưa cấp phiên đăng nhập có thể sử dụng."


def request_login(user, password):
    endpoint = os.getenv("PORTAL_AUTH_WORKER_URL", "http://portal_auth:8080/login")
    key = os.getenv("ENCRYPTION_KEY")
    if not key:
        return {"state": "UNAVAILABLE"}

    try:
        cipher = Fernet(key.encode())
        body = cipher.encrypt(json.dumps({"user": user, "password": password}).encode())
        request = Request(endpoint, data=body, headers={"Content-Type": "application/octet-stream"})
        with build_opener(ProxyHandler({})).open(request, timeout=55) as response:
            return json.loads(cipher.decrypt(response.read(1_000_000), ttl=75))
    except (URLError, OSError, InvalidToken, ValueError) as exc:
        LOGGER.warning("Portal login worker request failed: %s", type(exc).__name__)
        return {"state": "UNAVAILABLE"}


def read_login(response):
    """Return the bearer token and a message safe to display."""
    state = response.get("state")
    if state == "CHALLENGE_REQUIRED":
        return None, CHALLENGE
    if state == "FORM_UNAVAILABLE":
        return None, FORM_UNAVAILABLE
    if state == "UNAVAILABLE":
        return None, UNAVAILABLE
    if state == "INVALID_CREDENTIALS":
        return None, INVALID

    # Luồng mới giống PR #24: worker đọc token thẳng từ localStorage['account']
    if state == "TOKEN":
        token = response.get("token")
        if isinstance(token, str) and token:
            return token, "Thành công"
        return None, UNEXPECTED

    # Fallback luồng cũ (parse JSON body /api/v1/user/login) — giữ để tương thích
    status = response.get("status")
    if status == 429:
        return None, LIMITED
    if isinstance(status, int) and status >= 500:
        return None, UNAVAILABLE

    try:
        data = json.loads(response.get("body", ""))
    except (TypeError, ValueError):
        return None, UNEXPECTED
    if not isinstance(data, dict):
        return None, UNEXPECTED

    if data.get("status") == 2004:
        return None, CHALLENGE
    message = str(data.get("message") or "").lower()
    if (
        status in (200, 400, 401)
        and any(text in message for text in ("sai thông tin đăng nhập", "sai mật khẩu", "invalid credentials"))
    ):
        return None, INVALID
    token = data.get("token")
    if status == 200 and data.get("success") is True and isinstance(token, str) and token:
        return token, "Thành công"
    return None, UNEXPECTED


def retry_delay(value):
    """Honor Retry-After seconds or HTTP date, with a default for missing headers."""
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        try:
            return max(1, int(parsedate_to_datetime(value).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError):
            return 300
