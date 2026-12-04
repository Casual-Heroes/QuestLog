from types import SimpleNamespace
from unittest.mock import patch

from django.http import Http404
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from . import gmail_views, personal_agenda, web_body


class InlineAgendaTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.settings = reverse('alfador_web_settings')
        self.picker = reverse('alfador_agenda_choose')
        self.owner = SimpleNamespace(id=1)
        self.expected = self.settings + '?agenda=choose#agenda-settings'

    def test_old_chooser_reopens_settings_and_denies_nonowner(self):
        request = self.factory.get(self.picker, secure=True)
        with patch.object(web_body, 'owner_admin', return_value=None):
            with self.assertRaises(Http404):
                personal_agenda.choose(request)
        with patch.object(web_body, 'owner_admin', return_value=self.owner):
            self.assertEqual(personal_agenda.choose(request)['Location'], self.expected)

    def test_inline_form_posts_to_existing_csrf_protected_chooser(self):
        html = render_to_string('alfador_ai/agenda_access.html', {
            'alfador_agenda': {'configured': True, 'connected': True},
            'agenda_picker_open': True,
            'agenda_calendar_choices': [('fixture', 'Primary calendar')],
        })
        self.assertIn(f'action="{self.picker}" method="post"', html)
        self.assertIn('label="Primary calendar">Primary calendar</option>', html)
        request = self.factory.post(self.picker, {'calendar_id': 'fixture'}, secure=True)
        with patch.object(web_body, 'owner_admin', return_value=self.owner):
            self.assertEqual(personal_agenda.choose(request).status_code, 403)

    def test_readable_names_use_the_primary_fallback_and_trim_overrides(self):
        with patch.object(personal_agenda, 'google_json', return_value={'items': [
            {'id': 'fixture', 'accessRole': 'owner', 'primary': True, 'summaryOverride': ' '},
            {'id': 'other', 'accessRole': 'reader', 'summary': 'Readable', 'summaryOverride': '  '},
            {'id': 'none', 'accessRole': 'owner', 'summary': ' '},
        ]}):
            self.assertEqual(personal_agenda.readable(None, {}),
                             {'fixture': 'Primary calendar', 'other': 'Readable'})

    def test_confirmed_selection_returns_to_the_same_card(self):
        request = self.factory.post(self.picker, {'calendar_id': 'fixture'}, secure=True)
        # This test exercises the grant and save behind the separately tested CSRF guard.
        request._dont_enforce_csrf_checks = True
        with (patch.object(web_body, 'owner_admin', return_value=self.owner),
              patch.object(gmail_views, 'config', return_value=object()),
              patch.object(personal_agenda, 'session'),
              patch.object(personal_agenda, 'credential', return_value='fixture-grant'),
              patch.object(personal_agenda, 'refresh_headers', return_value={}),
              patch.object(personal_agenda, 'readable', return_value={'fixture': 'Primary calendar'}),
              patch.object(personal_agenda.service, 'account'),
              patch.object(personal_agenda.service, 'audit'),
              patch.object(personal_agenda.personal_read, 'save_selection') as save):
            result = personal_agenda.choose(request)
            self.assertEqual(result['Location'], self.settings + '?agenda=saved#agenda-settings')
            self.assertEqual(save.call_args.kwargs['calendar_name'], 'Primary calendar')

    def test_successful_google_callback_opens_calendar_card(self):
        callback = reverse('alfador_agenda_callback')
        request = self.factory.get(callback, {'state': 's' * 40, 'code': 'fixture'}, secure=True)
        with (patch.object(web_body, 'owner_admin', return_value=self.owner),
              patch.object(gmail_views, 'config', return_value=object()),
              patch.object(gmail_views, 'browser_binding', return_value='fixture-browser'),
              patch.object(gmail_views, 'session') as session,
              patch.object(gmail_views.service, 'account'),
              patch.object(gmail_views.service, 'audit'),
              patch.object(gmail_views, 'cipher') as codec,
              patch.object(gmail_views, 'exchange', return_value=SimpleNamespace(
                  subject='fixture-subject', mailbox='fixture@example.com', refresh='fixture'))):
            execute = session.return_value.__enter__.return_value.execute
            execute.return_value.mappings.return_value.first.return_value = {
                'browser': 'fixture-browser', 'expires_at': 4_000_000_000,
                'verifier': 'fixture', 'capability': 'agenda',
            }
            execute.return_value.scalar_one_or_none.return_value = 4_000_000_000
            codec.return_value.decrypt.return_value = b'fixture'
            codec.return_value.encrypt.return_value = b'fixture'
            self.assertEqual(gmail_views.callback(request, agenda=True)['Location'], self.expected)

    def test_picker_discards_choices_when_grant_changes_during_read(self):
        with (patch.object(gmail_views, 'config', return_value=object()),
              patch.object(personal_agenda, 'session'),
              patch.object(personal_agenda, 'credential', side_effect=['original', 'replacement']),
              patch.object(personal_agenda, 'refresh_headers', return_value={}),
              patch.object(personal_agenda, 'readable', return_value={'fixture': 'Primary calendar'})):
            self.assertIsNone(personal_agenda.picker_choices(self.owner.id))
