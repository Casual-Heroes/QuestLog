import json
from types import SimpleNamespace
from unittest.mock import patch

from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.alfador_ai import web_body
from app.alfador_ai.launcher import AlfadorLauncherMiddleware
from app.security_middleware import SecurityMiddleware


class AlfadorWebBodyTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '7'}))
        self.owner = self.enterContext(patch.object(web_body, 'get_web_user',
                                                  return_value=SimpleNamespace(id=7, is_admin=True)))
        self.upstream = self.enterContext(patch.object(web_body, 'upstream'))

    def request(self, method, path, **kwargs):
        request = getattr(self.factory, method)(path, **kwargs)
        request.session = {'web_user_id': 7, 'alfador_web_session': 'a' * 32}
        request._dont_enforce_csrf_checks = True
        return request

    def reply(self, **fields):
        self.upstream.return_value = (
            'application/json', json.dumps({'schema': web_body.SCHEMA, **fields}).encode()
        )

    def test_page_resolves_and_only_it_enables_microphone(self):
        chat = resolve('/alfador/chat/').func(self.request('get', '/alfador/chat/'))
        self.assertEqual(chat.status_code, 302)
        self.assertEqual(chat['Location'], '/alfador/')
        for path, value in (('/alfador/dock/', 'self'),
                            ('/alfador/character/', '')):
            response = SecurityMiddleware(resolve(path).func)(self.request('get', path))
            self.assertEqual(response.status_code, 200)
            self.assertIn(f'microphone=({value})', response['Permissions-Policy'])
            self.assertIn('no-store', response['Cache-Control'])
            if path == '/alfador/dock/':
                self.assertEqual(response['X-Frame-Options'], 'SAMEORIGIN')
                self.assertIn("frame-ancestors 'self'", response['Content-Security-Policy'])
                self.assertNotIn(b'id="ffxiv-handoff"', response.content)

    def test_other_account_cannot_poll(self):
        self.owner.return_value = SimpleNamespace(id=8, is_admin=True)
        with self.assertRaises(Http404):
            web_body.events(self.request('get', '/alfador/events/'))
        self.upstream.assert_not_called()

    def test_character_uses_dashboard_art_with_same_origin_assets(self):
        path = '/alfador/character/'
        response = SecurityMiddleware(resolve(path).func)(self.request('get', path))
        for asset in ('elric/elric.css', 'elric/elric.js', 'portrait.v1.css', 'portrait.v1.js'):
            self.assertContains(response, asset, count=1)
        self.assertContains(response, 'Elric and Mustang')
        self.assertNotContains(response, 'Janus')
        self.assertNotContains(response, 'dashboard-alfador.webp')
        self.assertNotContains(response, 'user-assets.meldstudio.co')
        self.assertIn("img-src 'self'", response['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'self'", response['Content-Security-Policy'])
        self.assertEqual(response['X-Frame-Options'], 'SAMEORIGIN')
        self.upstream.assert_not_called()

    def test_session_and_input_response_do_not_forward_core_credentials(self):
        self.reply(ready=True, internal='private')
        request = self.request('post', '/alfador/session/')
        first = web_body.session(request)
        self.assertTrue(json.loads(first.content)['consent_required'])
        self.upstream.assert_not_called()
        request.session['alfador_web_grant'] = 'fixture-grant'
        with patch.object(web_body, 'database_session'), patch.object(web_body.service, 'rate'), \
                patch.object(web_body.web_grant, 'access', return_value={'device_id': 'fixture'}) as issue:
            response = web_body.session(request)
        self.assertEqual(issue.call_args.args[1:], (7, 'questlog-web-7-' + 'a' * 32, 'fixture-grant'))
        self.upstream.assert_called_once_with(request, 'POST', 'session', json={'device_id': 'fixture'})
        self.assertNotIn(b'internal', response.content)
        self.reply(accepted=True)
        request = self.request('post', '/alfador/input/', data=b'voice', content_type='audio/webm')
        self.assertEqual(web_body.submit(request).status_code, 200)
        self.upstream.assert_called_with(request, 'POST', 'input', content=b'voice',
                                         content_type='audio/webm')

    def test_consent_requires_explicit_owner_action(self):
        request = self.request('post', '/alfador/voice-consent/', data={'approve': False},
                               content_type='application/json')
        self.assertEqual(web_body.consent(request).status_code, 400)
        request = self.request('post', '/alfador/voice-consent/', data={'approve': True},
                               content_type='application/json')
        with patch.dict('os.environ', {'ALFADOR_WEB_CORE_ORIGIN': 'http://127.0.0.1:9782',
                                       'ALFADOR_WEB_CORE_TOKEN': 'fixture-only'}), \
                patch.object(web_body, 'database_session'), patch.object(web_body.service, 'rate'), \
                patch.object(web_body.web_grant, 'create', return_value='fixture-grant') as create:
            response = web_body.consent(request)
        self.assertTrue(json.loads(response.content)['accepted'])
        self.assertNotIn(b'fixture-grant', response.content)
        self.assertEqual(request.session['alfador_web_grant'], 'fixture-grant')
        self.assertEqual(create.call_args.args[1:], (7, 'questlog-web-7-' + 'a' * 32))

    def test_post_requires_csrf_and_rejects_device_action_envelopes(self):
        request = self.request('post', '/alfador/input/',
                               data={'type': 'client.action_result'}, content_type='application/json')
        self.assertEqual(web_body.submit(request).status_code, 400)
        request = self.request('post', '/alfador/input/',
                               data={'type': 'text', 'text': 'hello'}, content_type='application/json')
        request._dont_enforce_csrf_checks = False
        self.assertEqual(web_body.submit(request).status_code, 403)
        self.upstream.assert_not_called()

    def test_events_use_fixed_cursor_and_project_browser_fields(self):
        self.reply(events=[{'cursor': 1, 'type': 'receipt', 'text': 'Review requested',
                            'response_id': 'd' * 32, 'authorization': 'private'}])
        request = self.request('get', '/alfador/events/?after=0')
        response = web_body.events(request)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'authorization', response.content)
        self.assertEqual(json.loads(response.content)['events'][0]['response_id'], 'd' * 32)
        self.upstream.assert_called_with(request, 'GET', 'events', params={'after': '0'},
                                         limit=2 * 1024 * 1024)

    def test_history_requires_owner_and_projects_text_only_without_a_core_grant(self):
        route = '/alfador/history/'
        self.assertIs(resolve(route).func, web_body.history)
        self.reply(messages=[{'id': 6, 'role': 'assistant', 'text': 'Saved reply',
                              'response_id': 'a' * 32, 'audio_url': '/private/audio'}],
                   next_before=None)
        request = self.request('get', route + '?before=7')
        response = web_body.history(request)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(json.loads(response.content)['messages'],
                         [{'id': 6, 'role': 'assistant', 'text': 'Saved reply'}])
        self.upstream.assert_called_once_with(request, 'GET', 'history', params={'before': '7'},
                                              limit=3 * 1024 * 1024)
        self.assertEqual(web_body.history(self.request('get', route + '?before=7&before=6')).status_code, 400)
        self.owner.return_value = SimpleNamespace(id=8, is_admin=True)
        with self.assertRaises(Http404):
            web_body.history(self.request('get', route))
        self.assertEqual(self.upstream.call_count, 1)

    def test_reminders_use_private_refresh(self):
        route = '/alfador/reminders/'
        self.assertIs(resolve(route).func, web_body.reminder_panel)
        panel = {'items': [
            {'label': '<work task>', 'status': 'scheduled',
             'display_due': 'Mon, Nov 30 at 7:00 PM EST', 'local_due': '2026-11-30T19:00-05:00'},
            {'label': 'Due task', 'status': 'due',
             'display_due': 'Sun, Nov 29 at 9:00 AM EST', 'local_due': '2026-11-29T09:00-05:00'}]}
        with patch('app.alfador_ai.reminders.browser_panel', return_value=panel) as query:
            api = web_body.reminder_panel(self.request('get', route))
            self.assertIn('no-store', api['Cache-Control'])
            self.assertEqual(json.loads(api.content), {'schema': web_body.SCHEMA, **panel})
            query.assert_called_with(7)
            before = query.call_count
            self.owner.return_value = SimpleNamespace(id=8, is_admin=True)
            with self.assertRaises(Http404):
                web_body.reminder_panel(self.request('get', route))
            self.assertEqual(query.call_count, before)

    def test_quick_chat_renders_if_previous_worker_has_no_reminders_route(self):
        from types import ModuleType
        from django.shortcuts import render
        from django.test import override_settings
        from app.alfador_ai import urls

        legacy = ModuleType('legacy_alfador_panel_urls')
        legacy.urlpatterns = [route for route in urls.urlpatterns if route.name != 'alfador_web_reminders']
        request = self.request('get', '/alfador/dock/')
        with override_settings(ROOT_URLCONF=legacy):
            reply = render(request, 'alfador_ai/web_body.html')
        self.assertContains(reply, 'Elric quick chat')
        self.assertContains(reply, 'Older messages')
        self.assertNotContains(reply, 'data-reminders=')

    def test_core_handoff_requires_dedicated_configured_https_credential(self):
        route = '/api/v1/alfador-ai/ffxiv-handoff/'
        credential = 'fixture-only'
        with patch.dict('os.environ', {'ALFADOR_FFXIV_HANDOFF_READ_TOKEN': credential}), \
                patch.object(web_body, 'ffxiv_snapshot') as snapshot:
            for secure, auth in ((False, f'Bearer {credential}'), (True, '')):
                request = self.request('get', route, secure=secure, HTTP_AUTHORIZATION=auth)
                with self.assertRaises(Http404):
                    web_body.ffxiv_handoff_core(request)
            snapshot.assert_not_called()
            request = self.request('get', route, secure=True,
                                   HTTP_AUTHORIZATION=f'Bearer {credential}')
            from django.http import JsonResponse
            snapshot.return_value = JsonResponse({'ok': True})
            response = web_body.ffxiv_handoff_core(request)
            snapshot.assert_called_once_with(7)
            self.assertIn('no-store', response['Cache-Control'])

    def test_audio_serves_bounded_ranges_privately(self):
        identity = 'd' * 32
        self.upstream.return_value = ('audio/wav', b'abcdefghij')
        path = f'/alfador/audio/{identity}/'
        for header, code, data, span in (
            ('bytes=0-1', 206, b'ab', 'bytes 0-1/10'),
            ('bytes=-3', 206, b'hij', 'bytes 7-9/10'),
            ('bytes=9-', 206, b'j', 'bytes 9-9/10'),
            ('bytes=12-', 416, b'', 'bytes */10'),
        ):
            response = web_body.audio(self.request('get', path, HTTP_RANGE=header), identity)
            self.assertEqual(response.status_code, code)
            self.assertEqual(response.content, data)
            self.assertEqual(response['Content-Range'], span)
            self.assertIn('no-store', response['Cache-Control'])

    def test_phone_switch_requires_explicit_boolean_and_keeps_conflict(self):
        url = '/alfador/session/'
        request = self.request('post', url, data={'takeover': 'true'}, content_type='application/json')
        self.assertEqual(web_body.session(request).status_code, 400)
        self.upstream.assert_not_called()
        request = self.request('post', url, data={'takeover': True}, content_type='application/json')
        request.session['alfador_web_grant'] = 'fixture-grant'
        self.reply(code='web_session_in_use')
        with patch.object(web_body, 'database_session'), patch.object(web_body.service, 'rate'), \
                patch.object(web_body.web_grant, 'access', return_value={'device_id': 'fixture'}):
            response = web_body.session(request)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.content)['code'], 'web_session_in_use')
        self.upstream.assert_called_once_with(
            request, 'POST', 'session', json={'device_id': 'fixture', 'takeover': True},
        )

    def test_launcher_on_complete_html_only_and_private_response(self):
        original = b'<!doctype html><html><body>Site content</body></html>'
        def view(_):
            return HttpResponse(original, headers={'Content-Length': str(len(original)), 'ETag': '"public"'})

        application = SecurityMiddleware(AlfadorLauncherMiddleware(view))
        for path in ('/', '/games/', '/admin/', '/ffxiv/'):
            response = application(self.request('get', path))
            self.assertContains(response, 'id="alfador-launcher"')
            self.assertContains(response, 'data-dock="/alfador/dock/"')
            self.assertContains(response, 'elric/art/elric.webp')
            self.assertEqual(response.content.count(b'id="alfador-launcher"'), 1)
            self.assertIn('microphone=(self)', response['Permissions-Policy'])
            self.assertIn('private', response['Cache-Control'])
            self.assertIn('no-store', response['Cache-Control'])
            self.assertIn('Cookie', response['Vary'])
            self.assertEqual(int(response['Content-Length']), len(response.content))
            self.assertNotIn('ETag', response.headers)

        for path, headers in (('/alfador/', {}), ('/api/status/', {}),
                              ('/games/', {'HTTP_SEC_FETCH_DEST': 'iframe'})):
            response = application(self.request('get', path, **headers))
            self.assertEqual(response.content, original)
            self.assertIn('microphone=()', response['Permissions-Policy'])

        request = self.request('get', '/games/')
        fragment = AlfadorLauncherMiddleware(lambda _: HttpResponse('<p>partial</p>'))
        self.assertEqual(fragment(request).content, b'<p>partial</p>')

    def test_launcher_and_dock_reject_non_admin_and_other_admin(self):
        app = SecurityMiddleware(AlfadorLauncherMiddleware(
            lambda _: HttpResponse('<html><body>Public</body></html>')
        ))
        for identity, admin in ((7, False), (8, True)):
            self.owner.return_value = SimpleNamespace(id=identity, is_admin=admin)
            request = self.request('get', '/games/')
            request.session['web_user_id'] = identity
            response = app(request)
            self.assertNotContains(response, 'alfador-launcher')
            self.assertIn('microphone=()', response['Permissions-Policy'])
            dock_request = self.request('get', '/alfador/dock/')
            dock_request.session['web_user_id'] = identity
            with self.assertRaises(Http404):
                web_body.dock(dock_request)
        request = self.request('get', '/games/')
        request.session.clear()
        self.assertNotContains(app(request), 'alfador-launcher')
