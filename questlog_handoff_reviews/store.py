"""Durable hash/action-bound approvals, never remote execution authority by arrival."""
import hashlib
import json
import re
import time
from uuid import uuid4
from sqlalchemy import MetaData,Table,Column,String,Text,BigInteger,Boolean,UniqueConstraint,Index,inspect,select,insert,update

metadata=MetaData()
OPTIONS=dict(mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')
policy=Table('web_handoff_review_policy',metadata,Column('id',String(24),primary_key=True),
    Column('enabled',Boolean,nullable=False),Column('owner_ids',Text,nullable=False),
    Column('generation',String(80),nullable=False),Column('position',BigInteger,nullable=False),
    Column('last_poll_at',BigInteger,nullable=False,default=0),
    Column('rejected_total',BigInteger,nullable=False,default=0),**OPTIONS)
reviews=Table('web_handoff_reviews',metadata,Column('id',String(36),primary_key=True),
    Column('source',String(24),nullable=False),Column('path',String(1000),nullable=False),
    Column('path_digest',String(64),nullable=False),Column('sha256',String(64),nullable=False),
    Column('bytes',BigInteger,nullable=False),Column('status',String(24),nullable=False),
    Column('revision',BigInteger,nullable=False),Column('created_at',BigInteger,nullable=False),
    Column('plan_json',Text),Column('plan_digest',String(64)),Column('approved_by',BigInteger),
    Column('approval_expires_at',BigInteger),Column('fluxer_notified',Boolean,nullable=False),
    Column('discord_notified',Boolean,nullable=False),Column('notice_attempts',BigInteger,nullable=False),
    Column('notice_lease',String(36)),Column('notice_until',BigInteger),
    UniqueConstraint('source','path_digest','sha256',name='uq_handoff_artifact'),
    Index('ix_handoff_review_recent','created_at'),Index('ix_handoff_review_work','status','created_at'),**OPTIONS)
events=Table('web_handoff_review_events',metadata,Column('id',String(36),primary_key=True),
    Column('review_id',String(36),nullable=False),Column('action',String(32),nullable=False),
    Column('actor_id',BigInteger),Column('revision',BigInteger,nullable=False),
    Column('plan_digest',String(64)),Column('plan_json',Text),Column('created_at',BigInteger,nullable=False),
    Index('ix_handoff_review_event','review_id','created_at'),
    Index('ix_handoff_dispatcher_snapshot','action','review_id','revision','created_at'),**OPTIONS)


class Rejected(ValueError):
    def __init__(self,code,status=400):self.code,self.status=code,status;super().__init__(code)


def require(value,code='invalid_request',status=400):
    if not value:raise Rejected(code,status)


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def decode(raw):
    def pairs(items):
        result={}
        for key,value in items:
            require(key not in result,'duplicate_json_field');result[key]=value
        return result
    try:
        return json.loads(raw,object_pairs_hook=pairs,
            parse_constant=lambda _value:(_ for _ in ()).throw(Rejected('invalid_json')))
    except (ValueError,UnicodeError,RecursionError):raise Rejected('invalid_json') from None


def ready(db):
    checker=inspect(db.connection())
    for table in metadata.sorted_tables:
        if not checker.has_table(table.name) or {c['name'] for c in checker.get_columns(table.name)}!=set(table.c.keys()):return False
        if checker.get_pk_constraint(table.name).get('constrained_columns')!=list(table.primary_key.columns.keys()):return False
        unique={tuple(c.columns.keys()) for c in table.constraints if isinstance(c,UniqueConstraint)}
        if not unique<={tuple(c['column_names']) for c in checker.get_unique_constraints(table.name)}:return False
        indexes={tuple(v['column_names']) for v in checker.get_indexes(table.name)}
        # This additive performance index is installed separately on existing
        # stores. Its absence must not disable approvals or worker polling.
        required_indexes=[index for index in table.indexes if index.name!='ix_handoff_dispatcher_snapshot']
        if any(tuple(c.name for c in index.columns) not in indexes for index in required_indexes):return False
        if db.bind.dialect.name in ('mysql','mariadb'):
            options=checker.get_table_options(table.name)
            if str(options.get('mysql_engine',options.get('mariadb_engine',''))).lower()!='innodb':return False
            if options.get('mysql_collate',options.get('mariadb_collate'))!='utf8mb4_bin':return False
    return True


def audit(db,row,action,actor=None,now=None):
    db.execute(insert(events).values(id=str(uuid4()),review_id=row['id'],action=action,actor_id=actor,
        revision=row['revision'],plan_digest=row.get('plan_digest'),plan_json=row.get('plan_json'),
        created_at=int(time.time()) if now is None else now))


def authorized(db,owner):
    current=db.execute(select(policy).where(policy.c.id=='handoffs')).mappings().first()
    require(current is not None and owner in json.loads(current['owner_ids']),'not_permitted',403)
    return current


def validate_arrival(event):
    require(isinstance(event,dict) and set(event)=={'event','path','sha256','bytes','status','execution_authorized','at_utc'})
    require(event['event']=='handoff_review_required' and event['status']=='unreviewed' and event['execution_authorized'] is False)
    path=event['path'];sha=event['sha256']
    require(isinstance(path,str) and 1<=len(path)<=1000 and all(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,199}',p)
        and p not in ('.','..') for p in path.split('/')),'invalid_artifact_path')
    require(isinstance(sha,str) and re.fullmatch('[a-f0-9]{64}',sha) and type(event['bytes']) is int
        and 0<=event['bytes']<=512*1024*1024,'invalid_artifact_hash_or_size')
    require(isinstance(event['at_utc'],str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ',event['at_utc']))
    return path,sha


def arrival(db,event,now=None):
    now=int(time.time()) if now is None else now
    path,sha=validate_arrival(event)
    path_digest=hashlib.sha256(path.encode()).hexdigest()
    prior=db.execute(select(reviews).where(reviews.c.source=='server_b',reviews.c.path_digest==path_digest,
        reviews.c.sha256==sha)).mappings().first()
    if prior:return dict(prior),False
    old=db.execute(select(reviews).where(reviews.c.source=='server_b',reviews.c.path_digest==path_digest,
        reviews.c.status.in_(['pending_review','ready','approved','needs_info'])) .with_for_update()).mappings().all()
    for item in old:
        changed={**dict(item),'revision':item['revision']+1,'status':'superseded'}
        db.execute(update(reviews).where(reviews.c.id==item['id']).values(status='superseded',
            revision=changed['revision'],approval_expires_at=None))
        audit(db,changed,'artifact_replaced',now=now)
    row=dict(id=str(uuid4()),source='server_b',path=path,path_digest=path_digest,sha256=sha,bytes=event['bytes'],
        status='pending_review',revision=1,created_at=now,plan_json=None,plan_digest=None,approved_by=None,
        approval_expires_at=None,fluxer_notified=False,discord_notified=False,notice_attempts=0,notice_lease=None,notice_until=None)
    db.execute(insert(reviews).values(**row));audit(db,row,'arrival',now=now)
    return row,True


def public(row,now=None):
    now=int(time.time()) if now is None else now
    result={key:row[key] for key in ('id','source','path','sha256','bytes','status','revision','created_at','plan_digest','approved_by','approval_expires_at')}
    result['plan']=json.loads(row['plan_json']) if row['plan_json'] else None
    if result['status']=='approved' and (result['approval_expires_at'] or 0)<=now:result['status']='expired'
    result['execution_status']='not_reported'
    return result


def decision(db,owner,identity,data,now=None,*,automated_prepare=False):
    now=int(time.time()) if now is None else now
    authorized(db,owner)
    reason=None
    if isinstance(data,dict) and 'reason' in data:
        from . import context
        reason=data['reason']
        require(data.get('action') in ('reject','request_info') and context.safe_text(reason,1200)
            and bool(reason.strip()) and context.no_secrets(reason),'invalid_owner_feedback')
        data={key:value for key,value in data.items() if key!='reason'}
    require(isinstance(data,dict) and set(data) in ({'action','expected_revision','sha256','plan'},
        {'action','expected_revision','sha256','plan_digest'}))
    row=db.execute(select(reviews).where(reviews.c.id==identity).with_for_update()).mappings().first()
    require(row is not None,'not_found',404);row=dict(row)
    require(type(data['expected_revision']) is int and data['expected_revision']==row['revision']
        and data['sha256']==row['sha256'],'review_changed_reload_required',409)
    action=data['action'];require(action in ('prepare','approve','reject','revoke','acknowledge','request_info','refresh_context'))
    require(not automated_prepare or action=='prepare','automated_decision_prohibited',403)
    require(row['status']!='superseded','artifact_replaced',409)
    changes={'revision':row['revision']+1,'approval_expires_at':None,'approved_by':None}
    from . import context
    if action=='refresh_context':
        require(set(data)=={'action','expected_revision','sha256','plan_digest'})
        return public(context.request_refresh(db,row,owner),now)
    if action=='prepare':
        plan=data.get('plan');require(isinstance(plan,dict) and set(plan)=={'summary','action','target','command'})
        require(plan['action'] in ('review_only','implement','test','package','install','activate','restart','rollback','update') and plan['target'] in ('server_a','server_b','desktop','addon'))
        for key,maximum in (('summary',1200),('command',4000)):
            require(isinstance(plan[key],str) and 1<=len(plan[key])<=maximum
                and not any(ord(c)<32 and c not in '\n\t' for c in plan[key]),'invalid_review_plan')
        # Plan text is literal data, never a shell command or model instruction.
        from scripts.security.check_staged_secrets import scan_lines
        require(not scan_lines(('review-plan.txt',n,line) for n,line in enumerate((plan['summary']+'\n'+plan['command']).splitlines(),1)),
            'credentials_not_allowed_in_review_plan')
        require(not re.search(r'(?i)(authorization\s*:\s*bearer\s+\S|--(?:token|password|secret)(?:=|\s+)\S)',
            plan['summary']+'\n'+plan['command']),'credentials_not_allowed_in_review_plan')
        context_digest=context.approval_guard(db,row,plan)
        binding={'artifact_sha256':row['sha256'],'plan':plan}
        if context_digest:binding['context_digest']=context_digest
        changes.update(status='ready',plan_json=json.dumps(plan),plan_digest=digest(binding))
    else:
        require(set(data)=={'action','expected_revision','sha256','plan_digest'})
        require(data['plan_digest']==row['plan_digest'],'review_changed_reload_required',409)
        if action=='approve':
            require(row['status']=='ready' and row['plan_json'] is not None,'review_plan_required',409)
            plan=decode(row['plan_json']);context_digest=context.approval_guard(db,row,plan)
            if context_digest:require(row['plan_digest']==digest({'artifact_sha256':row['sha256'],'plan':plan,'context_digest':context_digest}),
                'review_context_changed',409)
            changes.update(status='approved',approved_by=owner,approval_expires_at=now+3600)
        elif action=='reject':changes.update(status='rejected')
        elif action=='acknowledge':
            current=context.latest(db,[identity]).get(identity)
            require(current is not None and current['kind']!='action_request' and
                (current['kind'] in ('receipt','report','documentation') or current['document_text'] is not None),'readable_information_required',409)
            changes.update(status='acknowledged')
        elif action=='request_info':changes.update(status='needs_info')
        else:
            require(row['status']=='approved','not_approved',409);changes.update(status='revoked')
    db.execute(update(reviews).where(reviews.c.id==identity).values(**changes))
    result={**row,**changes};audit(db,result,action,None if automated_prepare else owner,now)
    if reason:
        audit(db,{**result,'plan_json':json.dumps({'schema':'questlog.handoff-feedback.v1','reason':reason})},'owner_feedback',owner,now)
    return public(result,now)
