"""Client for the UTH Android schedule API."""

import time
from email.utils import parsedate_to_datetime
from uuid import UUID, uuid5

import requests

import utils


BASE_URL = "https://portal-publicapp.ut.edu.vn/api/v1"
USER_AGENT = "okhttp/4.12.0"
CAPTCHA = "eweqweqweqweq"   # hardcoded từ Constants.CAPTCHA trong APK
OTP_REQUIRED = "UTH yêu cầu xác thực OTP..."
CHALLENGE = "Portal yêu cầu xác minh bảo mật..."
UNAVAILABLE = "Không thể kết nối đến dịch vụ đăng nhập Portal..."
LIMITED = "Portal đang giới hạn yêu cầu..."
INVALID = "Sai thông tin đăng nhập Portal."
UNEXPECTED = "Portal chưa cấp phiên đăng nhập có thể sử dụng."
DEVICE_NAMESPACE = UUID("63df41e2-3003-4f4b-b464-43046afb672e")


def _request(method, path, *, headers=None, **kwargs):
    return utils.safeRequest(
        method,
        f"{BASE_URL}/{path}",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})},
        session_factory=requests.Session,
        retries=1,
        retry_on_rate_limit=False,
        silent=False,
        allow_redirects=False,
        **kwargs,
    )


def is_challenge(response):
    return response.headers.get("cf-mitigated", "").lower() == "challenge"


def is_json(response):
    ct = response.headers.get("content-type", "").lower()
    return "json" in ct


def retry_delay(value):
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        try:
            return max(1, int(parsedate_to_datetime(value).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError):
            return 300


def login(chat_id, user, password):
    device_id = uuid5(DEVICE_NAMESPACE, f"{chat_id}:{user.casefold()}")
    response = _request(
        "POST",
        "user/login",
        params={"g-recaptcha-response": CAPTCHA},   # ← FIX 1: THÊM PARAM
        json={
            "username": user,
            "password": password,
            "deviceId": str(device_id),
            "deviceModel": "2412DPC0AG",
            "deviceName": "onyx",
            "deviceVersion": "15",
            "platform": "Android",
            "versionApp": "2.0.26",
            "lang": "vi",
            "lat": 0.0,
            "long": 0.0,
            "fcmToken": "",
        },
    )
    if response is None or response.status_code >= 500:
        return None, UNAVAILABLE, None
    if response.status_code == 429:
        return None, LIMITED, response.headers.get("Retry-After")

    # FIX 2: phân biệt 403 JSON (server logic) vs 403 HTML (challenge)
    if response.status_code == 403:
        if is_challenge(response):
            return None, CHALLENGE, None
        # 403 JSON — có thể thiếu field payload
        try:
            data = response.json()
            msg = data.get("message", "") if isinstance(data, dict) else ""
        except ValueError:
            msg = ""
        print(f"[login] 403 JSON: {msg}")
        return None, f"403: {msg or 'payload không hợp lệ'}", None

    # FIX 3: kiểm tra content-type trước khi parse JSON
    if not is_json(response):
        print(f"[login] Non-JSON response: content-type={response.headers.get('content-type')}, "
              f"body={response.text[:200]}")
        return None, UNEXPECTED, None

    try:
        data = response.json()
    except ValueError:
        return None, UNEXPECTED, None
    if not isinstance(data, dict):
        return None, UNEXPECTED, None

    status = data.get("status")
    if status == 429:
        return None, LIMITED, response.headers.get("Retry-After")

    if response.status_code == 200 and data.get("success") is True:
        token = data.get("token")
        if not token:
            return None, OTP_REQUIRED, None
        if status in (None, 200) and isinstance(token, str):
            return token, "Thành công", None

    message = str(data.get("message") or "").casefold()
    if response.status_code in (200, 400, 401) and any(
        t in message for t in ("sai thông tin đăng nhập", "sai mật khẩu", "invalid credentials")
    ):
        return None, INVALID, None
    return None, UNEXPECTED, None


def schedule(token, date, *, daily):
    path = "lichhoc/ngay" if daily else "lichhoc/tuan"
    return _request(
        "GET", path,
        params={"date": date},
        headers={"Authorization": f"Bearer {token}"},
    )


def monthly_schedule(token, month_start):
    return _request(
        "GET", "lichhoc/thang",
        params={"date": month_start},
        headers={"Authorization": f"Bearer {token}"},
    )
