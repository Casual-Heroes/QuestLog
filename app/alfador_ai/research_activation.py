"""Operator-only owner pilot, bound to fresh root verification and exact source."""
import hashlib
import json
from pathlib import Path
import stat

from sqlalchemy import select, update

from . import research_policy, research_schema as policy, research_sessions_schema as sessions, schema, service
from .protocol import CLIENT, Denied

ROOT = Path('/srv/ch-webserver')
PROOF = Path('/var/lib/questlog-research-activation/verification.json')
CORE = '20261111-r59-ffxiv-research-candidate01'
DESKTOP = '1.0.32'
DESKTOP_SHA = '431aeb7028bc9261cd8e4a24e6e98b39d3a033b3f1c111305b99217f52ce521d'


def authority_fingerprint(db):
    h = hashlib.sha256()
    for table in (schema.grants, schema.credentials):
        rows = db.execute(select(table).order_by(*table.primary_key.columns).limit(10001)).mappings().all()
        if len(rows) > 10000:
            raise Denied('authority_snapshot_capacity_requires_review', 503)
        h.update(json.dumps([dict(row) for row in rows], sort_keys=True, default=str).encode())
    return h.hexdigest()


def source_fingerprint():
    files = [*sorted((ROOT/'app/alfador_ai').glob('*.py')),
        ROOT/'app/management/commands/manage_alfador_ai_research.py',
        ROOT/'scripts/security/activate_alfador_ai_research.py',
        ROOT/'scripts/security/verify_alfador_ai_research.py',
        *sorted((ROOT/'deploy/alfador-ai').glob('research*.service')),
        *sorted((ROOT/'deploy/alfador-ai').glob('research*.gunicorn.py')),
        ROOT/'deploy/alfador-ai/research.nginx.conf']
    h = hashlib.sha256()
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise Denied('activation_source_missing', 503)
        h.update(str(path.relative_to(ROOT)).encode()+b'\0'+hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def load_proof():
    for path in (PROOF.parent, PROOF):
        info = path.stat()
        if (path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022
                or (path == PROOF and (not stat.S_ISREG(info.st_mode) or info.st_size > 65536))):
            raise Denied('root_verification_receipt_required', 403)
    return json.loads(PROOF.read_bytes())


def validate(proof, now):
    if (not isinstance(proof, dict) or proof.get('schema') != 'questlog.research-pilot.root-verification.v1'
            or proof.get('status') != 'verified' or proof.get('owner_ids') != [1]
            or proof.get('core_release') != CORE or proof.get('desktop_version') != DESKTOP
            or proof.get('desktop_sha256') != DESKTOP_SHA or proof.get('games') != sorted(research_policy.PILOT_GAMES)
            or proof.get('source_fingerprint') != source_fingerprint()
            or type(proof.get('verified_at')) is not int or not 0 <= now-proof['verified_at'] <= 600
            or any(proof.get(k) is not True for k in ('transport_verified', 'logging_verified',
                'innodb_verified', 'cancellation_verified', 'retention_verified', 'compatibility_verified'))
            or proof.get('ffxiv_enabled') is not False):
        raise Denied('activation_verification_incomplete_or_stale', 403)


def configure(db, proof, now):
    from .research_broker import ready
    from .research_adapters import release
    validate(proof, now)
    if not ready(db) or not research_policy.ready(db):
        raise Denied('research_not_installed', 503)
    client = db.execute(select(schema.clients).where(schema.clients.c.id == CLIENT).with_for_update()).mappings().one()
    if not client['enabled'] or 1 not in json.loads(client['owners']):
        raise Denied('existing_ai_owner_pilot_required', 403)
    authority_before = authority_fingerprint(db)
    service.account(db, 1)
    row = db.execute(select(policy.policy).where(policy.policy.c.id == 'research').with_for_update()).mappings().one()
    if json.loads(row['owner_ids']) not in ([], [1]):
        raise Denied('existing_research_owners_require_review', 409)
    pins = {game: release(db, game)['binding_digest'] for game in sorted(research_policy.PILOT_GAMES)}
    if pins != proof.get('release_bindings'):
        raise Denied('verified_release_changed', 409)
    if not research_policy.RESEARCH_ROLLOUT_APPROVED or not research_policy.PRIVATE_SELECTION_AGREED:
        raise Denied('reviewed_research_code_not_loaded', 503)
    db.execute(update(policy.policy).where(policy.policy.c.id == 'research').values(
        enabled=True, owner_ids='[1]', core_release=CORE, desktop_version=DESKTOP,
        broker_verified=True, transport_verified=True, updated_at=now))
    if authority_fingerprint(db) != authority_before:
        raise Denied('authority_changed_during_registration', 409)
    service.audit(db, 'operator_research_enabled', owner=1, now=now)
    return {'schema': 'questlog.research-pilot.registration.v1', 'enabled': True,
        'owner_ids': [1], 'games': sorted(pins), 'core_release': CORE, 'desktop_version': DESKTOP,
        'ffxiv_enabled': False, 'existing_grants_elevated': False, 'credentials_issued': False,
        'real_user_acceptance': False, 'source_fingerprint': proof['source_fingerprint']}


def disable(db, now):
    # Preserve grants/credentials. End contexts so re-enabling cannot resurrect
    # a previously approved session. Conversation-only v3 remains independent.
    db.execute(select(schema.clients).where(schema.clients.c.id == CLIENT).with_for_update()).one()
    db.execute(select(policy.policy).where(policy.policy.c.id == 'research').with_for_update()).one()
    db.execute(update(policy.policy).where(policy.policy.c.id == 'research').values(enabled=False, updated_at=now))
    db.execute(update(sessions.sessions).where(sessions.sessions.c.status.in_(('pending', 'active'))).values(status='ended'))
    service.audit(db, 'operator_research_disabled', now=now)
    return {'enabled': False, 'sessions_ended': True, 'credentials_changed': False,
        'ffxiv_enabled': False, 'services_restarted': False}
