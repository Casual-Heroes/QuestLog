"""Owner-bound read-only world reference sessions, with admission/final authorization."""
import json
import time
from uuid import UUID
from sqlalchemy import select,insert,update,delete,or_,text
from app.alfador_ai import research_policy,service as identity
from app.alfador_ai.protocol import Denied,opaque
from app.alfador_tracker.database import session
from . import broker_schema as s,release
from .service import execute as read_reference
from .index import WorldError
from .contracts import contract

OPERATIONS = tuple(contract()['request_schemas'])

ROOT='/api/v1/alfador-ai/research/ffxiv-world/'
IDLE=300
ABSOLUTE=1800
MAX_CALLS=100
MAX_BYTES=4*1024*1024
MAX_RESULT=65536
WORK_SECONDS=3


def exact(value,fields):
    if not isinstance(value,dict) or set(value)!=set(fields):raise Denied()


def key(value):
    try:
        if not isinstance(value,str) or str(UUID(value))!=value:raise ValueError()
    except (ValueError,AttributeError):raise Denied('invalid_request_key') from None


def policy(db,owner=None,enabled=True):
    if not s.ready(db):raise Denied('world_reference_not_installed',503)
    row=db.execute(select(s.policy).where(s.policy.c.id=='reference').with_for_update(read=True)).mappings().first()
    if row is None:raise Denied('world_reference_unavailable',503)
    owners=json.loads(row['owner_ids'])
    if not isinstance(owners,list) or any(type(v) is not int or v<=0 for v in owners):raise Denied('world_reference_unavailable',503)
    if enabled and (not row['enabled'] or owner is not None and owner not in owners):raise Denied('world_reference_disabled',403)
    return dict(row)


def authorize(db,envelope,now):
    owner,receipt=research_policy.authorize(db,envelope,now)
    hub_authorize(db,owner)
    return owner,receipt


def hub_authorize(db,owner):
    from types import SimpleNamespace
    from app.questlog_web.hub_access import effective_access_mode,hub_user_allowed
    row=db.execute(text('SELECT id,is_vip,is_mod,is_admin,is_banned,is_disabled FROM web_users WHERE id=:owner'),
        {'owner':owner}).mappings().first()
    if row is None or not hub_user_allowed(SimpleNamespace(**dict(row)),effective_access_mode('ffxiv','home')):
        raise Denied('game_access_denied',403)


def owned(db,owner,receipt,session_id):
    if not isinstance(session_id,str) or not __import__('re').fullmatch('[A-Za-z0-9_-]{43}',session_id):raise Denied('not_found',404)
    row=db.execute(select(s.sessions).where(s.sessions.c.id==session_id,s.sessions.c.owner_id==owner,
        s.sessions.c.grant_id==receipt['grant_id'],s.sessions.c.subject_id==receipt['subject_id'],
        s.sessions.c.device_id==receipt['device_id']).with_for_update()).mappings().first()
    if row is None:raise Denied('not_found',404)
    return dict(row)


def alive(row,now):
    return row['status']=='active' and now<min(row['absolute_expires_at'],row['last_activity_at']+IDLE)


def state(row,receipt,now):
    return {'schema':'questlog.ffxiv-world-session.v1','session_id':row['id'],'game':'ffxiv',
        'purpose':'public_world_reference','grant_id':row['grant_id'],'subject_id':row['subject_id'],
        'device_id':row['device_id'],'release_digest':row['release_digest'],
        'status':'active' if alive(row,now) else 'ended' if row['status']=='ended' else 'expired',
        'expires_at':min(row['absolute_expires_at'],row['last_activity_at']+IDLE,receipt['expires_at']),
        'calls_remaining':max(0,MAX_CALLS-row['calls']),'bytes_remaining':max(0,MAX_BYTES-row['response_bytes'])}


