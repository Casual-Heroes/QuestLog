"""Exercise the indexed projection and inverse against disposable MariaDB."""
import importlib.util
import json
from pathlib import Path
import os
import sys
from time import perf_counter

from sqlalchemy import create_engine, event, insert
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

here = Path(__file__).resolve().parent
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
from django.conf import settings
settings.LOGGING_CONFIG = None
settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
import django
django.setup()
from questlog_ffxiv_journeys import schema, workspace

candidate = workspace.recent_moments
if len(sys.argv) > 2:
    spec = importlib.util.spec_from_file_location('questlog_ffxiv_journeys.review_moments', Path(sys.argv[2]))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    candidate = module.recent_moments

engine = create_engine(URL.create('mysql+mysqldb', username='root', database='moments_rehearsal',
                                  query={'unix_socket': sys.argv[1], 'charset': 'utf8mb4'}))
schema.metadata.create_all(engine, tables=[schema.receipts])


def reference_moments(db, identity):
    from sqlalchemy import JSON, select, type_coerce
    from questlog_ffxiv_journeys.labels import label

    titles = {'player_died': 'Personal death', 'alive_again': 'Alive again',
              'duty_wiped': 'Duty wipe reported', 'duty_started': 'Duty started',
              'duty_completed': 'Duty completed', 'duty_recommenced': 'Duty recommenced'}
    receipts = schema.receipts.c
    body = type_coerce(receipts.payload, JSON)['event']
    kind = body['kind'].as_string()
    records = db.execute(select(receipts.created_at, kind, body['duty_id'].as_integer()).where(
        receipts.journey_id == identity, kind.in_(tuple(titles)),
    ).order_by(receipts.created_at.desc(), receipts.operation_id.desc()).limit(30))
    result = []
    for at, event_kind, duty in records:
        title = titles[event_kind]
        name = label('ContentFinderCondition', duty)
        result.append({'title': f'{title} · {name}'[:300] if name else title, 'recorded_at': at})
    return result


def row(i, payload, journey='fixture', at=None):
    return dict(journey_id=journey, operation_id=f'{i:06}', digest='a' * 64,
                created_at=i if at is None else at, payload=json.dumps(payload))


with Session(engine) as db, db.begin():
    for start in range(0, 100_000, 2000):
        db.execute(insert(schema.receipts), [
            row(i, {'event': {'kind': 'context'}} if i % 2 else {'kind': 'quest_journal'})
            for i in range(start, start + 2000)
        ])
    db.execute(insert(schema.receipts), [
        *[row(i, {'event': {'kind': 'duty_completed', 'duty_id': 12}}, at=i // 2)
          for i in range(100_000, 100_034)],
        row(100_100, {'event': {'kind': 'player_died'}}),
        row(100_101, {'event': {'kind': 'DUTY_STARTED'}}),
        row(100_102, {'kind': 'manual_plan', 'metadata': {'kind': 'duty_completed'}}),
        row(100_103, {'event': {'kind': 'duty_started'}}, 'other-fixture'),
        row(100_104, {'event': {'kind': 'player_died'}}, 'sparse', at=1),
        *[row(100_200 + offset, {'event': {'kind': kind}}, 'all-kinds')
          for offset, kind in enumerate(('player_died', 'alive_again', 'duty_wiped',
                                        'duty_started', 'duty_completed', 'duty_recommenced'))],
    ])

with Session(engine) as db:
    start = perf_counter()
    prior = reference_moments(db, 'fixture')
    prior_seconds = perf_counter() - start
    assert len(prior) == 30 and prior[0]['title'] == 'Personal death'
    sparse = reference_moments(db, 'sparse')
    all_kinds = reference_moments(db, 'all-kinds')
    assert len(all_kinds) == 6

with engine.begin() as connection:
    for statement in (here / 'add-moments-index.sql').read_text().split(';'):
        if statement.strip():
            connection.exec_driver_sql(statement)

with Session(engine) as db:
    connection = db.connection()
    executed = []

    def record(conn, cursor, statement, parameters, context, executemany):
        executed.append((statement, parameters))

    event.listen(connection, 'before_cursor_execute', record)
    start = perf_counter()
    actual = candidate(db, 'fixture')
    candidate_seconds = perf_counter() - start
    event.remove(connection, 'before_cursor_execute', record)
    (statement, parameters), = executed
    assert actual == prior
    assert candidate(db, 'sparse') == sparse
    assert len(candidate(db, 'other-fixture')) == 1
    assert candidate(db, 'all-kinds') == all_kinds
    plan = db.connection().exec_driver_sql(
        'EXPLAIN ' + statement, parameters,
    ).mappings().one()
    assert plan['key'] == 'ix_ffj_recent_moment' and 'filesort' not in plan['Extra']
    db.execute(insert(schema.receipts), [row(100_105, {'event': {'kind': 'alive_again'}})])
    assert candidate(db, 'fixture')[0]['title'] == 'Alive again'
    db.commit()

with engine.begin() as connection:
    connection.exec_driver_sql((here / 'remove-moments-index.sql').read_text())
with Session(engine) as db:
    assert reference_moments(db, 'fixture')[0]['title'] == 'Alive again'
print(f'PASS 100,000 routine receipts, exact ordered projection, sparse history, owner isolation and rollback. '
      f'Original {prior_seconds:.3f}s, indexed {candidate_seconds:.3f}s.')
