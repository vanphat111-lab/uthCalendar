"""Run with Python directly. Pass --check-live to probe the public login page."""

from contextlib import nullcontext
import http.client
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


PORTAL_HOST = "portal.ut.edu.vn"
SOURCE = Path(__file__).resolve().parents[1] / "source"
sys.path.insert(0, str(SOURCE))

import portalAuth


def check_live():
    # HTTPSConnection opens a direct connection and does not read proxy settings.
    connection = http.client.HTTPSConnection(PORTAL_HOST, timeout=10)
    try:
        connection.request("GET", "/login")
        response = connection.getresponse()
        print(f"Direct HTTPS GET /login: HTTP {response.status}")
        if response.getheader("cf-mitigated", "").lower() == "challenge":
            print("Cloudflare returned a challenge.")
            return 1
        return 0 if 200 <= response.status < 300 else 1
    except (OSError, http.client.HTTPException) as error:
        print(f"Direct HTTPS request failed: {error}", file=sys.stderr)
        return 1
    finally:
        connection.close()


class PortalScheduleTest(unittest.TestCase):
    def setUp(self):
        self.utils = Mock()
        self.cache = Mock()
        self.cache.getSession.return_value = "cached-token"
        self.cache.redisClient.get.return_value = None
        self.cache.redisClient.lock.return_value = nullcontext()
        spec = importlib.util.spec_from_file_location("portal_under_test", SOURCE / "portalService.py")
        self.portal = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, database=Mock(), utils=self.utils, redisManager=self.cache):
            spec.loader.exec_module(self.portal)

    def get_schedule(self):
        return self.portal.get_classes_by_week(1, "test-user", "test-password", "06/12/2026")

    def test_fetches_schedule_with_legacy_cached_token(self):
        classes = [{"ngayBatDauHoc": "06/12/2026"}]
        self.utils.safeRequest.return_value = Mock(status_code=200, json=lambda: {"body": classes})
        with patch.object(portalAuth, "request_login") as login:
            self.assertEqual(self.get_schedule(), (classes, None))
            login.assert_not_called()
        self.utils.safeRequest.assert_called_once_with(
            "GET",
            "https://portal.ut.edu.vn/api/v1/lichhoc/lichTuan?date=2026-12-06",
            headers={"authorization": "Bearer cached-token", "Referer": "https://portal.ut.edu.vn/calendar"},
            allow_redirects=False,
        )

    def test_reports_html_response_as_invalid(self):
        self.utils.safeRequest.return_value = Mock(status_code=200, json=Mock(side_effect=ValueError("not JSON")))
        self.assertEqual(self.get_schedule(), (False, "Dữ liệu lịch học Portal không hợp lệ."))

    def test_refreshes_expired_token_when_fetching_schedule(self):
        token = "header.eyJleHAiOjQxMDI0NDQ4MDB9.signature"
        self.utils.encryptData.return_value = "encrypted-token"
        classes = [{"ngayBatDauHoc": "06/12/2026"}]
        self.utils.safeRequest.side_effect = [
            Mock(status_code=401),
            Mock(status_code=200, json=lambda: {"body": classes}),
        ]
        with patch.object(portalAuth, "request_login", return_value={"state": "TOKEN", "token": token}) as login:
            self.assertEqual(self.get_schedule(), (classes, None))
            login.assert_called_once_with("test-user", "test-password")
        self.cache.deleteSession.assert_called_once_with(1, "portal")
        self.cache.saveSession.assert_called_once_with(1, "portal", {"encrypted_token": "encrypted-token"}, expire=7200)
        sent_tokens = [call.kwargs["headers"]["authorization"] for call in self.utils.safeRequest.call_args_list]
        self.assertEqual(sent_tokens, ["Bearer cached-token", f"Bearer {token}"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-live"]:
        sys.exit(check_live())
    unittest.main()
