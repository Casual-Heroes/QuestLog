"""Owned watchlist, numeric provenance and explicit membership changes."""
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import Client, RequestFactory
from sqlalchemy import select
from sqlalchemy.dialects.mysql import dialect

from app.questlog_web import hub_access as hub
from . import labels, schema, service, watchlist_progress, workspace
from .test_workspace import WorkspaceTests


class WatchlistRetentionTests(WorkspaceTests):
    def test_retained_history_reads_receipts_once_without_correlated_queries(self):
        db = Mock()
        db.execute.return_value.mappings.return_value = iter(())
        watchlist_progress.retained_progress(
            db, 'synthetic-journey', 'synthetic-snapshot',
            [{'achievement_id': 701, 'current': None, 'target': None}],
        )
        db.execute.assert_called_once()
        statement = str(db.execute.call_args.args[0].compile(dialect=dialect())).lower()
        self.assertEqual(statement.count(f'from {schema.receipts.name}'), 1)
        self.assertNotIn('exists (select', statement)
        self.assertNotIn('row_number()', statement)

    def test_retention(self):
        self.create(current_goal='Synthetic plan')
        owner = self.principal.owner
        with self.db() as db:
            row = workspace.extension(db, workspace.owned(db, owner, self.token))
            journey = row['id']
            link = service.begin_link(db, self.principal, {**self.claim, 'journey_id': journey}, now=self.now)
            service.review(db, owner, link['id'], 'approve', now=self.now)

        initial_time = self.now
        at = initial_time
        with self.db() as db:
            revision = service.owned(db, owner, journey)['revision']

        def write(fn, **body):
            nonlocal revision
            with self.db() as db:
                result = fn(db, self.principal, journey, {
                    'operation_id': str(uuid4()), 'expected_revision': revision, **body,
                }, now=at)
            revision = result['revision']

        write(service.control, action='start', generation=self.generation)
        write(service.event, event={'kind':'context', 'generation':self.generation,
            'sequence':1, 'observed_at':at, 'life':'alive',
            'context':{'job_id':35, 'level':92, 'synced_level':90, 'territory_id':1,
                       'world_id':1, 'duty_id':None}})

        def snapshot(rows, *, complete=True):
            identity = service.opaque()
            write(service.watchlist, action='begin', snapshot_id=identity, generation=self.generation,
                  observed_at=at, complete=complete)
            if rows:
                write(service.watchlist, action='chunk', snapshot_id=identity, chunk_index=0, rows=rows)
            write(service.watchlist, action='commit', snapshot_id=identity,
                  expected_chunks=int(bool(rows)), expected_rows=len(rows))
            return identity

        first = {'achievement_id':701, 'current':7, 'target':10, 'completed':False}
        retained = {'achievement_id':702, 'current':4, 'target':8, 'completed':False}
        unknown = {'achievement_id':702, 'current':None, 'target':None, 'completed':None}
        original = snapshot([first, retained])
        write(service.select_goals, achievement_ids=[702])
        at += 9
        write(service.event, event={'kind':'heartbeat', 'generation':self.generation,
                                    'sequence':2, 'observed_at':at})
        at += 1
        zero = {**first, 'current':0}
        updated = snapshot([zero, unknown])
        snapshot([{**retained, 'current':5}], complete=False)

        self.enterContext(patch.object(labels, 'tables',
                                     return_value={'Achievement': {'701': 'Fixture trailblazer'}}))
        self.enterContext(patch('app.alfador_tracker.views.session', self.db))
        self.enterContext(patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()))
        self.enterContext(patch('app.questlog_web.site_icon.active_icon', return_value=None))
        clock = self.enterContext(patch.object(service.time, 'time', return_value=at))
        client = Client(enforce_csrf_checks=True)
        headers = {'HTTP_AUTHORIZATION': 'Bearer '+self.issued['access_token'],
                   'HTTP_X_APP_VERSION':'1.0.120', 'HTTP_X_QUESTLOG_PROTOCOL':'1'}

        def read():
            with self.db() as db:
                service.watch_page(db, self.principal, journey, now=at)
            result = client.get(service.ROOT+f'journeys/{journey}/watchlist/', secure=True, **headers)
            self.assertEqual(result.status_code, 200, result.content)
            with patch.object(workspace, 'render', wraps=workspace.render) as render:
                page = workspace.page(RequestFactory().get(workspace.ROOT+self.token+'/', secure=True), self.token)
            self.assertEqual(page.status_code, 200)
            rows = render.call_args.args[2]['watch_rows']
            fields = tuple(first)
            result_json = result.json()
            native = [{field:r[field] for field in fields} for r in result_json['results']]
            self.assertEqual(native, [{field:r[field] for field in fields} for r in rows])
            self.assertEqual([row['name'] for row in result_json['results']],
                             [row['name'] for row in rows])
            return result_json, native, page.content

        page, rows, html = read()
        self.assertEqual(rows, [zero, retained])
        self.assertEqual((page['snapshot_id'], page['observed_at'], page['fresh']), (updated, at, True))
        self.assertEqual(page['selected_achievement_ids'], [702])
        self.assertEqual([row['name'] for row in page['results']], ['Fixture trailblazer', None])
        self.assertIsNone(page['results'][0]['catalog_release'])
        self.assertIn(b'Last reported', html)
        self.assertIn(b'4 / 8', html)
        with self.db() as db:
            goal = service.goals(db, self.principal, journey, now=at)['results'][0]
            saved = db.execute(select(schema.watch.c.current).where(
                schema.watch.c.snapshot_id == updated, schema.watch.c.achievement_id == 702)).scalar_one()
        self.assertEqual((goal['current'], goal['target'], goal['observed_at'], goal['fresh']),
                         (4, 8, initial_time, False))
        self.assertIsNone(saved)

        with self.db() as db:
            db.execute(schema.catalog.insert().values(
                achievement_id=701, name='Older curated title', reward='Fixture reward',
                release='fixture-release', source_digest='0' * 64,
            ))
        page, _, _ = read()
        self.assertEqual(page['results'][0]['name'], 'Fixture trailblazer')
        self.assertEqual((page['results'][0]['reward'], page['results'][0]['catalog_release']),
                         ('Fixture reward', 'fixture-release'))

        # Same-second changes must use revision order. An explicit removal
        # breaks the interval even when the owner pin remains selected.
        snapshot([])
        snapshot([zero, unknown])
        page, rows, _ = read()
        self.assertEqual(rows, [zero, unknown])
        self.assertEqual(page['selected_achievement_ids'], [702])

        # Missing ordering evidence may never resurrect guessed history.
        with self.db() as db:
            self.assertEqual(db.execute(select(schema.watch.c.current).where(
                schema.watch.c.snapshot_id == original, schema.watch.c.achievement_id == 702)).scalar_one(), 4)
        self.assertEqual(clock.return_value, at)

    def test_multi_goal_history(self):
        row = dict(id='fixture', selected='[702,701,703]', active_snapshot='new',
                   state='{"generation":"g","status":"paused"}', revision=5)
        with self.db() as db:
            for revision, key in enumerate(('old', 'middle', 'new'), 1):
                db.execute(schema.snapshots.insert().values(
                    id=key, journey_id='fixture', observed_at=1, generation='g',
                    expires_at=10, next_chunk=1, status='committed', row_count=2, complete=True))
                db.execute(schema.receipts.insert().values(
                    journey_id='fixture', operation_id=key, digest='a' * 64, created_at=1,
                    payload=service.encode(dict(action='commit', expected_revision=revision, snapshot_id=key))))
                for goal in (701, 702, 703):
                    if key == 'middle' and goal == 701:
                        continue
                    value = goal - 700 if key == 'old' or goal == 703 else None
                    db.execute(schema.watch.insert().values(
                        snapshot_id=key, achievement_id=goal, current=value,
                        target=10 if value else None, completed=False if value else None))
            with patch.object(watchlist_progress, 'retained_progress',
                              wraps=watchlist_progress.retained_progress) as history:
                goals = service.goal_projection(db, row, self.now)['results']
            self.assertEqual([(g['achievement_id'], g['current']) for g in goals],
                             [(702, 2), (701, None), (703, 3)])
            history.assert_called_once()
