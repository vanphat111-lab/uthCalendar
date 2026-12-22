"""Set CALDERA_TEST_DIR to a built caldera-lite checkout to run against both databases."""

from datetime import datetime, timedelta, timezone
from contextlib import closing
import json
import sqlite3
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


@skipUnless(os.getenv("CALDERA_TEST_DIR") and shutil.which("initdb") and shutil.which("pg_ctl"),
            "requires a built caldera-lite checkout and PostgreSQL tools")
class ICSIntegrationTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix="uth-ics-test-"))
        admin, pg_port = free_port(), free_port()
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
        checkout = Path(os.environ["CALDERA_TEST_DIR"]).resolve()
        self.sqlite = Path(directory) / "caldera.sqlite"
        env = {**os.environ, "DATABASE_PATH": str(self.sqlite), "PORT": str(admin),
               "PUBLIC_BASE_URL": f"http://127.0.0.1:{admin}", "STATE_HMAC_SECRET": "1" * 64,
               "CALDERA_ENCRYPTION_KEY": "2" * 64, "GOOGLE_CLIENT_ID": "test", "GOOGLE_CLIENT_SECRET": "test"}
        seed = subprocess.check_output(["node", "dist/db/seed.js"], cwd=checkout, env=env, text=True)
        key = seed.split("API Key: ")[1].strip()
        script = """import {buildApp} from './dist/app.js';
            import {startWorkers} from './dist/workers/index.js';
            const app = await buildApp();
            await app.listen({host:'127.0.0.1', port:Number(process.env.PORT)});
            startWorkers();"""
        server = subprocess.Popen(["node", "--input-type=module", "-e", script], cwd=checkout, env=env,
                                  stdout=subprocess.DEVNULL)
        self.addCleanup(self.stop_process, server)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", admin), timeout=0.2):
                    break
            except OSError:
                if server.poll() is not None:
                    self.fail("caldera-lite exited during startup")
                time.sleep(0.05)
        else:
            self.fail("caldera-lite did not start")
        from ics import observations, sync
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
            "CALDERA_API_URL": f"http://127.0.0.1:{admin}", "CALDERA_API_KEY": key,
        }))
        self.assertTrue(database.initDb())
        self.assertTrue(database.upsertUserCredentials(101, "synthetic", "synthetic"))

    @staticmethod
    def stop_process(process):
        process.terminate()
        process.wait(timeout=10)

    def remote(self, query):
        with closing(sqlite3.connect(self.sqlite)) as connection:
            return connection.execute(query).fetchall()

    def test_existing_subscription_requires_opt_in_once(self):
        from ics.observations import observe_deadlines
        self.sync.set_source(101, "deadline", True)
        observe_deadlines(101, [DEADLINE_FIXTURE], datetime.now(timezone.utc), "course")
        original = self.sync.settings(101)["external_id"]
        self.db.execute("UPDATE ics_events SET published = TRUE")
        self.db.execute("ALTER TABLE ics_subscriptions DROP COLUMN caldera_enabled")
        self.db.execute("ALTER TABLE ics_events DROP COLUMN version")
        self.assertTrue(self.db.initDb())
        row = self.sync.settings(101)
        self.assertEqual(row["external_id"], original)
        self.assertFalse(row["caldera_enabled"])
        self.assertIsNone(row["deadline_since"])
        self.assertEqual(self.sync.ready_subscriptions(), [])
        self.assertEqual(self.db.fetchAll("SELECT published FROM ics_events"), [(False,)])
        self.sync.set_source(101, "deadline", True)
        self.sync.process_subscription(101)
        self.assertEqual(self.remote("SELECT count(*) FROM source_events"), [(1,)])
        self.assertTrue(self.db.initDb())
        self.assertTrue(self.sync.settings(101)["caldera_enabled"])
        self.assertEqual(self.db.fetchAll("SELECT published FROM ics_events"), [(True,)])

    def test_google_link_and_select_calendar(self):
        from unittest.mock import Mock
        from ics import telegram
        from ics.client import Client
        from uuid import uuid4
        self.sync.set_source(101, "portal", True)
        bot = Mock()
        bot.get_me.return_value.username = "uth_test_bot"
        telegram._destination_action(bot, 101, 9, "google")
        keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"].to_dict()["inline_keyboard"]
        self.assertTrue(keyboard[0][0]["url"].startswith("https://accounts.google.com/"))

        account = str(uuid4())
        provider_id = "provider-" + "x" * 200
        calendar = {"name": "Học tập", "readOnly": False, "providerCalendarId": provider_id}
        with patch.object(Client, "request", side_effect=[{"calendars": [calendar]}, {"destinations": []},
                                                          {"calendars": [calendar]}, {}]) as api:
            telegram._destination_action(bot, 101, 9, "account:" + account)
            keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"].to_dict()["inline_keyboard"]
            callback = keyboard[0][0]["callback_data"]
            self.assertLessEqual(len(callback.encode()), 64)
            telegram._destination_action(bot, 101, 9, callback.removeprefix("ics:"))
            api.assert_called_with("PUT", "/v1/sync/destinations/" + account, body={"calendar_id": provider_id})

    def test_only_rescanned_deadlines_convert_once_and_retry_until_acknowledged(self):
        from ics.client import Client
        from ics.mapper import _event, moodle_display_time
        from ics.observations import observe_deadlines
        from ics import repository

        self.sync.set_source(101, "deadline", True)
        external = self.sync.settings(101)["external_id"]
        now = datetime.now(timezone.utc)
        original = DEADLINE_FIXTURE["timesort"]
        legacy = dict(_event(
            str(external), f"moodle:course:{number}", "Bài tập mẫu", moodle_display_time(stamp),
            color="darkorange", categories=["Deadline", "Bài tập"], transparent=True,
        ) for number, stamp in [(12, original), (13, original - 365 * 86400)])
        with self.db.transaction(dictCursor=True) as (_, cursor):
            repository.remember_events(cursor, external, "deadline", repository.OBSERVATION_MODE, legacy, now)
        self.sync.process_subscription(101)
        query = "SELECT id, uid, version, event FROM source_events ORDER BY uid"
        first = self.remote(query)
        self.assertEqual(len(first), 2)
        uid, outside = legacy
        self.assertTrue(all("dateTime" in row[3] for row in first))

        def scan(seconds, stamp=original):
            item = {**DEADLINE_FIXTURE, "timesort": stamp}
            observe_deadlines(101, [item, item], now + timedelta(seconds=seconds), "course")

        def state():
            return self.db.fetchOne("SELECT published, version FROM ics_events WHERE uid = %s", (uid,))

        scan(1)
        published, version = state()
        self.assertFalse(published)
        self.assertGreater(version, next(row[2] for row in first if row[1] == uid))
        with patch.object(Client, "request", return_value={"batch_id": "wrong"}):
            self.sync.process_subscription(101)
        self.assertEqual(state(), (False, version))
        self.assertEqual(self.remote(query), first)
        scan(2)
        self.db.execute("UPDATE ics_subscriptions SET retry_at = NOW() WHERE chat_id = '101'")
        self.sync.process_subscription(101)
        self.assertEqual(state(), (True, version))
        for seconds in (3, 4):
            scan(seconds)
            self.sync.process_subscription(101)
        scan(5, original + 1)
        self.sync.process_subscription(101)
        self.assertEqual(state(), (True, version))
        self.assertEqual(self.remote("SELECT count(*) FROM received_event_batches"), [(2,)])
        self.assertEqual(self.db.fetchOne("SELECT component->>'timesort' FROM ics_events WHERE uid = %s", (uid,)),
                         (str(original + 1),))
        for seconds, offset, title, day in [
            (6, 3600, "[08:00] Bài tập mẫu", "2026-12-10"),
            (7, 86400, "[07:00] Bài tập mẫu", "2026-12-11"),
        ]:
            scan(seconds, original + offset)
            self.sync.process_subscription(101)
            stored = self.remote(query)
            self.assertEqual([row[:2] for row in stored], [row[:2] for row in first])
            self.assertEqual([row for row in stored if row[1] == outside], [row for row in first if row[1] == outside])
            event = next(row for row in stored if row[1] == uid)
            self.assertGreater(event[2], version)
            version = event[2]
            self.assertEqual(json.loads(event[3])["title"], title)
            self.assertEqual(json.loads(event[3])["start"], {"date": day})

    def test_delivery_replay_update_and_account_cleanup(self):
        from ics.client import Client
        from ics.errors import Unavailable
        from ics.observations import observe_deadlines

        self.sync.set_source(101, "deadline", True)
        now = datetime.now(timezone.utc)
        observe_deadlines(101, [DEADLINE_FIXTURE], now, "course")
        send = Client.batch

        def lost_response(client, changes):
            send(client, changes)
            raise Unavailable("lost_response")

        with patch.object(Client, "batch", lost_response):
            self.sync.process_subscription(101)
        self.assertEqual(self.db.fetchAll("SELECT published FROM ics_events"), [(False,)])
        self.sync.request_sync(101)
        self.sync.process_subscription(101)
        self.assertEqual(self.remote("SELECT count(*) FROM received_event_batches"), [(1,)])
        uid, version = self.remote("SELECT uid, version FROM source_events")[0]
        observe_deadlines(101, [{**DEADLINE_FIXTURE, "activityname": "Mới"}], now + timedelta(seconds=2), "course")
        observe_deadlines(101, [DEADLINE_FIXTURE], now + timedelta(seconds=1), "course")
        self.sync.process_subscription(101)
        stored = self.remote("SELECT uid, version, json_extract(event, '$.title') FROM source_events")
        self.assertEqual((stored[0][0], stored[0][2]), (uid, "[07:00] Mới"))
        self.assertGreater(stored[0][1], version)
        self.assertTrue(self.db.delete_user_completely(101, "synthetic_test"))
        self.sync.process_revocations()
        for _ in range(80):
            if self.remote("SELECT phase FROM calendar_cleanups") == [("completed",)]:
                break
            time.sleep(0.05)
        self.db.execute("UPDATE caldera_cleanups SET retry_at = NOW()")
        self.sync.process_revocations()
        self.assertEqual(self.remote("SELECT uid FROM source_events"), [])
        self.assertEqual(self.db.fetchAll("SELECT external_id FROM caldera_cleanups"), [])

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
        uids = self.remote("SELECT uid FROM source_events")
        self.assertEqual(len(uids), 2)
        self.assertIn((uid,), uids)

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
        self.assertEqual(self.remote("SELECT count(*) FROM source_events WHERE event IS NOT NULL"), [(3,)])
        observe_portal(101, [first, other], stamp + timedelta(seconds=2), expected_day=day)
        sync.process_subscription(101)
        self.assertEqual(self.remote("SELECT uid FROM source_events WHERE event IS NULL"), [(item.slot_uid,)])
        self.assertEqual(self.db.fetchOne("SELECT COUNT(*) FROM ics_portal_duplicates")[0], 0)
