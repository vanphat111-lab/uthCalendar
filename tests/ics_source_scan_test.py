from datetime import date, datetime, time, timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from ics import source_scan
from ics.mapper import PORTAL_TZ
from ics.observations import observe_deadline_months


class PortalScanTest(unittest.TestCase):
    def test_month_index_spans_year_and_filters_past_days(self):
        now = datetime(2026, 12, 30, 21, tzinfo=PORTAL_TZ)
        december, january = date(2026, 12, 1), date(2027, 1, 1)
        self.assertEqual(list(source_scan.months_in_range(date(2026, 12, 31), date(2027, 1, 30))), [december, january])
        self.assertEqual(source_scan.portal_plan(now, {}, None), ("month", december))
        records = {
            ("portal_month", december): {"observed_at": now, "details": {"days": ["2026-12-29", "2026-12-31"]}},
        }
        self.assertEqual(source_scan.portal_plan(now, records, None), ("day", date(2026, 12, 31)))
        records[("portal_day", date(2026, 12, 31))] = {"observed_at": now, "details": {}}
        self.assertEqual(source_scan.portal_plan(now, records, None), ("month", january))
        records[("portal_month", january)] = {
            "observed_at": now,
            "details": {"days": ["2027-01-15", "2027-01-30"]},
        }
        self.assertEqual(source_scan.portal_plan(now, records, None), ("day", date(2027, 1, 15)))
        records[("portal_day", date(2027, 1, 15))] = {"observed_at": now - timedelta(days=3), "details": {}}
        self.assertIsNone(source_scan.portal_plan(now, records, None))

    def test_month_end_can_span_three_calendar_months(self):
        start = date(2027, 1, 31)
        self.assertEqual(list(source_scan.months_in_range(start, start + timedelta(days=30))), [
            date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1),
        ])

    def test_month_manifest_accepts_sparse_dates_and_deduplicates(self):
        month = date(2026, 12, 1)
        self.assertEqual(source_scan.month_days([
            {"date": "08/12/2026", "total": 2}, {"date": "08/12/2026", "total": 2},
            {"date": "09/12/2026", "total": 0},
        ], month), {date(2026, 12, 8)})
        with self.assertRaises(ValueError):
            source_scan.month_days([{"date": "01/01/2027", "total": 1}], month)

    def test_background_windows_and_maintenance(self):
        day = date(2026, 12, 10)

        def at(hour, minute=0):
            return datetime.combine(day, time(hour, minute), PORTAL_TZ)

        self.assertEqual(source_scan._allowed_sources(at(21)), (["portal"], True))
        self.assertEqual(source_scan._allowed_sources(at(23)), (["course", "thnn"], True))
        self.assertEqual(source_scan._allowed_sources(at(0, 45)), ([], True))
        self.assertEqual(source_scan._allowed_sources(at(1)), ([], False))
        self.assertEqual(source_scan._allowed_sources(at(3, 59)), ([], False))
        self.assertEqual(source_scan._allowed_sources(at(13, 30)), (["course", "thnn"], True))


class MoodleScanTest(unittest.TestCase):
    def test_batched_months_only_record_complete_matching_responses(self):
        first = date(2026, 12, 1)
        next_month = date(2027, 1, 1)
        today = datetime(2026, 12, 10, 12, tzinfo=PORTAL_TZ)
        stamp = int(datetime(2026, 12, 12, 18, tzinfo=PORTAL_TZ).timestamp())
        rows = [
            {"timestamp": int(datetime(2026, 12, day, tzinfo=PORTAL_TZ).timestamp()), "events": []}
            for day in range(1, 32)
        ]
        rows[11]["events"] = [{"id": 1, "timesort": stamp}]
        rows[8]["events"] = [{"id": 2, "timesort": rows[8]["timestamp"]}]
        response = {"error": False, "data": {"date": {"year": 2026, "mon": 12}, "weeks": [{"days": rows}]}}
        requests = [{"args": {"year": period.year, "month": period.month}} for period in [first, next_month]]
        with patch("ics.observations._observe", return_value=True) as observe:
            result = observe_deadline_months(123, "course", requests, [response, {"error": True}], today)
            self.assertEqual(result, {first})
            self.assertEqual(list(observe.call_args.args[2]), [{"id": 1, "timesort": stamp}])
            self.assertEqual(observe.call_args.kwargs["coverage"][first], {
                "start": "2026-12-10", "end_exclusive": "2027-01-01",
            })
            self.assertEqual(observe_deadline_months(123, "course", requests[1:], [response], today), set())
            rows.pop()
            self.assertEqual(observe_deadline_months(123, "course", requests[:1], [response], today), set())

    def test_existing_moodle_month_is_reused_when_it_covers_needed_dates(self):
        now = datetime(2026, 12, 28, 23, tzinfo=PORTAL_TZ)
        december = date(2026, 12, 1)
        coverage = {("course", december): {
            "observed_at": now - timedelta(hours=3),
            "details": {"start": "2026-12-28", "end_exclusive": "2027-01-01"},
        }}
        external_id = "00000000-0000-4000-8000-000000000001"
        needed = source_scan.deadline_plan(now, "course", external_id, coverage, now - timedelta(hours=3))
        self.assertEqual(needed, [date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1)])
