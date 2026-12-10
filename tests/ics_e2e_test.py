"""Run with ICS_TEST_BINARY pointing to a local icsd build and PostgreSQL tools on PATH."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

PORTAL_FIXTURE = {
    "id": 7, "ngayBatDauHoc": "10/12/2026", "tuGio": "07:00", "denGio": "09:00",
    "tenMonHoc": "Lịch mẫu", "isTamNgung": False,
}
DEADLINE_FIXTURE = {
    "id": 12, "activityname": "Bài tập mẫu", "eventtype": "due", "modulename": "assign",
    "timesort": 1796860800,
}


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@skipUnless(os.getenv("ICS_TEST_BINARY") and shutil.which("initdb") and shutil.which("pg_ctl"),
            "requires a local icsd binary and PostgreSQL tools")
class ICSIntegrationTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix="uth-ics-test-"))
        admin, self.feed_port, pg_port = free_port(), free_port(), free_port()
        key = "synthetic-producer-key-for-local-tests"
        data_dir = Path(directory) / "pg"
        pg_log = Path(directory) / "postgres.log"
        subprocess.run(
            ["initdb", "-D", str(data_dir), "-A", "trust", "--locale=C", "-E", "UTF8"],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["pg_ctl", "-D", str(data_dir), "-l", str(pg_log), "-w", "-o",
             f"-h 127.0.0.1 -p {pg_port} -k {directory}", "start"], check=True, capture_output=True,
        )
        self.addCleanup(subprocess.run, ["pg_ctl", "-D", str(data_dir), "-m", "fast", "-w", "stop"],
                        check=True, capture_output=True)
        config = Path(directory) / "icsd.yaml"
        config.write_text(f"""
server:
  api_host: 127.0.0.1
  api_port: {admin}
  feed_host: 127.0.0.1
  feed_port: {self.feed_port}
  feed_base_url: https://feed.example.test
database:
  path: {directory}/icsd.sqlite
auth:
  producers:
    - id: synthetic-tests
      enabled: true
      keys:
        - secret_hash: {sha256(key.encode()).hexdigest()}
