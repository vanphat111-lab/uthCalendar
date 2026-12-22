from psycopg2.extras import Json, execute_values


# Exclude pending fixtures left by early development builds.
OBSERVATION_MODE = "authorized"


SCHEMA = """
CREATE TABLE IF NOT EXISTS ics_subscriptions (
    chat_id TEXT PRIMARY KEY REFERENCES users(chat_id) ON DELETE CASCADE,
    external_id UUID NOT NULL UNIQUE,
    caldera_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    portal_since TIMESTAMPTZ,
    deadline_since TIMESTAMPTZ,
    delete_pending BOOLEAN NOT NULL DEFAULT FALSE,
    last_synced_at TIMESTAMPTZ,
    last_error TEXT,
    retry_at TIMESTAMPTZ,
    failures INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ics_events (
    external_id UUID NOT NULL REFERENCES ics_subscriptions(external_id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    mode TEXT NOT NULL,
    uid UUID NOT NULL,
    component JSONB NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    published BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (external_id, mode, uid)
);

CREATE INDEX IF NOT EXISTS ics_events_unpublished_idx
    ON ics_events(external_id, mode, source, observed_at) WHERE NOT published;

CREATE TABLE IF NOT EXISTS ics_portal_aliases (
    external_id UUID NOT NULL REFERENCES ics_subscriptions(external_id) ON DELETE CASCADE,
    alias_uid UUID NOT NULL,
    event_uid UUID NOT NULL,
    is_slot BOOLEAN NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (external_id, alias_uid)
);

CREATE INDEX IF NOT EXISTS ics_portal_aliases_event_idx ON ics_portal_aliases(external_id, event_uid)
    WHERE is_slot;

CREATE TABLE IF NOT EXISTS ics_portal_duplicates (
    external_id UUID NOT NULL REFERENCES ics_subscriptions(external_id) ON DELETE CASCADE,
    duplicate_uid UUID NOT NULL,
    keep_uid UUID NOT NULL,
    PRIMARY KEY (external_id, duplicate_uid)
);

CREATE TABLE IF NOT EXISTS ics_scan_coverage (
    external_id UUID NOT NULL REFERENCES ics_subscriptions(external_id) ON DELETE CASCADE,
    scope TEXT NOT NULL,
    period DATE NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    details JSONB NOT NULL,
    PRIMARY KEY (external_id, scope, period)
);

CREATE TABLE IF NOT EXISTS ics_scan_jobs (
    external_id UUID NOT NULL REFERENCES ics_subscriptions(external_id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    due_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    requested_at TIMESTAMPTZ,
    lease_until TIMESTAMPTZ,
    PRIMARY KEY (external_id, source)
);

CREATE INDEX IF NOT EXISTS ics_scan_jobs_due_idx ON ics_scan_jobs(source, due_at);

INSERT INTO ics_scan_jobs (external_id, source)
SELECT s.external_id, sources.name
FROM ics_subscriptions s CROSS JOIN (VALUES ('portal'), ('course'), ('thnn')) AS sources(name)
WHERE NOT s.delete_pending AND (
    (sources.name = 'portal' AND s.portal_since IS NOT NULL)
    OR (sources.name <> 'portal' AND s.deadline_since IS NOT NULL)
)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS caldera_cleanups (
    external_id UUID PRIMARY KEY,
    requested BOOLEAN NOT NULL DEFAULT FALSE,
    retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    attempts INTEGER NOT NULL DEFAULT 0
);

-- Old subscriptions must opt into sending data to the new service.
ALTER TABLE ics_subscriptions ADD COLUMN IF NOT EXISTS caldera_enabled BOOLEAN;
DELETE FROM ics_scan_jobs WHERE external_id IN
    (SELECT external_id FROM ics_subscriptions WHERE caldera_enabled IS NULL);
UPDATE ics_events SET published = FALSE WHERE external_id IN
    (SELECT external_id FROM ics_subscriptions WHERE caldera_enabled IS NULL);
UPDATE ics_subscriptions SET caldera_enabled = FALSE, portal_since = NULL, deadline_since = NULL,
    last_synced_at = NULL, failures = 0, last_error = NULL, retry_at = NULL
    WHERE caldera_enabled IS NULL;
ALTER TABLE ics_subscriptions ALTER COLUMN caldera_enabled SET DEFAULT TRUE;
CREATE SEQUENCE IF NOT EXISTS caldera_event_version;
ALTER TABLE ics_events ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;
ALTER TABLE ics_events ALTER COLUMN version SET DEFAULT (2 * nextval('caldera_event_version') + 1);
"""


