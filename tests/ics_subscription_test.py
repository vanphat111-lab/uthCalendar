import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from ics.client import Client, upsert_change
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

    def test_deadlines_keep_uid_and_clean_links(self):
        event = {
            "id": 17, "activityname": "Bài tập mẫu", "eventtype": "due", "modulename": "assign",
            "timesort": 1796860800, "timeduration": 3600,
            "url": "https://courses.ut.edu.vn/mod/assign/view.php?id=42&userid=101&token=secret",
            "course": {"fullname": "Khóa học mẫu"}, "description": "omit-note",
        }
        uid, result = deadline_event(EXTERNAL, event, "course")
        self.assertEqual(result["timesort"], event["timesort"])
        self.assertEqual(properties(result)["dtend"], ["2026-12-11"])
        self.assertEqual(properties(result)["url"], ["https://courses.ut.edu.vn/mod/assign/view.php?id=42"])
        self.assertNotEqual(uid, deadline_event(EXTERNAL, event, "thnn")[0])
        self.assertIsNone(deadline_event(EXTERNAL, {**event, "timesort": None}, "course"))

    def test_local_day_boundaries_and_single_time_prefix(self):
        from datetime import datetime
        from ics.mapper import PORTAL_TZ

        for hour, minute in [(0, 0), (6, 30), (14, 0), (23, 59)]:
            local = datetime(2026, 12, 31, hour, minute, tzinfo=PORTAL_TZ)
            stamp = int(local.timestamp())
            row = {"id": 123, "timesort": stamp, "name": "[10:00] [10:00] Điểm danh", "modulename": "attendance"}
            uid, component = deadline_event(EXTERNAL, row, "thnn")
            event = upsert_change({"uid": uid, "component": component, "version": 1})["event"]
            self.assertEqual(event["title"], f"[{hour:02d}:{minute:02d}] Điểm danh")
            self.assertEqual(event["start"], {"date": "2026-12-31"})
            self.assertEqual(event["end"], {"date": "2027-01-01"})
            self.assertEqual(event["transparency"], "transparent")
            self.assertNotIn("timesort", event)
            self.assertEqual(row["timesort"], stamp)

    def test_portal_class_and_exam_stay_timed(self):
        for title in ("Lịch học", "Thi cuối kỳ"):
            mapped = portal_observation(EXTERNAL, {**PORTAL_ROW, "tenMonHoc": title})
            event = upsert_change({"uid": mapped.id_uid, "component": mapped.event, "version": 1})["event"]
            self.assertEqual(event["title"], title)
            self.assertEqual(event["start"], {"dateTime": "2026-12-10T00:00:00Z", "timeZone": "Asia/Ho_Chi_Minh"})
            self.assertEqual(event["end"]["dateTime"], "2026-12-10T02:15:00Z")

    def test_telegram_and_calendar_share_moodle_milestones(self):
        from datetime import datetime, timedelta
        from ics.mapper import PORTAL_TZ
        from courseService import getDeadlineMessages

        start = datetime(2027, 1, 2, tzinfo=PORTAL_TZ)
        stamp = int(start.timestamp()) + 3600
        rows = [
            {"id": i, "timesort": stamp + i * 3600, "name": name, "activityname": "Bài 1",
             "modulename": module, "eventtype": kind, "course": {"fullname": "Môn A"}}
            for i, (name, module, kind) in enumerate([
                ("Bài 1 mở", "quiz", "open"), ("Bài 1 đóng", "quiz", "close"),
                ("Mở nộp bài", "assign", "allowsubmissionsfromdate"), ("Lịch môn", "", "course"),
            ], 1)
        ]
        # A partial month can still supply valid events to the Telegram date range.
        response = Mock(status_code=200)
        response.json.return_value = [{"error": False, "data": {"weeks": [{"days": [{"events": rows}]}]}}]
        with patch.dict(os.environ, {"CALDERA_API_URL": "http://caldera:3000"}), \
                patch("courseService._request_calendar", return_value=response), \
                patch("courseService.db.getCompletedTaskIds", return_value=set()), \
                patch("ics.observations._observe", return_value=True) as observe:
            messages = getDeadlineMessages(7, {}, "fixture", startDate=start)
        observed = list(observe.call_args.args[2])
        self.assertEqual(observed, rows)
        self.assertEqual(len(messages), len(rows))
        uids = set()
        for row, msg in zip(observed, messages, strict=True):
            uid, event = deadline_event(EXTERNAL, row, "course")
            uids.add(uid)
            props = properties(event)
            local = datetime.fromtimestamp(row["timesort"], PORTAL_TZ)
            self.assertEqual(props["summary"], [f"[{local:%H:%M}] {row['name']}"])
            self.assertEqual(props["dtstart"], ["2027-01-02"])
            self.assertIn(row["name"], msg["text"])
            reminder = local - timedelta(minutes=30)
            self.assertIn(reminder.strftime("%d/%m/%Y %H:%M"), msg["text"])
            self.assertEqual(msg["callback"], f"done_{row['id']}")
        self.assertEqual(len(uids), len(rows))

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
    def test_delivery_payload_and_stable_batch_id(self):
        mapped = portal_observation(EXTERNAL, PORTAL_ROW)
        event = upsert_change({"component": mapped.event, "uid": mapped.id_uid, "version": 3})
        self.assertEqual(event["event"]["location"], {"displayName": "B203, Cơ sở 2"})
        self.assertEqual(event["event"]["start"]["timeZone"], "Asia/Ho_Chi_Minh")
        with patch.dict(os.environ, {"CALDERA_API_URL": "http://caldera:3000", "CALDERA_API_KEY": "fixture"}):
            client = Client(EXTERNAL)
        with patch.object(client, "request", side_effect=lambda method, path, **kwargs: {
            "batch_id": path.split("/")[-1]
        }) as request:
            deleted = {"operation": "delete", "uid": EVENT, "version": 4}
            client.batch([event, deleted])
            client.batch([deleted, event])
            self.assertEqual(request.call_args_list[0], request.call_args_list[1])


