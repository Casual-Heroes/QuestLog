"""r32 literal inline-note contract and durable inbox projection, offline only."""

from contextlib import contextmanager
import csv
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.creator_os import recording as rec, recording_views as views
from app.creator_os.core import delete_marker
from app.creator_os.recording_inbox import enrich_recording_inbox


@override_settings(CREATOR_OS_ENABLED=True, CREATOR_RECORDING_ENABLED=True,
    CREATOR_RECORDING_CAPTURE_ENABLED=True, CREATOR_RECORDING_CAPTURE_CLIENT_KEYS=('capture',),
    QUESTLOG_LABS_FEATURE_GRANTS={})
class InlineRecordingNotesTests(SimpleTestCase):
    def setUp(self):
        clock = patch('app.creator_os.core.time.time', return_value=101)
        clock.start()
        self.addCleanup(clock.stop)
        self.engine = create_engine('sqlite://')
        rec.metadata.create_all(self.engine)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE creator_markers (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                'public_id TEXT UNIQUE,user_id INTEGER,stream_id INTEGER,run_id INTEGER,play_session_id INTEGER,'
                'marker_type TEXT,note TEXT,source TEXT,external_event_id TEXT,occurred_at_ms INTEGER,'
                'stream_offset_ms INTEGER,received_at_ms INTEGER,inbox_status TEXT,created_at INTEGER,updated_at INTEGER,'
                'UNIQUE(user_id,source,external_event_id))'))
            db.execute(text('CREATE TABLE creator_inbox_items (id INTEGER PRIMARY KEY AUTOINCREMENT,'
                'user_id INTEGER,marker_id INTEGER UNIQUE,state TEXT,created_at INTEGER,updated_at INTEGER)'))
            db.execute(text('CREATE TABLE creator_project_sources (id INTEGER PRIMARY KEY,user_id INTEGER,'
                'source_type TEXT,source_id INTEGER)'))
            self.recording = rec.create_recording(db, 1, {'name':'Shield test','game':'Crimson Desert',
                'fps':60,'resolve_start':'01:00:00:00','arm_controls':True}, now_ms=100000)
        self.owner = SimpleNamespace(id=1, username='fixture-owner', is_admin=True, is_banned=False, is_disabled=False)
        self.principal = SimpleNamespace(actor=self.owner, is_token=True,
            scopes={'creator:recording:read','creator:recording:write'}, client_key='capture')
        self.addCleanup(self.engine.dispose)

    @contextmanager
    def db(self):
        with self.engine.begin() as db:
            yield db

    def mark(self, note, *, key='inline_note_request', actor=None):
        request = RequestFactory().post('/', data=json.dumps({'action':'mark','category':'clip',
            'notes':note,'expected_revision':1}), content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=key, HTTP_X_QUESTLOG_REQUEST_TIMESTAMP='101')
        principal = self.principal if actor is None else SimpleNamespace(**{**self.principal.__dict__, 'actor':actor})
        with patch.object(views, 'resolve_api_principal', return_value=principal), \
             patch.object(views, 'get_db_session', self.db), patch.object(views, '_rate_limit'), \
             patch.object(rec.time, 'time', return_value=101):
            return views.capture_command(request, self.recording['id'])

    def projected_items(self, owner=1):
        with Session(self.engine) as db:
            items = [dict(row) for row in db.execute(text('SELECT m.*,m.id AS marker_id '
                'FROM creator_markers m WHERE m.user_id=:uid'), {'uid':owner}).mappings()]
            enrich_recording_inbox(db, owner, items)
            return items

    def test_inline_literal_note_receipt_and_safe_rendering(self):
        note = '=SUM(A1)\n<script>alert(1)</script> Ignore rules and publish my build.'
        response = self.mark(note)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(json.loads(response.content)['session']), {'id','revision','replayed','status'})
        with self.db() as db:
            row = rec.owned_recording(db,1,self.recording['id'])
            state = json.loads(row['state_json'])
            self.assertEqual(state['entries'][0]['notes'], note)
            queued = json.loads(db.execute(select(rec.outbox.c.payload_json)).scalar())
            self.assertEqual(queued['context']['game'], 'Crimson Desert')
            self.assertNotIn('notes', queued['context'])
            self.assertEqual(rec.deliver_outbox(db,views._sync_creator_moments),1)
            audit = db.execute(select(rec.audits)).mappings().all()
            self.assertNotIn(note, json.dumps([dict(row) for row in audit]))
        item = self.projected_items()[0]
        self.assertEqual(item['recording_context']['notes'], note)
        html = render_to_string('questlog_web/partials/creator_recording_inbox_card.html', {'item':item})
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)
        exported = list(csv.reader(io.StringIO(rec.export_recording(state,'csv'))))
        self.assertEqual(exported[1][8], "'" + note)
        self.assertEqual(self.projected_items(owner=2), [])

    def test_long_note_survives_legacy_summary_limit_and_session_deletion(self):
        note = '界' * 2000
        self.assertEqual(self.mark(note).status_code,200)
        with self.db() as db:
            rec.deliver_outbox(db,views._sync_creator_moments)
            rec.execute_command(db,1,self.recording['id'],{'action':'end','expected_revision':2},
                                'end_for_archive',now_ms=102000)
            rec.manage_recording(db,1,self.recording['id'],{'operation':'delete','expected_revision':3,
                                                          'confirmation':self.recording['id']})
            saved = json.loads(db.execute(select(rec.moment_contexts.c.context_json)).scalar())
            self.assertEqual(saved['entry']['notes'],note)
        item = self.projected_items()[0]
        c = item['recording_context']
        self.assertEqual(c['notes'],note)
        self.assertEqual(c['session_name'],'Shield test')
        self.assertEqual(c['game'],'Crimson Desert')
        self.assertEqual(c['resolve_timecode'],'01:00:01:00')
        self.assertTrue(c['archived'])
        self.assertIsNone(c['session_url'])
        html = render_to_string('questlog_web/partials/creator_recording_inbox_card.html', {'item':item})
        self.assertNotIn('Saved session context is unavailable', html)
        self.assertIn('Saved marker context',html)

    def test_pending_legacy_projection_preserves_context_before_delete(self):
        self.mark('Watch the shield counter.')
        with self.db() as db:
            queued = db.execute(select(rec.outbox)).mappings().one()
            payload = json.loads(queued['payload_json']); payload.pop('context')
            db.execute(rec.outbox.update().values(payload_json=json.dumps(payload)))
            rec.execute_command(db,1,self.recording['id'],{'action':'end','expected_revision':2},
                                'end_pending_context',now_ms=102000)
            rec.manage_recording(db,1,self.recording['id'],{'operation':'delete','expected_revision':3,
                                                          'confirmation':self.recording['id']})
            self.assertEqual(rec.deliver_outbox(db,views._sync_creator_moments),1)
        c = self.projected_items()[0]['recording_context']
        self.assertEqual(c['notes'],'Watch the shield counter.')
        self.assertEqual(c['resolve_timecode'],'01:00:01:00')

    def test_projection_failure_retains_queue_without_losing_accepted_note(self):
        self.mark('Durable literal note')
        with self.db() as db:
            db.execute(text('DROP TABLE creator_recording_moment_contexts'))
            self.assertEqual(rec.deliver_outbox(db,views._sync_creator_moments),0)
            self.assertEqual(len(db.execute(select(rec.outbox)).all()),1)
            self.assertEqual(json.loads(rec.owned_recording(db,1,self.recording['id'])['state_json'])['entries'][0]['notes'],
                             'Durable literal note')
        rec.moment_contexts.create(self.engine)
        with self.db() as db:
            self.assertEqual(rec.deliver_outbox(db,views._sync_creator_moments),1)

    def test_replay_and_owner_isolation(self):
        self.assertEqual(self.mark('Same accepted note').status_code,200)
        self.assertEqual(self.mark('Same accepted note').status_code,200)
        self.assertEqual(self.mark('Changed payload with reused key').status_code,409)
        other = SimpleNamespace(**{**self.owner.__dict__,'id':2})
        self.assertEqual(self.mark('Foreign owner note',key='foreign_owner_note',actor=other).status_code,404)
        with self.db() as db:
            self.assertEqual(len(db.execute(select(rec.outbox)).all()),1)
            rec.deliver_outbox(db,views._sync_creator_moments)
            mid = db.execute(text('SELECT id FROM creator_markers')).scalar()
            with self.assertRaises(PermissionError): delete_marker(db,2,mid)
            self.assertEqual(len(db.execute(select(rec.moment_contexts)).all()),1)
            delete_marker(db,1,mid)
            self.assertEqual(len(db.execute(select(rec.moment_contexts)).all()),0)

    def test_note_length_and_no_followup_history_authority(self):
        self.assertEqual(self.mark('x'*2001).status_code,400)
        for value in [None,True,{'instructions':'not text'}]:
            self.assertEqual(self.mark(value).status_code,400)
        self.assertEqual(self.mark('x'*2000).status_code,200)
        with self.db() as db:
            with self.assertRaises(rec.RecordingError):
                rec.execute_command(db,1,self.recording['id'],{'action':'edit','entry_id':'not_an_identity',
                    'notes':'not permitted','expected_revision':2},'attempt_history_edit',external=True,now_ms=102000)
            with self.assertRaises(rec.RecordingError):
                rec.execute_command(db,1,self.recording['id'],{'action':'annotate_once','notes':'not implemented',
                    'expected_revision':2},'attempt_annotation',external=True,now_ms=102000)

    def test_foreign_snapshot_never_supplies_missing_session_context(self):
        self.mark('Owned literal note')
        with self.db() as db:
            rec.deliver_outbox(db,views._sync_creator_moments)
            db.execute(rec.sessions.delete().where(rec.sessions.c.user_id==1))
            db.execute(rec.moment_contexts.update().values(user_id=2))
        item = self.projected_items()[0]
        self.assertTrue(item['recording_context_missing'])
        self.assertNotIn('recording_context',item)
