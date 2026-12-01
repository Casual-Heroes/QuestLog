"""Owner-bound manual FFXIV planning over the canonical website Journey."""
import json
import time

from sqlalchemy import insert, select, text

from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE, SCOPES, TrackerError, purpose_hash
from app.journeys import state as planning
from . import schema as s, service as core, workspace as browser

PLAN_KIND = 'manual_plan'
REVISION_PATTERN = r'[a-f0-9]{64}'
ACTION_FIELDS = {
    'save_plan': ('current_goal', 'next_action', 'private_notes'),
    'add': ('new_objective_title',),
    'queue': ('new_objective_title',),
    'complete_current': (),
    'make_next': ('objective_id',),
    'remove_queued': ('objective_id',),
}


class PlanConflict(TrackerError):
    def __init__(self, revision):
        super().__init__('planning_revision_conflict', 'The Journey plan has changed.', 409)
        self.planning_revision = revision


def check_binding(row, principal, commitment=None):
    core.require(row['grant_id'] == principal.grant and row['character_commitment'] and row['source_id'] is not None,
                 'ffxiv_browser_link_required', 409)
    if commitment is not None:
        core.require(commitment == row['character_commitment'], 'character_binding_changed', 409)


def _canonical(db, principal, identity, now, *, write=False):
    scope = PLAY_PROGRESS_SCOPE if write else SCOPES[2]
    core.authorize(db, principal, scope, now)
    if write:
        core.require(PLAY_CONTROL_SCOPE in principal.scopes, 'insufficient_scope', 403)
        core.grant(db, principal.owner, principal.grant, scope, now, also_required=(PLAY_CONTROL_SCOPE,))
    source = core.owned(db, principal.owner, identity, lock=write)
    check_binding(source, principal)
    suffix = ' FOR UPDATE' if write and db.bind.dialect.name != 'sqlite' else ''
    canonical = db.execute(text(
        'SELECT user_id,session_token FROM sl_collection_sessions WHERE id=:source AND user_id=:owner '
        "AND game='ffxiv' AND COALESCE(is_archived,0)!=2" + suffix,
    ), {'source': source['source_id'], 'owner': principal.owner}).mappings().first()
    core.require(canonical is not None and canonical['session_token'], 'not_found', 404)
    return source, canonical


def _read(db, canonical, *, lock=False):
    core.require(planning.journey_plan_columns_available(db), 'planning_unavailable', 503)
    plan = browser.load_plan(db, canonical, lock=lock)
    core.require(plan['available'], 'planning_unavailable', 503)
    return plan


def read_plan(db, principal, identity, now=None):
    now = int(time.time()) if now is None else now
    _, canonical = _canonical(db, principal, identity, now)
    plan = _read(db, canonical)
    return {'schema': 'questlog.ffxiv-journey-plan.v1', 'journey_id': identity,
            'planning_revision': browser.revision(plan), 'planning': plan}


def read_moments(db, principal, identity, now=None):
    now = int(time.time()) if now is None else now
    _canonical(db, principal, identity, now)
    return {'schema': 'questlog.ffxiv-journey-moments.v1', 'journey_id': identity,
            'results': browser.recent_moments(db, identity)}


def _receipt_binding(source, principal):
    return purpose_hash('ffxiv-plan-binding', f"{principal.grant}:{source['character_commitment']}")


def receipt_output(source, principal, row, payload):
    check_binding(source, principal)
    core.require(payload['binding'] == _receipt_binding(source, principal), 'not_found', 404)
    return {'schema': 'questlog.ffxiv-plan-operation.v1', 'operation_id': row['operation_id'],
            'applied_planning_revision': payload['planning_revision'], 'accepted': True,
            'recorded_at': row['created_at']}


def write_plan(db, principal, identity, data, now=None):
    now = int(time.time()) if now is None else now
    core.require(isinstance(data, dict) and isinstance(data.get('action'), str) and data['action'] in ACTION_FIELDS)
    action = data['action']
    fields = ACTION_FIELDS[action]
    core.exact(data, {'action', 'character_commitment', 'expected_planning_revision', 'operation_id', *fields})
    expected = core.token(data['expected_planning_revision'], REVISION_PATTERN)
    operation_id = core.uuid(data['operation_id'])
    commitment = core.token(data['character_commitment'], REVISION_PATTERN)
    for field in fields:
        value = data[field]
        if field == 'objective_id':
            core.token(value, r'[A-Za-z0-9]{1,32}')
        else:
            limit = planning.PRIVATE_NOTES_MAX_LENGTH if field == 'private_notes' else planning.OBJECTIVE_TITLE_MAX_LENGTH
            core.require((isinstance(value, str) and len(value) <= limit)
                         or (action == 'save_plan' and value is None))
    source, canonical = _canonical(db, principal, identity, now, write=True)
    check_binding(source, principal, commitment)
    fingerprint = purpose_hash('ffxiv-plan-request', core.encode(data))
    old = db.execute(select(s.receipts).where(s.receipts.c.journey_id == identity,
        s.receipts.c.operation_id == operation_id).with_for_update()).mappings().first()
    if old:
        saved = json.loads(old['payload'])
        core.require(saved.get('kind') == PLAN_KIND and old['digest'] == fingerprint, 'idempotency_conflict', 409)
        return receipt_output(source, principal, old, saved)
    existing_plan = _read(db, canonical, lock=True)
    current = browser.revision(existing_plan)
    if expected != current:
        raise PlanConflict(current)
    try:
        browser.apply_plan(db, canonical, action, data, existing_plan=existing_plan)
    except planning.JourneyStateUnavailable:
        raise TrackerError('planning_unavailable', status=503) from None
    except ValueError:
        raise TrackerError('invalid_plan_action', status=400) from None
    applied = browser.revision(_read(db, canonical, lock=True))
    core.grant(db, principal.owner, principal.grant, PLAY_PROGRESS_SCOPE, now, also_required=(PLAY_CONTROL_SCOPE,))
    # Private plan contents stay in the canonical record. Receipts store only
    # the keyed request fingerprint, applied revision and the grant binding.
    payload = {'kind': PLAN_KIND, 'planning_revision': applied, 'binding': _receipt_binding(source, principal)}
    receipt = {'journey_id': identity, 'operation_id': operation_id, 'digest': fingerprint,
               'created_at': now, 'payload': core.encode(payload)}
    db.execute(insert(s.receipts).values(**receipt))
    return receipt_output(source, principal, receipt, payload)
