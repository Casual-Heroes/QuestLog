"""Fail-closed v3 issuance gate. Token consent is not private-resource authority."""
import json

from sqlalchemy import inspect, select

from . import research_schema as s

BROKER_IMPLEMENTED = True
# Reviewed Core r59 + Desktop 1.0.32 contract support. These are implementation
# capabilities, NOT activation: root-verified, owner-specific DB policy remains
# mandatory. Old grants never acquire scopes from registration.
RESEARCH_ROLLOUT_APPROVED = True
PRIVATE_SELECTION_AGREED = True
PILOT_GAMES = frozenset({'elden_ring', 'err'})
FFXIV_QUEST_OPERATIONS = ("ffxiv-game-search", "ffxiv-game-record")
FFXIV_LEGACY_QUEST_OPERATIONS = frozenset({"ffxiv-quest-search", "ffxiv-quest-record"})
FFXIV_QUEST_RELEASE = 'questlog-ffxiv-quests-7.58-v1'


def allows_ffxiv_quest(operation, arguments=None):
    if operation in FFXIV_LEGACY_QUEST_OPERATIONS:
        return True
    return operation in FFXIV_QUEST_OPERATIONS and arguments is not None and arguments.get("kind") == "quest"


def ready(db):
    inspector = inspect(db.connection())
    if not inspector.has_table(s.policy.name):
        return False
    if {c['name'] for c in inspector.get_columns(s.policy.name)} != set(s.policy.c.keys()):
        return False
    if db.bind.dialect.name in ('mysql', 'mariadb'):
        options = inspector.get_table_options(s.policy.name)
        if str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower() != 'innodb':
            return False
    return True


def enabled(db, owner=None):
    if not ready(db):
        return False
    row = db.execute(select(s.policy).where(s.policy.c.id == 'research').with_for_update(read=True)).mappings().first()
    if not row:
        return False
    try:
        owners = json.loads(row['owner_ids'])
        if (not isinstance(owners, list) or not owners or len(owners) > 100
                or any(type(value) is not int or value <= 0 for value in owners)):
            return False
    except (TypeError, ValueError):
        return False
    return bool(BROKER_IMPLEMENTED and RESEARCH_ROLLOUT_APPROVED and row['enabled'] and row['core_release'] and row['desktop_version']
        and row['broker_verified'] and row['transport_verified'] and (owner is None or owner in owners))


def descriptor(db):
    from .protocol import CONSENT_V3, RESEARCH_SCOPE
    return {'schema': 'questlog.alfador-ai.research-authorization-manifest.v1',
        'version': '1.0.0', 'authorization_implemented': True,
        'enabled': enabled(db), 'consent_version': CONSENT_V3, 'required_scope': RESEARCH_SCOPE,
        'introspection_schema': 'questlog.alfador-ai.introspection.v3',
        'token_response_schema': 'TokenResponseV3', 'core_receipt_schema': 'alfador.ai-connection-receipt.v3',
        'research_permission_is_private_context_authority': False,
        'selected_resource_browser_approval_required': True,
        'private_selection_contract_agreed': PRIVATE_SELECTION_AGREED,
        'pilot_games': sorted(PILOT_GAMES),
        'v1_v2_grants_elevated': False, 'observations_authorized_by_research': False,
        'activity_authorized_by_research': False, 'writes': False,
        'broker_implemented': True, 'broker_endpoints': [
            '/api/v1/alfador-ai/research/'+op+'/' for op in ('session-request', 'session-status', 'execute', 'end')],
        'openapi_url': '/api/v1/alfador-ai/research-authorization-openapi/',
        'live_owner_acceptance': False}


def authorize(db, data, now):
    """Reusable initial/final check for the future private mTLS broker only.

    Do not hold this transaction while running a calculator or fetching data.
    This returns identity plus permission, never selected-resource authority.
    """
    from . import service
    from .protocol import AUDIENCE, CONSENT_V3, RESEARCH_SCOPE, Denied, fields
    fields(data, {'token', 'device_id', 'audience'})
    if data['audience'] != AUDIENCE:
        raise Denied('invalid_token', 401)
    try:
        grant, _ = service.grant_for(db, data['token'], 'access', data['device_id'], now)
    except Denied:
        raise Denied('invalid_token', 401) from None
    if grant['consent_version'] != CONSENT_V3 or RESEARCH_SCOPE not in grant['scopes'].split():
        raise Denied('insufficient_scope', 403)
    receipt = service.introspect(db, data, now)
    if not receipt.get('active') or not receipt['capabilities']['game_research']:
        raise Denied('invalid_token', 401)
    return grant['owner_id'], receipt
