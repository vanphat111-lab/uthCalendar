from collections import defaultdict

from psycopg2.extras import execute_values

from . import repository
from .mapper import portal_observation


def _stored(cursor, external_id, candidates):
    cursor.execute("""
        SELECT alias_uid, event_uid FROM ics_portal_aliases
        WHERE external_id = %s AND alias_uid = ANY(%s::uuid[])
    """, (external_id, candidates))
    aliases = {row["alias_uid"]: row["event_uid"] for row in cursor.fetchall()}
    cursor.execute("""
        SELECT uid, component, observed_at FROM ics_events
        WHERE external_id = %s AND mode = %s AND source = 'portal' AND uid = ANY(%s::uuid[])
    """, (external_id, repository.OBSERVATION_MODE, list(set(candidates) | set(aliases.values()))))
    stored = {row["uid"]: row for row in cursor.fetchall()}
    return {key: value for key, value in aliases.items() if value in stored}, stored


def _with_uid(event, uid):
    name, properties, children = event["component"]
    return {"component": [name, [
        [prop[0], prop[1], prop[2], uid] if prop[0] == "uid" else prop for prop in properties
    ], children]}


def resolve_portal_events(cursor, external_id, rows, observed_at, expected_day):
    if not rows:
        return {}, False
    # Serialize identity assignment per calendar even when two workers are observing the same day.
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 7106))", (external_id,))
    observations = [
        found for item in rows if isinstance(item, dict)
        if (found := portal_observation(external_id, item, expected_day=expected_day)) is not None
    ]
    if not observations:
        return {}, False

    slot_ids = defaultdict(set)
    candidates = set()
    for item in observations:
        candidates.update(uid for uid in (item.id_uid, item.slot_uid) if uid)
        if item.slot_uid and item.id_uid:
            slot_ids[item.slot_uid].add(item.id_uid)
    aliases, stored = _stored(cursor, external_id, list(candidates))
    strong_claims = {
        aliases.get(item.id_uid, item.id_uid): item.id_uid for item in observations if item.id_uid
    }
    resolved = defaultdict(list)
    for item in observations:
        slot = item.slot_uid if len(slot_ids[item.slot_uid]) <= 1 else None
        strong = aliases.get(item.id_uid, item.id_uid)
        weak = aliases.get(slot, slot)
        # A slot belonging to a different ID in this same daily response is no longer available.
        if weak in strong_claims and strong_claims[weak] != item.id_uid:
            slot = weak = None
        if item.id_uid is None and slot and slot_ids[slot]:
            # The daily response also contains a stronger record for this slot.
            continue
        uid = strong if strong in stored else weak if weak in stored else strong
        if uid is not None:
            resolved[uid].append((item.id_uid, slot, _with_uid(item.event, uid)))

    events, new_aliases, duplicates = {}, [], set()
    for uid, entries in resolved.items():
        event_id, slot_uid, event = entries[0]
        if any(entry != entries[0] for entry in entries):
            # Preserve the last valid event if this response cannot distinguish the occurrences.
            continue
        events[uid] = event
        current = stored.get(uid)
        if current and current["observed_at"] > observed_at:
            continue
        if event_id:
            new_aliases.append((external_id, event_id, uid, False, observed_at))
        if slot_uid:
            cursor.execute("""
                DELETE FROM ics_portal_aliases
                WHERE external_id = %s AND event_uid = %s AND is_slot AND alias_uid <> %s AND observed_at <= %s
            """, (external_id, uid, slot_uid, observed_at))
            new_aliases.append((external_id, slot_uid, uid, True, observed_at))

        legacy = stored.get(slot_uid)
        if (event_id and current and legacy and slot_uid not in resolved
                and legacy["observed_at"] <= observed_at
                and _with_uid(legacy["component"], uid) == current["component"]):
            duplicates.add((external_id, slot_uid, uid))

    if new_aliases:
        execute_values(cursor, """
            INSERT INTO ics_portal_aliases (external_id, alias_uid, event_uid, is_slot, observed_at) VALUES %s
            ON CONFLICT (external_id, alias_uid) DO UPDATE SET observed_at = EXCLUDED.observed_at
            WHERE ics_portal_aliases.event_uid = EXCLUDED.event_uid
                AND ics_portal_aliases.observed_at < EXCLUDED.observed_at
        """, new_aliases)
    if duplicates:
        execute_values(cursor, """
            INSERT INTO ics_portal_duplicates (external_id, duplicate_uid, keep_uid) VALUES %s
            ON CONFLICT DO NOTHING
        """, sorted(duplicates))
    return events, bool(duplicates)
