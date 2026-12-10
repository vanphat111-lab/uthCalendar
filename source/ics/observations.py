from datetime import datetime, timedelta

import database as db
from redisManager import redisClient
from utils import log

from . import config, repository
from .mapper import PORTAL_TZ, deadline_event, portal_event


def observe_portal(chat_id, rows, observed_at, *, expected_day=None):
    _observe(
        chat_id, "portal", rows, observed_at,
        lambda external_id, item: portal_event(external_id, item, expected_day=expected_day),
        scope="portal_day", coverage={expected_day: {}} if expected_day is not None else None,
        require_all=True,
    )


def observe_deadlines(chat_id, rows, observed_at, system):
    _observe(
        chat_id, "deadline", rows, observed_at,
        lambda external_id, item: deadline_event(external_id, item, system),
    )


def observe_deadline_months(chat_id, system, payload, responses, observed_at):
    if not isinstance(responses, list) or len(responses) != len(payload):
        return set()
    today = observed_at.astimezone(PORTAL_TZ).date()
    before = today + timedelta(days=90)
    events = {}
    coverage = {}
    for request, response in zip(payload, responses, strict=True):
        try:
            if response["error"] is not False:
                continue
            period = datetime(int(request["args"]["year"]), int(request["args"]["month"]), 1).date()
            data = response["data"]
            if (data["date"]["year"], data["date"]["mon"]) != (period.year, period.month):
                continue
            weeks = data["weeks"]
            if not isinstance(weeks, list) or not weeks:
                continue
            rows = {}
            days = set()
            month_end = (period + timedelta(days=32)).replace(day=1)
            for week in weeks:
                if not isinstance(week["days"], list) or not week["days"]:
                    raise ValueError
                for day in week["days"]:
                    if type(day["timestamp"]) is not int or not isinstance(day["events"], list):
                        raise ValueError
                    day_date = datetime.fromtimestamp(day["timestamp"], tz=PORTAL_TZ).date()
                    if period <= day_date < month_end:
                        days.add(day_date)
                    for item in day["events"]:
                        if type(item["timesort"]) is not int or type(item["id"]) is not int:
                            raise ValueError
                        date = datetime.fromtimestamp(item["timesort"], tz=PORTAL_TZ).date()
                        if today <= date < before and date.replace(day=1) == period:
                            rows[item["id"]] = item
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            continue
        events.update(rows)
        if len(days) == (month_end - period).days and month_end > today and period < before:
            coverage[period] = {
                "start": max(period, today).isoformat(), "end_exclusive": min(month_end, before).isoformat(),
            }
    if _observe(
        chat_id, "deadline", events.values(), observed_at,
        lambda external_id, item: deadline_event(external_id, item, system),
        scope=system, coverage=coverage,
    ):
        return set(coverage)
    return set()


def _observe(chat_id, source, rows, observed_at, mapper, *, scope=None, coverage=None, require_all=False):
    if not (rows or coverage) or not config.api_url():
        return False
    try:
        with db.transaction(dictCursor=True) as (_, cursor):
            cursor.execute("SET LOCAL lock_timeout = '250ms'")
            cursor.execute("""
                SELECT external_id, portal_since, deadline_since
                FROM ics_subscriptions WHERE chat_id = %s AND NOT delete_pending
            """, (str(chat_id),))
            row = cursor.fetchone()
            if row is None or row[f"{source}_since"] is None or observed_at < row[f"{source}_since"]:
                return False
            events = map_observation(row["external_id"], rows, mapper)
            pending = repository.remember_events(
                cursor, row["external_id"], source, repository.OBSERVATION_MODE, events, observed_at,
            )
            if coverage and (not require_all or len(events) == len(rows)):
                repository.remember_coverage(cursor, row["external_id"], scope, coverage, observed_at)
    except Exception:
        log("WARN", "Không thể ghi nhận dữ liệu cho đồng bộ ICS.")
        return False
    if pending:
        enqueue_publication(chat_id, row["external_id"])
    return True


def enqueue_publication(chat_id, external_id):
    try:
        if redisClient.set(f"ics:publish:{external_id}", "1", ex=10, nx=True):
            from celeryApp import app

            app.send_task("tasks.icsPublishTask", args=(str(chat_id), external_id), expires=120, retry=False)
    except Exception:
        # The pending rows are durable and the periodic worker can pick them up.
        log("WARN", "Không thể đưa batch ICS vào hàng đợi ngay.")


def map_observation(external_id, rows, mapper):
    events = {}
    ambiguous = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        mapped = mapper(external_id, item)
        if mapped is None:
            continue
        uid, event = mapped
        if uid in events and events[uid] != event:
            ambiguous.add(uid)
        events[uid] = event
    return {uid: event for uid, event in events.items() if uid not in ambiguous}
