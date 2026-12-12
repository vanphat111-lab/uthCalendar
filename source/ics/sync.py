from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

import database as db
from utils import log

from . import config, repository
from .client import Client, upsert_change
from .errors import ICSError, ProtocolError, RateLimited, Unavailable


MAX_FAILURES = 5
SOURCES = {"portal": "Portal", "deadline": "Deadline"}


def _now():
    return datetime.now(timezone.utc)


def _sources(row):
    return [source for source in SOURCES if row[f"{source}_since"] is not None]


def settings(chat_id):
    return db.fetchOne("""
        SELECT external_id, caldera_enabled, portal_since, deadline_since, delete_pending,
            last_synced_at, last_error
        FROM ics_subscriptions WHERE chat_id = %s
    """, (str(chat_id),), dictResult=True)


def set_source(chat_id, source, enabled):
    if source not in SOURCES:
        raise ProtocolError("invalid_source")
    if enabled and not config.api_url():
        raise ProtocolError("ics_unconfigured")
    chat_id = str(chat_id)
    now = _now()
    column = f"{source}_since"
    with db.transaction(dictCursor=True) as (_, cursor):
        cursor.execute("SELECT 1 FROM users WHERE chat_id = %s FOR UPDATE", (chat_id,))
        if cursor.fetchone() is None:
            raise ProtocolError("registration_required")
        row = repository.lock_subscription(cursor, chat_id)
        if row and row["delete_pending"]:
            raise ProtocolError("revocation_pending")
        if row is None:
            if not enabled:
                return
            cursor.execute("""
                INSERT INTO ics_subscriptions (chat_id, external_id)
                VALUES (%s, %s)
                RETURNING *
            """, (chat_id, str(uuid4())))
            row = cursor.fetchone()
        if enabled == (row[column] is not None):
            return
        cursor.execute(f"""
            UPDATE ics_subscriptions
            SET {column} = %s, caldera_enabled = TRUE, retry_at = NULL, last_error = NULL, failures = 0
            WHERE chat_id = %s
        """, (now if enabled else None, chat_id))
        if enabled:
            repository.queue_scan(cursor, row["external_id"], source)
        else:
            cursor.execute(
                "DELETE FROM ics_scan_jobs WHERE external_id = %s AND source = ANY(%s)",
                (row["external_id"], list(repository.scan_sources(source))),
            )


def request_delete(chat_id):
    with db.transaction(dictCursor=True) as (_, cursor):
        row = repository.lock_subscription(cursor, chat_id)
        if not row or row["delete_pending"]:
            return
        repository.queue_revocation(cursor, row)
        cursor.execute("""
            UPDATE ics_subscriptions SET delete_pending = TRUE,
                portal_since = NULL, deadline_since = NULL
            WHERE chat_id = %s
        """, (str(chat_id),))
        cursor.execute("DELETE FROM ics_events WHERE external_id = %s", (row["external_id"],))
        cursor.execute("DELETE FROM ics_portal_duplicates WHERE external_id = %s", (row["external_id"],))
        cursor.execute("DELETE FROM ics_portal_aliases WHERE external_id = %s", (row["external_id"],))
        cursor.execute("DELETE FROM ics_scan_jobs WHERE external_id = %s", (row["external_id"],))
        cursor.execute("DELETE FROM ics_scan_coverage WHERE external_id = %s", (row["external_id"],))
        return row["external_id"]


def request_sync(chat_id):
    with db.transaction(dictCursor=True) as (_, cursor):
        row = repository.lock_subscription(cursor, chat_id)
        if not row or row["delete_pending"] or not _sources(row):
            raise ProtocolError("source_disabled")
        cursor.execute("""
            UPDATE ics_subscriptions SET retry_at = NULL, failures = 0, last_error = 'manual_sync'
            WHERE chat_id = %s
        """, (str(chat_id),))
        for source in _sources(row):
            repository.queue_scan(cursor, row["external_id"], source)


def _sync_batch(cursor, client, row, sources):
    external_id = row["external_id"]
    mode = repository.OBSERVATION_MODE
    events = repository.pending_events(cursor, external_id, mode, sources)
    if events:
        client.batch([upsert_change(event) for event in events])
        repository.mark_published(cursor, external_id, mode, events)
        cursor.execute("UPDATE ics_subscriptions SET last_synced_at = NOW() WHERE chat_id = %s", (row["chat_id"],))

    if "portal" not in sources:
        return
    cursor.execute("""
        SELECT d.duplicate_uid, d.keep_uid, e.version FROM ics_portal_duplicates d
        JOIN ics_events e ON e.external_id = d.external_id AND e.uid = d.duplicate_uid AND e.mode = %s
        JOIN ics_events k ON k.external_id = d.external_id AND k.uid = d.keep_uid AND k.mode = e.mode
        WHERE d.external_id = %s AND k.published ORDER BY d.duplicate_uid LIMIT 100 FOR UPDATE OF e, d
    """, (mode, external_id))
    duplicates = cursor.fetchall()
    if duplicates:
        client.batch([{"operation": "delete", "uid": str(d["duplicate_uid"]), "version": d["version"] + 1}
                      for d in duplicates])
        for d in duplicates:
            cursor.execute("UPDATE ics_portal_aliases SET event_uid = %s WHERE external_id = %s AND event_uid = %s",
                           (d["keep_uid"], external_id, d["duplicate_uid"]))
            cursor.execute("DELETE FROM ics_events WHERE external_id = %s AND mode = %s AND uid = %s",
                           (external_id, mode, d["duplicate_uid"]))
            cursor.execute("DELETE FROM ics_portal_duplicates WHERE external_id = %s AND duplicate_uid = %s",
                           (external_id, d["duplicate_uid"]))


