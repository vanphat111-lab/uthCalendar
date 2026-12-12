import base64
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[1] / "source"
sys.path.insert(0, str(SOURCE))

import uthMobile
import warpManager


def response(status, body=None, headers=None):
    headers = {"content-type": "application/json", **(headers or {})}
    return Mock(status_code=status, headers=headers, json=Mock(return_value=body))


def token_with_expiration(seconds):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": int(time.time()) + seconds}).encode()).decode()
    return f"header.{payload}.signature"


class UthMobileTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", clear=True))
        self.db = Mock()
        self.cache = Mock()
        self.cache.getSession.return_value = None
        self.cache.redisClient.get.return_value = None
        self.cache.redisClient.lock.return_value = nullcontext()
        self.utils = Mock()
        self.utils.getWeatherByHour.return_value = None
        self.utils.decryptData.side_effect = lambda value: value.removeprefix("encrypted:")
        self.utils.encryptData.side_effect = lambda value: f"encrypted:{value}"
        self.db.getUserCredentials.return_value = {"uth_user": "student", "uth_pass": "password"}
        spec = importlib.util.spec_from_file_location("mobile_portal_under_test", SOURCE / "portalService.py")
        self.portal = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, database=self.db, redisManager=self.cache, utils=self.utils):
            spec.loader.exec_module(self.portal)
        self.proxy_url = "socks5://proxy.example.test:1080"
        self.proxy = self.enterContext(patch.object(warpManager, "warp_manager"))
        self.proxy.get_proxy.return_value = self.proxy_url
        self.transport = self.enterContext(patch.object(uthMobile.requests, "Session"))
        self.request = self.transport.return_value.__enter__.return_value.request
        self.token = token_with_expiration(86400)

    def save_cached_token(self):
        self.cache.getSession.return_value = {"encrypted_token": f"encrypted:{self.token}"}

    def test_registration_sends_stable_device_and_caches_mobile_jwt(self):
        self.request.return_value = response(200, {"success": True, "status": 200, "body": "sv", "token": self.token})
        self.assertTrue(self.portal.verifyAndSaveUser(17, "student", "password")[0])
        self.assertTrue(self.portal.verifyAndSaveUser(17, "student", "password")[0])
        self.assertTrue(self.portal.verifyAndSaveUser(18, "student", "password")[0])
        first, second, third = self.request.call_args_list
        self.assertTrue(all(
            call.args == ("POST", f"{uthMobile.BASE_URL}/user/login")
            for call in (first, second, third)
        ))
        self.assertEqual(
            first.kwargs["headers"],
            {"Accept": "application/json", "User-Agent": uthMobile.USER_AGENT, "Connection": "close"},
        )
        self.assertEqual(first.kwargs["proxies"], {"http": self.proxy_url, "https": self.proxy_url})
        self.assertFalse(first.kwargs["allow_redirects"])
        self.assertNotIn("impersonate", first.kwargs)
        device = first.kwargs["json"]
        self.assertEqual(device["platform"], "Android")
        self.assertEqual(device["deviceModel"], "2412DPC0AG")
        self.assertEqual(device["deviceName"], "onyx")
        self.assertEqual(device["deviceVersion"], "15")
        self.assertEqual(device["versionApp"], "2.0.26")
        self.assertEqual(device["deviceId"], second.kwargs["json"]["deviceId"])
        self.assertNotEqual(device["deviceId"], third.kwargs["json"]["deviceId"])
        cache_write = self.cache.saveSession.call_args_list[0]
        self.assertEqual(cache_write.args, (17, "portal-mobile", {"encrypted_token": f"encrypted:{self.token}"}))
        self.assertGreater(cache_write.kwargs["expire"], 7200)

    def test_daily_reminder_uses_mobile_schedule_and_real_hours(self):
        self.save_cached_token()
        self.request.return_value = response(200, {"success": True, "status": 200, "body": [
            {"tenMonHoc": "A & B", "tenPhong": "CS2", "tuGio": "06:45:00", "denGio": "09:15",
             "link": None, "giangVien": None},
        ]})
        message = self.portal.formatCalendarMessage(17, "09/12/2026", isAuto=True)
        self.assertIn("NHẮC LỊCH TỰ ĐỘNG", message)
        self.assertIn("06:45 - 09:15", message)
        self.assertIn("A &amp; B", message)
        self.utils.getWeatherByHour.assert_called_once_with("CS2", "06:45", "09/12/2026")
        self.cache.getSession.assert_called_once_with(17, "portal-mobile")
        self.request.assert_called_once()
        call = self.request.call_args
        self.assertEqual(call.args, ("GET", f"{uthMobile.BASE_URL}/lichhoc/ngay"))
        self.assertEqual(call.kwargs["params"], {"date": "2026-12-09"})
        self.assertEqual(call.kwargs["headers"]["Authorization"], f"Bearer {self.token}")
        self.assertEqual(call.kwargs["proxies"]["https"], self.proxy_url)

    def test_week_queries_monday_and_displays_periods(self):
        self.save_cached_token()
        self.request.return_value = response(200, {"success": True, "body": [
            {"tenMonHoc": "Cơ sở dữ liệu", "ngayBatDauHoc": "07/12/2026",
             "tuTiet": 7, "denTiet": 9, "isTamNgung": True},
        ]})
        message = self.portal.format_week_calendar_message(17, "09/12/2026")
        self.assertIn("Tiết 7–9", message)
        self.assertIn("Tạm ngưng", message)
        self.request.assert_called_once()
        call = self.request.call_args
        self.assertEqual(call.args, ("GET", f"{uthMobile.BASE_URL}/lichhoc/tuan"))
        self.assertEqual(call.kwargs["params"], {"date": "2026-12-07"})
        self.assertEqual(call.kwargs["headers"]["Authorization"], f"Bearer {self.token}")
        self.assertEqual(call.kwargs["proxies"]["https"], self.proxy_url)

    def test_week_uses_daily_times_only_for_unambiguous_class_matches(self):
        self.save_cached_token()
        first = {"maLopHocPhan": "A", "tuTiet": 1, "denTiet": 3}
        second = {"maLopHocPhan": "B", "tuTiet": 7, "denTiet": 9}
        self.request.side_effect = [
            response(200, {"success": True, "body": [
                {**first, "tenMonHoc": "Cơ sở dữ liệu", "ngayBatDauHoc": "07/12/2026"},
                {**second, "tenMonHoc": "Mạng máy tính", "ngayBatDauHoc": "07/12/2026"},
            ]}),
            response(200, {"success": True, "body": [
                {**first, "tuGio": "06:45"},
                {**second, "tuGio": "13:00"},
                {**second, "tuGio": "13:30"},
            ]}),
        ]
        message = self.portal.format_week_calendar_message(17, "09/12/2026")
        self.assertIn("<code>06:45</code>", message)
        self.assertIn("<code>Tiết 7–9</code>", message)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.request.call_args.args, ("GET", f"{uthMobile.BASE_URL}/lichhoc/ngay"))
        self.assertEqual(self.request.call_args.kwargs["params"], {"date": "2026-12-07"})

    def test_week_still_displays_when_daily_lookup_fails(self):
        self.save_cached_token()
        self.request.side_effect = [
            response(200, {"success": True, "body": [
                {"maLopHocPhan": "A", "tenMonHoc": "Cơ sở dữ liệu", "ngayBatDauHoc": date,
                 "tuTiet": 1, "denTiet": 3}
                for date in ("07/12/2026", "08/12/2026")
            ]}),
            response(503),
        ]
        message = self.portal.format_week_calendar_message(17, "09/12/2026")
        self.assertEqual(message.count("<code>Tiết 1–3</code>"), 2)
        self.assertEqual(self.request.call_count, 2)

    def test_ics_week_uses_only_the_daily_response_to_publish(self):
        self.save_cached_token()
        weekly = {
            "maLopHocPhan": "A", "tenMonHoc": "Buổi mẫu", "ngayBatDauHoc": "07/12/2026",
            "tuTiet": 1, "denTiet": 3, "tuGio": "06:45", "denGio": "09:15",
        }
        daily = {**weekly, "id": 17}
        self.request.side_effect = [
            response(200, {"success": True, "body": [weekly]}),
            response(200, {"success": True, "body": [daily]}),
        ]
        with patch.dict("os.environ", {"CALDERA_API_URL": "http://caldera:3000"}):
            with patch("ics.observations.portal_days_needing_daily", return_value={"07/12/2026"}):
                with patch("ics.observations.observe_portal") as observe:
                    message = self.portal.format_week_calendar_message(17, "09/12/2026")
        self.assertIn("<code>06:45</code>", message)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.request.call_args.args, ("GET", f"{uthMobile.BASE_URL}/lichhoc/ngay"))
        observe.assert_called_once()
        self.assertEqual(observe.call_args.args[1], [daily])

    def test_rejected_token_triggers_one_login_and_one_schedule_retry(self):
        self.save_cached_token()
        new_token = self.token + "-new"
        self.request.side_effect = [
            response(401),
            response(200, {"success": True, "token": new_token}),
            response(200, {"success": True, "body": []}),
        ]
        self.assertEqual(self.portal.getClassesByDate(17, "student", "password", "09/12/2026"), ([], None))
        self.cache.deleteSession.assert_called_once_with(17, "portal-mobile")
        first, second, third = self.request.call_args_list
        self.assertEqual([first.args[0], second.args[0], third.args[0]], ["GET", "POST", "GET"])
        self.assertEqual(third.kwargs["headers"]["Authorization"], f"Bearer {new_token}")

    def test_existing_user_logs_in_to_android_without_using_web_cache(self):
        cached = {"portal": "legacy-web-token"}
        self.cache.getSession.side_effect = lambda _, service: cached.get(service)
        self.request.side_effect = [
            response(200, {"success": True, "status": 200, "token": self.token}),
            response(200, {"success": True, "status": 200, "body": []}),
        ]
        message = self.portal.formatCalendarMessage(17, "09/12/2026")
        self.assertIn("bạn được nghỉ", message)
        login, schedule = self.request.call_args_list
        self.assertEqual(login.args, ("POST", f"{uthMobile.BASE_URL}/user/login"))
        self.assertEqual(schedule.kwargs["headers"]["Authorization"], f"Bearer {self.token}")
        self.db.upsertUserCredentials.assert_not_called()

    def test_expired_android_token_is_replaced_before_requesting_schedule(self):
        expired_token = token_with_expiration(-60)
        self.cache.getSession.return_value = {"encrypted_token": f"encrypted:{expired_token}"}
        self.request.side_effect = [
            response(200, {"success": True, "token": self.token}),
            response(200, {"success": True, "body": []}),
        ]
        self.assertEqual(self.portal.getClassesByDate(17, "student", "password", "09/12/2026"), ([], None))
        login, schedule = self.request.call_args_list
        self.assertEqual(login.args[0], "POST")
        self.assertEqual(schedule.kwargs["headers"]["Authorization"], f"Bearer {self.token}")

    def test_cached_token_ttl_cannot_outlast_jwt_expiration(self):
        with patch.object(self.portal.time, "time", return_value=1_800_000_000):
            self.assertEqual(self.portal._token_ttl(token_with_expiration(30)), 30)
            self.assertEqual(self.portal._token_ttl(token_with_expiration(-1)), 0)
            self.assertEqual(self.portal._token_ttl("invalid"), 0)

    def test_second_unauthorized_response_invalidates_new_token(self):
        self.save_cached_token()
        new_token = self.token + "-new"
        self.cache.getSession.side_effect = [
            self.cache.getSession.return_value,
            self.cache.getSession.return_value,
            self.cache.getSession.return_value,
            {"encrypted_token": f"encrypted:{new_token}"},
        ]
        self.request.side_effect = [
            response(401),
            response(200, {"success": True, "token": new_token}),
            response(401),
        ]
        self.assertEqual(
            self.portal.getClassesByDate(17, "student", "password", "09/12/2026"),
            (False, uthMobile.UNEXPECTED),
        )
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.cache.deleteSession.call_count, 2)

    def test_rate_limit_preserves_token_and_honors_retry_after(self):
        self.save_cached_token()
        self.request.return_value = response(429, headers={"Retry-After": "90"})
        self.assertEqual(
            self.portal.getClassesByDate(17, "student", "password", "09/12/2026"),
            (False, uthMobile.LIMITED),
        )
        self.cache.redisClient.set.assert_called_once_with("portal-mobile:login-status:17", uthMobile.LIMITED, ex=90)
        self.cache.redisClient.get.return_value = uthMobile.LIMITED
        self.portal.getClassesByDate(17, "student", "password", "09/12/2026")
        self.request.assert_called_once()
        self.proxy.get_proxy.assert_called_once()
        self.proxy.mark_blocked.assert_not_called()
        self.cache.deleteSession.assert_not_called()

    def test_challenge_does_not_trigger_login(self):
        self.save_cached_token()
        self.request.return_value = response(403, headers={"cf-mitigated": "challenge"})
        self.assertEqual(
            self.portal.getClassesByDate(17, "student", "password", "09/12/2026"),
            (False, uthMobile.CHALLENGE),
        )
        self.request.assert_called_once()
        self.cache.deleteSession.assert_not_called()

    def test_cached_challenge_stops_automatic_login(self):
        self.cache.redisClient.get.return_value = uthMobile.CHALLENGE
        self.assertEqual(
            self.portal.getClassesByDate(17, "student", "password", "09/12/2026"),
            (False, uthMobile.CHALLENGE),
        )
        self.transport.assert_not_called()

    def test_login_distinguishes_rate_limit_and_invalid_credentials(self):
        self.request.side_effect = [
            response(429, headers={"Retry-After": "120"}),
            response(200, {"success": False, "message": "Sai mật khẩu"}),
        ]
        self.assertEqual(self.portal.verifyAndSaveUser(17, "student", "password"), (False, uthMobile.LIMITED))
        self.cache.redisClient.set.assert_called_once_with(
            "portal-mobile:login-status:17", uthMobile.LIMITED, ex=120,
        )
        self.assertEqual(self.portal.verifyAndSaveUser(18, "student", "password"), (False, uthMobile.INVALID))
        self.db.upsertUserCredentials.assert_not_called()
        self.cache.saveSession.assert_not_called()

    def test_forbidden_login_handles_non_object_json_as_an_error(self):
        self.request.return_value = response(403, [])
        ok, message = self.portal.verifyAndSaveUser(17, "student", "password")
        self.assertFalse(ok)
        self.assertIn("403", message)
        self.db.upsertUserCredentials.assert_not_called()

    def test_login_waits_for_otp_when_success_does_not_contain_jwt(self):
        self.request.return_value = response(200, {"success": True, "body": "sv"})
        self.assertEqual(self.portal.verifyAndSaveUser(17, "student", "password"), (False, uthMobile.OTP_REQUIRED))
        self.db.upsertUserCredentials.assert_not_called()

    def test_login_does_not_cache_token_from_incomplete_auth_response(self):
        self.request.return_value = response(200, {"success": True, "status": 2004, "token": self.token})
        self.assertEqual(self.portal.verifyAndSaveUser(17, "student", "password"), (False, uthMobile.UNEXPECTED))
        self.db.upsertUserCredentials.assert_not_called()
        self.cache.saveSession.assert_not_called()

    def test_html_schedule_is_reported_as_invalid(self):
        self.save_cached_token()
        self.request.return_value = response(200, headers={"content-type": "text/html"})
        self.request.return_value.json.side_effect = ValueError("not JSON")
        self.assertEqual(
            self.portal.getClassesByDate(17, "student", "password", "09/12/2026"),
            (False, "Dữ liệu lịch học Portal không hợp lệ."),
        )
        self.request.assert_called_once()

    def test_invalid_schedule_is_not_displayed_as_a_day_off(self):
        self.save_cached_token()
        for body in ({"success": True}, {"success": False, "status": 500, "body": []}):
            with self.subTest(body=body):
                self.request.return_value = response(200, body)
                message = self.portal.formatCalendarMessage(17, "09/12/2026")
                self.assertTrue(message.startswith("❌ "))
