import json
from contextlib import contextmanager
from unittest import TestCase, mock

from app.questlog_web import fluxer_webhooks


class _RecordingSession:
    def __init__(self):
        self.inserts = []
        self.committed = False

    def execute(self, statement, params):
        self.inserts.append((str(statement), dict(params)))
        return type('_Result', (), {'rowcount': 1})()

    def commit(self):
        self.committed = True


class SignupSecurityNotificationTests(TestCase):
    def test_each_account_event_queues_private_notices_with_context(self):
        events = {
            'registered': 'New QuestLog Registration',
            'email_verified': 'QuestLog Email Verified',
            'manual_verified': 'QuestLog Email Manually Verified',
            'discord_joined': 'New QuestLog Discord Member',
            'discord_restricted': 'Restricted Discord Registration',
            'discord_review_requested': 'Discord Account Review Requested',
            'fluxer_joined': 'New QuestLog Fluxer Member',
        }

        for event, expected_title in events.items():
            with self.subTest(event=event):
                session = _RecordingSession()

                @contextmanager
                def session_factory():
                    yield session

                with mock.patch.object(
                    fluxer_webhooks, 'get_db_session', session_factory
                ), mock.patch.object(
                    fluxer_webhooks,
                    '_signup_log_destinations',
                    return_value={
                        'discord': {'guild_id': 1, 'channel_id': 2},
                        'fluxer': {'guild_id': 3, 'channel_id': 4},
                    },
                ):
                    result = fluxer_webhooks.notify_member_signup_log(
                        'new_member',
                        'https://questlog.casual-heroes.com/u/new_member/',
                        event=event,
                        method='Discord SSO',
                        user_id=42,
                        email_verified=False,
                        remote_ip='203.0.113.8',
                        protection_status='restricted',
                        risk_reasons=('account_too_new',),
                    )

                self.assertEqual(result['queued'], ['fluxer', 'discord'])
                self.assertTrue(result['site_notified'])
                self.assertTrue(session.committed)
                broadcast_inserts = [
                    params for _, params in session.inserts if 'p' in params
                ]
                site_inserts = [
                    params for _, params in session.inserts if 'actor_id' in params
                ]
                self.assertEqual(len(broadcast_inserts), 2)
                self.assertEqual(len(site_inserts), 1)
                payloads = [json.loads(params['p']) for params in broadcast_inserts]
                self.assertTrue(all(row['title'] == expected_title for row in payloads))
                description = payloads[0]['description']
                self.assertIn('QuestLog user ID: `42`', description)
                self.assertIn('Source IP: `203.0.113.8`', description)
                self.assertIn('account_too_new', description)
                if event == 'fluxer_joined':
                    for row in payloads:
                        self.assertIn('Path: `Fluxer SSO`', row['description'])
                        self.assertNotIn('Discord SSO', row['description'])
                    self.assertIn(
                        'New QuestLog Fluxer Member: new_member · Fluxer SSO',
                        site_inserts[0]['message'],
                    )
                    self.assertNotIn('Discord', site_inserts[0]['message'])
                elif event in ('discord_joined', 'discord_restricted'):
                    self.assertIn('Path: `Discord SSO`', description)
                    self.assertIn('Discord SSO', site_inserts[0]['message'])

    def test_site_admin_notification_does_not_require_broadcast_channel(self):
        session = _RecordingSession()

        @contextmanager
        def session_factory():
            yield session

        with mock.patch.object(
            fluxer_webhooks, 'get_db_session', session_factory
        ), mock.patch.object(
            fluxer_webhooks, '_signup_log_destinations', return_value={}
        ):
            result = fluxer_webhooks.notify_member_signup_log(
                'review_member',
                'https://questlog.casual-heroes.com/u/review_member/',
                event='discord_review_requested',
                method='Discord protection appeal',
                user_id=90,
                protection_status='appeal_pending',
            )

        self.assertEqual(result['queued'], [])
        self.assertTrue(result['site_notified'])
        self.assertTrue(session.committed)
        self.assertEqual(len(session.inserts), 1)
        self.assertIn('INSERT INTO web_notifications', session.inserts[0][0])