def _failure(cursor, row, exc):
    count = row["failures"] + 1
    retryable = isinstance(exc, (Unavailable, RateLimited, ProtocolError))
    delay = max(15 * 2 ** (min(count, MAX_FAILURES) - 1), exc.retry_after or 0)
    retry_at = _now() + timedelta(seconds=min(delay, 86400)) if retryable and count < MAX_FAILURES else None
    cursor.execute("""
        UPDATE ics_subscriptions SET last_error = %s, failures = %s, retry_at = %s
        WHERE chat_id = %s
    """, (exc.code, count, retry_at, row["chat_id"]))
    log("WARN", f"Đồng bộ ICS gặp lỗi ({exc.code}).")


def process_subscription(chat_id, *, external_id=None):
    with db.transaction(dictCursor=True) as (_, cursor):
        row = repository.lock_subscription(cursor, chat_id, skip_locked=True)
        if not row or row["delete_pending"] or (row["retry_at"] and row["retry_at"] > _now()):
            return
        if external_id is not None and row["external_id"] != external_id:
            return
        if row["failures"] and not row["retry_at"]:
            return
        sources = _sources(row)
        if not sources or not row["caldera_enabled"]:
            return
        try:
            _sync_batch(cursor, Client(row["external_id"]), row, sources)
        except ICSError as exc:
            _failure(cursor, row, exc)
        else:
            cursor.execute("""
                UPDATE ics_subscriptions SET last_error = NULL, failures = 0, retry_at = NULL WHERE chat_id = %s
            """, (row["chat_id"],))


def process_revocations(*, stop_at=None, external_id=None):
    # Keep the intent after any failure, including when both source switches are off.
    for _ in range(1 if external_id else 4):
        if stop_at is not None and monotonic() >= stop_at:
            break
        with db.transaction(dictCursor=True) as (_, cursor):
            cursor.execute("""
                SELECT * FROM caldera_cleanups WHERE retry_at <= NOW()
                    AND (%s::uuid IS NULL OR external_id = %s)
                ORDER BY retry_at LIMIT 1 FOR UPDATE SKIP LOCKED
            """, (external_id, external_id))
            row = cursor.fetchone()
            if not row:
                break
            try:
                client = Client(row["external_id"])
                if row["requested"]:
                    result = client.request("GET", "/v1/sync/calendars/cleanup")
                else:
                    result = {}
                if not row["requested"] or result.get("failed_events") or result.get("last_error"):
                    result = client.request("DELETE", "/v1/sync/calendars", status=(200, 202))
                if result.get("status") != "completed":
                    cursor.execute("UPDATE caldera_cleanups SET requested = TRUE, retry_at = NOW() + INTERVAL '1 minute' WHERE external_id = %s",
                                   (row["external_id"],))
                    continue
            except ICSError as exc:
                delay = max(min(60 * 2 ** min(row["attempts"], 7), 7200), exc.retry_after or 0)
                cursor.execute("""
                    UPDATE caldera_cleanups SET attempts = attempts + 1, retry_at = NOW() + %s
                    WHERE external_id = %s
                """, (timedelta(seconds=min(delay, 86400)), row["external_id"]))
                log("WARN", f"Thu hồi lịch ICS chưa hoàn tất ({exc.code}).")
            else:
                cursor.execute("DELETE FROM caldera_cleanups WHERE external_id = %s", (row["external_id"],))
    db.execute("""
        DELETE FROM ics_subscriptions s WHERE s.delete_pending
            AND NOT EXISTS (SELECT 1 FROM caldera_cleanups r WHERE r.external_id = s.external_id)
    """)


def ready_subscriptions():
    return db.fetchAll("""
        SELECT s.chat_id FROM ics_subscriptions s
        WHERE NOT s.delete_pending AND (s.retry_at <= NOW() OR (s.retry_at IS NULL AND s.failures = 0))
            AND s.caldera_enabled AND ((s.portal_since IS NOT NULL AND EXISTS (
                    SELECT 1 FROM ics_portal_duplicates d WHERE d.external_id = s.external_id
                ))
                OR EXISTS (
                    SELECT 1 FROM ics_events e WHERE e.external_id = s.external_id AND e.mode = %s AND NOT e.published
                        AND ((e.source = 'portal' AND s.portal_since IS NOT NULL)
                            OR (e.source = 'deadline' AND s.deadline_since IS NOT NULL))
                ))
        ORDER BY s.last_synced_at NULLS FIRST, s.chat_id
        LIMIT 12
    """, (repository.OBSERVATION_MODE,), dictResult=True)
