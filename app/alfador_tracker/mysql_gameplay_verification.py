"""Real InnoDB concurrency with isolated parent tables and a negative owner.

Only the native candidate ledgers contain disposable fixture rows. Process-local
SQL routing sends every legacy parent/child statement to exact fresh fixture
tables. No player, credential or policy is created/changed. This is database
acceptance, not owner/device or end-to-end Desktop acceptance.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
import json
import re
import secrets
import time

from sqlalchemy import text, insert, select, delete, update, event
from sqlalchemy.orm import Session
from . import gameplay as core, gameplay_schema as s, enrollment_schema as e, schema as a, service, reads
from .protocol import GAMEPLAY_SCOPES,SCOPES,JOURNEY_LIFECYCLE_SCOPE,RECOVERY_SCOPE,CLIENT,AUDIENCE,opaque,TrackerError
from .operations import legacy_fingerprint


def verify(engine, *, correction_checks=False, unlink_checks=False):
    if engine.dialect.name not in ('mysql','mariadb'):
        raise RuntimeError('Real MySQL/InnoDB required')
    owner=-(int.from_bytes(secrets.token_bytes(6),'big')+1); grant=opaque(); binding=opaque(); public=opaque()
    source=owner; now=int(time.time()*1000)
    release={'game':'err','version':'isolated-gameplay-fixture','sha256':'0'*64}
    from .protocol import ENROLLMENT_SCOPE
    principal=service.Principal(owner,grant,frozenset((*SCOPES,*GAMEPLAY_SCOPES,JOURNEY_LIFECYCLE_SCOPE,RECOVERY_SCOPE,
        *((ENROLLMENT_SCOPE,) if unlink_checks else ()))),
        'Isolated gameplay fixture','1.0.23')
    prefix='ql_at_fixture_'+secrets.token_hex(6)
    names={name:prefix+'_'+short for name,short in (
        ('sl_collection_sessions','sessions'),('sl_session_bosses','bosses'),
        ('sl_collection_item_status','items'),('sl_death_events','deaths'))}
    fields={
        'sl_collection_sessions':('id BIGINT PRIMARY KEY,user_id BIGINT,game VARCHAR(32),game_mode VARCHAR(32),'
            'ended_at BIGINT NULL,is_archived INTEGER DEFAULT 0,is_hardcore INTEGER DEFAULT 0,'
            'death_count BIGINT DEFAULT 0,session_death_count BIGINT DEFAULT 0,lifetime_playtime_sec BIGINT DEFAULT 0,'
            'listener_session_sec BIGINT DEFAULT 0,app_session_sec BIGINT DEFAULT 0,app_streak_sec BIGINT DEFAULT 0,'
            'longest_life_sec BIGINT DEFAULT 0,app_longest_sec BIGINT DEFAULT 0,rage_pct INTEGER DEFAULT 0,'
            'hollow_streak BIGINT DEFAULT 0,last_attempted_boss_key VARCHAR(200) NULL,last_attempted_boss VARCHAR(200) NULL,'
            'time_in_hollow_sec BIGINT DEFAULT 0,hollow_entered_at BIGINT NULL,timing_mode VARCHAR(16),'
            'session_start_ts BIGINT NULL,leaderboard_submitted_at BIGINT NULL,is_paused INTEGER DEFAULT 0,'
            'listener_last_ping BIGINT DEFAULT 0,listener_game_running INTEGER DEFAULT 0,current_life_start BIGINT NULL,'
            'rage_name VARCHAR(32),build_name VARCHAR(80),session_token VARCHAR(64),last_death_boss VARCHAR(200),total_survival_sec BIGINT DEFAULT 0)'),
        'sl_session_bosses':('id BIGINT PRIMARY KEY,session_id BIGINT,boss_key VARCHAR(200),boss_name VARCHAR(200),'
            'is_defeated INTEGER DEFAULT 0,defeated_at BIGINT NULL,tier VARCHAR(32))'),
        'sl_collection_item_status':('id BIGINT PRIMARY KEY,session_id BIGINT,item_name VARCHAR(200),item_type VARCHAR(32),'
            'is_collected INTEGER NULL,collected_at BIGINT NULL,collection_method VARCHAR(64))'),
        'sl_death_events':('id BIGINT PRIMARY KEY AUTO_INCREMENT,session_id BIGINT,boss_name VARCHAR(200),'
            'boss_key VARCHAR(200),area_name VARCHAR(200),died_at BIGINT,life_duration_sec BIGINT')}
    def route(connection,cursor,statement,parameters,context,executemany):
        if statement.startswith('SELECT web_at_gameplay_policy.enabled') and tuple(parameters)==('gameplay',):
            return 'SELECT 1',()  # Process-local fixture policy, never enable production.
        if statement.startswith('SELECT email_verified FROM web_users WHERE id='):
            if tuple(parameters)!=(owner,):raise RuntimeError('Unexpected owner lookup')
            return 'SELECT 1',()
        for original,target in names.items():
            statement=re.sub(r'\b'+original+r'\b',target,statement)
        return statement,parameters
    def resource(db,value,kind,identity):
        if (value,kind,identity)!=(owner,'journey',public):raise TrackerError('not_found',status=404)
        return {'source_id':source,'game':'err'}
    def baseline(db):
        return db.execute(text('SELECT * FROM '+names['sl_collection_sessions']+' WHERE id=:id'),{'id':source}).mappings().one()
    def auth(db,raw=None,scope=None,app_version=None,protocol=None,**kwargs):
        row=db.execute(select(a.grants).where(a.grants.c.id==grant,a.grants.c.owner_id==owner).with_for_update(read=True)).mappings().one()
        if row['revoked_at'] is not None:raise TrackerError('invalid_token',status=401)
        return principal
    def invoke(action,data,key,barrier=None,revoke_final=False):
        if barrier:barrier.wait(timeout=10)
        with Session(engine) as db:
            try:
                auth(db)
                answer=action(db,principal,public,data,key,now=now+1000)
                if revoke_final:
                    raise TrackerError('invalid_token',status=401)
                auth(db,final=True);db.commit()
                return 'ok',answer
            except TrackerError as exc:
                db.rollback();return exc.code,None
    def context():
        with Session(engine) as db:
            frame=core.read(db,principal,public,now=now)
        return {key:frame[key] for key in ('game','release','binding_id','binding_revision')}|{'expected_revision':frame['progress_revision']}
    result={'schema':'questlog.tracker-gameplay.mysql-acceptance.v1','real_innodb':True,
        'synthetic_negative_owner_only':True,'player_journeys_changed':False,'registration_changed':False,
        'credentials_issued':False,'services_restarted':False,'live_desktop_acceptance':False}
    created=[];before=None
    claim={'save_identity':'2'*64,'character_identity':'3'*32,'save_slot':0,
        'existing_lock_commitment':'4'*64,'preserve_existing_locks':True}
    try:
        with Session(engine) as db:
            if not core.ready(db):raise RuntimeError('Install candidate schema first')
            before=legacy_fingerprint(db)
        with engine.begin() as db:
            for original,target in names.items():
                db.execute(text('CREATE TABLE '+target+' ('+fields[original].removesuffix(')')+') ENGINE=InnoDB'))
                created.append(target)
            db.execute(text('INSERT INTO '+names['sl_collection_sessions']+
                " (id,user_id,game,game_mode,build_name,lifetime_playtime_sec,timing_mode) VALUES (:id,:owner,'elden_ring','err','Isolated fixture',600,'listener')"),{'id':source,'owner':owner})
            db.execute(insert(a.grants).values(id=grant,owner_id=owner,client_id=CLIENT,audience=AUDIENCE,
                installation_id=opaque(),device_name='Isolated fixture',scopes=' '.join(principal.scopes),
                created_at=now//1000,idle_expires_at=now//1000+600,absolute_expires_at=now//1000+600,revoked_at=None))
            db.execute(insert(e.bindings).values(id=binding,owner_id=owner,journey_id=public,source_id=source,
                grant_id=grant,request_id=opaque(),game='err',release_json=json.dumps(release),
                revision='1'*64,claim_json=json.dumps(claim),save_digest='2'*64,character_digest='3'*32,
                save_slot=0,created_at=now//1000))
        event.listen(engine,'before_cursor_execute',route,retval=True)
        from . import enrollment
        with patch.object(core,'enabled',return_value=True),patch.object(enrollment,'release',return_value=release),\
                patch.object(reads,'_resource',side_effect=resource):
            data={**context(),'action':'start'};barrier=Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes=[f.result(timeout=20) for f in [pool.submit(invoke,core.control,data,str(uuid4()),barrier) for _ in range(2)]]
            if sorted(value[0] for value in outcomes)!=['ok','revision_conflict']:
                raise RuntimeError('Concurrent start failed single-winner check')
            result['concurrent_start']='one_winner_one_revision_conflict'
            frame=next(value[1] for value in outcomes if value[0]=='ok')
            with Session(engine) as db, db.begin():
                core.heartbeat(db,principal,public,{key:frame[key] for key in ('game','release','binding_id','binding_revision','epoch')}|
                    {'sequence':1,'game_running':True},now=now)
            death={'event_id':str(uuid4()),'kind':'death','boss_key':None,'observed_at':reads.timestamp((now+1000)/1000)}
            data={**context(),'events':[death]};key=str(uuid4());barrier=Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes=[f.result(timeout=20) for f in [pool.submit(invoke,core.ingest,data,key,barrier) for _ in range(2)]]
            if any(value[0]!='ok' for value in outcomes) or outcomes[0][1]!=outcomes[1][1]:
                raise RuntimeError('Concurrent replay failed receipt check')
            with Session(engine) as db:
                if baseline(db)['death_count']!=1 or db.execute(text('SELECT COUNT(*) FROM sl_death_events')).scalar_one()!=1:
                    raise RuntimeError('Duplicate death or partial history')
            result['concurrent_event_replay']='one_death_one_history_row_same_receipt'
            data={**context(),'action':'pause'}
            if invoke(core.control,data,str(uuid4()),revoke_final=True)[0]!='invalid_token':
                raise RuntimeError('Final authorization failure did not reject')
            with Session(engine) as db:
                if core.read(db,principal,public,now=now)['state']!='running':
                    raise RuntimeError('Final denial left partial mutation')
            result['final_authorization_rollback']='state_and_receipt_rolled_back'
            with engine.begin() as db:
                db.execute(update(a.grants).where(a.grants.c.id==grant,a.grants.c.owner_id==owner).values(revoked_at=now//1000))
            if invoke(core.control,{**context(),'action':'pause'},str(uuid4()))[0]!='invalid_token':
                raise RuntimeError('Revoked fixture grant was accepted')
            result['revoked_before_request']='denied'
            # Fresh independently consented grants recover the EXISTING link.
            # Owner/policy adapters are synthetic; actual parent locks, binding
            # transfer, recovery permits and transactional disarm use real SQL.
            from . import recovery,recovery_schema
            people=[];requests=[]
            with engine.begin() as db:
                for _ in range(2):
                    new=service.Principal(owner,opaque(),principal.scopes,'Isolated recovery fixture','1.0.23')
                    people.append(new)
                    db.execute(insert(a.grants).values(id=new.grant,owner_id=owner,client_id=CLIENT,audience=AUDIENCE,
                        installation_id=opaque(),device_name='Isolated recovery fixture',scopes=' '.join(new.scopes),
                        created_at=now//1000,idle_expires_at=now//1000+600,absolute_expires_at=now//1000+600,revoked_at=None))
            def policy(db,**kwargs):
                return {'enabled':True,'scopes':' '.join(principal.scopes),'owners':[owner],'minimum_version':'1.0.15'}
            with patch.object(service,'policy',side_effect=policy),patch.object(service,'account',return_value={'id':owner}):
                for new in people:
                    with Session(engine) as db,db.begin():
                        request=recovery.begin(db,new,{'journey_id':public,'binding_id':binding,'binding_revision':'1'*64,
                            'game':'err','release':release,**claim},str(uuid4()),now=now//1000)
                        recovery.review(db,owner,request['id'],'approve',now=now//1000)
                        approved=recovery.get(db,new,request['id'],now=now//1000)
                        requests.append((new,request['id'],{'approval_permit':approved['approval_permit'],
                            'existing_lock_commitment':claim['existing_lock_commitment'],'preserved_existing_locks':True}))
                barrier=Barrier(2)
                def transfer(values):
                    new,request_id,body=values;barrier.wait(timeout=10)
                    with Session(engine) as db:
                        try:
                            receipt=recovery.consume(db,new,request_id,body,str(uuid4()),now=now//1000)
                            db.commit();return 'ok',receipt
                        except TrackerError as exc:
                            db.rollback();return exc.code,None
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes=list(pool.map(transfer,requests))
                if sorted(value[0] for value in outcomes)!=['ok','recovery_context_changed']:
                    raise RuntimeError('Recovery race failed single-transfer check')
                with Session(engine) as db:
                    current=db.execute(select(s.state).where(s.state.c.binding_id==binding)).mappings().one()
                    changed=db.execute(select(e.bindings).where(e.bindings.c.id==binding)).mappings().one()
                    if current['mode']!='disarmed' or changed['claim_json']!=json.dumps(claim):
                        raise RuntimeError('Recovery failed disarm/lock preservation')
                    try:core.read(db,principal,public,now=now)
                    except TrackerError as exc:
                        if exc.code!='enrollment_required_for_this_device':raise
                    else:raise RuntimeError('Old device retained binding access')
                result['concurrent_recovery']='one_transfer_one_conflict_disarmed_locks_preserved'
                result['old_device_after_recovery']='denied'
                if correction_checks:
                    from .mysql_correction_verification import verify_fixture
                    result['binding_correction'] = verify_fixture(engine, owner, public, binding, people, release, now//1000)
                if unlink_checks:
                    from . import unlink, unlink_schema
                    winner = next(p for p in people if p.grant == changed['grant_id'])
                    revision = changed['revision']; barrier = Barrier(2)
                    def disconnect(_):
                        barrier.wait(timeout=10)
                        with Session(engine) as db, db.begin():
                            return unlink.revoke(db, owner, source, revision, str(uuid4()), now=now//1000)
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        # Different requests race; the second must observe the
                        # changed revision rather than resurrect or duplicate it.
                        futures=[pool.submit(disconnect,i) for i in range(2)]
                        outcomes=[]
                        for future in futures:
                            try:outcomes.append(('ok',future.result(timeout=20)))
                            except TrackerError as exc:outcomes.append((exc.code,None))
                    if sorted(r[0] for r in outcomes)!=['ok','revision_conflict']:
                        raise RuntimeError('Concurrent unlink failed single-winner check')
                    with Session(engine) as db, db.begin():
                        fresh={**claim,'journey_id':public,'game':'err','release':release,
                            'character_label':'Fresh linked fixture','character_identity':'7'*32,'save_slot':6}
                        request=enrollment.begin(db,winner,fresh,str(uuid4()),now=now//1000)
                        enrollment.review(db,owner,request['id'],'approve',now=now//1000)
                        approved=enrollment.get(db,winner,request['id'],now=now//1000)
                        linked=enrollment.consume(db,winner,request['id'],{
                            'approval_permit':approved['approval_permit'],'existing_lock_commitment':claim['existing_lock_commitment'],
                            'preserved_existing_locks':True},str(uuid4()),now=now//1000)
                        if linked['id']==binding or baseline(db)['death_count']!=1:
                            raise RuntimeError('Fresh relink did not fence old binding/preserve counters')
                        if db.execute(select(s.state.c.mode).where(s.state.c.binding_id==linked['id'])).scalar_one()!='disarmed':
                            raise RuntimeError('Relink activated tracking')
                    result['unlink_relink']='one_unlink_one_conflict_fresh_binding_disarmed_history_preserved'
        with engine.connect() as db:
            result['legacy_keys_unchanged']=legacy_fingerprint(db)==before
        if not result['legacy_keys_unchanged']:raise RuntimeError('Concurrent legacy-key change')
    finally:
        if event.contains(engine,'before_cursor_execute',route):event.remove(engine,'before_cursor_execute',route)
        with engine.begin() as db:
            from . import recovery_schema
            db.execute(delete(recovery_schema.requests).where(recovery_schema.requests.c.owner_id==owner))
            if correction_checks:
                from . import correction_schema
                db.execute(delete(correction_schema.requests).where(correction_schema.requests.c.owner_id==owner))
            if unlink_checks:
                from . import unlink_schema
                db.execute(delete(unlink_schema.events).where(unlink_schema.events.c.owner_id==owner))
                db.execute(delete(e.requests).where(e.requests.c.owner_id==owner))
            for table in (s.operations,s.events,s.state,e.bindings):
                db.execute(delete(table).where(table.c.owner_id==owner))
            db.execute(delete(a.grants).where(a.grants.c.owner_id==owner))
            for table in reversed(created):db.execute(text('DROP TABLE '+table))
    with engine.connect() as db:
        result['fixture_cleanup_verified']=not any(db.execute(select(table.c.owner_id).where(table.c.owner_id==owner)).first()
            for table in (s.operations,s.events,s.state,e.bindings,a.grants))
    if not result['fixture_cleanup_verified']:raise RuntimeError('Fixture cleanup incomplete')
    result['status']='passed'
    return result