""", encoding="utf-8")
        server = subprocess.Popen(
            [os.environ["ICS_TEST_BINARY"], "-config", str(config)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop_process, server)
        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1", admin), timeout=0.2):
                    break
            except OSError:
                if server.poll() is not None:
                    self.fail("local icsd did not start")
                time.sleep(0.05)
        else:
            self.fail("timed out waiting for local icsd")

        from ics import http, observations, sync
        import database
        import utils

        self.sync = sync
        self.db = database
        self.addCleanup(database.closeDbPool)
        self.enterContext(patch.object(database, "DB_CONFIG", {
            "host": "127.0.0.1", "port": pg_port, "dbname": "postgres", "connect_timeout": 1,
        }))
        self.enterContext(patch.object(utils, "cipherSuite", Fernet(Fernet.generate_key())))
        self.publish = self.enterContext(patch.object(observations, "enqueue_publication"))
        self.enterContext(patch.dict(os.environ, {
            "ICS_API_URL": f"http://127.0.0.1:{admin}",
            "ICS_PRODUCER_KEY": key, "ICS_REQUEST_TIMEOUT": "1",
        }))
        self.enterContext(patch.object(http, "_transport", None))
        self.addCleanup(lambda: http._transport and http._transport.close())
        self.assertTrue(database.initDb())
        self.assertTrue(database.upsertUserCredentials(101, "synthetic", "synthetic"))

    @staticmethod
    def stop_process(process):
        process.terminate()
        process.wait(timeout=10)

    def feed(self, value):
        session = requests.Session()
        session.trust_env = False
        with session:
            return session.get(f"http://127.0.0.1:{self.feed_port}{urlsplit(value).path}", timeout=2)

    def test_one_feed_rotate_and_delete_user(self):
        from ics.observations import observe_deadlines, observe_portal

        sync = self.sync
        self.assertIsNone(sync.settings(101))
        sync.set_source(101, "portal", True)
        row = sync.settings(101)
        self.assertIsNotNone(row["portal_since"])
        self.assertIsNone(row["deadline_since"])
        observe_deadlines(101, [DEADLINE_FIXTURE], datetime.now(timezone.utc), "course")
        self.assertEqual(self.db.fetchOne("SELECT COUNT(*) FROM ics_events")[0], 0)
        sync.set_source(101, "deadline", True)
        self.assertEqual([row["chat_id"] for row in sync.ready_subscriptions()], ["101"])
        sync.process_subscription(101)
        self.assertNotIn(b"BEGIN:VEVENT", self.feed(sync.feed_url(101)).content)
        now = datetime.now(timezone.utc)
        observe_portal(101, [PORTAL_FIXTURE], now)
        observe_deadlines(101, [DEADLINE_FIXTURE], now, "course")
        sync.process_subscription(101)
        row = sync.settings(101)
        self.assertEqual(len(sync._client().list_calendars().data["items"]), 1)
        url = sync.feed_url(101)
        encrypted, = self.db.fetchOne("SELECT feed_url_encrypted FROM ics_subscriptions WHERE chat_id = '101'")
        self.assertNotEqual(encrypted, url)
        self.assertIsNotNone(row["last_synced_at"])
        feed = self.feed(url)
        self.assertEqual(feed.status_code, 200)
        self.assertIn(b"COLOR:royalblue", feed.content)
        self.assertIn(b"COLOR:darkorange", feed.content)
        revision = sync._client().get_calendar(row["calendar_id"]).revision
        sync.request_sync(101)
        sync.process_subscription(101)
        self.assertEqual(sync._client().get_calendar(row["calendar_id"]).revision, revision)

        sync.request_rotation(101)
        self.assertIsNone(sync.feed_url(101))
        sync.process_subscription(101)
        new_url = sync.feed_url(101)
        self.assertNotEqual(new_url, url)
        self.assertEqual(self.feed(url).status_code, 404)

        sync.set_source(101, "portal", False)
        self.assertIsNone(sync.settings(101)["portal_since"])
        self.assertIsNotNone(sync.settings(101)["deadline_since"])
        sync.set_source(101, "deadline", False)
        self.assertEqual(sync.ready_subscriptions(), [])
        self.assertEqual(self.feed(new_url).status_code, 200)
        self.assertTrue(self.db.delete_user_completely(101, "synthetic_test"))
        self.assertIsNone(sync.settings(101))
        sync.process_revocations()
        self.assertEqual(self.feed(new_url).status_code, 404)

    def test_lost_create_response_and_out_of_order_observation(self):
        from ics.errors import Unavailable
        from ics.observations import observe_portal

        sync = self.sync
        sync.set_source(101, "portal", True)
        client = sync._client()
        original_create = client.create_calendar

        def create_and_lose_response(*args, **kwargs):
            original_create(*args, **kwargs)
            raise Unavailable("ics_transport_unavailable")

        with patch.object(sync, "_client", return_value=client):
            with patch.object(client, "create_calendar", side_effect=create_and_lose_response):
                sync.process_subscription(101)
            self.assertIsNone(sync.feed_url(101))
            sync.request_sync(101)
            sync.process_subscription(101)
            sync.process_subscription(101)
        self.assertEqual(len(client.list_calendars().data["items"]), 1)
        url = sync.feed_url(101)

        stamp = datetime.now(timezone.utc) + timedelta(seconds=1)
        source = {**PORTAL_FIXTURE, "isTamNgung": True}
        observe_portal(101, [source], stamp)
        observe_portal(101, [{**source, "isTamNgung": False}], stamp - timedelta(milliseconds=1))
        observe_portal(101, [], stamp + timedelta(seconds=1))
        sync.process_subscription(101)
        self.assertIn(b"COLOR:crimson", self.feed(url).content)

        observe_portal(101, [{**source, "isTamNgung": False}], stamp + timedelta(seconds=2))
        sync.process_subscription(101)
        content = self.feed(url).content
        self.assertIn(b"COLOR:royalblue", content)
        self.assertEqual(content.count(b"BEGIN:VEVENT"), 1)
        sync.request_delete(101)
        sync.process_revocations()
        self.assertEqual(self.feed(url).status_code, 404)

    def test_revision_conflict_and_delete_without_saved_calendar_id(self):
        from ics.errors import Unavailable
        from ics.observations import observe_portal

        sync = self.sync
        sync.set_source(101, "portal", True)
        sync.process_subscription(101)
        observe_portal(101, [PORTAL_FIXTURE], datetime.now(timezone.utc))
        row = sync.settings(101)
        client = sync._client()
        original_batch = client.batch_upsert

        def concurrent_metadata_change(calendar_id, revision, events):
            if client.batch_upsert.call_count == 1:
                client.update_calendar(calendar_id, revision, {"properties": [["name", {}, "text", "Test"]]})
            return original_batch(calendar_id, revision, events)

        with patch.object(sync, "_client", return_value=client):
            with patch.object(client, "batch_upsert", side_effect=concurrent_metadata_change) as batch:
                sync.process_subscription(101)
                self.assertEqual(batch.call_count, 2)
        self.assertEqual(len(client.list_events(row["calendar_id"]).data["items"]), 1)

        self.assertTrue(self.db.upsertUserCredentials(102, "synthetic", "synthetic"))
        sync.set_source(102, "deadline", True)
        original_create = client.create_calendar
        created = []

        def create_then_timeout(*args, **kwargs):
            created.append(original_create(*args, **kwargs).data["feed_url"])
            raise Unavailable("ics_transport_unavailable")

        with patch.object(sync, "_client", return_value=client):
            with patch.object(client, "create_calendar", side_effect=create_then_timeout):
                sync.process_subscription(102)
            self.assertIsNone(sync.settings(102)["calendar_id"])
            self.assertTrue(self.db.delete_user_completely(102, "synthetic_test"))
            self.db.execute("UPDATE ics_revocations SET retry_at = NOW()")
            sync.process_revocations()
        self.assertEqual(self.feed(created[0]).status_code, 404)
        self.assertEqual(len(client.list_calendars().data["items"]), 1)

    def test_portal_month_jobs_use_a_future_day_once_and_enqueue_publication(self):
        from celeryApp import app
        from ics import source_scan
        from ics.mapper import PORTAL_TZ
        from ics.observations import observe_portal
        from unittest.mock import MagicMock
        import portalService
        from utils import encryptData

        sync = self.sync
        self.assertTrue(self.db.upsertUserCredentials(101, encryptData("fixture"), encryptData("fixture")))
        sync.set_source(101, "portal", True)
        now = datetime.now(timezone.utc)
        today = now.astimezone(PORTAL_TZ).date()
        tomorrow = today + timedelta(days=1)
        redis = MagicMock()
        redis.lock.return_value.acquire.return_value = True
        self.enterContext(patch.object(source_scan, "redisClient", redis))
        self.enterContext(patch.object(source_scan, "_allowed_sources", return_value=(["portal"], True)))

        def month_response(chat_id, user, password, month):
            return [
                {"date": date.strftime("%d/%m/%Y"), "total": 2}
                for date in (today, tomorrow) if date.replace(day=1) == month
            ], None

        def day_response(chat_id, user, password, target):
            self.assertEqual(target, tomorrow.strftime("%d/%m/%Y"))
            events = [{**PORTAL_FIXTURE, "id": i, "ngayBatDauHoc": target} for i in (1, 2)]
            observe_portal(chat_id, events, datetime.now(timezone.utc), expected_day=tomorrow)
            return events, None

        with patch.object(portalService, "get_classes_by_month", side_effect=month_response) as month:
            with patch.object(portalService, "getClassesByDate", side_effect=day_response) as day:
                with patch.object(app, "send_task") as send:
                    for _ in range(5):
                        source_scan.enqueue_due("101")
                        if not send.called:
                            break
                        args = send.call_args.kwargs["args"]
                        source_scan.process_job(*args)
                        source_scan.process_job(*args)
                        send.reset_mock()
                self.assertGreaterEqual(month.call_count, 1)
                day.assert_called_once()
        self.assertEqual(self.db.fetchOne("SELECT COUNT(*) FROM ics_events")[0], 2)
        self.publish.assert_called_once()

    def test_portal_slot_reuses_the_uid_and_releases_the_previous_slot_after_a_move(self):
        from datetime import date
        from ics.observations import observe_portal

        sync = self.sync
        sync.set_source(101, "portal", True)
        sync.process_subscription(101)
        day = date(2026, 12, 10)
        stamp = datetime.now(timezone.utc)
        first = {**PORTAL_FIXTURE, "maLopHocPhan": "SECTION-A", "tuTiet": 1, "denTiet": 3}
        observe_portal(101, [{**first, "id": None}], stamp, expected_day=day)
        self.assertEqual(self.db.fetchOne("SELECT COUNT(*) FROM ics_events")[0], 0)
        observe_portal(101, [first], stamp + timedelta(seconds=1), expected_day=day)
        uid, = self.db.fetchOne("SELECT uid FROM ics_events")
        for index, other_id in enumerate((None, 99), start=2):
            observe_portal(101, [{**first, "id": other_id, "tenPhong": "B203"}],
                           stamp + timedelta(seconds=index), expected_day=day)
        self.assertEqual(self.db.fetchAll("SELECT uid FROM ics_events"), [(uid,)])

        moved = {**first, "id": 99, "tuTiet": 4, "denTiet": 6, "tuGio": "10:00", "denGio": "12:00"}
        replacement = {**first, "id": 101}
        observe_portal(101, [moved, replacement], stamp + timedelta(seconds=4), expected_day=day)
        sync.process_subscription(101)
        feed = self.feed(sync.feed_url(101))
        self.assertEqual(feed.content.count(b"BEGIN:VEVENT"), 2)
        self.assertIn(f"UID:{uid}".encode(), feed.content)

    def test_portal_repairs_a_matching_legacy_duplicate_without_touching_other_events(self):
        from datetime import date
        from ics.mapper import portal_observation
        from ics.observations import observe_portal
        from ics.portal_events import _with_uid
        from ics.repository import OBSERVATION_MODE, remember_events

        sync = self.sync
        sync.set_source(101, "portal", True)
        sync.process_subscription(101)
        day = date(2026, 12, 10)
        stamp = datetime.now(timezone.utc)
        first = {**PORTAL_FIXTURE, "maLopHocPhan": "SECTION-A", "tuTiet": 1, "denTiet": 3}
        other = {**first, "id": 100, "maLopHocPhan": "SECTION-B"}
        external_id, = self.db.fetchOne("SELECT external_id FROM ics_subscriptions")
        item = portal_observation(external_id, first, expected_day=day)
        with self.db.transaction(dictCursor=True) as (_, cursor):
            remember_events(cursor, external_id, "portal", OBSERVATION_MODE, {
                item.slot_uid: _with_uid(item.event, item.slot_uid),
            }, stamp)
        # Seed the second historical UID without having the new observer resolve it.
        with self.db.transaction(dictCursor=True) as (_, cursor):
            remember_events(cursor, external_id, "portal", OBSERVATION_MODE, {
                item.id_uid: item.event,
            }, stamp)
        observe_portal(101, [other], stamp + timedelta(seconds=1), expected_day=day)
        sync.process_subscription(101)
        url = sync.feed_url(101)
        self.assertEqual(self.feed(url).content.count(b"BEGIN:VEVENT"), 3)

        client = sync._client()
        calendar_id = sync.settings(101)["calendar_id"]
        page = client.list_events(calendar_id)
        legacy = next(
            item_view for item_view in page.data["items"]
            if ["uid", {}, "text", item.slot_uid] in item_view["component"][1]
        )
        client.update_event(calendar_id, legacy["id"], page.revision, {
            "properties": {"summary": [["summary", {}, "text", "Fixture sửa ngoài bot"]]},
        })
        observe_portal(101, [first, other], stamp + timedelta(seconds=2), expected_day=day)
        sync.process_subscription(101)
        self.assertEqual(self.feed(url).content.count(b"BEGIN:VEVENT"), 3)

        revision = client.get_calendar(calendar_id).revision
        client.replace_event(calendar_id, legacy["id"], revision, _with_uid(item.event, item.slot_uid)["component"])
        observe_portal(101, [first, other], stamp + timedelta(seconds=3), expected_day=day)
        sync.process_subscription(101)
        content = self.feed(url).content
        self.assertEqual(content.count(b"BEGIN:VEVENT"), 2)
        self.assertIn(f"UID:{item.id_uid}".encode(), content)
        self.assertNotIn(f"UID:{item.slot_uid}".encode(), content)
        self.assertEqual(self.db.fetchOne("SELECT COUNT(*) FROM ics_portal_duplicates")[0], 0)
