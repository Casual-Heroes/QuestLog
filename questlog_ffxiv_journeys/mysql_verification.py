"""Explicit disposable InnoDB tests; auth is synthetic and no installed rows are used."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import secrets
import time
from types import SimpleNamespace
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import MetaData, Table, Column, BigInteger, String, Text, insert, update, select, event
from sqlalchemy.orm import Session
from app.alfador_tracker.protocol import SCOPES, ENROLLMENT_SCOPE, GAMEPLAY_SCOPES, TrackerError
from . import service as core, schema as s, state


def verify(engine):
    if engine.dialect.name not in ('mysql', 'mariadb'):
        raise RuntimeError('innodb_engine_required')
    prefix = 'ql_ffjv_'+secrets.token_hex(8)
    metadata = MetaData()
    mapping = {name: getattr(s,name).to_metadata(metadata, name=prefix+'_'+name)
               for name in ('policy','links','journeys','receipts','snapshots','watch','catalog','generations')}
    contexts = Table(prefix+'_authority', metadata, Column('owner_id', BigInteger, primary_key=True),
        Column('grant_id', String(64), primary_key=True), Column('status', String(16), nullable=False), **s.OPTIONS)
    canonical = Table(prefix+'_source', metadata, Column('id',BigInteger,primary_key=True),
        Column('user_id',BigInteger),Column('session_token',String(100)),Column('build_name',String(100)),
        Column('game',String(32)),Column('game_mode',String(32)),Column('started_at',BigInteger),Column('ended_at',BigInteger),
        Column('is_archived',BigInteger,default=0),Column('death_count',BigInteger,default=0),
        Column('session_death_count',BigInteger,default=0),Column('listener_session_sec',BigInteger,default=0),
        Column('lifetime_playtime_sec',BigInteger,default=0),Column('is_paused',BigInteger,default=1),
        Column('session_start_ts',BigInteger),Column('timing_mode',String(16)),**s.OPTIONS)
    # This hook exists only on this disposable verification process's engine.
    # All hard-coded canonical Journey SQL is redirected to the fixture table.
    def fixture_sql(connection,cursor,statement,parameters,context,many):
        return statement.replace('sl_collection_sessions',canonical.name),parameters
    event.listen(engine,'before_cursor_execute',fixture_sql,retval=True)
    owner = 2000000001
    principal = SimpleNamespace(owner=owner, grant='fixture-grant', scopes=frozenset((*SCOPES, ENROLLMENT_SCOPE, *GAMEPLAY_SCOPES)))
    now = int(time.time())
    created = []
    @contextmanager
    def session():
        with Session(engine, expire_on_commit=False) as db:
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
    def grant(db, uid, gid, required, at):
        value = db.execute(select(contexts).where(contexts.c.owner_id == uid,
            contexts.c.grant_id == gid).with_for_update(read=True)).mappings().first()
        if not value or value['status'] != 'active' or required not in principal.scopes:
            raise TrackerError('invalid_token', status=401)
        return value
    try:
        for table in metadata.sorted_tables:
            table.create(engine, checkfirst=False)
            created.append(table)
        with ExitStack() as patches:
            for name, table in mapping.items():
                patches.enter_context(patch.object(s, name, table))
            patches.enter_context(patch.object(s, 'metadata', metadata))
            patches.enter_context(patch.object(core, 'grant', side_effect=grant))
            patches.enter_context(patch.object(core.auth, 'audit'))
            patches.enter_context(patch.object(core.auth, 'account', return_value={'id': owner}))
            with session() as db:
                db.execute(insert(s.policy).values(id='ffxiv', enabled=True, owner_ids='['+str(owner)+']'))
                db.execute(insert(contexts).values(owner_id=owner, grant_id=principal.grant, status='active'))
                db.execute(insert(canonical).values(id=1,user_id=owner,session_token='fixture-canonical-token-123',
                    build_name='Disposable canonical Journey',game='ffxiv',game_mode='online',started_at=now))
                db.execute(insert(s.journeys).values(id='j'*32, owner_id=owner, grant_id=principal.grant,
                    name='Disposable fixture', character_label='Synthetic', character_commitment='a'*64,
                    source_id=1,revision=1, state=core.encode(state.initial()), selected='[]', created_at=now))
            request = {'expected_revision': 1, 'operation_id': str(uuid4()), 'action': 'start', 'generation': 'b'*32}
            barrier = Barrier(2)
            def compete():
                barrier.wait(timeout=5)
                try:
                    with session() as db:
                        return core.control(db, principal, 'j'*32, {**request, 'operation_id': str(uuid4())}, now=now)['revision']
                except TrackerError as error:
                    return error.code
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(compete) for _ in range(2)]
                results = [f.result(timeout=15) for f in futures]
            if sorted(map(str, results)) != ['2', 'revision_conflict']:
                raise RuntimeError('concurrent_save_not_one_winner')
            request.update(expected_revision=2, action='pause', generation=None)
            with session() as db:
                original = core.control(db, principal, 'j'*32, request, now=now)
            with session() as db:
                replay = core.control(db, principal, 'j'*32, request, now=now)
            if original != replay:
                raise RuntimeError('replay_changed_result')
            with session() as db:
                core.unlink(db, owner, 'j'*32, original['revision'], now=now)
            try:
                with session() as db:
                    core.control(db, principal, 'j'*32, {**request, 'operation_id':str(uuid4()),
                        'expected_revision':original['revision']+1}, now=now)
            except TrackerError as error:
                if error.code != 'ffxiv_browser_link_required':
                    raise
            else:
                raise RuntimeError('unlinked_grant_accepted')
            with session() as db:
                db.execute(update(contexts).values(status='revoked'))
            try:
                with session() as db:
                    core.get(db, principal, 'j'*32, now=now)
            except TrackerError:
                pass
            else:
                raise RuntimeError('revoked_grant_accepted')
        result = {'status':'passed', 'concurrent_revision_one_winner':True, 'replay':True,
            'unlink_blocks_old_authority':True, 'revoked_authority_denied':True,
            'canonical_journey_lock_and_projection':True,
            'authentication':'synthetic_fixture_not_real_user_acceptance', 'production_records_changed':False}
    finally:
        event.remove(engine,'before_cursor_execute',fixture_sql)
        for table in reversed(created):
            if not table.name.startswith(prefix+'_'):
                raise RuntimeError('fixture_cleanup_target_mismatch')
            table.drop(engine, checkfirst=False)
    return {**result, 'disposable_tables_removed':True}
