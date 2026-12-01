"""Recording inbox context, historical recovery, and owner-safe source links."""

from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from sqlalchemy import create_engine, text, event
from sqlalchemy.orm import Session

from app.creator_os import recording as rec, recording_views as views
from app.creator_os.recording_inbox import enrich_recording_inbox, recording_context


class RecordingInboxTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        rec.metadata.create_all(self.engine)
        with self.engine.begin() as db:
            db.execute(text("CREATE TABLE creator_media_assets (id INTEGER PRIMARY KEY, user_id INTEGER, "
                            "public_id TEXT, title TEXT, asset_type TEXT, state TEXT, created_at INTEGER)"))
            db.execute(text("INSERT INTO creator_media_assets VALUES "
                            "(10,1,'owned_media','Stream recording','recording','new',1),"
                            "(20,2,'foreign_media','Private recording','vod','new',2),"
                            "(30,1,'deleted_media','Removed recording','recording','deleted',3)"))
        self.state = rec.new_state({'name': 'Tank Build', 'game': 'Crimson Desert'}, 100000,
                                   public_id='recording_fixture')
        self.entry = {'id': 'entry_fixture', 'kind': 'segment', 'category': 'commentary',
                      'name': 'Commentary', 'notes': 'Explain why this armor helps.',
                      'timestamp_ms': 12450, 'end_ms': 17450}
        self.state['entries'] = [self.entry]
        self.addCleanup(self.engine.dispose)

    def save(self, state=None, owner=1):
        state = state or self.state
        with self.engine.begin() as db:
            db.execute(rec.sessions.insert().values(public_id=state['id'], user_id=owner,
                active_owner=None, revision=1, summary_json='{}', state_json=json.dumps(state),
                created_at_ms=100000, updated_at_ms=100000))

    def item(self, session_id='recording_fixture', entry_id='entry_fixture'):
        return {'marker_id': 5, 'source': 'recording', 'marker_type_label': 'Note',
                'note': '[commentary] Commentary', 'external_event_id': f'recording:{session_id}:{entry_id}'}

    def enrich(self, items, owner=1):
        with Session(self.engine) as db:
            enrich_recording_inbox(db, owner, items)
        return items

    def test_historical_cards_recover_exact_context_without_reprojection(self):
        self.entry['notes'] = 'Actual note ' + 'x' * 1500
        self.save()
        item = self.enrich([self.item()])[0]
        c = item['recording_context']
        self.assertEqual(c['session_name'], 'Tank Build')
        self.assertEqual(c['game'], 'Crimson Desert')
        self.assertEqual(c['elapsed'], '00:00:12')
        self.assertEqual(c['resolve_timecode'], '01:00:12:27')
        self.assertEqual(c['duration'], '00:00:05')
        self.assertEqual(c['notes'], self.entry['notes'])
        self.assertEqual(c['session_url'], '/creatoros/recording/?session=recording_fixture&entry=entry_fixture')
        self.assertEqual(item['project_title'], 'Commentary — Tank Build at 00:00:12')
        self.assertEqual(item['note'], '[commentary] Commentary', 'Original stored marker remains intact')

    def test_foreign_and_missing_session_or_entry_are_not_substituted(self):
        self.save(owner=2)
        for item in [self.item(), self.item('missing_session'), self.item(entry_id='missing_entry')]:
            result = self.enrich([item])[0]
            self.assertTrue(result['recording_context_missing'])
            self.assertNotIn('recording_context', result)

    def test_owned_source_only_and_deleted_sources_stay_hidden(self):
        self.state['recording_media_id'] = 10
        self.save()
        result = self.enrich([self.item()])[0]['recording_context']
        self.assertEqual(result['source_url'], '/creatoros/?view=workbench&media=owned_media')
        for media_id in (20, 30):
            with self.engine.begin() as db:
                state = {**self.state, 'recording_media_id': media_id}
                db.execute(rec.sessions.update().values(state_json=json.dumps(state)))
            result = self.enrich([self.item()])[0]['recording_context']
            self.assertIsNone(result['source_url'])
            self.assertIsNone(result['source_title'])

    def test_batch_loading_does_not_query_once_per_card(self):
        self.state['recording_media_id'] = 10
        self.save()
        statements = []
        def record(conn, cursor, statement, params, context, many):
            statements.append(statement)
        event.listen(self.engine, 'before_cursor_execute', record)
        self.enrich([self.item() for _ in range(100)])
        selects = [sql for sql in statements if sql.startswith('SELECT')]
        self.assertEqual(len(selects), 2)
        self.assertTrue(all('user_id=' in sql for sql in selects))

    def test_instant_custom_name_empty_note_and_html_safe_render(self):
        self.entry.update(category='item', name='<script>Named item</script>', notes='', end_ms=None)
        self.state['name'] = '<img src=x onerror=alert(1)>'
        self.save()
        item = self.enrich([self.item()])[0]
        self.assertEqual(item['recording_context']['duration'], 'Instant')
        html = render_to_string('questlog_web/partials/creator_recording_inbox_card.html', {'item': item})
        self.assertIn('Item marker — no note captured.', html)
        self.assertIn('No recording attached', html)
        self.assertIn('Attach recording', html)
        self.assertNotIn('Unattached source', html)
        self.assertNotIn('<script>', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('<details', html, 'Project conversion stays collapsed until requested')

    def test_new_session_metadata_changes_are_visible_without_outbox_backfill(self):
        self.save()
        self.state.update(name='Renamed session', game='Another game')
        self.entry['notes'] = 'Updated explanation'
        with self.engine.begin() as db:
            db.execute(rec.sessions.update().values(state_json=json.dumps(self.state)))
        c = self.enrich([self.item()])[0]['recording_context']
        self.assertEqual(c['session_name'], 'Renamed session')
        self.assertEqual(c['notes'], 'Updated explanation')

    def test_bad_reference_or_legacy_nonrecording_stays_available(self):
        item = self.item()
        item['external_event_id'] = 'recording:../../etc:bad'
        other = {'note': 'My original idea', 'source': 'web'}
        self.enrich([item, other])
        self.assertTrue(item['recording_context_missing'])
        self.assertEqual(other['inbox_title'], 'My original idea')

    def test_media_attachment_validates_owner_and_type_before_save(self):
        @contextmanager
        def db_context():
            with self.engine.begin() as db:
                yield db
        self.save()
        for media_id, expected in [(20, 404), (30, 404), (True, 400), ('10', 400)]:
            request = RequestFactory().post('/', data=json.dumps({'action': 'metadata', 'recording_media_id': media_id,
                'expected_revision': 1}), content_type='application/json', HTTP_IDEMPOTENCY_KEY='fixture_request')
            request.web_user = SimpleNamespace(id=1)
            request.recording_source = 'browser'
            with patch.object(views, 'get_db_session', db_context), self.assertRaises(rec.RecordingError) as raised:
                views._command(request, 'recording_fixture')
            self.assertEqual(raised.exception.status, expected)
        request = RequestFactory().post('/', data=json.dumps({'action': 'metadata', 'recording_media_id': 10,
            'expected_revision': 1}), content_type='application/json', HTTP_IDEMPOTENCY_KEY='fixture_request')
        request.web_user = SimpleNamespace(id=1)
        request.recording_source = 'browser'
        with patch.object(views, 'get_db_session', db_context):
            response = views._command(request, 'recording_fixture')
        self.assertEqual(json.loads(response.content)['session']['recording_media_id'], 10)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(self.state, {'action': 'metadata', 'recording_media_id': 10}, 101000, external=True)

    def test_missing_recording_table_preserves_legacy_inbox(self):
        with self.engine.begin() as db:
            db.execute(text('DROP TABLE creator_recording_sessions'))
        item = self.enrich([self.item()])[0]
        self.assertTrue(item['recording_context_missing'])
        self.assertEqual(item['inbox_title'], 'Commentary')

    def test_missing_session_keeps_saved_offset_without_guessing_resolve(self):
        item = self.item()
        item.update(stream_offset_ms=90000, occurred_at_ms=1700000000000)
        result = self.enrich([item])[0]
        self.assertEqual(result['saved_elapsed'], '00:01:30')
        html = render_to_string('questlog_web/partials/creator_recording_inbox_card.html', {'item': result})
        self.assertIn('Saved elapsed time:', html)
        self.assertIn('00:01:30', html)
        self.assertIn('cannot be recovered', html)

    @override_settings(CREATOR_RECORDING_ENABLED=True)
    def test_source_picker_is_owner_scoped_and_never_public(self):
        @contextmanager
        def db_context():
            with self.engine.begin() as db:
                yield db
        with patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=1)), \
             patch.object(views, 'recording_user_allowed', return_value=True), \
             patch.object(views, '_rate_limit'), patch.object(views, 'get_db_session', db_context):
            response = views.recording_media(RequestFactory().get('/api/creatoros/recordings/media/'))
        self.assertEqual(json.loads(response.content)['sources'], [{'id':10, 'title':'Stream recording'}])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        with patch.object(views, 'get_web_user', return_value=None):
            response = views.recording_media(RequestFactory().get('/api/creatoros/recordings/media/'))
        self.assertEqual(response.status_code, 401)
