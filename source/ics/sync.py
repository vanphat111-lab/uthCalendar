from datetime import datetime, timedelta, timezone
import re
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import database as db
from utils import decryptData, encryptData, log

from . import config, repository
from .client import Client, resource_id
from .errors import (
    ExternalIdConflict, ICSError, ProtocolError, RateLimited, ResourceNotFound,
    RevisionConflict, Unavailable,
)
from .http import get_transport


METADATA = {"properties": [["name", {}, "text", "UTHCalendar"]]}
FEED_PATH = re.compile(r"/feeds/[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]\.ics$")
MAX_FAILURES = 5
MAX_DELETE_ATTEMPTS = 8
SERVER_PROPERTIES = {"dtstamp", "created", "last-modified", "sequence"}
SOURCES = {"portal": "Portal", "deadline": "Deadline"}


def _client():
    return Client(get_transport())


def _now():
    return datetime.now(timezone.utc)


def _sources(row):
    return [source for source in SOURCES if row[f"{source}_since"] is not None]


def settings(chat_id):
    return db.fetchOne("""
        SELECT calendar_id, portal_since, deadline_since, delete_pending, rotate_revision,
            last_synced_at, last_error, feed_url_encrypted IS NOT NULL AS has_feed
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
            SET {column} = %s, retry_at = NULL, last_error = NULL, failures = 0
            WHERE chat_id = %s
        """, (now if enabled else None, chat_id))
        if enabled:
            repository.queue_scan(cursor, row["external_id"], source)
        else:
            cursor.execute(
                "DELETE FROM ics_scan_jobs WHERE external_id = %s AND source = ANY(%s)",
                (row["external_id"], list(repository.scan_sources(source))),
            )


def feed_url(chat_id):
    row = db.fetchOne("""
        SELECT feed_url_encrypted FROM ics_subscriptions
        WHERE chat_id = %s AND NOT delete_pending AND rotate_revision IS NULL
    """, (str(chat_id),))
    return decryptData(row[0]) if row else None


def request_rotation(chat_id):
    with db.transaction(dictCursor=True) as (_, cursor):
        row = repository.lock_subscription(cursor, chat_id)
        if not row or row["delete_pending"] or not row["calendar_id"]:
            raise ProtocolError("calendar_required")
        if row["rotate_revision"] is None:
            current = _read_calendar(_client(), row["calendar_id"], row["external_id"])
            revision = current.revision
        else:
            revision = row["rotate_revision"]
        cursor.execute("""
            UPDATE ics_subscriptions SET rotate_revision = %s, retry_at = NULL, last_error = NULL, failures = 0
            WHERE chat_id = %s
        """, (revision, str(chat_id)))


