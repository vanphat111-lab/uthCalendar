import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from ics.client import Client
from ics.errors import ExternalIdConflict, RateLimited, RevisionConflict, Unavailable
from ics.http import Transport
from ics.mapper import clean_url, deadline_event, portal_observation


EXTERNAL = "b6426a25-6a50-4d58-95a4-0b779ca390d1"
CALENDAR = "698c9146-5030-40e9-aa0d-22ef7d1d08b3"
EVENT = "2a66adef-7d23-42b6-8fb5-99a8f93d231d"
PORTAL_ROW = {
    "id": 17, "tenMonHoc": "📚 Môn mẫu", "maLopHocPhan": "SAMPLE-01", "ngayBatDauHoc": "10/12/2026",
    "tuGio": "07:00", "denGio": "09:15", "tenPhong": "B203, Cơ sở 2", "coSoToDisplay": "Cơ sở 2",
    "link": "https://courses.ut.edu.vn/course/view.php?idnumber=SAMPLE-01&token=secret&sesskey=secret",
    "giangVien": "omit-lecturer", "ghiChu": "<p>omit-note</p>",
    "image": "omit-image", "weather": "omit-weather",
}


def properties(event):
    return {row[0]: row[3:] for row in event["component"][1]}


class MappingTest(unittest.TestCase):
    def test_portal_uid_and_content(self):
        mapped = portal_observation(EXTERNAL, PORTAL_ROW)
        uid, event = mapped.id_uid, mapped.event
        props = properties(event)
        self.assertEqual(props["dtstart"], ["2026-12-10T00:00:00Z"])
        self.assertEqual(props["dtend"], ["2026-12-10T02:15:00Z"])
        self.assertEqual(props["summary"], ["Môn mẫu"])
        self.assertEqual(props["location"], ["B203, Cơ sở 2"])
        self.assertEqual(props["color"], ["royalblue"])
        self.assertEqual(props["url"], ["https://courses.ut.edu.vn/course/view.php?idnumber=SAMPLE-01"])
        self.assertNotIn("secret", json.dumps(event))
        self.assertNotIn("omit-", json.dumps(event))
        for suspended in (True, False):
            update = portal_observation(EXTERNAL, {
                **PORTAL_ROW, "isTamNgung": suspended, "tuGio": "07:30",
            })
            self.assertEqual(uid, update.id_uid)
            updated = update.event
            updated_props = properties(updated)
            self.assertEqual(updated_props["color"], ["crimson" if suspended else "royalblue"])
            self.assertEqual("transp" in updated_props, suspended)
            self.assertEqual(updated["component"][2], [])
        self.assertIsNone(portal_observation(EXTERNAL, {**PORTAL_ROW, "denGio": ""}))

    def test_deadlines_are_filtered_and_namespaced(self):
        event = {
            "id": 17, "activityname": "Bài tập mẫu", "eventtype": "due", "modulename": "assign",
            "timesort": 1796860800, "timeduration": 3600,
            "url": "https://courses.ut.edu.vn/mod/assign/view.php?id=42&userid=101&token=secret",
            "course": {"fullname": "Khóa học mẫu"}, "description": "omit-note",
        }
        uid, result = deadline_event(EXTERNAL, event, "course")
        self.assertNotIn("dtend", properties(result))
        self.assertEqual(properties(result)["url"], ["https://courses.ut.edu.vn/mod/assign/view.php?id=42"])
        self.assertNotEqual(uid, deadline_event(EXTERNAL, event, "thnn")[0])
        self.assertIsNone(deadline_event(EXTERNAL, {**event, "eventtype": "open"}, "course"))

    def test_url_allowlist(self):
        hosts = ("courses.ut.edu.vn",)
        paths = ("/course/view.php",)
        for value in (
            "http://courses.ut.edu.vn/course/view.php?id=1",
            "https://courses.ut.edu.vn.evil.example/course/view.php?id=1",
            "https://user@courses.ut.edu.vn/course/view.php?id=1",
            "https://courses.ut.edu.vn/course/view.php?id=1&id=2",
            "https://courses.ut.edu.vn/course/view.php?token=secret",
            "https://courses.ut.edu.vn/course/view.php?idnumber=123456789",
        ):
            with self.subTest(value=value):
                self.assertIsNone(clean_url(value, hosts=hosts, paths=paths))

