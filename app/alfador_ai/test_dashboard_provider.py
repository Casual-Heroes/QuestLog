from contextlib import ExitStack
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from . import calendar_sync, dashboard_youtube as youtube, gmail_oauth, gmail_views, web_body
from . import personal_agenda, personal_read, reminders


class DashboardProviderTests(SimpleTestCase):
    def test_current_upload_uses_public_video_after_private_upload(self):
        get = Mock(side_effect=[
            {'items': [{'contentDetails': {'relatedPlaylists': {'uploads': 'uploads-fixture'}}}]},
            {'items': [{'contentDetails': {'videoId': identity}} for identity in ('Private1234', 'Latest12345')]},
            {'items': [
                {'id': 'Private1234', 'status': {'privacyStatus': 'private'}},
                {'id': 'Latest12345', 'status': {'privacyStatus': 'public'},
                 'snippet': {'title': 'Latest', 'publishedAt': '2026-12-01T12:00:00Z', 'liveBroadcastContent': 'none'},
                 'statistics': {'viewCount': '2001'}},
            ]},
        ])
        video = youtube.uploads(get)
        self.assertEqual(video['view_count'], '2,001')
        self.assertEqual(video['thumbnail'], 'https://i.ytimg.com/vi/Latest12345/hqdefault.jpg')

    def test_channel_and_per_video_earnings_are_separate(self):
        video = {'id': 'Latest12345', 'published': date(2020, 1, 1)}
        get = Mock(side_effect=[
            {'rows': [['2026-11-20', 2001, 245, 12.44]]}, {'rows': [[120, 98, 0.71]]},
        ])
        report = youtube.analytics(get, video)
        self.assertEqual(report['views'], '2,001')
        self.assertEqual(report['earnings'], '$12.44')
        self.assertEqual(video['earnings'], '$0.71')
        self.assertEqual(video['hours'], '2.0 hrs')
        self.assertEqual(video['average_view'], '1:38')
        self.assertEqual(get.call_args.args[1]['filters'], 'video==Latest12345')

    def test_views_remain_available_when_google_withholds_monetary_metrics(self):
        get = Mock(side_effect=[gmail_oauth.Unavailable(), {'rows': [['2026-11-20', 7, 60]]}])
        report = youtube.analytics(get, None)
        self.assertEqual(report['views'], '7')
        self.assertIsNone(report['earnings'])
        self.assertEqual(report['days'][0]['earnings'], '—')

    @override_settings(YOUTUBE_CLIENT_ID='fixture-client', YOUTUBE_CLIENT_SECRET='fixture-credential')
    def test_youtube_scopes_exclude_gmail_and_calendar(self):
        config = gmail_views.config('youtube')
        self.assertEqual(config.redirect_uri, 'https://questlog.casual-heroes.com/alfador/youtube/callback/')
        scopes = gmail_oauth.SCOPES['youtube']
        gmail_oauth.verify_scope(scopes + ' openid email', 'youtube')
        with self.assertRaises(gmail_oauth.Unavailable):
            gmail_oauth.verify_scope(scopes + ' ' + gmail_oauth.SCOPES['read'], 'youtube')

    def test_calendar_reminder_notifies_with_popup_at_due_time(self):
        event = calendar_sync.event_data({
            'id': 'a' * 32, 'time_zone': 'UTC', 'due_at': 1893456000, 'label': 'Fixture',
        })
        self.assertEqual(event['visibility'], 'private')
        self.assertEqual(event['reminders'], {'useDefault': False,
            'overrides': [{'method': 'popup', 'minutes': 0}]})

    def test_writable_primary_calendar_can_be_named_without_exposing_its_id(self):
        provider_response = {'items': [
            {'id': 'primary-fixture', 'accessRole': 'owner', 'primary': True, 'summary': ' '},
            {'id': 'read-only-fixture', 'accessRole': 'reader', 'summary': 'Read only'},
        ]}
        with patch.object(calendar_sync, 'google_json', return_value=provider_response):
            self.assertEqual(calendar_sync.writable(None, {}), {'primary-fixture': 'Primary calendar'})

    def test_calendar_choices_are_rendered_inside_owner_settings(self):
        request = RequestFactory().get('/elric/settings/', {'calendar': 'choose'})
        request.session = {'web_user_id': 7}
        with ExitStack() as mocks:
            mocks.enter_context(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '7'}))
            mocks.enter_context(patch.object(web_body, 'get_web_user', return_value=SimpleNamespace(id=7, is_admin=True)))
            for module, method in (
                (reminders, 'browser_panel'), (gmail_views, 'panel'),
                (personal_read, 'panel'), (youtube, 'connection'),
            ):
                mocks.enter_context(patch.object(module, method, return_value=None))
            mocks.enter_context(patch.object(personal_agenda, 'panel', return_value={'connected': False}))
            mocks.enter_context(patch.object(calendar_sync, 'panel', return_value={'connected': True}))
            choices = mocks.enter_context(patch.object(
                calendar_sync, 'picker_choices', return_value=[('items', 'Work & Personal')]))
            page = web_body.settings_page(request)
            self.assertContains(page, '<option value="items" label="Work &amp; Personal">Work &amp; Personal</option>',
                                html=True)
            self.assertContains(page, 'action="/elric/calendar/choose/"')
            self.assertNotContains(page, 'Spotify')
            choices.assert_called_once_with(7)
            choices.return_value = []
            empty = web_body.settings_page(request)
            self.assertContains(empty, 'Google returned no calendars you can write to.')
            self.assertNotContains(empty, 'Save calendar')
            choices.return_value = None
            unavailable = web_body.settings_page(request)
            self.assertContains(unavailable, 'Couldn’t load calendars from Google.')
            self.assertNotContains(unavailable, 'Save calendar')

    def test_old_calendar_picker_bookmark_redirects_to_settings(self):
        request = RequestFactory().get('/elric/calendar/choose/')
        request.session = {'web_user_id': 7}
        with (patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '7'}),
              patch.object(web_body, 'get_web_user', return_value=SimpleNamespace(id=7, is_admin=True)),
              patch.object(gmail_views, 'config', return_value=object()),
              patch.object(calendar_sync, 'access') as provider):
            response = calendar_sync.choose(request)
        self.assertEqual(response['Location'], '/elric/settings/?calendar=choose#calendar-settings')
        provider.assert_not_called()

    def test_email_reminder_enrollment_is_retired(self):
        request = RequestFactory().post('/elric/gmail/', {'action': 'connect', 'capability': 'reminders'})
        request.session = {'web_user_id': 7}
        request._dont_enforce_csrf_checks = True
        with patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '7'}), patch.object(
            web_body, 'get_web_user', return_value=SimpleNamespace(id=7, is_admin=True),
        ), patch.object(gmail_views, 'session') as session:
            self.assertEqual(gmail_views.manage(request).status_code, 400)
        session.assert_not_called()
