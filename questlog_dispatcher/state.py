"""Append-only snapshots in the installed handoff audit store; no schema changes."""
import json,time
from uuid import uuid4,uuid5,NAMESPACE_URL
from sqlalchemy import select,func,insert,and_
from questlog_handoff_reviews import store as h

SEED=str(uuid5(NAMESPACE_URL,'questlog.dispatcher.seed.v1'))
FAMILIES=('dispatcher_policy','dispatcher_worker','dispatcher_task')

def initialize(db):
    h.require(h.ready(db),'handoff_schema_not_installed',503)
    if not db.execute(select(h.events.c.id).where(h.events.c.id==SEED)).first():
        db.execute(insert(h.events).values(id=SEED,review_id=SEED,action='dispatcher_seed',actor_id=None,
            revision=0,created_at=int(time.time()),plan_json='{}',plan_digest=None))
        append(db,'dispatcher_policy',SEED,{'id':SEED,'enabled':False,'owner_id':1,'auto_development':True,'revision':1})

def lock(db):
    h.require(db.execute(select(h.events.c.id).where(h.events.c.id==SEED).with_for_update()).first(),
        'dispatcher_not_initialized',503)

def append(db,family,identity,value):
    raw=json.dumps(value,sort_keys=True,separators=(',',':'))
    h.require(len(raw.encode())<=60000,'dispatcher_state_too_large',413)
    db.execute(insert(h.events).values(id=str(uuid4()),review_id=identity,action=family,actor_id=None,
        revision=value['revision'],created_at=int(time.time()),plan_json=raw,plan_digest=h.digest(value)))
    return value

def latest(db,family,identity,required=True):
    row=db.execute(select(h.events.c.plan_json).where(h.events.c.review_id==identity,h.events.c.action==family)
        .order_by(h.events.c.revision.desc()).limit(1)).first()
    h.require(row is not None or not required,'dispatcher_record_not_found',404)
    return h.decode(row[0]) if row else None

def all_latest(db,family):
    versions=select(h.events.c.review_id,func.max(h.events.c.revision).label('revision')).where(
        h.events.c.action==family).group_by(h.events.c.review_id).subquery()
    rows=db.execute(select(h.events.c.plan_json).join(versions,and_(h.events.c.review_id==versions.c.review_id,
        h.events.c.revision==versions.c.revision)).where(h.events.c.action==family).limit(1001)).all()
    h.require(len(rows)<=1000,'dispatcher_capacity_review_required',503)
    return [h.decode(row[0]) for row in rows]

def bump(db,family,value,**changes):
    return append(db,family,value['id'],{**value,**changes,'revision':value['revision']+1})

def policy(db):return latest(db,'dispatcher_policy',SEED)

def public_worker(value):return {key:item for key,item in value.items() if key!='public_key'}

def event(db,identity,family,payload,key):
    eid=str(uuid5(NAMESPACE_URL,key))
    db.execute(insert(h.events).values(id=eid,review_id=identity,action=family,actor_id=None,revision=0,
        created_at=int(time.time()),plan_json=json.dumps(payload,separators=(',',':')),plan_digest=h.digest(payload)))

def operation(db,worker_id,op_id):
    eid=str(uuid5(NAMESPACE_URL,'dispatcher-op:'+worker_id+':'+op_id))
    row=db.execute(select(h.events.c.plan_json).where(h.events.c.id==eid)).first()
    return h.decode(row[0]) if row else None