def request_delete(chat_id):
    with db.transaction(dictCursor=True) as (_, cursor):
        row = repository.lock_subscription(cursor, chat_id)
        if not row or row["delete_pending"]:
            return
        repository.queue_revocation(cursor, row)
        cursor.execute("""
            UPDATE ics_subscriptions SET delete_pending = TRUE, feed_url_encrypted = NULL,
                portal_since = NULL, deadline_since = NULL, rotate_revision = NULL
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


def _read_calendar(client, calendar_id, external_id):
    response = client.get_calendar(calendar_id)
    if response.data.get("id") != calendar_id or response.data.get("external_id") != external_id:
        raise ProtocolError("unexpected_calendar")
    return response


def _save_feed(cursor, row, response):
    calendar_id = resource_id(response.data.get("id"))
    if (response.data.get("external_id") != row["external_id"]
            or (row["calendar_id"] and row["calendar_id"] != calendar_id)):
        raise ProtocolError("unexpected_calendar")
    value = response.data.get("feed_url")
    try:
        parsed = urlsplit(value) if isinstance(value, str) else None
        if (not parsed or parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not FEED_PATH.search(parsed.path)):
            raise ValueError
    except ValueError:
        raise ProtocolError("invalid_feed_response") from None
    cursor.execute("""
        UPDATE ics_subscriptions SET calendar_id = %s, feed_url_encrypted = %s, rotate_revision = NULL
        WHERE chat_id = %s
    """, (calendar_id, encryptData(value), row["chat_id"]))


def _provision(cursor, client, row):
    external_id = row["external_id"]
    calendar_id = client.lookup_calendar(external_id)
    if calendar_id is None:
        try:
            response = client.create_calendar(external_id, metadata=METADATA)
        except ExternalIdConflict:
            calendar_id = client.lookup_calendar(external_id)
            if calendar_id is None:
                raise ProtocolError("lookup_after_create_conflict") from None
        else:
            _save_feed(cursor, row, response)
            return
    # A committed create with a lost response cannot return its previous URL.
    revision = _read_calendar(client, calendar_id, external_id).revision
    cursor.execute("""
        UPDATE ics_subscriptions SET calendar_id = %s, rotate_revision = %s WHERE chat_id = %s
    """, (calendar_id, revision, row["chat_id"]))


def _rotate(cursor, client, row):
    calendar_id = row["calendar_id"]
    revision = row["rotate_revision"]
    try:
        response = client.rotate_token(calendar_id, revision)
    except RevisionConflict:
        # Resolve lost responses and outside writes while the rotation is still requested.
        revision = _read_calendar(client, calendar_id, row["external_id"]).revision
        response = client.rotate_token(calendar_id, revision)
    _save_feed(cursor, row, response)


def _properties(event):
    return {prop[0]: prop for prop in event["component"][1] if prop[0] not in SERVER_PROPERTIES}


def _listed_events(client, calendar_id, revision):
    cursor = None
    seen_cursors = set()
    while True:
        page = client.list_events(calendar_id, cursor=cursor, limit=200)
        if page.revision != revision:
            raise RevisionConflict("revision_mismatch")
        yield from page.data["items"]
        cursor = page.data.get("next_cursor")
        if not cursor:
            break
        if cursor in seen_cursors:
            raise ProtocolError("invalid_event_cursor")
        seen_cursors.add(cursor)


def _reconcile(client, calendar_id, revision, events):
    remaining = {row["uid"]: row for row in events}
    for remote in _listed_events(client, calendar_id, revision):
        props = _properties(remote)
        uid = props.get("uid", [None] * 4)[3]
        row = remaining.get(uid)
        if row and props == _properties(row["component"]) and remote["component"][2] == row["component"]["component"][2]:
            del remaining[uid]
            if not remaining:
                break
    return [row["component"] for row in remaining.values()]


def _portal_duplicate_matches(remote, expected):
    def producer_properties(event):
        return sorted(
            (prop for prop in event["component"][1] if prop[0] not in SERVER_PROPERTIES),
            key=lambda prop: prop[0],
        )

    return (
        remote["component"][0] == expected["component"][0] == "vevent"
        and producer_properties(remote) == producer_properties(expected)
        and remote["component"][2] == expected["component"][2]
    )


def _repair_portal_duplicates(cursor, client, row):
    cursor.execute("""
        SELECT d.duplicate_uid, d.keep_uid, duplicate.component
        FROM ics_portal_duplicates d
        JOIN ics_events duplicate ON duplicate.external_id = d.external_id
            AND duplicate.uid = d.duplicate_uid AND duplicate.mode = %s AND duplicate.source = 'portal'
        JOIN ics_events keeper ON keeper.external_id = d.external_id
            AND keeper.uid = d.keep_uid AND keeper.mode = duplicate.mode AND keeper.source = 'portal'
        WHERE d.external_id = %s AND keeper.published
        ORDER BY d.duplicate_uid LIMIT 10
    """, (repository.OBSERVATION_MODE, row["external_id"]))
    candidates = cursor.fetchall()
    if not candidates:
        return
    calendar_id = row["calendar_id"]
    revision = _read_calendar(client, calendar_id, row["external_id"]).revision
    wanted = {candidate[key] for candidate in candidates for key in ("keep_uid", "duplicate_uid")}
    remote_events = {}
    for event in _listed_events(client, calendar_id, revision):
        props = _properties(event)
        uid = props.get("uid", [None] * 4)[3]
        if uid in wanted and "recurrence-id" not in props:
            remote_events[uid] = event
            if remote_events.keys() >= wanted:
                break

    for candidate in candidates:
        keep_uid, duplicate_uid = candidate["keep_uid"], candidate["duplicate_uid"]
        duplicate = remote_events.get(duplicate_uid)
        if keep_uid not in remote_events or (duplicate and not _portal_duplicate_matches(duplicate, candidate["component"])):
            # An outside writer changed the evidence. Do not delete either event.
            log("WARN", "Bỏ qua dọn trùng Portal vì dữ liệu feed đã thay đổi.")
        else:
            if duplicate:
                revision = client.delete_event(calendar_id, duplicate["id"], revision).revision
            cursor.execute("""
                DELETE FROM ics_events WHERE external_id = %s AND mode = %s AND uid = %s AND source = 'portal'
            """, (row["external_id"], repository.OBSERVATION_MODE, duplicate_uid))
            cursor.execute("""
                UPDATE ics_portal_aliases SET event_uid = %s WHERE external_id = %s AND event_uid = %s
            """, (keep_uid, row["external_id"], duplicate_uid))
        cursor.execute("""
            DELETE FROM ics_portal_duplicates WHERE external_id = %s AND duplicate_uid = %s
        """, (row["external_id"], duplicate_uid))


def _sync_batch(cursor, client, row, sources):
    mode = repository.OBSERVATION_MODE
    calendar_id = row["calendar_id"]
    reconcile = row["last_error"] is not None
    for attempt in range(2):
        events = repository.pending_events(cursor, row["external_id"], mode, sources)
        if not events:
            return
        try:
            revision = _read_calendar(client, calendar_id, row["external_id"]).revision
            pending = _reconcile(client, calendar_id, revision, events) if reconcile else [
                event["component"] for event in events
            ]
            if pending:
                client.batch_upsert(calendar_id, revision, pending)
            repository.mark_published(cursor, row["external_id"], mode, events)
            cursor.execute("UPDATE ics_subscriptions SET last_synced_at = NOW() WHERE chat_id = %s", (row["chat_id"],))
            return
        except RevisionConflict:
            if attempt:
                raise
            reconcile = True


def _failure(cursor, row, exc):
    count = row["failures"] + 1
    retryable = isinstance(exc, (Unavailable, RateLimited, RevisionConflict, ProtocolError))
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
        if not sources and row["rotate_revision"] is None:
            return
        try:
            client = _client()
            if row["rotate_revision"] is not None:
                _rotate(cursor, client, row)
            elif not row["calendar_id"]:
                _provision(cursor, client, row)
            else:
                _sync_batch(cursor, client, row, sources)
                if "portal" in sources:
                    _repair_portal_duplicates(cursor, client, row)
        except ICSError as exc:
            _failure(cursor, row, exc)
        else:
            cursor.execute("""
                UPDATE ics_subscriptions SET last_error = NULL, failures = 0, retry_at = NULL WHERE chat_id = %s
            """, (row["chat_id"],))


def _revoke(cursor, client, row):
    external_id = row["external_id"]
    calendar_id = row["calendar_id"]
    delete_attempts = row["delete_attempts"]
    if calendar_id is None:
        calendar_id = client.lookup_calendar(external_id)
        if calendar_id is None:
            return
        cursor.execute(
            "UPDATE ics_revocations SET calendar_id = %s WHERE external_id = %s",
            (calendar_id, external_id),
        )
    for attempt in range(2):
        try:
            current = _read_calendar(client, calendar_id, external_id)
            if delete_attempts >= MAX_DELETE_ATTEMPTS:
                raise ProtocolError("ics_revocation_needs_review")
            delete_attempts += 1
            cursor.execute(
                "UPDATE ics_revocations SET delete_attempts = %s WHERE external_id = %s",
                (delete_attempts, external_id),
            )
            client.delete_calendar(calendar_id, current.revision)
            return
        except ResourceNotFound:
            return
        except RevisionConflict:
            if attempt:
                raise


def process_revocations(*, stop_at=None, external_id=None):
    # Keep the intent after any failure, including when both source switches are off.
    for _ in range(1 if external_id else 4):
        if stop_at is not None and monotonic() >= stop_at:
            break
        with db.transaction(dictCursor=True) as (_, cursor):
            cursor.execute("""
                SELECT * FROM ics_revocations WHERE retry_at <= NOW()
                    AND (%s::uuid IS NULL OR external_id = %s)
                ORDER BY retry_at LIMIT 1 FOR UPDATE SKIP LOCKED
            """, (external_id, external_id))
            row = cursor.fetchone()
            if not row:
                break
            try:
                _revoke(cursor, _client(), row)
            except ICSError as exc:
                delay = max(min(60 * 2 ** min(row["attempts"], 7), 7200), exc.retry_after or 0)
                cursor.execute("""
                    UPDATE ics_revocations SET attempts = attempts + 1, retry_at = NOW() + %s
                    WHERE external_id = %s
                """, (timedelta(seconds=min(delay, 86400)), row["external_id"]))
                log("WARN", f"Thu hồi lịch ICS chưa hoàn tất ({exc.code}).")
            else:
                cursor.execute("DELETE FROM ics_revocations WHERE external_id = %s", (row["external_id"],))
    db.execute("""
        DELETE FROM ics_subscriptions s WHERE s.delete_pending
            AND NOT EXISTS (SELECT 1 FROM ics_revocations r WHERE r.external_id = s.external_id)
    """)


def ready_subscriptions():
    return db.fetchAll("""
        SELECT s.chat_id FROM ics_subscriptions s
        WHERE NOT s.delete_pending AND (s.retry_at <= NOW() OR (s.retry_at IS NULL AND s.failures = 0))
            AND (s.rotate_revision IS NOT NULL
                OR (s.calendar_id IS NULL AND (s.portal_since IS NOT NULL OR s.deadline_since IS NOT NULL))
                OR (s.portal_since IS NOT NULL AND EXISTS (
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
