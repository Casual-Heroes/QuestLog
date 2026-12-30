from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.staticfiles import finders
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase
from django.urls import Resolver404, resolve, reverse

from . import web_body
from .dashboard_preview import (
    dashboard_quotes, MOTION_ASSETS, REFRESH_ASSETS,
    ANIMATED_ASSETS, DASHBOARD_CHAT_ASSET, LEGACY_ASSETS, LIVE_BASELINE_ASSETS, PREVIOUS_ASSETS, dashboard_home, dashboard_preview,
    ffxiv_journey_summary, latest_youtube_upload,
)


class AlfadorDashboardPreviewTests(SimpleTestCase):
    def setUp(self):
        self.path = reverse('alfador_dashboard_preview')
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '7'}))
        self.user = self.enterContext(patch.object(
            web_body, 'get_web_user', return_value=SimpleNamespace(id=7, is_admin=True),
        ))

    def request(self, method='get', owner=7):
        request = getattr(RequestFactory(), method)(self.path)
        request.session = {'web_user_id': owner} if owner is not None else {}
        return request

    def publish_assets(self, assets):
        static_root = self.enterContext(patch('app.alfador_ai.dashboard_preview.Path')).return_value
        static_root.__truediv__.side_effect = lambda name: SimpleNamespace(is_file=lambda: name in assets)

    def test_owner_view_uses_local_demo_assets_and_denies_runtime_capabilities(self):
        self.publish_assets(ANIMATED_ASSETS)
        self.assertIs(resolve(self.path).func, dashboard_preview)
        request = self.request()
        with patch.object(web_body, 'upstream') as upstream:
            response = dashboard_preview(request)
        upstream.assert_not_called()
        self.assertContains(response, 'Owner preview · Demo data')
        self.assertContains(response, 'Evercold Prep')
        self.assertContains(response, 'Needs attention')
        self.assertContains(response, 'id="dashboard-security-catalog"')
        self.assertContains(response, 'CVE-2026-124827')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response['X-Robots-Tag'], 'noindex, nofollow')
        self.assertIn('microphone=()', response['Permissions-Policy'])
        for directive in ("connect-src 'none'", "form-action 'none'", "frame-ancestors 'none'"):
            self.assertIn(directive, response['Content-Security-Policy'])
        self.assertEqual(request.session, {'web_user_id': 7})
        for file in (
            'dashboard-preview.aura-9613a677df58.css', 'dashboard-preview.home-830763374413.js', 'dashboard-alfador.webp',
            'dashboard-janus-body.webp', 'dashboard-janus-tail.webp', 'dashboard-room.webp',
        ):
            self.assertIsNotNone(finders.find('alfador_ai/' + file))

    def test_preview_uses_one_complete_published_pair(self):
        self.publish_assets(PREVIOUS_ASSETS)
        response = dashboard_preview(self.request())
        for name in PREVIOUS_ASSETS:
            self.assertContains(response, name)
        self.assertNotContains(response, ANIMATED_ASSETS[1])
        self.assertContains(response, 'Message Elric')
        self.assertContains(response, 'id="attention"')
        self.assertContains(response, 'id="overview-summary"')
        self.assertContains(response, 'id="dashboard-energy"')
        self.assertContains(response, 'id="dashboard-security-catalog"')

    def test_legacy_preview_pair_keeps_its_matching_markup(self):
        self.publish_assets(LEGACY_ASSETS)
        response = dashboard_preview(self.request())
        self.assertNotContains(response, 'id="dashboard-security-catalog"')

    def test_preview_without_a_complete_pair_shows_a_clear_error(self):
        self.publish_assets((ANIMATED_ASSETS[0], LEGACY_ASSETS[1]))
        response = dashboard_preview(self.request())
        self.assertContains(response, 'preview is temporarily unavailable', status_code=503)
        self.assertIn('no-store', response['Cache-Control'])

    def test_guest_other_admin_and_non_admin_owner_are_denied(self):
        for owner in (None, 8):
            with self.subTest(owner=owner), self.assertRaises(Http404):
                dashboard_preview(self.request(owner=owner))
        self.user.assert_not_called()
        self.user.return_value = SimpleNamespace(id=7, is_admin=False)
        with self.assertRaises(Http404):
            dashboard_preview(self.request())

    def test_owner_cannot_post_to_preview(self):
        self.assertEqual(dashboard_preview(self.request(method='post')).status_code, 405)

    def test_owner_home_uses_live_reminders_and_saved_upload(self):
        self.path = reverse('alfador_web')
        self.publish_assets((*ANIMATED_ASSETS, DASHBOARD_CHAT_ASSET))
        self.assertEqual(self.path, '/elric/')
        self.assertIs(resolve(self.path).func, dashboard_home)
        with (
            patch('app.alfador_ai.dashboard_preview.browser_panel', return_value={
                'items': [{'label': 'Test reminder', 'status': 'due'}],
            }) as reminders,
            patch('app.alfador_ai.dashboard_preview.dashboard_youtube.dashboard', return_value=(None, {})),
            patch('app.alfador_ai.dashboard_preview.latest_youtube_upload', return_value={
                'title': 'Saved video', 'url': 'https://www.youtube.com/watch?v=AbcDef78901', 'view_count': 123,
            }) as youtube,
            patch('app.alfador_ai.dashboard_preview.ffxiv_journey_summary', return_value={
                'name': 'Test Journey', 'character': 'Test Character', 'level': 92,
                'url': '/ffxiv/tools/journeys/disposable-fixture/',
            }),
            patch('app.alfador_ai.dashboard_preview.dashboard_personal.panel', return_value={
                'tickers': ['MSFT'], 'trip': {'name': 'Test trip', 'target': 1200, 'saved': 650},
                'playlists': [{'name': 'Saved playlist fixture', 'url': 'https://open.spotify.com/playlist/fixture'}],
            }),
            patch('app.alfador_ai.dashboard_preview.dashboard_handoffs.mailbox', return_value={
                'folder': 'inbox',
                'inbox': [{'title': 'Review fixture', 'action': 'approve'}],
                'updates': [{'title': 'Receipt fixture'}],
                'outbox': [],
            }),
            patch.object(web_body, 'upstream') as upstream,
        ):
            response = dashboard_home(self.request())
        reminders.assert_called_once_with(7)
        youtube.assert_called_once_with(7)
        upstream.assert_not_called()
        self.assertContains(response, 'Test reminder')
        self.assertContains(response, 'Saved video')
        self.assertContains(response, '<dd>123</dd>', html=True)
        for title in ('Your Day', 'Messages', 'Detected Game', 'Personal', 'Recent Activity'):
            self.assertContains(response, title)
        self.assertContains(response, 'Test Character')
        self.assertContains(response, 'Test Journey')
        self.assertContains(response, 'id="elric-portrait"', count=1)
        self.assertContains(response, 'Elric and Mustang')
        self.assertNotContains(response, 'Janus')
        self.assertLess(response.content.index(b'elric/elric.js'), response.content.index(b'portrait.v1.js'))
        self.assertContains(response, 'id="composer"')
        self.assertContains(response, 'id="messages"', count=1)
        self.assertContains(response, 'id="handoff-messages"', count=1)
        markup = response.content.decode()
        chat_start = markup.index('class="companion-chat dashboard-chat"')
        self.assertIn('id="messages"', markup[chat_start:markup.index('</section>', chat_start)])
        inbox_start = markup.index('id="handoff-messages"')
        inbox = markup[inbox_start:markup.index('</section>', inbox_start)]
        self.assertIn('Review fixture', inbox)
        self.assertNotIn('Receipt fixture', inbox)
        self.assertContains(response, 'Receipt fixture')

        self.assertContains(response, DASHBOARD_CHAT_ASSET)
        self.assertContains(response, 'data-input="/elric/input/"')
        self.assertNotContains(response, 'src="/elric/character/"')
        self.assertNotContains(response, 'Demo data')
        self.assertNotContains(response, 'Saved playlist fixture')
        self.assertNotContains(response, 'Spotify')
        self.assertNotContains(response, 'Evercold Prep')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('microphone=(self)', response['Permissions-Policy'])
        self.assertEqual(response['Referrer-Policy'], 'same-origin')
        self.assertIn("media-src 'self'", response['Content-Security-Policy'])
        self.assertIn("form-action 'self'", response['Content-Security-Policy'])
        self.assertContains(response, 'MSFT')
        self.assertContains(response, 'action="/elric/personal/"')

    def test_owner_home_denies_other_accounts_and_requires_admin(self):
        self.path = reverse('alfador_web')
        self.assertEqual(dashboard_home(self.request(owner=None)).status_code, 302)
        with self.assertRaises(Http404):
            dashboard_home(self.request(owner=8))
        self.user.return_value = SimpleNamespace(id=7, is_admin=False)
        with self.assertRaises(Http404):
            dashboard_home(self.request())
        self.assertEqual(dashboard_home(self.request(method='post')).status_code, 405)

    def test_home_never_renders_the_retired_control_panel_when_assets_are_missing(self):
        self.publish_assets((ANIMATED_ASSETS[0], PREVIOUS_ASSETS[1], DASHBOARD_CHAT_ASSET))
        with patch('app.alfador_ai.dashboard_preview.browser_panel') as reminders:
            response = dashboard_home(self.request())
        reminders.assert_not_called()
        self.assertContains(response, 'Elric is temporarily unavailable', status_code=503)
        self.assertNotContains(response, 'Elric control panel', status_code=503)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response['Retry-After'], '60')

    def test_direct_tab_uses_complete_live_baseline_when_new_bundle_is_missing(self):
        self.publish_assets((*LIVE_BASELINE_ASSETS, DASHBOARD_CHAT_ASSET, ANIMATED_ASSETS[0]))
        request = RequestFactory().get('/elric/?view=personal')
        request.session = {'web_user_id': 7}
        with (
            patch('app.alfador_ai.dashboard_preview.browser_panel', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_youtube.dashboard', return_value=(None, {})),
            patch('app.alfador_ai.dashboard_preview.latest_youtube_upload', return_value=None),
            patch('app.alfador_ai.dashboard_preview.ffxiv_journey_summary', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_personal.panel', return_value=None),
        ):
            response = dashboard_home(request)
        self.assertContains(response, LIVE_BASELINE_ASSETS[1])
        self.assertNotContains(response, ANIMATED_ASSETS[1])
        self.assertContains(response, 'data-view="personal"')
        self.assertContains(response, 'data-dashboard-view="personal" aria-current="page"')

    def test_youtube_reads_only_owner_published_upload_with_safe_video_link(self):
        with patch('app.alfador_ai.dashboard_preview.get_db_session') as session:
            query = session.return_value.__enter__.return_value.execute
            row = query.return_value.mappings.return_value
            row.first.return_value = {'external_id': 'AbcDef78901', 'title': 'Saved', 'view_count': 0}
            self.assertEqual(latest_youtube_upload(7)['view_count'], 0)
            self.assertIn('user_id = :owner', str(query.call_args.args[0]))
            self.assertEqual(query.call_args.args[1], {'owner': 7})
            row.first.return_value['external_id'] = 'https://evil.invalid'
            self.assertIsNone(latest_youtube_upload(7))

    def test_ffxiv_summary_uses_authorized_fresh_projection_only(self):
        user = SimpleNamespace(id=7)
        with (
            patch('app.alfador_ai.dashboard_preview.ffxiv') as ffxiv,
            patch('app.alfador_ai.dashboard_preview.get_db_session') as session,
            patch('app.alfador_ai.dashboard_preview.label', side_effect=lambda kind, row: f'{kind} {row}'),
        ):
            query = session.return_value.__enter__.return_value.execute
            query.return_value.mappings.return_value.first.return_value = {
                'id': 4, 'user_id': 7, 'session_token': 'disposable-fixture', 'build_name': 'Test Journey',
            }
            observed = ffxiv.tracker.read_output
            observed.return_value = {'character_label': 'Test Character', 'state': {
                'fresh': True, 'context': {'job_id': 35, 'territory_id': 1, 'level': 92},
            }}
            ffxiv.allowed.return_value = False
            self.assertIsNone(ffxiv_journey_summary(user))
            query.assert_not_called()
            ffxiv.allowed.return_value = True
            self.assertEqual(ffxiv_journey_summary(user)['job'], 'ClassJob 35')
            self.assertEqual(query.call_args.args[1], {'owner': 7})
            observed.return_value['state']['fresh'] = False
            self.assertNotIn('character', ffxiv_journey_summary(user))


    def test_owner_reads_only_saved_symbols_with_no_store(self):
        request = self.request()
        request.GET = {'symbols': 'OTHER'}
        with (
            patch('app.alfador_ai.dashboard_preview.is_ratelimited', return_value=False),
            patch('app.alfador_ai.dashboard_preview.dashboard_personal.panel',
                  return_value={'tickers': ['MSFT', 'VTI']}) as personal,
            patch('app.alfador_ai.dashboard_preview.market_quotes.panel', return_value={
                'status': 'ready', 'feed': 'IEX', 'rows': {
                    'MSFT': {'bid': '25.1', 'ask': None, 'time': '2026-12-03T20:00:00+00:00'},
                },
            }) as provider,
        ):
            response = dashboard_quotes(request)
        personal.assert_called_once_with(7)
        provider.assert_called_once_with(['MSFT', 'VTI'])
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertJSONEqual(response.content, {
            'status': 'ready', 'feed': 'IEX', 'rows': [
                {'symbol': 'MSFT', 'quote': {'bid': '25.1', 'ask': None, 'time': '2026-12-03T20:00:00+00:00'}},
                {'symbol': 'VTI', 'quote': None},
            ],
        })

    def test_guests_other_users_and_rate_limited_owner_never_contact_provider(self):
        with patch('app.alfador_ai.dashboard_preview.market_quotes.panel') as provider:
            for owner in (None, 8):
                response = dashboard_quotes(self.request(owner=owner))
                self.assertEqual(response.status_code, 404)
                self.assertIn('no-store', response['Cache-Control'])
            with patch('app.alfador_ai.dashboard_preview.is_ratelimited', return_value=True):
                response = dashboard_quotes(self.request())
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response['Retry-After'], '60')
            provider.assert_not_called()

    def test_live_refresh_assets_render_only_when_complete(self):
        all_assets = {*REFRESH_ASSETS, *ANIMATED_ASSETS, DASHBOARD_CHAT_ASSET}
        self.publish_assets(all_assets)
        self.path = reverse('alfador_web')
        with (
            patch('app.alfador_ai.dashboard_preview.browser_panel', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_youtube.dashboard', return_value=(None, {})),
            patch('app.alfador_ai.dashboard_preview.latest_youtube_upload', return_value=None),
            patch('app.alfador_ai.dashboard_preview.ffxiv_journey_summary', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_handoffs.mailbox', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_personal.panel',
                  return_value={'tickers': ['MSFT']}),
            patch('app.alfador_ai.dashboard_preview.market_quotes.panel',
                  return_value={'status': 'ready', 'feed': 'IEX', 'rows': {}}),
        ):
            response = dashboard_home(self.request())
            self.assertContains(response, 'data-stock-quotes="/elric/dashboard/quotes/"', count=2)
            self.assertContains(response, 'class="dashboard-ribbons"')
            self.assertNotContains(response, 'id="dashboard-energy"')
            self.assertContains(response, REFRESH_ASSETS[2])
            all_assets.remove(REFRESH_ASSETS[2])
            response = dashboard_home(self.request())
            self.assertContains(response, 'id="dashboard-energy"')
            self.assertNotContains(response, 'data-stock-quotes')

    def test_live_motion_control_requires_complete_assets_and_keeps_quote_refresh(self):
        all_assets = {*REFRESH_ASSETS, *MOTION_ASSETS, *ANIMATED_ASSETS, DASHBOARD_CHAT_ASSET}
        self.publish_assets(all_assets)
        self.path = reverse('alfador_web')
        with (
            patch('app.alfador_ai.dashboard_preview.browser_panel', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_youtube.dashboard', return_value=(None, {})),
            patch('app.alfador_ai.dashboard_preview.latest_youtube_upload', return_value=None),
            patch('app.alfador_ai.dashboard_preview.ffxiv_journey_summary', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_handoffs.mailbox', return_value=None),
            patch('app.alfador_ai.dashboard_preview.dashboard_personal.panel',
                  return_value={'tickers': ['MSFT']}),
            patch('app.alfador_ai.dashboard_preview.market_quotes.panel',
                  return_value={'status': 'ready', 'feed': 'IEX', 'rows': {}}),
        ):
            response = dashboard_home(self.request())
            self.assertContains(response, 'id="dashboard-motion-toggle"')
            self.assertContains(response, MOTION_ASSETS[1])
            self.assertContains(response, REFRESH_ASSETS[2])
            all_assets.remove(MOTION_ASSETS[2])
            response = dashboard_home(self.request())
            self.assertNotContains(response, 'id="dashboard-motion-toggle"')
            self.assertContains(response, REFRESH_ASSETS[2])


class ElricRouteTests(SimpleTestCase):
    def test_browser_routes_move_without_legacy_redirects(self):
        from .urls import urlpatterns

        routes = [str(route.pattern) for route in urlpatterns]
        self.assertEqual(sum(path.startswith('elric/') for path in routes), 29)
        self.assertEqual(
            {path for path in routes if path.startswith('alfador/')},
            {f'alfador/{service}/callback/' for service in ('gmail', 'calendar', 'agenda', 'youtube')},
        )
        for suffix in ('', 'settings/', 'dock/', 'weather/forecast/', 'handoffs/ffxiv/'):
            with self.subTest(suffix=suffix):
                resolve('/elric/' + suffix)
                with self.assertRaises(Resolver404):
                    resolve('/alfador/' + suffix)
        self.assertEqual(reverse('alfador_web'), '/elric/')
        for service in ('gmail', 'calendar', 'agenda', 'youtube'):
            self.assertEqual(reverse(f'alfador_{service}_callback'), f'/alfador/{service}/callback/')
