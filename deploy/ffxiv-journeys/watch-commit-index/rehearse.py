"""Disposable MariaDB only. Exercise the exact retained-progress query."""
import json
import os
import sys
from pathlib import Path
from time import perf_counter

from sqlalchemy import inspect, DDL, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from questlog_ffxiv_journeys import schema, watchlist_progress

here = Path(__file__).resolve().parent
scratch = Path(os.environ['TMPDIR'])
assert Path(sys.argv[1]) == scratch / 'm.sock'
assert Path(watchlist_progress.__file__).parent.parent == here.parents[2]
engine = create_engine(URL.create('mysql+mysqldb', username='root', database='watch_rehearsal',
                       query={'unix_socket': sys.argv[1]}))
schema.metadata.create_all(engine)
tables = schema.receipts, schema.snapshots, schema.watch
receipts, snapshots, watch = tables


def receipt(i, payload, journey='fixture'):
    return dict(journey_id=journey, operation_id=str(i), digest='a'*64, created_at=1,
                payload=json.dumps(payload))


def migrate(path):
    with engine.begin() as conn:
        for statement in path.read_text().split(';'):
            if statement.strip():
                conn.execute(DDL(statement))
                with Session(bind=conn) as db:
                    assert schema.ready(db), 'Tracker must stay ready during each schema step'


with engine.begin() as conn:
    for start in range(0, 100000, 1000):
        conn.execute(receipts.insert(), [receipt(i, dict(kind='quest_journal', expected_revision=i))
                                        for i in range(start, start+1000)])
    for n, key in enumerate(('first', 'latest')):
        conn.execute(snapshots.insert().values(id=key, journey_id='fixture', generation='g',
                     observed_at=1, expires_at=20, next_chunk=1, status='committed', row_count=2, complete=True))
        data = dict(action='commit', snapshot_id=key, expected_revision=n)
        conn.execute(receipts.insert(), [receipt(key, data), receipt(key, data, 'foreign')])
        for goal in (1, 2):
            conn.execute(watch.insert().values(snapshot_id=key, achievement_id=goal,
                         current=None if n else goal, target=None if n else 10))
rows = [dict(achievement_id=i, current=None, target=None) for i in (1, 2)]
queries = []


@event.listens_for(engine, 'before_cursor_execute')
def capture(conn, cursor, statement, parameters, context, many):
    if statement.startswith('SELECT') and receipts.name in statement:
        queries.append(statement)


def check(stage, ambiguous=False):
    queries.clear()
    with Session(engine) as db:
        start = perf_counter()
        result = watchlist_progress.retained_progress(db, 'fixture', 'latest', rows)
        print(stage, round(perf_counter()-start, 4), flush=True)
        assert {k: v['current'] for k, v in result.items()} == ({} if ambiguous else {1: 1, 2: 2})
        assert len(queries) == 1
        assert ('watch_commit' in queries[0]) == (stage == 'indexed')


migrate(here.parent / 'moments-index' / 'add-moments-index.sql')
check('original')
migrate(here / 'add.sql')
with Session(engine) as db:
    marker = inspect(db.connection()).get_columns(receipts.name)[-1]
    assert schema.watch_commit_marker(marker)
    assert not schema.watch_commit_marker({'computed': {'sqltext': '(1)', 'persisted': False}})
    assert not schema.watch_commit_marker({'computed': dict(marker['computed'], persisted=True)})
    assert schema.ready(db), 'Tracker schema rejected watch_commit'
check('indexed')
with engine.begin() as conn:
    conn.execute(receipts.insert(), receipt('duplicate', data))
check('indexed', True)
migrate(here / 'rollback.sql')
check('rollback', True)

with engine.begin() as conn:
    conn.execute(DDL('ALTER TABLE web_ffxiv_journey_receipts ADD COLUMN watch_commit BOOLEAN'))
    with Session(bind=conn) as db:
        assert not schema.ready(db), 'An ordinary column must never pass as the virtual marker'
print('PASS Tracker schema, indexed query, foreign isolation, ambiguity, rollback and invalid marker')
