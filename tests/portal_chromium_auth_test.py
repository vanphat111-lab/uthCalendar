import base64
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import sys
import time
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[1] / "source"
sys.path.insert(0, str(SOURCE))
import portalAuth


class PortalChromiumAuthTest(unittest.TestCase):
    def setUp(self):
        self.utils = Mock()
        self.cache = Mock()
        self.cache.getSession.return_value = None
        self.cache.redisClient.get.return_value = None
        self.cache.redisClient.lock.return_value = nullcontext()
        self.db = Mock()
        redis_errors = ModuleType("redis.exceptions")
        redis_errors.RedisError = type("RedisError", (Exception,), {})
        spec = importlib.util.spec_from_file_location("portal_under_test", SOURCE / "portalService.py")
        self.portal = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, database=self.db, utils=self.utils, redisManager=self.cache,
                        **{"redis.exceptions": redis_errors}):
            spec.loader.exec_module(self.portal)

    def token(self, seconds):
        payload = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + seconds}).encode())
        return "header." + payload.decode().rstrip("=") + ".signature"

    def test_verified_login_does_not_fetch_the_schedule(self):
        token = self.token(300)
        with patch.object(portalAuth, "request_login", return_value={"state": "TOKEN", "token": token}) as login:
            self.assertEqual(self.portal.verifyUthCredentials("student", "password"), (True, "Thành công"))
            login.assert_called_once_with("student", "password")
        self.utils.safeRequest.assert_not_called()

    def test_cooldown_and_invalid_credentials_use_distinct_results(self):
        self.assertEqual(portalAuth.read_login({"status": 429}), (None, portalAuth.LIMITED))
        raw = {"status": 200, "body": '{"success":false,"message":"Sai mật khẩu"}'}
        self.assertEqual(portalAuth.read_login(raw), (None, portalAuth.INVALID))
        self.assertEqual(portalAuth.read_login({"status": 403, "body": ""}), (None, portalAuth.UNEXPECTED))
        self.assertEqual(portalAuth.retry_delay("120"), 120)

    def test_does_not_use_token_from_otp_response(self):
        raw = {"status": 200, "body": '{"success":true,"status":2004,"token":"temporary"}'}
        self.assertEqual(portalAuth.read_login(raw), (None, portalAuth.CHALLENGE))

    def test_repeated_401_invalidates_the_refreshed_token(self):
        denied = Mock(status_code=401, json=lambda: {})
        with patch.object(self.portal, "_session", side_effect=[("old", None), ("new", None)]), patch.object(
            self.portal, "_schedule_request", return_value=denied,
        ), patch.object(self.portal, "_invalidate_token") as invalidate:
            self.assertEqual(
                self.portal.get_classes_by_week(1, "student", "password", "07/12/2026"),
                (False, portalAuth.UNEXPECTED),
            )
            invalidate.assert_called_once_with(1, "new")

    def test_expired_token_is_invalid_and_ttl_does_not_exceed_expiration(self):
        self.assertEqual(self.portal._token_ttl(self.token(-1)), 0)
        self.assertGreater(self.portal._token_ttl(self.token(30)), 0)
        self.assertLessEqual(self.portal._token_ttl(self.token(30)), 30)
        self.assertEqual(self.portal._token_ttl("invalid"), 0)

    def test_refreshes_once_when_schedule_returns_401(self):
        with patch.object(self.portal, "_session", side_effect=[("old", None), ("new", None)]) as session, patch.object(
            self.portal, "_schedule_request", side_effect=[Mock(status_code=401), Mock(status_code=200, json=lambda: {"body": []})]
        ) as api:
            self.assertEqual(self.portal.get_classes_by_week(1, "student", "password", "07/12/2026"), ([], None))
            self.assertEqual(session.call_args.kwargs, {"rejected": "old"})
            self.assertEqual([call.args[0] for call in api.call_args_list], ["old", "new"])

    def test_cached_challenge_stops_automatic_login(self):
        self.cache.redisClient.get.return_value = portalAuth.CHALLENGE
        with patch.object(portalAuth, "request_login") as login:
            self.assertEqual(self.portal._session(1, "student", "password"), (None, portalAuth.CHALLENGE))
            login.assert_not_called()


if __name__ == "__main__":
    unittest.main()