class ManagementTest(unittest.TestCase):
    def setUp(self):
        self.transport = Transport("http://icsd.example.test:8081", "synthetic-key", 1)
        self.addCleanup(self.transport.close)
        patcher = patch.object(self.transport.session, "request")
        self.request = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = Client(self.transport)
        self.base = f"/api/v1/calendars/{CALENDAR}"

    def response(self, status, data=None, revision=None, retry=None):
        response = self.request.return_value.__enter__.return_value
        response.status_code = status
        response.headers = {}
        if revision is not None:
            response.headers["Calendar-Revision"] = str(revision)
        if retry is not None:
            response.headers["Retry-After"] = retry
        response.json.return_value = {} if data is None else data

    def test_calendar_and_event_route_contract(self):
        def check(method, path, revision=None, **kwargs):
            self.request.assert_called_once()
            args, options = self.request.call_args
            self.assertEqual(args, (method, "http://icsd.example.test:8081" + path))
            self.assertFalse(options["allow_redirects"])
            self.assertEqual(options["headers"].get("If-Calendar-Revision"), str(revision) if revision else None)
            for field, value in kwargs.items():
                self.assertEqual(options[field], value)
            self.request.reset_mock()

        self.response(200, {"items": [{"id": CALENDAR, "external_id": EXTERNAL}]})
        self.assertEqual(self.client.lookup_calendar(EXTERNAL), CALENDAR)
        check("GET", "/api/v1/calendars", params={"external_id": EXTERNAL, "cursor": None, "limit": None})
        self.response(201, revision=1)
        self.client.create_calendar(EXTERNAL)
        check("POST", "/api/v1/calendars", json={"external_id": EXTERNAL})
        self.response(200, revision=1)
        self.client.get_calendar(CALENDAR)
        check("GET", self.base)
        self.client.update_calendar(CALENDAR, 1, {"properties": []})
        check("PATCH", self.base, 1, json={"metadata": {"properties": []}})
        self.client.rotate_token(CALENDAR, 1)
        check("POST", self.base + "/rotate-token", 1)
        self.client.list_events(CALENDAR, cursor="cursor", limit=10)
        check("GET", self.base + "/events", params={"cursor": "cursor", "limit": 10})
        self.client.get_event(CALENDAR, EVENT)
        check("GET", self.base + "/events/" + EVENT)
        self.client.replace_event(CALENDAR, EVENT, 1, ["vevent", [], []])
        check("PUT", self.base + "/events/" + EVENT, 1, json={"component": ["vevent", [], []]})
        self.client.update_event(CALENDAR, EVENT, 1, {"alarms": []})
        check("PATCH", self.base + "/events/" + EVENT, 1, json={"alarms": []})
        self.client.batch_upsert(CALENDAR, 1, [{"component": ["vevent", [], []]}])
        check("POST", self.base + "/events:batch", 1, json={"events": [{"component": ["vevent", [], []]}]})
        self.client.replace_snapshot(CALENDAR, 1, [])
        check("PUT", self.base + "/events", 1, json={"events": []})
        self.response(201, revision=1)
        self.client.create_event(CALENDAR, 1, ["vevent", [], []])
        check("POST", self.base + "/events", 1, json={"component": ["vevent", [], []]})
        self.response(204, revision=2)
        self.assertEqual(self.client.delete_event(CALENDAR, EVENT, 1).revision, 2)
        check("DELETE", self.base + "/events/" + EVENT, 1)
        self.client.clear_events(CALENDAR, 1)
        check("DELETE", self.base + "/events", 1)
        self.response(204)
        self.assertIsNone(self.client.delete_calendar(CALENDAR, 1).revision)
        check("DELETE", self.base, 1)

    def test_problems_and_no_transport_retry(self):
        for status, code, kind in (
            (409, "external_id_conflict", ExternalIdConflict),
            (412, "revision_mismatch", RevisionConflict),
            (429, "rate_limited", RateLimited),
            (503, "service_unavailable", Unavailable),
        ):
            self.response(status, {"code": code, "detail": "secret"}, retry="17")
            with self.assertRaises(kind) as raised:
                self.client.batch_upsert(CALENDAR, 1, [])
            self.assertEqual(str(raised.exception), code)
            self.assertEqual(raised.exception.retry_after, 17)
            self.request.assert_called_once()
            self.request.reset_mock()


class TelegramTest(unittest.TestCase):
    def test_source_switches_reflect_each_users_database_settings(self):
        from ics import telegram

        bot = Mock()
        row = {
            "calendar_id": None, "portal_since": "enabled", "deadline_since": None,
            "delete_pending": False, "rotate_revision": None, "last_synced_at": None,
            "last_error": None, "has_feed": False,
        }
        with patch.dict(os.environ, {"ICS_API_URL": "http://icsd:8081"}):
            with patch.object(telegram.sync, "settings", side_effect=(None, row)):
                telegram._show_panel(bot, 1)
                inactive = bot.send_message.call_args
                telegram._show_panel(bot, 2)
                active = bot.send_message.call_args
        self.assertIn("Portal · Tắt", inactive.args[1])
        self.assertIn("Deadline · Tắt", inactive.args[1])
        self.assertIn("Portal · Bật", active.args[1])
        self.assertIn("Deadline · Tắt", active.args[1])
        self.assertIn("ics:disable_portal", json.dumps(active.kwargs["reply_markup"].to_dict()))
        self.assertIn("ics:enable_deadline", json.dumps(active.kwargs["reply_markup"].to_dict()))

    def test_link_is_hidden_in_panel_and_group_callbacks_are_rejected(self):
        from ics import telegram

        bot = Mock()
        task = Mock()
        telegram.register_handlers(bot, task)
        row = {
            "calendar_id": CALENDAR, "has_feed": True, "portal_since": None, "deadline_since": None,
            "delete_pending": False, "rotate_revision": None, "last_synced_at": None, "last_error": None,
        }
        with patch.object(telegram.sync, "settings", return_value=row):
            with patch.object(telegram.sync, "feed_url") as decrypt:
                telegram._show_panel(bot, 7)
                decrypt.assert_not_called()
        panel = bot.send_message.call_args
        self.assertNotIn("https://", panel.args[1])
        self.assertIn("ics:link", json.dumps(panel.kwargs["reply_markup"].to_dict()))

        handler = bot.callback_query_handler.return_value.call_args.args[0]
        handler(SimpleNamespace(
            id="synthetic-callback", data="ics:link", from_user=SimpleNamespace(id=7),
            message=SimpleNamespace(date=1, chat=SimpleNamespace(type="group", id=7), message_id=1),
        ))
        task.apply_async.assert_not_called()
        self.assertTrue(bot.answer_callback_query.call_args.kwargs["show_alert"])
