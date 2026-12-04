"""Owner/device/grant-bound public sessions without a second browser review.

Uses existing session storage, workers, release pins and budgets. Never writes
the legacy owner slot or upgrades a pending/selected session.
"""
import json
import stat
import time
from pathlib import Path

from sqlalchemy import insert, select, update,exists

from app.alfador_ai import research_broker as broker, research_adapters as adapters
from app.alfador_ai import research_sessions_schema as s, schema as auth, service, research_policy
from app.alfador_ai.protocol import Denied, opaque
from . import schema

ROOT=broker.ROOT
CONFIG=Path('/etc/questlog-public-research.json')
VERSION='1.0.0'
MAX_PUBLIC_SESSIONS=2
MAX_START_REQUESTS=30
MAX_WORKLOAD_REQUESTS=60


def configuration():
    if not CONFIG.exists():return {'enabled':False,'owner_ids':[]}
    for path in (CONFIG,*CONFIG.parents):
        info=path.lstat()
        if path.is_symlink() or info.st_uid!=0 or info.st_mode&0o022:raise Denied('public_start_not_enabled',403)
    if not stat.S_ISREG(CONFIG.stat().st_mode) or CONFIG.stat().st_size>8192:raise Denied('public_start_not_enabled',403)
    value=json.loads(CONFIG.read_bytes())
    if (not isinstance(value,dict) or set(value)!={'enabled','owner_ids'} or type(value['enabled']) is not bool
            or not isinstance(value['owner_ids'],list) or not 1<=len(value['owner_ids'])<=100
            or any(type(x) is not int or x<=0 for x in value['owner_ids'])):raise Denied('public_start_not_enabled',403)
    return value


def public_state(row,now):
    if row['mode']!='public' or row['approved_at'] is None or json.loads(row['resources_json'])!=[]:
        raise Denied('public_session_integrity_failed',503)
    return broker.state(row,now)


def begin(db,authorization,data,now=None):
    now=int(time.time()) if now is None else now
    # Authoritative grant verification always precedes session/cache access.
    owner,receipt=broker.authorize(db,authorization,now)
    config=configuration()
    if not config['enabled'] or owner not in config['owner_ids']:raise Denied('public_start_not_enabled',403)
    if not schema.ready(db):raise Denied('public_start_schema_not_installed',503)
    broker.exact(data,{'game','request_key'});broker.key(data['request_key'])
    service.rate(db,'research-public-request-owner:'+str(owner),MAX_START_REQUESTS,now)
    service.rate(db,'research-public-request-grant:'+receipt['grant_id'],MAX_START_REQUESTS,now)
    game=data['game']
    if not isinstance(game,str) or not broker.game_allowed(db, game, 'public'):
        raise Denied('game_not_enabled_for_research_pilot',403)
    adapters.matrix(game);adapters.user(db,owner,game)
    release=adapters.release(db,game)
    # Lock the existing stable owner subject to serialize across grants/devices.
    subject=db.execute(select(auth.subjects.c.id).where(auth.subjects.c.owner_id==owner).with_for_update()).scalar_one_or_none()
    if subject!=receipt['subject_id']:raise Denied('invalid_token',401)
    fingerprint=adapters.digest({'contract':'public-start-v1','request':data})
    previous=db.execute(select(schema.starts).where(schema.starts.c.owner_id==owner,
        schema.starts.c.grant_id==receipt['grant_id'],schema.starts.c.request_key==data['request_key']).with_for_update()).mappings().first()
    if previous:
        if previous['request_digest']!=fingerprint:raise Denied('idempotency_conflict',409)
        saved=broker.row_for(db,owner,receipt,previous['session_id'])
        if not broker.alive(saved,now) or saved['status']!='active':raise Denied('public_start_request_expired',409)
        broker.check_context(db,saved)
        return public_state(saved,now)
    legacy=db.execute(select(s.sessions.c.id).where(s.sessions.c.owner_id==owner,
        s.sessions.c.grant_id==receipt['grant_id'],s.sessions.c.request_key==data['request_key'])).first()
    if legacy:raise Denied('idempotency_conflict',409)
    def remember(row):
        db.execute(insert(schema.starts).values(owner_id=owner,grant_id=receipt['grant_id'],request_key=data['request_key'],
            request_digest=fingerprint,session_id=row['id'],created_at=now))
        return public_state(row,now)
    service.rate(db,'research-public-start-owner:'+str(owner),6,now)
    service.rate(db,'research-public-start-grant:'+receipt['grant_id'],6,now)
    active=db.execute(select(s.sessions).where(s.sessions.c.owner_id==owner,s.sessions.c.mode=='public',
        s.sessions.c.status=='active',s.sessions.c.absolute_expires_at>now,
        s.sessions.c.last_activity_at>now-broker.IDLE,exists(select(auth.grants.c.id).where(
            auth.grants.c.id==s.sessions.c.grant_id,auth.grants.c.owner_id==owner,auth.grants.c.revoked_at.is_(None),
            auth.grants.c.absolute_expires_at>now,auth.grants.c.idle_expires_at>now))).with_for_update()).mappings().all()
    same=[r for r in active if r['grant_id']==receipt['grant_id'] and r['device_id']==receipt['device_id']]
    if len(same)>1:raise Denied('public_session_integrity_failed',503)
    if same:
        old=same[0]
        if old['subject_id'] != receipt['subject_id']:
            raise Denied('public_session_integrity_failed',503)
        public_state(old,now)
        same_game = old['game'] == game
        current_release = same_game and json.loads(old['release_json']) == release
        if current_release:
            broker.check_context(db,old)
            if old['call_count']>=broker.MAX_CALLS or old['response_bytes']>=broker.MAX_BYTES:
                raise Denied('session_budget_exhausted',429)
            # No timer, budget or consent extension on repeated starts.
            return remember(old)
        if old['inflight_key'] and old['inflight_until']>now:raise Denied('session_busy',429)
        if same_game and (old['inflight_key'] is not None or db.execute(
                select(s.workers.c.id).where(s.workers.c.session_id == old['id']).limit(1)).first()):
            # A rollover cannot retire work whose terminal outcome is still unknown.
            raise Denied('session_busy',429)
        db.execute(update(s.sessions).where(s.sessions.c.id==old['id']).values(status='ended'))
        action = 'research_public_release_rollover' if same_game else 'research_public_game_switch'
        service.audit(db,action,owner=owner,grant=receipt['grant_id'],now=now)
    elif len(active)>=MAX_PUBLIC_SESSIONS:raise Denied('public_session_capacity_exhausted',429)
    row=dict(id=opaque(),owner_id=owner,grant_id=receipt['grant_id'],device_id=receipt['device_id'],
        subject_id=receipt['subject_id'],game=game,mode='public',release_json=json.dumps(release,sort_keys=True),
        resources_json='[]',status='active',request_key=data['request_key'],request_digest=fingerprint,
        created_at=now,approved_at=now,last_activity_at=now,absolute_expires_at=now+broker.ABSOLUTE,
        call_count=0,response_bytes=0,inflight_key=None,inflight_until=None)
    db.execute(insert(s.sessions).values(**row))
    service.audit(db,'research_public_auto_start',owner=owner,grant=receipt['grant_id'],now=now)
    return remember(row)