def context(db,owner,row=None):
    current=policy(db,owner)
    document=json.loads(current['release_json'])
    if row and row['release_digest']!=release.fingerprint(document):raise Denied('release_changed',409)
    try:catalog=release.check(document)
    except (WorldError,OSError,ValueError,KeyError,TypeError):raise Denied('release_changed',409) from None
    return document,catalog


def start(db,envelope,data,now=None):
    now=int(time.time()) if now is None else now
    exact(data,{'request_key','expected_release'});key(data['request_key'])
    owner,receipt=authorize(db,envelope,now)
    document,_=context(db,owner)
    digest=release.fingerprint(document)
    if data['expected_release']!=digest:raise Denied('release_changed',409)
    identity.rate(db,'world-start-owner:'+str(owner),6,now)
    previous=db.execute(select(s.sessions).where(s.sessions.c.grant_id==receipt['grant_id'],
        s.sessions.c.request_key==data['request_key']).with_for_update()).mappings().first()
    if previous:
        previous=owned(db,owner,receipt,previous['id'])
        if previous['release_digest']!=digest:raise Denied('idempotency_conflict',409)
        return state(previous,receipt,now)
    active=db.execute(select(s.sessions.c.id).where(s.sessions.c.owner_id==owner,s.sessions.c.status=='active',
        s.sessions.c.absolute_expires_at>now,s.sessions.c.last_activity_at>now-IDLE)).all()
    if len(active)>=2:raise Denied('session_capacity_exhausted',429)
    row=dict(id=opaque(),owner_id=owner,grant_id=receipt['grant_id'],subject_id=receipt['subject_id'],
        device_id=receipt['device_id'],release_digest=digest,request_key=data['request_key'],status='active',
        created_at=now,last_activity_at=now,absolute_expires_at=min(now+ABSOLUTE,receipt['expires_at']),
        calls=0,response_bytes=0,inflight_key=None,inflight_until=None)
    db.execute(insert(s.sessions).values(**row))
    identity.audit(db,'world_reference_start',owner=owner,grant=receipt['grant_id'],now=now)
    return state(row,receipt,now)


def status_or_end(db,envelope,data,end=False,now=None):
    now=int(time.time()) if now is None else now
    exact(data,{'session_id'})
    owner,receipt=authorize(db,envelope,now)
    row=owned(db,owner,receipt,data['session_id'])
    # Owner cancellation remains available if this reference-only pilot is off.
    if end:
        db.execute(update(s.sessions).where(s.sessions.c.id==row['id']).values(status='ended'))
        row['status']='ended'
        identity.audit(db,'world_reference_end',owner=owner,grant=receipt['grant_id'],now=now)
    else:context(db,owner,row)
    return state(row,receipt,now)


