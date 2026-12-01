"""Owner-browser revocation of one link, followed by ordinary fresh enrollment."""
import json
import time
from sqlalchemy import inspect, select, insert, update, text
from . import unlink_schema as s, enrollment_schema as e, gameplay_schema as gs, service, reads
from .protocol import TrackerError, opaque


def ready(db):
    inspector = inspect(db.connection())
    return inspector.has_table(s.events.name) and {c['name'] for c in inspector.get_columns(s.events.name)} == set(s.events.c.keys())


def is_unlinked(db, binding):
    if not binding['grant_id'].startswith('unlinked_') or not ready(db):
        return False
    return bool(db.execute(select(s.events.c.id).where(s.events.c.owner_id == binding['owner_id'],
        s.events.c.binding_id == binding['id'], s.events.c.unlinked_revision == binding['revision'])).first())


def owned(db, owner, source):
    service.account(db, owner, lock=True)
    suffix = ' FOR UPDATE' if db.bind.dialect.name != 'sqlite' else ''
    row = db.execute(text('SELECT id,user_id,build_name FROM sl_collection_sessions '
        'WHERE id=:id AND user_id=:owner AND COALESCE(is_archived,0)!=2'+suffix),
        {'id': source, 'owner': owner}).mappings().first()
    if not row:
        raise TrackerError('not_found', status=404)
    binding = db.execute(select(e.bindings).where(e.bindings.c.owner_id == owner,
        e.bindings.c.source_id == source).with_for_update()).mappings().first()
    return row, binding


def revoke(db, owner, source, expected_revision, operation_key, *, now=None):
    from .enrollment import key
    key(operation_key); now = int(time.time()) if now is None else now
    if not ready(db):
        raise TrackerError('unlink_not_installed', status=503)
    journey, binding = owned(db, owner, source)
    old = db.execute(select(s.events).where(s.events.c.owner_id == owner,
        s.events.c.operation_key == operation_key)).mappings().first()
    if old:
        if old['source_id'] != source or old['previous_revision'] != expected_revision:
            raise TrackerError('idempotency_conflict', status=409)
        if not binding or binding['id'] != old['binding_id'] or binding['revision'] != old['unlinked_revision'] or not is_unlinked(db, binding):
            raise TrackerError('unlink_state_changed', status=409)
        return {'unlinked': True, 'replayed': True}
    if not binding:
        return {'unlinked': True, 'replayed': False}
    if binding['revision'] != expected_revision:
        raise TrackerError('revision_conflict', status=409)
    if is_unlinked(db, binding):
        return {'unlinked': True, 'replayed': False}
    state = db.execute(select(gs.state).where(gs.state.c.owner_id == owner,
        gs.state.c.binding_id == binding['id']).with_for_update()).mappings().first()
    revision = reads.revision({'unlink': opaque(), 'previous': binding['revision']})
    with db.begin_nested():
        db.execute(insert(s.events).values(id=opaque(), owner_id=owner, source_id=source,
            binding_id=binding['id'], previous_revision=binding['revision'], unlinked_revision=revision,
            binding_json=json.dumps(dict(binding), sort_keys=True), state_json=json.dumps(dict(state), sort_keys=True) if state else None,
            operation_key=operation_key, created_at=now))
        # Retain the link as a tombstone. Free its old save/slot identity only;
        # original claims/receipts remain in the durable unlink evidence.
        changed = db.execute(update(e.bindings).where(e.bindings.c.id == binding['id'], e.bindings.c.owner_id == owner,
            e.bindings.c.revision == expected_revision).values(grant_id='unlinked_'+opaque(), revision=revision,
            save_digest=reads.revision({'unlinked': binding['id']})))
        if changed.rowcount != 1:
            raise TrackerError('revision_conflict', status=409)
        if state:
            db.execute(update(gs.state).where(gs.state.c.binding_id == binding['id'], gs.state.c.owner_id == owner).values(
                mode='disarmed', game_running=False, epoch=opaque(), version=state['version']+1,
                last_seen_ms=0, accounted_ms=now*1000, pulse_sequence=0, pulse_digest=None, pulse_reply=None,
                last_changes='[]'))
        db.execute(text('UPDATE sl_collection_sessions SET is_paused=1,listener_game_running=0,listener_last_ping=0 '
            'WHERE id=:source AND user_id=:owner'), {'source': source, 'owner': owner})
        service.audit(db, 'owner_unlink', 'allow', 'tracker_disconnected_history_preserved', owner=owner,
            grant=binding['grant_id'])
    return {'unlinked': True, 'replayed': False}


def context_revision(db, owner, journey):
    from .enrollment import _revision
    binding = db.execute(select(e.bindings).where(e.bindings.c.owner_id == owner,
        e.bindings.c.source_id == journey['id'])).mappings().first()
    return reads.revision({'journey': _revision(journey), 'unlinked': binding['revision']}) if binding and is_unlinked(db, binding) else _revision(journey)