def descriptor(db):
    config=configuration()
    games = set(research_policy.PILOT_GAMES) if research_policy.enabled(db) else set()
    if games and broker.ready(db) and broker.game_allowed(db, broker.CONVERGENCE, 'public'):
        games.add(broker.CONVERGENCE)
    if games and broker.ready(db) and broker.ffxiv_public_available(db):
        games.add('ffxiv')
    matrices={game:adapters.matrix(game) for game in sorted(games)}
    return {'schema':'questlog.ai-public-start-manifest.v1','version':VERSION,
        'implemented':True,'schema_installed':schema.ready(db),
        'enabled':config['enabled'] and schema.ready(db) and research_policy.enabled(db) and broker.ready(db),
        'required_scope':'ai:research','consent_version':'alfador-ai-connect-v3',
        'public_start_url':ROOT+'public-start/','manifest_url':ROOT+'public-manifest/',
        'openapi_url':ROOT+'public-openapi/','session_status_url':ROOT+'session-status/',
        'execute_url':ROOT+'execute/','end_url':ROOT+'end/',
        'session_schema':'questlog.ai-research-session.v1','initial_status':'active','mode':'public',
        'resources_always_empty':True,'browser_review_required':False,
        'selected_resources_browser_review_required':True,'legacy_session_request_unchanged':True,
        'games':sorted(games),
        'operations':[op for op in broker.OPERATIONS if op not in broker.PRIVATE and (
            not op.startswith('ffxiv-') or ('ffxiv' in games and op in research_policy.FFXIV_QUEST_OPERATIONS))],
        'public_operation_matrix':{game:{'operations':matrix['public']+(['calculate'] if matrix['calculations'] else []),
            'calculations':matrix['calculations']} for game,matrix in matrices.items()},
        'limits':{'starts_per_owner_per_minute':6,'starts_per_grant_per_minute':6,
            'requests_per_owner_per_minute':MAX_START_REQUESTS,'requests_per_grant_per_minute':MAX_START_REQUESTS,
            'requests_per_workload_per_minute':MAX_WORKLOAD_REQUESTS,
            'active_public_sessions_per_owner':MAX_PUBLIC_SESSIONS,'active_public_sessions_per_grant':1,
            'absolute_seconds':broker.ABSOLUTE,'idle_seconds':broker.IDLE,
            'tool_calls':broker.MAX_CALLS,'session_response_bytes':broker.MAX_BYTES,
            'maximum_input_bytes':4096,'maximum_output_bytes':broker.MAX_RESULT},
        'writes':False,'private_enumeration':False,'existing_grants_elevated':False}
