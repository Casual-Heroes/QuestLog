"""Bounded expiry scrubbing and 180-day research audit retention.

Never releases compute leases: only confirmed worker termination may do that.
Expired session/call identities remain tombstones for replay diagnostics.
"""
from sqlalchemy import delete, inspect, select, update, or_, exists

from . import research_sessions_schema as s

RETENTION_SECONDS = 180 * 86400
BATCH = 200


def prune(db, now):
    if not inspect(db.connection()).has_table(s.sessions.name):
        return {'research_schema_present': False}
    expired = list(db.execute(select(s.sessions.c.id).where(or_(
        s.sessions.c.status.in_(('ended', 'denied')),
        s.sessions.c.absolute_expires_at <= now,
        (s.sessions.c.status == 'active') & (s.sessions.c.last_activity_at <= now - 900)
    ), or_(s.sessions.c.resources_json != '[]', exists(select(s.calls.c.key).where(
        s.calls.c.session_id == s.sessions.c.id, s.calls.c.reply_json.is_not(None)
    )))).order_by(s.sessions.c.created_at).limit(BATCH).with_for_update()).scalars())
    # Re-scrubbing is harmless; select only rows still holding private material
    # next time so old tombstones cannot starve newer expiry work.
    scrubbed = 0
    if expired:
        calls = list(db.execute(select(s.calls.c.session_id, s.calls.c.key).where(
            s.calls.c.session_id.in_(expired), s.calls.c.reply_json.is_not(None)
        ).limit(BATCH).with_for_update()).all())
        for sid, key in calls:
            db.execute(update(s.calls).where(s.calls.c.session_id == sid, s.calls.c.key == key)
                .values(reply_json=None))
        scrubbed = len(calls)
        db.execute(update(s.sessions).where(s.sessions.c.id.in_(expired)).values(
            status='ended', resources_json='[]'))
    audit_ids = list(db.execute(select(s.security_events.c.id).where(
        s.security_events.c.created_at < now - RETENTION_SECONDS
    ).order_by(s.security_events.c.created_at).limit(BATCH).with_for_update()).scalars())
    if audit_ids:
        db.execute(delete(s.security_events).where(s.security_events.c.id.in_(audit_ids)))
    old = list(db.execute(select(s.sessions.c.id).where(
        s.sessions.c.absolute_expires_at < now - RETENTION_SECONDS,
        ~exists(select(s.workers.c.id).where(s.workers.c.session_id == s.sessions.c.id))
    ).order_by(s.sessions.c.created_at).limit(BATCH).with_for_update()).scalars())
    if old:
        db.execute(delete(s.calls).where(s.calls.c.session_id.in_(old)))
        db.execute(delete(s.slots).where(s.slots.c.session_id.in_(old)))
        db.execute(delete(s.sessions).where(s.sessions.c.id.in_(old)))
    return {'research_schema_present': True, 'responses_scrubbed': scrubbed,
            'security_events_pruned': len(audit_ids), 'session_tombstones_pruned': len(old),
            'audit_retention_days': 180}
