"""Synthetic owner authorization and durable, one-time reminder regressions."""
import json
from unittest.mock import patch

from django.http import Http404
from django.test import SimpleTestCase
from sqlalchemy import select

from . import reminders
from .tests import AIContractTests


class ReminderTests(SimpleTestCase):
    db = AIContractTests.db
    request_data = AIContractTests.request_data
    pending = AIContractTests.pending
    approved = AIContractTests.approved
    issued = AIContractTests.issued

    def setUp(self):
        AIContractTests.setUp(self)
        reminders.metadata.create_all(self.engine)
        self.machine = 'k' * 64  # synthetic fixture
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '1',
                          'ALFADOR_REMINDERS_ENABLED': 'true', 'ALFADOR_REMINDERS_CORE_TOKEN': self.machine}))
        self.enterContext(patch.object(reminders, 'session', self.db))
        self.enterContext(patch.object(reminders.time, 'time', return_value=self.now))
        self.desktop, _ = self.issued(observation=False)
        self.browser, _ = self.issued(observation=False)
        self.other, _ = self.issued(observation=False, owner=2)

    def post(self, operation, args, grant=None, *, machine=None, device='synthetic-device-1'):
        grant = grant or self.desktop
        request = self.factory.post('/api/v1/alfador-ai/reminders/',
            data=json.dumps({'operation': operation, 'args': args, 'token': grant['access_token'], 'device_id': device}),
            content_type='application/json', secure=True,
            HTTP_AUTHORIZATION='Bearer ' + (machine or self.machine))
        response = reminders.core_api(request)
        return response.status_code, json.loads(response.content)

    def test_same_owner_two_grants_persist_work_and_game_reminders(self):
        item = {'label': 'Send release notes', 'due_at': self.now + 1800,
                'time_zone': 'America/New_York', 'operation_id': 'a' * 64}
        created = self.post('create', item)
        self.assertEqual(created[0], 200)
        self.assertEqual(self.post('create', item, self.browser), created)
        self.assertEqual(self.post('create', {**item, 'label': 'Changed'}, self.browser)[0], 409)
        self.assertEqual(self.post('create', {**item, 'label': 'Work on the relic',
                                             'operation_id': 'b' * 64}, self.browser)[0], 200)
        self.assertEqual(len(self.post('list', {})[1]['reminders']), 2)
        self.assertEqual(self.post('list', {'due_only': True})[1]['reminders'], [])
        upcoming = reminders.browser_panel(1)['items']
        self.assertEqual([row['status'] for row in upcoming], ['scheduled', 'scheduled'])
        self.assertTrue(all(row['display_due'] for row in upcoming))
        with (patch.object(reminders.time, 'time', return_value=self.now + 2000),
              patch.object(self, 'now', self.now + 2000)):
            self.assertEqual([row['status'] for row in reminders.browser_panel(1)['items']], ['due', 'due'])
            renewed, _ = self.issued(observation=False)
            self.assertEqual(len(self.post('list', {'due_only': True}, renewed)[1]['reminders']), 2)
        self.assertEqual(self.post('cancel', {'label': item['label']}, self.browser)[1]['reminder']['status'], 'cancelled')
        self.assertEqual(len(self.post('list', {})[1]['reminders']), 1)
        self.assertEqual(len(reminders.browser_panel(1)['items']), 1)
        self.assertIsNone(reminders.browser_panel(2))
        with self.db() as db:
            self.assertEqual(len(db.execute(select(reminders.records)).all()), 2)

    def test_other_owner_device_and_disabled_feature_cannot_list(self):
        self.assertEqual(self.post('list', {}, self.other)[0], 403)
        self.assertEqual(self.post('list', {}, device='unmatched-device')[0], 401)
        with self.assertRaises(Http404):
            self.post('list', {}, machine='x' * 64)
        with patch.dict('os.environ', {'ALFADOR_REMINDERS_ENABLED': 'false'}):
            self.assertIsNone(reminders.browser_panel(1))
            with self.assertRaises(Http404):
                self.post('list', {})

    def test_ambiguous_cancellation_and_past_time(self):
        item = {'label': 'Same task', 'due_at': self.now + 60,
                'time_zone': 'America/New_York', 'operation_id': 'a' * 64}
        self.assertEqual(self.post('create', {**item, 'due_at': self.now - 1})[0], 409)
        self.assertEqual(self.post('create', item)[0], 200)
        self.assertEqual(self.post('create', {**item, 'due_at': self.now + 120,
                                             'operation_id': 'b' * 64})[0], 200)
        self.assertEqual(self.post('cancel', {'label': item['label']})[1]['error'], 'ambiguous_reminder')
        self.assertEqual(len(self.post('list', {})[1]['reminders']), 2)
