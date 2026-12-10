from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

import database as db
from redisManager import redisClient
from utils import decryptData, log

from . import config, repository
from .mapper import PORTAL_TZ


SOURCE_WINDOWS = {
    "portal": ((time(21), time(23)),),
    "course": ((time(23), time.max), (time(0), time(0, 45)), (time(13, 30), time(16))),
    "thnn": ((time(23), time.max), (time(0), time(0, 45)), (time(13, 30), time(16))),
}
MAINTENANCE = (time(1), time(4))
LOOKAHEAD = 30
NEAR_DEADLINES = 14
FULL_DEADLINES = 90
LEASE_MINUTES = 4
MAX_JOBS_PER_TICK = 4


def _now():
    return datetime.now(timezone.utc)


def months_in_range(start, until):
    """Month starts intersecting [start, until)."""
    month = start.replace(day=1)
    while month < until:
        yield month
        month = (month + timedelta(days=32)).replace(day=1)


def month_days(rows, month):
    days = set()
    for row in rows:
        raw, count = row.get("date"), row.get("total")
        if not isinstance(raw, str) or type(count) is not int or count < 0:
            raise ValueError("invalid Portal month schedule")
        day = datetime.strptime(raw, "%d/%m/%Y").date()
        if day.replace(day=1) != month:
            raise ValueError("unexpected day in Portal month schedule")
        if count:
            days.add(day)
    return days


def _in_window(clock, windows):
    return any(start <= clock < end for start, end in windows)


def _allowed_sources(now):
    clock = now.astimezone(PORTAL_TZ).time()
    if _in_window(clock, (MAINTENANCE,)):
        return [], False
    return [source for source, windows in SOURCE_WINDOWS.items() if _in_window(clock, windows)], True


def enqueue_due(chat_id=None):
    if not config.api_url():
        return
    from celeryApp import app

    sources, requested_allowed = _allowed_sources(_now())
    if not requested_allowed:
        return
    with db.transaction(dictCursor=True) as (_, cursor):
        cursor.execute("""
            WITH candidates AS (
                SELECT j.external_id, j.source, s.chat_id
                FROM ics_scan_jobs j JOIN ics_subscriptions s USING (external_id)
                WHERE j.due_at <= NOW() AND (j.lease_until IS NULL OR j.lease_until <= NOW())
                    AND NOT s.delete_pending AND (%s::text IS NULL OR s.chat_id = %s)
                    AND (j.source = ANY(%s) OR j.requested_at IS NOT NULL)
                ORDER BY j.requested_at IS NULL, j.due_at, j.external_id, j.source
                LIMIT %s FOR UPDATE OF j SKIP LOCKED
            )
            UPDATE ics_scan_jobs j SET lease_until = NOW() + %s
            FROM candidates c WHERE j.external_id = c.external_id AND j.source = c.source
            RETURNING c.chat_id, j.external_id, j.source, j.lease_until
        """, (chat_id, chat_id, sources, MAX_JOBS_PER_TICK, timedelta(minutes=LEASE_MINUTES)))
        rows = cursor.fetchall()
    for index, row in enumerate(rows):
        try:
            app.send_task(
                "tasks.icsFetchTask",
                args=(row["chat_id"], row["external_id"], row["source"], row["lease_until"].isoformat()),
                countdown=0 if chat_id else 5 * index, expires=90, retry=False,
            )
        except Exception:
            db.execute("""
                UPDATE ics_scan_jobs SET lease_until = NULL
                WHERE external_id = %s AND source = %s AND lease_until = %s
            """, (row["external_id"], row["source"], row["lease_until"]))
            log("WARN", "Không thể đưa lượt lấy nguồn ICS vào hàng đợi.")


def _coverage(external_id, scopes, start, until):
    rows = db.fetchAll("""
        SELECT scope, period, observed_at, details FROM ics_scan_coverage
        WHERE external_id = %s AND scope = ANY(%s) AND period >= %s AND period < %s
    """, (external_id, scopes, start.replace(day=1), until), dictResult=True)
    return {(row["scope"], row["period"]): row for row in rows}


def _fresh(row, now, lifetime, requested_at):
    minimum = now - lifetime
    if requested_at:
        minimum = max(minimum, requested_at - timedelta(minutes=15))
    return bool(row and row["observed_at"] >= minimum)


def portal_plan(now, coverage, requested_at):
    today = now.astimezone(PORTAL_TZ).date()
    start = today + timedelta(days=1)
    until = start + timedelta(days=LOOKAHEAD)
    for month in months_in_range(start, until):
        row = coverage.get(("portal_month", month))
        if not _fresh(row, now, timedelta(hours=20), requested_at):
            return "month", month
        for value in row["details"]["days"]:
            day = date.fromisoformat(value)
            if start <= day < until:
                lifetime = timedelta(hours=20 if day < start + timedelta(days=7) else 144)
                if not _fresh(coverage.get(("portal_day", day)), now, lifetime, requested_at):
                    return "day", day
    return None


def deadline_plan(now, source, external_id, coverage, requested_at):
    local = now.astimezone(PORTAL_TZ)
    today = local.date()
    cohort_day = (local - timedelta(minutes=45)).date() if local.hour == 0 else today
    cohort = UUID(external_id).int % 7
    full = requested_at is not None or cohort == cohort_day.weekday()
    if time(13, 30) <= local.time() < time(16):
        full = full or cohort == (today - timedelta(days=1)).weekday()
    until = today + timedelta(days=FULL_DEADLINES if full else NEAR_DEADLINES)
    months = []
    for month in months_in_range(today, until):
        row = coverage.get((source, month))
        next_month = (month + timedelta(days=32)).replace(day=1)
        if (not _fresh(row, now, timedelta(hours=20), requested_at)
                or date.fromisoformat(row["details"]["start"]) > max(today, month)
                or date.fromisoformat(row["details"]["end_exclusive"]) < min(until, next_month)):
            months.append(month)
    return months


