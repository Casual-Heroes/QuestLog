"""Opt-in InnoDB broker acceptance: call verify(engine) in a dedicated process.

Never obtains a configured/default engine. The caller must supply a reviewed
non-production engine with candidate schema installed and CREATE/DROP privilege.
Fixture tables are shared, uniquely named, short-lived ordinary InnoDB tables:
connection-local TEMPORARY tables cannot exercise cross-connection locking.
No installed table is mutated, and no credential or policy is elevated. Auth,
browser identity, release and native computation are process-local adapters;
broker admission, row locks, receipts and final checks are the actual source.
Not transport, native-worker, native-data, or live-owner acceptance. Do not run
alongside application threads: module patches are process-wide.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import json
import secrets
from threading import Barrier, Event, Lock
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import BigInteger, Column, MetaData, String, Table, insert, inspect, select, update
from sqlalchemy.orm import Session

from . import research_broker as core, research_sessions_schema as schema, schema as auth
from .protocol import CONSENT_V3, RESEARCH_SCOPE, Denied, opaque


def _require_fixture(owner, value, game='err'):
    if type(owner) is not int or owner >= 0 or type(value) is not int or value != owner or game != 'err':
        raise RuntimeError('Unexpected fixture owner/game')


def _tables(prefix):
    if not prefix.startswith('ql_airv_') or len(prefix) != 24 or any(c not in '0123456789abcdef' for c in prefix[8:]):
        raise RuntimeError('Invalid fixture table prefix')
    metadata = MetaData()
    tables = {name: table.to_metadata(metadata, name=prefix+'_'+name)
              for name, table in vars(schema).items() if isinstance(table, Table)}
    for name in ('subjects', 'grants', 'audits'):
        tables[name] = getattr(auth, name).to_metadata(metadata, name=prefix+'_'+name)
    tables['context'] = Table(prefix+'_context', metadata,
        Column('owner_id', BigInteger, primary_key=True),
        Column('revision', String(64), nullable=False), mysql_engine='InnoDB')
    # The auth schema has no engine options; fixtures must explicitly be InnoDB.
    for table in metadata.tables.values():
        table.dialect_options['mysql']['engine'] = 'InnoDB'
    return SimpleNamespace(metadata=metadata, **tables)


def _expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def _cleanup(engine, created):
    # Attempt every drop even if one fails; do not hide incomplete cleanup.
    errors = []
    for table in reversed(created):
        try:
            with engine.begin() as db:
                table.drop(db, checkfirst=False)
        except Exception:
            errors.append(table.name)
    with engine.connect() as db:
        remaining = [table.name for table in created if inspect(db).has_table(table.name)]
    if errors or remaining:
        raise RuntimeError('Fixture cleanup incomplete: '+', '.join(sorted(set(errors+remaining))))


def verify(engine):
    """Return a JSON-safe acceptance report; raise on failure, always clean up.

    Requires >=2 independent pool connections, READ COMMITTED, bounded driver
    socket/lock timeouts, and an otherwise idle dedicated Python process.
    No engine creation, schema installation, or production DB execution here.
    """
    if engine.dialect.name not in ('mysql', 'mariadb'):
        raise RuntimeError('Real MySQL/InnoDB required')
    with Session(engine) as db:
        if db.connection().get_isolation_level() != 'READ COMMITTED':
            raise RuntimeError('READ COMMITTED required (matches broker runtime)')
        if not core.ready(db):
            raise RuntimeError('Install reviewed disabled candidate schema first')
    owner = -(secrets.randbits(47)+1)
    tables = _tables('ql_airv_'+secrets.token_hex(8))
    grant, subject, device = opaque(), opaque(), opaque()
    envelope = {'fixture': opaque()}
    receipt = {'grant_id': grant, 'subject_id': subject, 'device_id': device}
    release = {'game': 'err', 'version': 'isolated-inno-db-fixture',
               'data_digest': 'a'*64, 'calculator_digest': 'b'*64, 'binding_digest': 'c'*64}
    report = {'schema': 'questlog.alfador-ai.research.mysql-acceptance.v1',
              'real_innodb': True, 'synthetic_negative_owner_only': True,
              'production_tables_mutated': False, 'credentials_issued': False,
              'policy_elevated': False, 'live_owner_acceptance': False}
    created = []

    @contextmanager
    def session():
        with Session(engine) as db, db.begin():
            yield db

    def account(db, value):
        _require_fixture(owner, value)
        _expect(db.execute(select(tables.subjects.c.id).where(tables.subjects.c.owner_id == owner)
                           .with_for_update()).scalar_one() == subject, 'Fixture owner lock missing')

    def policy(db, value=None):
        _require_fixture(owner, value)
        return True

    def authorize(db, data, now):
        if data != envelope:
            raise Denied('invalid_token', 401)
        account(db, owner)  # Same exclusive owner-first serialization contract.
        row = db.execute(select(tables.grants).where(tables.grants.c.owner_id == owner,
            tables.grants.c.id == grant).with_for_update()).mappings().one()
        if row['revoked_at'] is not None or now >= min(row['absolute_expires_at'], row['idle_expires_at']):
            raise Denied('invalid_token', 401)
        return owner, dict(receipt)

    def user(db, value, game):
        _require_fixture(owner, value, game)

    def pinned(db, game):
        _require_fixture(owner, owner, game)
        return dict(release)

    def owned(db, value, game, kind, source):
        _require_fixture(owner, value, game)
        if (kind, source) != ('builds', 1):
            raise Denied('not_found', 404)
        revision = db.execute(select(tables.context.c.revision).where(tables.context.c.owner_id == owner)).scalar_one()
        return {'id': 1, 'read_revision': revision, 'data': {'name': 'Isolated fixture'}}

    def audit(db, event, decision='allow', owner=None, grant=None, request_id=None, now=None):
        _require_fixture(fixture_owner, owner)
        _expect(grant == receipt['grant_id'], 'Unexpected audit grant')
        db.execute(insert(tables.audits).values(id=opaque(), owner_id=owner, grant_id=grant,
            event=event, decision=decision, request_id=request_id or opaque(), created_at=now))

    fixture_owner = owner

    def invoke(fn, *args):
        try:
            return 'ok', fn(*args)
        except Denied as exc:
            return exc.code, None

    def begin(body):
        with session() as db:
            return core.begin(db, envelope, body)

    def end(identity):
        with session() as db:
            return core.end(db, envelope, identity)

    def new_session():
        request = begin({'game': 'err', 'mode': 'selected', 'request_key': str(uuid4())})
        with session() as db:
            row = dict(db.execute(select(tables.sessions).where(tables.sessions.c.id == request['session_id'])).mappings().one())
            record = owned(db, owner, 'err', 'builds', 1)
            core.review(db, owner, row['id'], 'approve', [core.choice(row, 'builds', record)])
        with session() as db:
            status = core.status(db, envelope, request['session_id'])
        return {'session_id': request['session_id'], 'call_key': str(uuid4()),
                'operation': 'selected-record', 'arguments': {'handle': status['resources'][0]['handle']}}

    def check_ledger(data, count, code=None):
        with session() as db:
            row = db.execute(select(tables.sessions).where(tables.sessions.c.id == data['session_id'])).mappings().one()
            calls = db.execute(select(tables.calls).where(tables.calls.c.session_id == data['session_id'])).mappings().all()
            _expect(row['call_count'] == count and len(calls) == count, 'Duplicate/partial admission')
            _expect(row['inflight_key'] is None and row['inflight_until'] is None, 'Inflight lease leaked')
            _expect(not db.execute(select(tables.workers).where(tables.workers.c.session_id.is_not(None))).first(), 'Worker lease leaked')
            _expect(all(c['status'] == ('failed' if code else 'complete') for c in calls), 'Wrong call state')
            if code:
                _expect(row['response_bytes'] == 0 and all(c['reply_json'] is None and
                    c['response_bytes'] == 0 and c['error_code'] == code for c in calls), 'Denied evidence persisted')
            else:
                _expect(row['response_bytes'] == sum(c['response_bytes'] for c in calls) > 0, 'Reply byte accounting mismatch')

    entered, finish = Event(), Event()
    executions = 0
    counter_lock = Lock()

    def compute(value, row, operation, arguments, timeout):
        nonlocal executions
        _require_fixture(owner, value, row['game'])
        _expect(operation == 'selected-record' and row['owner_id'] == owner, 'Unexpected fixture computation')
        with counter_lock:
            executions += 1
        entered.set()
        if not finish.wait(8):
            raise RuntimeError('Fixture computation gate timed out')
        return {'name': 'Isolated untrusted evidence'}

    def during(data, change, expected, contenders=False):
        entered.clear(); finish.clear()
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(invoke, core.execute, envelope, data)
            try:
                _expect(entered.wait(8), 'Computation never entered')
                if contenders:
                    same = invoke(core.execute, envelope, data)
                    other = invoke(core.execute, envelope, {**data, 'call_key': str(uuid4())})
                    _expect(same[0] == 'call_already_admitted_no_blind_retry', 'Running replay admitted')
                    _expect(other[0] == 'session_busy', 'Concurrent call admitted')
                # Separate connection must commit while computation is blocked.
                changed = pool.submit(change)
                changed.result(timeout=6)
            finally:
                finish.set()
            outcome = pending.result(timeout=10)
        _expect(outcome[0] == expected, 'Wrong broker final-check outcome: '+outcome[0])
        check_ledger(data, 1, None if expected == 'ok' else expected)
        return outcome[1]

    try:
        # No create_all/drop_all: track each successful DDL for partial failure.
        for table in tables.metadata.sorted_tables:
            with engine.begin() as db:
                table.create(db, checkfirst=False)
            created.append(table)
        with session() as db:
            for table in created:
                options = inspect(db.connection()).get_table_options(table.name)
                _expect(str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower() == 'innodb', 'Fixture not InnoDB')
            now = int(time.time())
            db.execute(insert(tables.subjects).values(id=subject, owner_id=owner))
            db.execute(insert(tables.grants).values(id=grant, owner_id=owner, device_id=device,
                scopes=RESEARCH_SCOPE, consent_version=CONSENT_V3, created_at=now,
                absolute_expires_at=now+3600, idle_expires_at=now+3600))
            db.execute(insert(tables.context).values(owner_id=owner, revision='d'*64))
            db.execute(insert(tables.workers), [{'id': n, 'expires_at': 0} for n in range(1, 5)])
        with ExitStack() as stack:
            stack.enter_context(patch.object(core.research_policy, 'PRIVATE_SELECTION_AGREED', True))
            for target, name, replacement in (
                (core, 's', tables), (core, 'auth', SimpleNamespace(grants=tables.grants)),
                (core, 'session', session), (core, 'compute', compute),
                (core, 'mac', lambda value: hashlib.sha256(value.encode()).hexdigest()),
                (core.research_policy, 'authorize', authorize), (core.research_policy, 'enabled', policy),
                (core.service, 'account', account), (core.service, 'policy', policy), (core.service, 'audit', audit),
                (core.adapters, 'user', user), (core.adapters, 'release', pinned), (core.adapters, 'owned', owned)):
                stack.enter_context(patch.object(target, name, replacement))
            barrier = Barrier(2)

            def race(body):
                barrier.wait(8)
                return invoke(begin, body)

            bodies = [{'game': 'err', 'mode': 'selected', 'request_key': str(uuid4())} for _ in range(2)]
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(race, body) for body in bodies]
                outcomes = [future.result(timeout=15) for future in futures]
            _expect(sorted(r[0] for r in outcomes) == ['active_session_exists_end_it_first', 'ok'], 'Session race did not serialize')
            end(next(r[1]['session_id'] for r in outcomes if r[0] == 'ok'))
            report['concurrent_session_creation'] = 'one_winner'
            barrier = Barrier(2)
            body = {**bodies[0], 'request_key': str(uuid4())}
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(race, body) for _ in range(2)]
                outcomes = [future.result(timeout=15) for future in futures]
            _expect(all(r[0] == 'ok' for r in outcomes) and outcomes[0][1] == outcomes[1][1], 'Concurrent session replay differs')
            with session() as db:
                rows = db.execute(select(tables.sessions.c.id).where(tables.sessions.c.owner_id == owner)).scalars().all()
                slot = db.execute(select(tables.slots.c.session_id).where(tables.slots.c.owner_id == owner)).scalar_one()
                _expect(len(rows) == 2 and slot == outcomes[0][1]['session_id'], 'Duplicate sessions or incorrect owner slot')
            end(outcomes[0][1]['session_id'])
            report['concurrent_session_replay'] = 'same_session'

            data = new_session()
            before = executions
            reply = during(data, lambda: None, 'ok', contenders=True)
            _expect(core.execute(envelope, data) == reply and executions == before+1, 'Replay recomputed or changed reply')
            _expect(invoke(core.execute, envelope, {**data, 'arguments': {'handle': opaque()}})[0] == 'idempotency_conflict', 'Conflicting replay accepted')
            check_ledger(data, 1)
            report['concurrent_calls_and_replay'] = 'one_admission_one_computation_identical_receipt'
            end(data['session_id'])

            data = new_session()
            during(data, lambda: end(data['session_id']), 'authorization_changed')
            report['end_during_execution'] = 'result_discarded'

            def revision():
                with session() as db:
                    db.execute(update(tables.context).where(tables.context.c.owner_id == owner).values(revision='e'*64))

            data = new_session()
            during(data, revision, 'selected_revision_changed')
            end(data['session_id'])
            report['selected_revision_during_execution'] = 'result_discarded'

            data = new_session()
            original_release = dict(release)
            during(data, lambda: release.update(data_digest='f'*64), 'release_changed')
            release.update(original_release)
            end(data['session_id'])
            report['release_change_during_execution'] = 'result_discarded'

            def revoke():
                with session() as db:
                    db.execute(update(tables.grants).where(tables.grants.c.owner_id == owner,
                        tables.grants.c.id == grant).values(revoked_at=int(time.time())))

            data = new_session()
            during(data, revoke, 'invalid_token')
            _expect(invoke(core.execute, envelope, data)[0] == 'invalid_token', 'Revoked replay returned evidence')
            check_ledger(data, 1, 'invalid_token')
            report['revocation_during_execution'] = 'result_discarded_and_replay_denied'
    finally:
        finish.set()
        _cleanup(engine, created)
    report['fixture_cleanup_verified'] = True
    report['status'] = 'passed'
    return report
