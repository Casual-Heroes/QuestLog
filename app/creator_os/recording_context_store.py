"""Bounded literal context retained with an owned inbox marker, not AI memory."""

import json
import time

from sqlalchemy import inspect, select, text, update
from sqlalchemy.exc import NoInspectionAvailable

from .recording import moment_contexts, outbox, RecordingError

CONTEXT_SCHEMA = 'creatoros.recording-moment-context.v1'
SESSION_FIELDS = ('id', 'name', 'game', 'fps', 'resolve_start', 'created_at_ms', 'recording_media_id')
ENTRY_FIELDS = ('id', 'kind', 'category', 'name', 'notes', 'timestamp_ms', 'end_ms', 'occurred_at_ms')
MAX_CONTEXT_BYTES = 16 * 1024


def table_available(db, name='creator_recording_moment_contexts'):
    try:
        bind = db.get_bind() if hasattr(db, 'get_bind') else db
        return inspect(bind).has_table(name)
    except (NoInspectionAvailable, AttributeError):
        return False


def session_context(state):
    return {key: state[key] for key in SESSION_FIELDS if key in state}


def save_moment_context(db, user_id, marker_id, state, entry, revision):
    payload = {'schema': CONTEXT_SCHEMA, 'session': session_context(state),
               'entry': {key: entry[key] for key in ENTRY_FIELDS if key in entry}}
    body = json.dumps(payload, ensure_ascii=False)
    if len(body.encode('utf-8')) > MAX_CONTEXT_BYTES:
        raise RecordingError('Recording moment context exceeds its storage limit.', 409)
    values = {'user_id': user_id, 'session_id': state['id'], 'entry_id': entry['id'],
              'recording_revision': revision, 'context_json': body,
              'updated_at_ms': int(time.time() * 1000)}
    existing = db.execute(select(moment_contexts.c.user_id, moment_contexts.c.recording_revision)
                          .where(moment_contexts.c.marker_id == marker_id,
                                 moment_contexts.c.user_id == user_id)).mappings().first()
    if existing:
        if existing['user_id'] != user_id:
            raise RecordingError('Recording moment was not found.', 404)
        if existing['recording_revision'] <= revision:
            db.execute(update(moment_contexts).where(moment_contexts.c.marker_id == marker_id,
                moment_contexts.c.user_id == user_id,
                moment_contexts.c.recording_revision <= revision).values(**values))
    else:
        db.execute(moment_contexts.insert().values(marker_id=marker_id, **values))


def preserve_session_moments(db, user_id, state, revision):
    """Refresh retained inbox context before an explicitly confirmed deletion."""
    pending = db.execute(select(outbox.c.id, outbox.c.payload_json).where(
        outbox.c.user_id == user_id, outbox.c.session_id == state['id']).limit(1001)).mappings().all()
    if len(pending) > 1000:
        raise RecordingError('Let inbox synchronization catch up before deleting this session.', 409)
    for row in pending:
        payload = json.loads(row['payload_json'])
        if not payload.get('context'):
            payload['context'] = session_context(state)
            db.execute(update(outbox).where(outbox.c.id == row['id'], outbox.c.user_id == user_id)
                       .values(payload_json=json.dumps(payload)))
    if not table_available(db, 'creator_markers'):
        return
    prefix = 'recording:' + state['id'] + ':'
    rows = db.execute(text("SELECT id,external_event_id FROM creator_markers WHERE user_id=:uid "
                           "AND source='recording' AND SUBSTR(external_event_id,1,:length)=:prefix LIMIT 1000"),
                      {'uid': user_id, 'length': len(prefix), 'prefix': prefix}).mappings().all()
    if not rows:
        return
    if not table_available(db):
        raise RecordingError('Install recording moment context storage before deleting this session.', 503)
    entries = {entry['id']: entry for entry in state['entries']}
    for row in rows:
        entry = entries.get(row['external_event_id'][len(prefix):])
        if entry:
            save_moment_context(db, user_id, row['id'], state, entry, revision)