def lock_subscription(cursor, chat_id, *, skip_locked=False):
    lock = "FOR NO KEY UPDATE SKIP LOCKED" if skip_locked else "FOR NO KEY UPDATE"
    cursor.execute(f"SELECT * FROM ics_subscriptions WHERE chat_id = %s {lock}", (str(chat_id),))
    return cursor.fetchone()


def remember_events(cursor, external_id, source, mode, events, observed_at):
    if not events:
        return False
    rows = execute_values(cursor, """
        INSERT INTO ics_events (external_id, source, mode, uid, component, observed_at)
        VALUES %s
        ON CONFLICT (external_id, mode, uid) DO UPDATE SET
            component = EXCLUDED.component,
            observed_at = EXCLUDED.observed_at,
            version = CASE WHEN (ics_events.component - 'timesort') = (EXCLUDED.component - 'timesort')
                           THEN ics_events.version
                           ELSE GREATEST(ics_events.version + 2, EXCLUDED.version) END,
            published = ics_events.published AND (ics_events.component - 'timesort') = (EXCLUDED.component - 'timesort')
        WHERE ics_events.observed_at < EXCLUDED.observed_at
        RETURNING published
    """, [(external_id, source, mode, uid, Json(event), observed_at) for uid, event in events.items()], fetch=True)
    return any(not row["published"] for row in rows)


def remember_coverage(cursor, external_id, scope, periods, observed_at):
    if periods:
        execute_values(cursor, """
            INSERT INTO ics_scan_coverage (external_id, scope, period, observed_at, details)
            VALUES %s
            ON CONFLICT (external_id, scope, period) DO UPDATE SET
                observed_at = EXCLUDED.observed_at, details = EXCLUDED.details
            WHERE ics_scan_coverage.observed_at < EXCLUDED.observed_at
        """, [(external_id, scope, period, observed_at, Json(details)) for period, details in periods.items()])


def scan_sources(source):
    return ("portal",) if source == "portal" else ("course", "thnn")


def queue_scan(cursor, external_id, source):
    execute_values(cursor, """
        INSERT INTO ics_scan_jobs (external_id, source, requested_at) VALUES %s
        ON CONFLICT (external_id, source) DO UPDATE SET
            due_at = LEAST(ics_scan_jobs.due_at, NOW()), requested_at = EXCLUDED.requested_at
        WHERE ics_scan_jobs.requested_at IS NULL
    """, [(external_id, item) for item in scan_sources(source)], template="(%s, %s, NOW())")


def pending_events(cursor, external_id, mode, sources, *, limit=100):
    cursor.execute("""
        SELECT uid, component, version, observed_at
        FROM ics_events e
        WHERE external_id = %s AND mode = %s AND source = ANY(%s) AND NOT published
            AND NOT EXISTS (
                SELECT 1 FROM ics_portal_duplicates d WHERE d.external_id = e.external_id AND d.duplicate_uid = e.uid
            )
        ORDER BY observed_at, uid
        LIMIT %s
    """, (external_id, mode, sources, limit))
    return cursor.fetchall()


def mark_published(cursor, external_id, mode, events):
    execute_values(cursor, """
        UPDATE ics_events AS e SET published = TRUE
        FROM (VALUES %s) AS sent(uid, version, external_id, mode)
        WHERE e.external_id = sent.external_id::uuid AND e.mode = sent.mode
            AND e.uid = sent.uid::uuid AND e.version = sent.version
    """, [(row["uid"], row["version"], external_id, mode) for row in events])


def queue_revocation(cursor, row):
    if row["caldera_enabled"]:
        cursor.execute("""
            INSERT INTO caldera_cleanups (external_id) VALUES (%s) ON CONFLICT DO NOTHING
        """, (row["external_id"],))


def revoke_on_user_deletion(cursor, chat_id):
    cursor.execute("SET LOCAL lock_timeout = '750ms'")
    row = lock_subscription(cursor, chat_id)
    if row:
        queue_revocation(cursor, row)