def _next_due(job, now, *, complete=False, delay=60):
    due = now + (timedelta(hours=18 if job["source"] != "portal" else 20)
                 if complete else timedelta(seconds=delay))
    db.execute("""
        UPDATE ics_scan_jobs SET
            due_at = CASE WHEN requested_at IS NOT NULL AND requested_at IS DISTINCT FROM %s::timestamptz
                          THEN NOW() ELSE %s END,
            lease_until = NULL,
            requested_at = CASE WHEN %s AND requested_at IS NOT DISTINCT FROM %s::timestamptz
                                THEN NULL ELSE requested_at END
        WHERE external_id = %s AND source = %s AND lease_until = %s
    """, (job["requested_at"], due, complete, job["requested_at"],
          job["external_id"], job["source"], job["lease_until"]))


def process_job(chat_id, external_id, source, lease):
    if not config.api_url() or source not in SOURCE_WINDOWS:
        return
    job = db.fetchOne("""
        UPDATE ics_scan_jobs j SET lease_until = NOW() + %s
        FROM ics_subscriptions s
        WHERE j.external_id = s.external_id AND j.external_id = %s AND j.source = %s AND j.lease_until = %s
            AND j.lease_until > NOW() AND s.chat_id = %s AND NOT s.delete_pending
        RETURNING j.*, s.chat_id, s.portal_since, s.deadline_since
    """, (timedelta(minutes=LEASE_MINUTES), external_id, source, lease, str(chat_id)), dictResult=True)
    if not job:
        return
    now = _now()
    enabled_since = job["portal_since" if source == "portal" else "deadline_since"]
    if enabled_since is None:
        return
    sources, requested_allowed = _allowed_sources(now)
    if source not in sources and not (job["requested_at"] and requested_allowed):
        _next_due(job, now, delay=60)
        return
    try:
        today = now.astimezone(PORTAL_TZ).date()
        scopes = ["portal_day", "portal_month"] if source == "portal" else [source]
        coverage = _coverage(external_id, scopes, today, today + timedelta(days=FULL_DEADLINES + 1))
        plan = (
            portal_plan(now, coverage, job["requested_at"])
            if source == "portal" else deadline_plan(now, source, external_id, coverage, job["requested_at"])
        )
        if not plan:
            _next_due(job, now, complete=True)
            return
        credentials = db.getUserCredentials(chat_id)
        if not credentials:
            _next_due(job, now, delay=3600)
            return
        _next_due(job, _now(), delay=_read(job, plan, credentials, now))
    except Exception:
        _next_due(job, _now(), delay=900)
        log("WARN", "Không thể hoàn tất lượt lấy nguồn ICS.")


def _read(job, plan, credentials, now):
    import courseService
    import portalService

    source = job["source"]
    chat_id = job["chat_id"]
    host_lock = redisClient.lock(f"ics:school:{source}", timeout=150, blocking_timeout=0)
    if not host_lock.acquire():
        return 60
    try:
        key = f"ics:school-cooldown:{source}"
        if source == "portal":
            cached = bool(redisClient.exists(f"auth:portal-mobile:{chat_id}"))
        else:
            cached = bool(redisClient.exists(f"auth:{source}:{chat_id}"))
        if not redisClient.set(key, "1", nx=True, ex=5 if cached else 20):
            return max(60, redisClient.ttl(key))
        user = decryptData(credentials["uth_user"])
        password = decryptData(credentials["uth_pass"])
        if source == "portal":
            return _read_portal(portalService, job, plan, user, password, now, key)
        complete, retry_after, throttled = courseService.fetchIcsDeadlineMonths(chat_id, user, password, source, plan)
        if throttled:
            redisClient.set(key, "1", ex=min(retry_after, 86400))
        return max(60, retry_after) if set(plan) == complete else max(900, retry_after)
    finally:
        host_lock.release()


def _read_portal(portal, job, plan, user, password, now, cooldown_key):
    kind, day = plan
    chat_id = job["chat_id"]
    if kind == "month":
        rows, error = portal.get_classes_by_month(chat_id, user, password, day)
    else:
        rows, error = portal.getClassesByDate(chat_id, user, password, day.strftime("%d/%m/%Y"))
    if rows is False:
        if error == portal.uthMobile.LIMITED:
            delay = max(60, redisClient.ttl(portal._login_status_key(chat_id)))
            redisClient.set(cooldown_key, "1", ex=delay)
            return delay
        return 900
    if kind == "month":
        days = month_days(rows, day)
        with db.transaction() as (_, cursor):
            cursor.execute("""
                SELECT 1 FROM ics_subscriptions WHERE external_id = %s AND NOT delete_pending AND portal_since <= %s
            """, (job["external_id"], now))
            if cursor.fetchone():
                repository.remember_coverage(cursor, job["external_id"], "portal_month", {
                    day: {"days": [item.isoformat() for item in sorted(days)]},
                }, now)
    elif not db.fetchOne("""
        SELECT 1 FROM ics_scan_coverage WHERE external_id = %s AND scope = 'portal_day'
            AND period = %s AND observed_at >= %s
    """, (job["external_id"], day, now)):
        return 900
    return 0