def execute(envelope,data):
    from .broker_wire import validate
    validate('Execute',data)
    exact(data,{'session_id','request_key','release_digest','query'});key(data['request_key'])
    if not isinstance(data['query'],dict):raise Denied()
    operation=data['query'].get('operation')
    if operation not in OPERATIONS:raise Denied('unsupported_operation',403)
    if operation=='search' and (type(data['query'].get('limit')) is not int or not 1<=data['query']['limit']<=25):raise Denied()
    request_digest=release.fingerprint(data)
    now=int(time.time());began=time.monotonic()
    with session() as db:
        owner,receipt=authorize(db,envelope,now)
        document,catalog=context(db,owner)
        row=owned(db,owner,receipt,data['session_id'])
        if not alive(row,now):raise Denied('session_expired',403)
        if data['release_digest']!=row['release_digest'] or row['release_digest']!=release.fingerprint(document):raise Denied('release_changed',409)
        prior=db.execute(select(s.calls).where(s.calls.c.session_id==row['id'],s.calls.c.request_key==data['request_key'])).mappings().first()
        if prior:
            if prior['request_digest']!=request_digest:raise Denied('idempotency_conflict',409)
            if prior['status']=='complete' and prior['reply_json']:
                response=json.loads(prior['reply_json'])
                if now<response['expires_at']:return response
                raise Denied('reply_expired',409)
            raise Denied('operation_pending_or_unavailable',409)
        if row['inflight_key'] and row['inflight_until']>now:raise Denied('session_busy',429)
        if row['calls']>=MAX_CALLS or row['response_bytes']>=MAX_BYTES:raise Denied('session_budget_exhausted',429)
        identity.rate(db,'world-read-owner:'+str(owner),60,now)
        identity.rate(db,'world-read-grant:'+receipt['grant_id'],60,now)
        db.execute(insert(s.calls).values(session_id=row['id'],request_key=data['request_key'],request_digest=request_digest,status='running',created_at=now))
        db.execute(update(s.sessions).where(s.sessions.c.id==row['id']).values(calls=row['calls']+1,
            inflight_key=data['request_key'],inflight_until=now+WORK_SECONDS+1))
    try:
        result=read_reference(catalog,data['query'])
        if time.monotonic()-began>=WORK_SECONDS:raise Denied('reference_timeout',503)
        with session() as db:
            now=int(time.time());current_owner,current_receipt=authorize(db,envelope,now)
            current=owned(db,current_owner,current_receipt,row['id'])
            context(db,current_owner,current)
            if time.monotonic()-began>=WORK_SECONDS:raise Denied('reference_timeout',503)
            if not alive(current,now) or current['inflight_key']!=data['request_key']:raise Denied('session_ended_or_superseded',409)
            response={'schema':'questlog.ffxiv-world-reply.v1','session_id':row['id'],'request_key':data['request_key'],
                'subject_id':current_receipt['subject_id'],'grant_id':current_receipt['grant_id'],
                'device_id':current_receipt['device_id'],'release_digest':row['release_digest'],'computed_at':now,
                'expires_at':min(current['absolute_expires_at'],current_receipt['expires_at'],now+60),
                'evidence_kind':'static_reference','native_live_mapping_verified':False,'data':result}
            encoded=json.dumps(response,allow_nan=False,separators=(',',':'))
            size=len(encoded.encode())
            if size>MAX_RESULT or current['response_bytes']+size>MAX_BYTES:raise Denied('response_too_large',413)
            db.execute(update(s.calls).where(s.calls.c.session_id==row['id'],s.calls.c.request_key==data['request_key']).values(status='complete',reply_json=encoded))
            db.execute(update(s.sessions).where(s.sessions.c.id==row['id']).values(last_activity_at=now,
                response_bytes=current['response_bytes']+size,inflight_key=None,inflight_until=None))
            return response
    except Exception as exc:
        with session() as db:
            db.execute(update(s.calls).where(s.calls.c.session_id==row['id'],s.calls.c.request_key==data['request_key']).values(status='failed',reply_json=None))
            db.execute(update(s.sessions).where(s.sessions.c.id==row['id'],s.sessions.c.inflight_key==data['request_key']).values(inflight_key=None,inflight_until=None))
        if isinstance(exc,Denied):raise
        if isinstance(exc,(WorldError,ValueError,TypeError,KeyError)):raise Denied('invalid_or_unavailable_reference',400) from None
        raise Denied('world_reference_unavailable',503) from None


def prune(db,now=None):
    now=int(time.time()) if now is None else now
    expired=select(s.sessions.c.id).where(or_(s.sessions.c.status=='ended',s.sessions.c.absolute_expires_at<=now,
        s.sessions.c.last_activity_at<=now-IDLE))
    cleared=db.execute(update(s.calls).where(or_(s.calls.c.session_id.in_(expired),s.calls.c.created_at<now-3600)).values(reply_json=None)).rowcount
    old=select(s.sessions.c.id).where(s.sessions.c.created_at<now-86400)
    db.execute(delete(s.calls).where(s.calls.c.session_id.in_(old)))
    removed=db.execute(delete(s.sessions).where(s.sessions.c.created_at<now-86400)).rowcount
    return {'replies_scrubbed':cleared,'sessions_pruned':removed}
