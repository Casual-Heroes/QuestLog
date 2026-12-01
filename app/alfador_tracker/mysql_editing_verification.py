"""Operator-only InnoDB verification on disposable clones, not player rows.

All monkeypatching is local to this verification process, never web workers.
No real credentials are issued; fixture tokens and private payloads are not output.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import json
import re
import secrets
from threading import Barrier, Event
import time
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory
from sqlalchemy import MetaData, text, insert, update
from sqlalchemy.orm import Session

from . import editing, reads, schema, service, views
from .protocol import CLIENT, AUDIENCE, SCOPES, BUILD_WRITE_SCOPE, opaque, digest


def verify(engine):
    if engine.dialect.name != 'mysql':
        raise RuntimeError('Real MySQL/MariaDB is required')
    from app.questlog_web import soulslike_build_history as history
    prefix='ql_at_editcheck_'+secrets.token_hex(6)
    if not re.fullmatch(r'ql_at_editcheck_[a-f0-9]{12}',prefix):
        raise RuntimeError('Invalid fixture namespace')
    names={'elden_ring':prefix+'_er','err':prefix+'_err'}
    history_name=prefix+'_history'
    owner=-(int.from_bytes(secrets.token_bytes(3),'big')+1)
    public=opaque();now=int(time.time());created=[]
    meta=MetaData()
    isolated=SimpleNamespace(**{name:getattr(schema,name).to_metadata(meta,name=prefix+'_'+name)
        for name in ('grants','credentials','rates','audits')})
    allowed=' '.join((*SCOPES,BUILD_WRITE_SCOPE))
    result={'schema':'questlog.alfador-tracker.mysql-build-verification.v1',
        'backend':'mysql','disposable_tables_only':True,'tokens_emitted':False}

    @contextmanager
    def session():
        with engine.connect() as connection,Session(connection,expire_on_commit=False) as db:
            # Connection-local shadow: never insert a fake production web user.
            db.execute(text('CREATE TEMPORARY TABLE web_users (id BIGINT PRIMARY KEY, username VARCHAR(80), is_banned INT, is_disabled INT, email_verified INT) ENGINE=InnoDB'))
            db.execute(text("INSERT INTO web_users VALUES (:owner,'Verification fixture',0,0,1)"),{'owner':owner})
            db.commit()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.execute(text('DROP TEMPORARY TABLE web_users'))
                db.commit()

    def resource(db,requested_owner,kind,identity):
        if requested_owner!=owner or kind!='build' or identity!=public:
            raise RuntimeError('Unexpected fixture resource')
        return {'game':active_game,'source_id':1}

    def policy(db,**kwargs):
        if kwargs.get('owner',owner)!=owner:
            raise RuntimeError('Unexpected fixture policy owner')
        return {'enabled':True,'scopes':allowed,'owners':[owner],'minimum_version':'1.0.15'}

    def issue():
        grant=opaque();raw='qata_'+secrets.token_urlsafe(32)
        with engine.begin() as db:
            db.execute(insert(isolated.grants).values(id=grant,owner_id=owner,client_id=CLIENT,audience=AUDIENCE,
                installation_id=opaque(),device_name='Disposable fixture',scopes=allowed,created_at=now,
                idle_expires_at=now+600,absolute_expires_at=now+600))
            db.execute(insert(isolated.credentials).values(digest=digest(raw),grant_id=grant,kind='access',created_at=now,expires_at=now+600))
        return grant,raw

    def request(raw,payload):
        response=views.build_update(RequestFactory().put(
            f'/api/v1/alfador-tracker/me/builds/{public}/save/',json.dumps(payload),content_type='application/json',
            HTTP_AUTHORIZATION='Bearer '+raw,HTTP_X_APP_VERSION='1.0.23',HTTP_X_QUESTLOG_PROTOCOL='1'),public)
        return response.status_code

    try:
        with engine.begin() as db:
            for source,target in (
                    (reads.TABLES['elden_ring'],names['elden_ring']),
                    (reads.TABLES['err'],names['err']),(history.HISTORY_TABLE,history_name)):
                db.execute(text(f'CREATE TABLE `{target}` LIKE `{source}`'));created.append(target)
                db.execute(text(f'ALTER TABLE `{target}` ENGINE=InnoDB'))
            for table in meta.sorted_tables:
                table.create(db);created.append(table.name)
            for table in names.values():
                db.execute(text(f'INSERT INTO `{table}` (id,user_id,name,created_at,updated_at,total_level,vigor,mind,endurance,strength,dexterity,intelligence,faith,arcane) VALUES (1,:owner,\'Fixture build\',:now,:now,1,10,10,10,10,10,10,10,10)'),{'owner':owner,'now':now})
        with ExitStack() as stack:
            stack.enter_context(patch.object(reads,'TABLES',names))
            stack.enter_context(patch.object(reads,'_resource',side_effect=resource))
            stack.enter_context(patch.object(history,'HISTORY_TABLE',history_name))
            stack.enter_context(patch.object(editing,'_records',return_value=[]))
            stack.enter_context(patch.object(service,'s',isolated))
            stack.enter_context(patch.object(service,'policy',side_effect=policy))
            stack.enter_context(patch.object(views,'session',session))
            for active_game in names:
                _,raw=issue()
                with session() as db:
                    before=editing.editor(db,owner,public)
                payload={'game':active_game,'expected_revision':before['revision'],'build':before['build']}
                payload['build']['name']='Accepted race edit'
                barrier=Barrier(2)
                def concurrent_save():
                    barrier.wait(timeout=10)
                    return request(raw,deepcopy(payload))
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures=[pool.submit(concurrent_save) for _ in range(2)]
                    codes=sorted(f.result(timeout=20) for f in futures)
                if codes!=[200,409]:raise RuntimeError('Concurrent build-save verification failed')
                with engine.connect() as db:
                    count=db.execute(text(f'SELECT COUNT(*) FROM `{history_name}` WHERE game_key=:game'),{'game':active_game}).scalar_one()
                    if count!=2:raise RuntimeError('Partial or duplicate fixture history')
                result[active_game+'_concurrent_save']='one_200_one_409_two_history_revisions'
                with session() as db:before=editing.editor(db,owner,public)
                payload={'game':active_game,'expected_revision':before['revision'],'build':before['build']}
                payload['build']['name']='Must roll back'
                grant,raw=issue();saved=Event();proceed=Event();save=editing.save
                def held_save(*args,**kwargs):
                    reply=save(*args,**kwargs);saved.set()
                    if not proceed.wait(10):raise RuntimeError('Revocation barrier timeout')
                    return reply
                with patch.object(editing,'save',side_effect=held_save),ThreadPoolExecutor(max_workers=1) as pool:
                    future=pool.submit(request,raw,payload)
                    try:
                        if not saved.wait(10):raise RuntimeError('Fixture save did not reach final authorization')
                        with engine.begin() as db:
                            db.execute(update(isolated.grants).where(isolated.grants.c.id==grant).values(revoked_at=int(time.time()),revocation_reason='fixture_revoke'))
                    finally:proceed.set()
                    if future.result(timeout=20)!=401:raise RuntimeError('Revoked save was accepted')
                with session() as db:
                    after=editing.editor(db,owner,public)
                    count=db.execute(text(f'SELECT COUNT(*) FROM `{history_name}` WHERE game_key=:game'),{'game':active_game}).scalar_one()
                    if after['revision']!=before['revision'] or count!=2:
                        raise RuntimeError('Revoked save or history did not roll back')
                result[active_game+'_revoke_during_save']='401_build_and_history_rolled_back'
    finally:
        with engine.begin() as db:
            for name in reversed(created):
                if not re.fullmatch(re.escape(prefix)+r'_[a-z_]+',name):raise RuntimeError('Unsafe fixture cleanup target')
                db.execute(text(f'DROP TABLE `{name}`'))
        result['fixture_tables_removed']=True
    return result
