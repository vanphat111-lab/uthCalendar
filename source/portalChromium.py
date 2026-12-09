"""Internal worker for the official UTH Portal browser login (Patchright).

Logic lấy token giống hệt tools/get_token.py:
goto -> wait input text -> fill -> wait 5s -> click "ĐĂNG NHẬP"
-> poll localStorage['account'] mỗi 1s tối đa 20s -> strip.
"""

import json
import logging
import os
from time import sleep
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore

from cryptography.fernet import Fernet, InvalidToken
from patchright.sync_api import Error, sync_playwright


LOGGER = logging.getLogger(__name__)
HEADLESS = os.getenv("PORTAL_BROWSER_HEADLESS", "true").lower() != "false"
PORTAL_URL = "https://portal.ut.edu.vn/"
PROXY_ERRORS = (
    "ERR_PROXY_CONNECTION_FAILED",
    "ERR_SOCKS_CONNECTION_FAILED",
    "ERR_TUNNEL_CONNECTION_FAILED",
)


def proxy_failed(error):
    return any(code in str(error) for code in PROXY_ERRORS)


def browser_login(user, password, timeout_seconds=20):
    """Y hệt fetch_portal_token() trong tools/get_token.py, chỉ đổi async->sync."""
    routes = [route.strip() for route in os.getenv("PORTAL_BROWSER_PROXIES", "").split(",") if route.strip()]
    primary, *fallback = (routes or [None])[:2]
    with sync_playwright() as playwright:
        for proxy in (primary, *fallback):
            options = {"proxy": {"server": proxy}} if proxy else {}
            browser = playwright.chromium.launch(headless=HEADLESS, **options)
            try:
                context = browser.new_context()
                page = context.new_page()

                try:
                    page.goto(PORTAL_URL, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_selector('input[type="text"]', timeout=15000)
                    page.fill('input[type="text"]', user)
                    page.fill('input[type="password"]', password)
                    page.wait_for_timeout(5000)
                    page.click('button:has-text("ĐĂNG NHẬP")')

                    raw_token = None
                    for _ in range(timeout_seconds):
                        page.wait_for_timeout(1000)
                        raw_token = page.evaluate("() => localStorage.getItem('account')")
                        if raw_token:
                            break

                    if not raw_token:
                        return {"state": "UNAVAILABLE"}

                    token = str(raw_token).strip().strip('"')
                    return {"state": "TOKEN", "token": token}
                except Error as exc:
                    if proxy and proxy_failed(exc):
                        LOGGER.warning("Portal login proxy connection failed")
                        continue
                    LOGGER.warning("Portal login failed: %s", type(exc).__name__)
                    return {"state": "UNAVAILABLE"}
            finally:
                if not HEADLESS:
                    sleep(3)
                browser.close()
    return {"state": "UNAVAILABLE"}


class LoginHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/login":
            self.send_error(404)
            return
        self.connection.settimeout(5)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError
            body = self.rfile.read(length)
            credentials = json.loads(self.server.cipher.decrypt(body, ttl=60))
            user, password = credentials["user"], credentials["password"]
            if not isinstance(user, str) or not isinstance(password, str) or not user or not password:
                raise ValueError
        except (InvalidToken, ValueError, KeyError, TypeError, OSError):
            LOGGER.warning("Portal login worker rejected the internal request")
            self.send_error(400)
            return

        result = {"state": "UNAVAILABLE"}
        if self.server.slots.acquire(blocking=False):
            LOGGER.info("Portal login worker accepted a request")
            try:
                result = browser_login(user, password)
            except (Error, OSError) as exc:
                LOGGER.warning("Portal browser operation failed: %s", type(exc).__name__)
            finally:
                self.server.slots.release()
        else:
            LOGGER.warning("Portal login worker has no free browser slot")

        LOGGER.info("Portal login worker completed state=%s", result["state"])
        payload = self.server.cipher.encrypt(json.dumps(result).encode())
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    server = ThreadingHTTPServer(("0.0.0.0", 8080), LoginHandler)
    server.cipher = Fernet(os.environ["ENCRYPTION_KEY"].encode())
    server.slots = BoundedSemaphore(2 if HEADLESS else 1)
    LOGGER.info("Portal Chromium worker listening on port 8080, headless=%s, engine=patchright", HEADLESS)
    server.serve_forever()