class TelegramTest(unittest.TestCase):
    def test_refresh_pending_cleanup_processes_only_existing_request(self):
        from ics import telegram

        bot = Mock()
        pending = {"delete_pending": True, "external_id": EXTERNAL, "portal_since": None,
                   "deadline_since": None, "last_synced_at": None}
        with patch.object(telegram.sync, "settings", side_effect=[pending, pending, None, None, None]), \
                patch.object(telegram.sync, "process_revocations") as process, \
                patch.object(telegram.sync, "request_delete") as delete:
            telegram._show_panel(bot, 7, 10)
            keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"].to_dict()
            self.assertIn("ics:cleanup_status", json.dumps(keyboard))
            for _ in range(2):
                telegram.run_action(bot, 7, 10, "cleanup_status")
            process.assert_called_once_with(external_id=EXTERNAL)
            delete.assert_not_called()

    def test_refresh_ignores_only_unchanged_panel(self):
        from ics import telegram
        from telebot.apihelper import ApiTelegramException

        bot = Mock()
        with patch.object(telegram.sync, "settings", return_value=None), patch.object(telegram, "log") as log:
            for description in ("Bad Request: message is not modified", "Bad Request: message to edit not found"):
                bot.edit_message_text.side_effect = ApiTelegramException(
                    "editMessageText", None, {"error_code": 400, "description": description},
                )
                telegram._show_panel(bot, 1, 2)
                if "not modified" in description:
                    log.assert_not_called()
            log.assert_called_once()
            bot.send_message.assert_not_called()

    def test_source_switches_reflect_each_users_database_settings(self):
        from ics import telegram

        bot = Mock()
        row = {
            "portal_since": "enabled", "deadline_since": None,
            "delete_pending": False, "last_synced_at": None,
            "last_error": None, "caldera_enabled": True,
        }
        with patch.dict(os.environ, {"CALDERA_API_URL": "http://caldera:3000"}):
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

    def test_apple_connection_uses_one_time_reference_and_offers_calendar_selection(self):
        from cryptography.fernet import Fernet
        from ics import telegram
        bot, task = Mock(), Mock()
        email, password = "fixture@example.test", "aaaa-bbbb-cccc-dddd"
        message = SimpleNamespace(chat=SimpleNamespace(id=7), message_id=10, text=f"{email} {password}",
                                  reply_to_message=SimpleNamespace(message_id=9))
        row = {"external_id": EXTERNAL, "caldera_enabled": True, "delete_pending": False}
        store = {"ics:apple:prompt:7:9": json.dumps([EXTERNAL, 8])}
        with patch.object(telegram, "redisClient") as cache, patch("utils.cipherSuite", Fernet(Fernet.generate_key())), \
                patch.object(telegram.db, "transaction", return_value=nullcontext((None, Mock()))), \
                patch.object(telegram.repository, "lock_subscription", return_value=row), \
                patch.object(telegram, "Client") as client:
            cache.getdel.side_effect = lambda key: store.pop(key, None)
            cache.set.side_effect = lambda key, value, ex: store.update({key: value})
            telegram._receive_apple(bot, task, message)
            bot.delete_message.assert_called_once_with(7, 10)
            args = task.apply_async.call_args.kwargs["args"]
            self.assertNotIn(password, repr(args) + repr(store))
            client.return_value.request.return_value = {"account_id": CALENDAR}
            telegram._destination_action(bot, *args)
            client.return_value.request.assert_called_once_with("POST", "/v1/auth/apple/connect",
                                                               body={"email": email, "appSpecificPassword": password})
            self.assertEqual(store, {})
            keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"].to_dict()
            self.assertIn("ics:account:" + CALENDAR, json.dumps(keyboard))
            with self.assertRaisesRegex(telegram.ProtocolError, "apple_expired"):
                telegram._destination_action(bot, *args)
            client.return_value.request.assert_called_once()

    def test_panel_in_group_rejects_destination_actions(self):
        from ics import telegram

        bot = Mock()
        task = Mock()
        telegram.register_handlers(bot, task)
        row = {
            "caldera_enabled": True, "portal_since": None, "deadline_since": None,
            "delete_pending": False, "last_synced_at": None, "last_error": None,
        }
        with patch.object(telegram.sync, "settings", return_value=row):
            telegram._show_panel(bot, 7)
        panel = bot.send_message.call_args
        self.assertNotIn("https://", panel.args[1])

        handler = bot.callback_query_handler.return_value.call_args.args[0]
        handler(SimpleNamespace(
            id="synthetic-callback", data="ics:destinations", from_user=SimpleNamespace(id=7),
            message=SimpleNamespace(date=1, chat=SimpleNamespace(type="group", id=7), message_id=1),
        ))
        task.apply_async.assert_not_called()
        self.assertTrue(bot.answer_callback_query.call_args.kwargs["show_alert"])
