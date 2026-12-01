"""Run only inside the isolated InnoDB gameplay fixture and its SQL routing."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
import json

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import correction as core, correction_schema as cs, enrollment_schema as es
from . import gameplay_schema as gs, schema as auth
from .protocol import TrackerError


def verify_fixture(engine, owner, public, binding_id, people, release, now):
    if owner >= 0:
        raise RuntimeError('Disposable negative owner required')
    def grant(db, value, identity, at):
        if value != owner or identity not in {p.grant for p in people}:
            raise TrackerError('invalid_token', status=401)
        row = db.execute(select(auth.grants).where(auth.grants.c.id == identity,
            auth.grants.c.owner_id == owner).with_for_update(read=True)).mappings().one()
        if row['revoked_at'] is not None:
            raise TrackerError('invalid_token', status=401)
        return row
    def snapshot(db):
        parent = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=:id'), {'id': owner}).mappings().one())
        state = dict(db.execute(select(gs.state).where(gs.state.c.binding_id == binding_id)).mappings().one())
        return parent, state
    with patch.object(core, '_grant', side_effect=grant):
        with Session(engine) as db:
            if not core.ready(db):
                raise RuntimeError('Install correction schema before fixture verification')
            before_binding = dict(db.execute(select(es.bindings).where(es.bindings.c.id == binding_id)).mappings().one())
            before_parent, before_state = snapshot(db)
        pending = []
        for index, person in enumerate(people):
            with Session(engine) as db, db.begin():
                request = core.begin(db, person, {'journey_id': public, 'binding_id': binding_id,
                    'expected_binding_revision': before_binding['revision']}, str(uuid4()), now=now)
                old_claim = json.loads(before_binding['claim_json'])
                claim = {**old_claim, 'journey_id': public, 'game': 'err', 'release': release,
                    'character_label': 'Correction fixture', 'save_slot': index+5,
                    'character_identity': str(index+5)*32}
                core.evidence(db, person, request['id'], {'challenge': request['challenge'], 'observed_at': now,
                    'previous_lock_commitment': old_claim['existing_lock_commitment'], 'claim': claim}, now=now)
                core.review(db, owner, request['id'], 'approve', now=now)
                approved = core.get(db, person, request['id'], now=now)
                pending.append((person, request['id'], {'approval_permit': approved['approval_permit'],
                    'preserved_existing_locks': True}, str(uuid4())))
        # A final authorization failure must roll back even if the caller catches it.
        person, identity, data, key = pending[0]
        calls = []
        def final_denied(*args):
            calls.append(1)
            if len(calls) == 2:
                raise TrackerError('invalid_token', status=401)
            return grant(*args)
        with Session(engine) as db, db.begin(), patch.object(core, '_grant', side_effect=final_denied):
            try:
                core.consume(db, person, identity, data, key, now=now)
            except TrackerError as exc:
                if exc.code != 'invalid_token':
                    raise
            else:
                raise RuntimeError('Final authorization rejection missing')
        with Session(engine) as db:
            if dict(db.execute(select(es.bindings).where(es.bindings.c.id == binding_id)).mappings().one()) != before_binding:
                raise RuntimeError('Final denial left a partial binding correction')
            if snapshot(db) != (before_parent, before_state):
                raise RuntimeError('Final denial changed clocks/history')
        barrier = Barrier(2)
        def apply(values):
            person, identity, data, key = values
            barrier.wait(timeout=10)
            with Session(engine) as db:
                try:
                    receipt = core.consume(db, person, identity, data, key, now=now)
                    db.commit()
                    return 'ok', receipt, values
                except TrackerError as exc:
                    db.rollback()
                    return exc.code, None, values
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(apply, pending))
        if sorted(row[0] for row in results) != ['correction_context_changed', 'ok']:
            raise RuntimeError('Concurrent correction failed single-winner check')
        _, receipt, (person, identity, data, key) = next(row for row in results if row[0] == 'ok')
        with Session(engine) as db, db.begin():
            if core.consume(db, person, identity, data, key, now=now) != receipt:
                raise RuntimeError('Correction lost-response replay failed')
            parent, state = snapshot(db)
            for field in ('is_paused', 'listener_game_running', 'listener_last_ping'):
                parent[field] = before_parent[field]
            if parent != before_parent:
                raise RuntimeError('Correction altered retained Journey fields')
            for field in ('session_ms', 'life_ms', 'lifetime_ms', 'longest_ms', 'session_deaths',
                    'last_death_ms', 'sitting_epoch_ms', 'life_epoch_ms', 'fury_base', 'hollow_base'):
                if state[field] != before_state[field]:
                    raise RuntimeError('Correction changed retained clocks/counters')
            if state['mode'] != 'disarmed' or state['epoch'] == before_state['epoch']:
                raise RuntimeError('Correction failed to fence gameplay')
            old = db.execute(select(cs.requests.c.old_binding_json).where(cs.requests.c.id == identity)).scalar_one()
            if json.loads(old) != before_binding:
                raise RuntimeError('Original binding evidence was not retained')
    return {'concurrent_corrections': 'one_winner_one_conflict', 'final_denial': 'full_rollback',
        'lost_response': 'same_receipt', 'persisted_totals': 'unchanged', 'state': 'disarmed',
        'original_binding_evidence': 'retained', 'proof': 'synthetic_client_report_not_save_attestation'}
