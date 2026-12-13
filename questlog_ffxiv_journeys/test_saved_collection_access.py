from contextlib import closing
import json
import os
import sqlite3
from io import BytesIO
from types import SimpleNamespace
from wsgiref.util import setup_testing_defaults
from unittest.mock import patch

from django.test import Client, SimpleTestCase, override_settings
from sqlalchemy import insert, select, update

from app.alfador_ai import research_wsgi, schema as ai_schema, service as ai
from app.alfador_ai import tests as ai_tests
from app.alfador_ai.protocol import AUDIENCE, CLIENT, CONSENT, opaque
from app.ffxiv import collection_catalog
from . import companion_tracking, milestones, presentation, saved_collection_access as access
from . import schema, service, test_workspace, workspace


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class SavedCollectionAccessTests(SimpleTestCase):
    db = test_workspace.WorkspaceTests.db
    authorization = test_workspace.WorkspaceTests.authorization
    issue = test_workspace.WorkspaceTests.issue
    create = test_workspace.WorkspaceTests.create
    linked = test_workspace.WorkspaceTests._linked_plan_journey

    def setUp(self):
        test_workspace.WorkspaceTests.setUp(self)
        ai_schema.metadata.create_all(self.engine)
        milestones.metadata.create_all(self.engine)
        companion_tracking.META.create_all(self.engine)
        with self.db() as db:
            db.execute(insert(ai_schema.clients).values(id=CLIENT, enabled=True, owners='[1,2]', updated_at=self.now))
        self.journey = self.linked()
        self.grant, self.token_ai = self.issue_ai(1)
        self.other_grant, self.other_token = self.issue_ai(2)
        self.browser = Client(enforce_csrf_checks=True)
        self.browser_path = workspace.ROOT + self.token + '/?tab=settings'
        self.referer = "https://testserver" + self.browser_path
        self.certificate = ai_tests.AIContractTests.certificate(self)
        self.enterContext(patch.dict(os.environ, {access.FLAG: '1', 'QUESTLOG_AI_PRIVATE_MTLS_LISTENER': '1'}))
        self.enterContext(patch.object(research_wsgi, 'session', self.db))

    def issue_ai(self, owner):
        grant = dict(id=opaque(), owner_id=owner, device_id=f'fixture-device-{owner}',
                     scopes='ai:conversation ai:observations', consent_version=CONSENT,
                     created_at=self.now, revoked_at=None, absolute_expires_at=self.now + 600,
                     idle_expires_at=self.now + 600)
        with self.db() as db:
            db.execute(insert(ai_schema.grants).values(**grant))
            return grant, ai.issue(db, grant, self.now)['access_token']

    def request(self, token=None, device=None, verified='SUCCESS', **fields):
        body = json.dumps({
            'authorization': {'token': token or self.token_ai,
                              'device_id': device or self.grant['device_id'], 'audience': AUDIENCE},
            'request': dict(schema=access.REQUEST, offset=0, limit=24, view='cards') | fields,
        }).encode()
        environ = {}
        setup_testing_defaults(environ)
        environ.update(REQUEST_METHOD='POST', PATH_INFO=access.PATH, CONTENT_TYPE='application/json',
                       CONTENT_LENGTH=str(len(body)), HTTP_X_QUESTLOG_MTLS_VERIFY=verified,
                       HTTP_X_QUESTLOG_MTLS_CERT=self.certificate)
        environ['wsgi.input'] = BytesIO(body)
        response = SimpleNamespace()

        def start(status, headers):
            response.status_code = int(status.split()[0])
            response.headers = dict(headers)

        response.content = b''.join(research_wsgi.application(environ, start))
        response.json = lambda: json.loads(response.content)
        return response

    def decision(self, decision, journey=None):
        with self.db() as db:
            row = service.owned(db, 1, journey or self.journey)
            state = access.preference(db, row, self.now)
        return dict(action='set_saved_collection_ai', decision=decision, consent_revision=state['revision']) | (
            {'connection': state['choices'][0]['value']} if decision == 'allow' else {})

    def allow(self):
        settings = self.browser.get(self.browser_path, secure=True)
        self.assertContains(settings, 'Allow Alfador to read saved collections')
        self.csrf = self.browser.cookies['csrftoken'].value
        self.assertEqual(self.browser.post(self.browser_path, self.decision('allow'), secure=True, HTTP_REFERER=self.referer).status_code, 403)
        self.assertEqual(self.browser.post(self.browser_path, self.decision('allow'), secure=True, HTTP_REFERER=self.referer,
                                          HTTP_X_CSRFTOKEN=self.csrf).status_code, 302)

    def test_owner_csrf_approval_read_and_revoke(self):
        self.assertEqual(self.request().status_code, 403)
        self.assertEqual(self.request(verified='FAILED').status_code, 403)
        self.assertEqual(self.request(view='gear').status_code, 400)
        self.allow()
        with self.db() as db:
            row = service.owned(db, 1, self.journey)
            self.assertNotIn(access.FIELD, service.output(row, self.now)['state'])
            db.execute(insert(companion_tracking.positives).values(
                journey_id=self.journey, domain='triple_triad_cards', character_commitment=row['character_commitment'],
                grant_id=row['grant_id'], record_id=17, observed_at=self.now))
        with closing(sqlite3.connect(':memory:')) as catalog:
            catalog.row_factory = sqlite3.Row
            catalog.execute('CREATE TABLE collectibles (category TEXT, id INTEGER, name TEXT, search_name TEXT, payload TEXT)')
            catalog.execute("INSERT INTO collectibles VALUES ('cards', 17, 'Fixture Card', 'fixture card', '{}')")
            with (patch.object(collection_catalog, 'open_catalog', return_value=closing(catalog)),
                  patch.object(presentation, 'asset_href', return_value=None)):
                result = self.request()
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.json()['rows'], [{'id': 17, 'label': 'Fixture Card', 'state': 'registered'}])
            self.assertEqual(set(result.json()), {'schema', 'view', 'offset', 'limit', 'total', 'access_version', 'rows'})
        self.assertEqual(self.request(token=self.other_token, device=self.other_grant['device_id']).status_code, 403)
        self.assertEqual(self.request(device='wrong-device').status_code, 401)
        self.assertEqual(self.browser.post(self.browser_path, self.decision('revoke'), secure=True, HTTP_REFERER=self.referer,
                                          HTTP_X_CSRFTOKEN=self.csrf).status_code, 302)
        self.assertEqual(self.request().status_code, 403)
        with self.db() as db:
            row = service.owned(db, 1, self.journey)
            self.assertIsNone(access._saved(row))
            self.assertEqual(len(list(companion_tracking.registered_rows(db, row))), 1)

    def test_stale_binding_and_revoked_grant_are_denied(self):
        self.allow()
        old_form = self.decision('revoke')
        with self.db() as db:
            db.execute(update(schema.journeys).where(schema.journeys.c.id == self.journey)
                       .values(character_commitment='d' * 64))
        self.assertEqual(self.request().status_code, 403)
        stale = self.browser.post(self.browser_path, old_form, secure=True, HTTP_REFERER=self.referer, HTTP_X_CSRFTOKEN=self.csrf)
        self.assertEqual(stale.status_code, 400)
        with self.db() as db:
            db.execute(update(ai_schema.grants).where(ai_schema.grants.c.id == self.grant['id']).values(revoked_at=self.now))
        self.assertEqual(self.request().status_code, 401)

    def test_reapproval_has_new_version_and_total_request_is_closed(self):
        with patch.dict(os.environ, {access.FLAG: '0'}):
            self.assertEqual(self.request().status_code, 404)
        self.assertEqual(self.request(offset=24, limit=1).status_code, 400)
        self.assertEqual(self.request(journey_id=self.journey).status_code, 400)
        self.allow()
        query = {'offset': 0, 'limit': 1}
        with patch.object(presentation, 'collections',
                          return_value={'total_verified': 0, 'rows': []}):
            first = self.request(**query)
            self.assertEqual(first.status_code, 200, first.content)
            self.assertEqual(first.headers['Cache-Control'], 'private, no-store')
            self.assertEqual(first.json()['total'], 0)
            self.assertEqual(first.json()['rows'], [])
            self.assertEqual(self.browser.post(self.browser_path, self.decision('revoke'), secure=True,
                HTTP_REFERER=self.referer, HTTP_X_CSRFTOKEN=self.csrf).status_code, 302)
            self.assertEqual(self.request(**query).status_code, 403)
            self.allow()
            fresh = self.request(**query)
            self.assertEqual(fresh.status_code, 200, fresh.content)
            old_page = first.json()
            new_page = fresh.json()
            self.assertNotEqual(old_page.pop('access_version'), new_page.pop('access_version'))
            self.assertEqual(old_page, new_page)
            self.assertEqual(self.request(token=self.other_token,
                             device=self.other_grant['device_id']).status_code, 403)

    def test_unlink_clears_consent_and_legacy_and_public_paths_do_not_grant_it(self):
        self.assertEqual(self.browser.get(access.PATH, secure=True).status_code, 404)
        self.assertEqual(self.browser.get('/api/v1/alfador-ai/ffxiv/saved-collections/',
                                          secure=True).status_code, 404)
        self.allow()
        with self.db() as db:
            row = service.owned(db, 1, self.journey)
            service.unlink(db, 1, self.journey, row['revision'], now=self.now)
        self.assertEqual(self.request().status_code, 403)
        with self.db() as db:
            row = service.owned(db, 1, self.journey)
            self.assertIsNone(access._saved(row))

    def test_mismatched_projection_cannot_be_presented_as_verified_zero(self):
        self.allow()
        with patch.object(presentation, 'collections',
                          return_value={'total_verified': 1, 'rows': []}):
            response = self.request()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('total', response.json())

    def test_one_journey_per_ai_connection_and_explicit_transfer(self):
        first_path, first_journey = self.browser_path, self.journey
        self.claim = {**self.claim, 'character_commitment': 'c' * 64}
        second_journey = self.linked()
        second_path = workspace.ROOT + self.token + '/?tab=settings'
        self.assertNotEqual(first_journey, second_journey)

        def post(path, form):
            return self.browser.post(path, form, secure=True,
                                     HTTP_REFERER='https://testserver' + path,
                                     HTTP_X_CSRFTOKEN=self.csrf)

        self.assertEqual(self.browser.get(first_path, secure=True).status_code, 200)
        self.csrf = self.browser.cookies['csrftoken'].value

        # Both forms can be open before either approval is submitted.
        first_approval = self.decision('allow', first_journey)
        second_approval = self.decision('allow', second_journey)
        self.assertEqual(post(first_path, first_approval).status_code, 302)

        def project(db, row, now, view, page, *, require_catalog):
            identity = 17 if row['id'] == first_journey else 18
            return {'total_verified': 1,
                    'rows': [{'id': identity, 'name': 'Fixture Card', 'state': 'registered'}]}

        with patch.object(presentation, 'collections', side_effect=project):
            previous = self.request()
            self.assertEqual(previous.status_code, 200, previous.content)
            self.assertEqual(previous.json()['rows'][0]['id'], 17)
            conflict = post(second_path, second_approval)
            self.assertContains(conflict, 'Revoke saved collection access on the previous Journey', status_code=400)
            current = self.request()
            self.assertEqual(current.status_code, 200, current.content)
            self.assertEqual(current.json(), previous.json())
            with self.db() as db:
                self.assertIsNone(access._saved(service.owned(db, 1, second_journey)))

            self.assertEqual(post(first_path, self.decision('revoke', first_journey)).status_code, 302)
            self.assertEqual(self.request().status_code, 403)
            self.assertEqual(post(second_path, second_approval).status_code, 302)
            transferred = self.request()
            self.assertEqual(transferred.status_code, 200, transferred.content)
            self.assertEqual(transferred.json()['rows'][0]['id'], 18)
            self.assertNotEqual(transferred.json()['access_version'], previous.json()['access_version'])
