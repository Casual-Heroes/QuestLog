import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app.questlog_web.content_moderation import (
    detect_executable_markup,
    reject_executable_markup,
)
from app.lfg.lfg_service import LFGError, create_group


class _RecordingSession:
    def __init__(self):
        self.added = []
        self.committed = False

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.committed = True


class ContentSecurityDetectionTests(SimpleTestCase):
    def test_detects_reported_entity_encoded_script_probe(self):
        match = detect_executable_markup(
            '&lt;script&gt;alert(1)&lt;/script&gt; &#x20;'
        )

        self.assertIsNotNone(match)
        self.assertEqual(match.rule, 'executable_html_tag')

    def test_detects_url_encoded_and_double_encoded_payloads(self):
        self.assertIsNotNone(detect_executable_markup('%3Csvg%20onload%3Dalert(1)%3E'))
        self.assertIsNotNone(detect_executable_markup('&amp;lt;iframe srcdoc=x&amp;gt;'))

    def test_detects_event_handlers_and_script_schemes(self):
        self.assertEqual(
            detect_executable_markup('<img src=x onerror=alert(1)>').rule,
            'html_event_handler',
        )
        self.assertEqual(
            detect_executable_markup('[click](javascript:alert(1))').rule,
            'script_url_scheme',
        )

    def test_allows_normal_gaming_and_code_words_without_executable_markup(self):
        self.assertIsNone(detect_executable_markup(
            'That boss script is wild. I got the alert after phase two.'
        ))


class ContentSecurityRejectionTests(SimpleTestCase):
    def test_rejection_warns_user_and_queues_private_alert(self):
        session = _RecordingSession()

        @contextmanager
        def session_factory():
            yield session

        request = SimpleNamespace(
            web_user=SimpleNamespace(id=42, username='probe_user'),
            META={'REMOTE_ADDR': '203.0.113.8'},
        )
        with patch(
            'app.questlog_web.content_moderation.get_db_session',
            session_factory,
        ), patch(
            'app.questlog_web.fluxer_webhooks.notify_content_security_alert',
        ) as notify:
            response = reject_executable_markup(
                request,
                '&lt;script&gt;alert(1)&lt;/script&gt;',
                surface='social post',
            )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(json.loads(response.content)['moderation_action'], 'removed')
        self.assertTrue(session.committed)
        self.assertEqual(len(session.added), 1)
        warning = session.added[0]
        self.assertEqual(warning.user_id, 42)
        self.assertEqual(warning.notification_type, 'account_security')
        notify.assert_called_once()
        self.assertEqual(notify.call_args.kwargs['rule'], 'executable_html_tag')

    def test_clear_content_has_no_side_effects(self):
        request = SimpleNamespace(
            web_user=SimpleNamespace(id=42, username='normal_user'),
            META={},
        )
        self.assertIsNone(reject_executable_markup(
            request, 'Looking for two more players tonight.', surface='social post'
        ))


class ContentSecurityLfgTests(SimpleTestCase):
    def test_domain_service_rejects_encoded_probe_before_creating_group(self):
        actor = SimpleNamespace(id=42)
        payload = {
            'game_name': 'Test Game',
            'title': 'Test Group',
            'description': '&lt;script&gt;alert(1)&lt;/script&gt;',
        }

        with self.assertRaises(LFGError) as raised:
            create_group(MagicMock(), actor, payload)

        self.assertEqual(raised.exception.code, 'content_security_rejected')
        self.assertEqual(raised.exception.status, 422)
