from types import SimpleNamespace
from unittest.mock import patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web import (
    lfg_api_auth,
    views_2fa,
    views_admin,
    views_auth,
    views_bot_dashboard,
    views_soulslike,
)


class _Session(dict):
    modified = False

    def flush(self):
        self.clear()


class _Query:
    def __init__(self, value):
        self.value = value

    def filter_by(self, **_kwargs):
        return self

    def first(self):
        return self.value


class _AuthDb:
    def __init__(self, totp):
        self.totp = totp
        self.merged = []

    def query(self, _model):
        return _Query(self.totp)

    def merge(self, value):
        self.merged.append(value)

    def commit(self):
        return None


class _DbContext:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *_args):
        return False


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class _StreamDb:
    def __init__(self, exists):
        self.exists = exists

    def execute(self, _statement, _params):
        return _ScalarResult(1 if self.exists else None)


class SsoTotpSecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.web_user = SimpleNamespace(
            id=7,
            username='hero',
            avatar_url='',
            is_admin=False,
            last_login_at=None,
        )

    def test_sso_with_totp_stages_second_factor_without_full_session(self):
        request = self.factory.get('/auth/discord/sso/callback/')
        request.session = _Session({
            'web_user_id': 999,
            'discord_user': {'id': '123'},
            'discord_admin_guilds': [{'id': '456'}],
        })
        db = _AuthDb(totp=object())

        def logout(req):
            req.session.flush()

        with patch.object(views_auth, 'get_db_session', return_value=_DbContext(db)), \
                patch.object(views_auth, 'django_logout', side_effect=logout) as mocked_logout, \
                patch.object(views_auth.auth, 'login') as mocked_login:
            result = views_auth._sso_login(
                request,
                self.web_user,
                next_url='/soulslike/runs/',
                method='discord_sso',
            )

        self.assertEqual(result, '2fa_pending')
        self.assertNotIn('web_user_id', request.session)
        self.assertEqual(request.session['web_2fa_pending_user_id'], 7)
        self.assertEqual(request.session['web_2fa_pending_next'], '/soulslike/runs/')
        self.assertEqual(request.session['web_2fa_pending_method'], 'discord_sso')
        self.assertEqual(request.session['discord_user'], {'id': '123'})
        self.assertEqual(request.session['discord_admin_guilds'], [{'id': '456'}])
        mocked_logout.assert_called_once_with(request)
        mocked_login.assert_not_called()

    def test_sso_without_totp_keeps_normal_full_login(self):
        request = self.factory.get('/auth/fluxer/sso/callback/')
        request.session = _Session()
        db = _AuthDb(totp=None)
        django_user = object()

        with patch.object(views_auth, 'get_db_session', return_value=_DbContext(db)), \
                patch.object(views_auth.DjangoUser.objects, 'get', return_value=django_user), \
                patch.object(views_auth.auth, 'login') as mocked_login:
            result = views_auth._sso_login(
                request,
                self.web_user,
                method='fluxer_sso',
            )

        self.assertEqual(result, 'complete')
        self.assertEqual(request.session['web_user_id'], 7)
        self.assertNotIn('web_2fa_pending_user_id', request.session)
        mocked_login.assert_called_once_with(request, django_user)
        self.assertEqual(db.merged, [self.web_user])

    def test_completed_totp_restores_django_and_questlog_authentication(self):
        request = self.factory.post('/2fa/verify/')
        request.session = _Session()
        db = _AuthDb(totp=None)
        db.query = lambda _model: _Query(self.web_user)
        django_user = object()

        with patch.object(
            views_2fa.DjangoUser.objects,
            'get',
            return_value=django_user,
        ), patch.object(views_2fa.auth, 'login') as mocked_login:
            views_2fa._complete_2fa_login(request, self.web_user.id, db)

        mocked_login.assert_called_once_with(
            request,
            django_user,
            backend='django.contrib.auth.backends.ModelBackend',
        )
        self.assertEqual(request.session['web_user_id'], self.web_user.id)


class SoulslikeSseSecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        views_soulslike._SSE_SUBSCRIBERS.clear()
        views_soulslike._SSE_CLIENT_COUNTS.clear()
        views_soulslike._SSE_QUEUE_CLIENTS.clear()

    def tearDown(self):
        views_soulslike._SSE_SUBSCRIBERS.clear()
        views_soulslike._SSE_CLIENT_COUNTS.clear()
        views_soulslike._SSE_QUEUE_CLIENTS.clear()

    def _request(self, token, *, exists=True, ip='198.51.100.10'):
        request = self.factory.get(
            f'/api/soulslike/session/{token}/stream/',
            REMOTE_ADDR=ip,
        )
        db = _StreamDb(exists=exists)
        with patch.object(
            views_soulslike,
            'get_db_session',
            return_value=_DbContext(db),
        ):
            return views_soulslike.api_sl_stream(request, token)

    def test_unknown_token_is_rejected_without_registry_allocation(self):
        response = self._request('fabricated-token', exists=False)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(views_soulslike._SSE_SUBSCRIBERS, {})
        self.assertEqual(views_soulslike._SSE_CLIENT_COUNTS, {})

    def test_valid_token_streams_and_disconnect_cleans_all_accounting(self):
        response = self._request('valid-token')

        self.assertTrue(response.streaming)
        self.assertEqual(response['Content-Type'], 'text/event-stream')
        self.assertEqual(response['Cache-Control'], 'no-cache')
        self.assertEqual(response['X-Accel-Buffering'], 'no')
        self.assertEqual(response['Access-Control-Allow-Origin'], '*')
        stream = iter(response.streaming_content)
        self.assertEqual(next(stream), b'event: connected\ndata: {"ok":true}\n\n')
        self.assertEqual(len(views_soulslike._SSE_SUBSCRIBERS['valid-token']), 1)
        response.close()
        self.assertEqual(views_soulslike._SSE_SUBSCRIBERS, {})
        self.assertEqual(views_soulslike._SSE_CLIENT_COUNTS, {})
        self.assertEqual(views_soulslike._SSE_QUEUE_CLIENTS, {})

    def test_per_client_limit_rejects_without_creating_phantom_token(self):
        with patch.object(views_soulslike, '_SSE_MAX_PER_CLIENT', 1):
            first = self._request('valid-one')
            second = self._request('valid-two')

        self.assertEqual(second.status_code, 429)
        self.assertNotIn('valid-two', views_soulslike._SSE_SUBSCRIBERS)
        first.close()

    def test_per_token_limit_rejects_second_client(self):
        with patch.object(views_soulslike, '_SSE_MAX_PER_TOKEN', 1):
            first = self._request('valid-token', ip='198.51.100.10')
            second = self._request('valid-token', ip='198.51.100.11')

        self.assertEqual(second.status_code, 429)
        self.assertEqual(
            len(views_soulslike._SSE_SUBSCRIBERS['valid-token']),
            1,
        )
        first.close()

    def test_global_limit_rejects_without_creating_phantom_token(self):
        with patch.object(views_soulslike, '_SSE_MAX_TOTAL', 1):
            first = self._request('valid-one', ip='198.51.100.10')
            second = self._request('valid-two', ip='198.51.100.11')

        self.assertEqual(second.status_code, 503)
        self.assertNotIn('valid-two', views_soulslike._SSE_SUBSCRIBERS)
        first.close()

    def test_full_subscriber_queue_remains_counted(self):
        response = self._request('valid-token')
        subscriber = views_soulslike._SSE_SUBSCRIBERS['valid-token'][0]
        for index in range(subscriber.maxsize):
            subscriber.put_nowait({'index': index})

        views_soulslike.sse_publish('valid-token', {'overflow': True})

        self.assertEqual(
            views_soulslike._SSE_SUBSCRIBERS['valid-token'],
            [subscriber],
        )
        self.assertEqual(
            views_soulslike._SSE_CLIENT_COUNTS,
            {'198.51.100.10': 1},
        )
        self.assertEqual(
            views_soulslike._SSE_QUEUE_CLIENTS[subscriber],
            '198.51.100.10',
        )
        response.close()


class MediumFindingSecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_password_reset_revokes_django_and_custom_questlog_sessions(self):
        class StoredSession:
            def __init__(self, payload):
                self.payload = payload
                self.deleted = False

            def get_decoded(self):
                return self.payload

            def delete(self):
                self.deleted = True

        django_session = StoredSession({'_auth_user_id': '11'})
        questlog_session = StoredSession({'web_user_id': 22})
        unrelated = StoredSession({'web_user_id': 23})
        queryset = SimpleNamespace(
            iterator=lambda: iter([django_session, questlog_session, unrelated]),
        )
        manager = SimpleNamespace(filter=lambda **_kwargs: queryset)
        current_session = _Session({'web_user_id': 22})

        with patch.object(views_auth.Session, 'objects', manager):
            views_auth._revoke_account_sessions(
                django_user_id=11,
                web_user_id=22,
                current_session=current_session,
            )

        self.assertTrue(django_session.deleted)
        self.assertTrue(questlog_session.deleted)
        self.assertFalse(unrelated.deleted)
        self.assertEqual(current_session, {})

    def test_banned_and_disabled_api_actors_are_rejected(self):
        for actor in (
            SimpleNamespace(is_banned=True, is_disabled=False),
            SimpleNamespace(is_banned=False, is_disabled=True),
        ):
            with self.subTest(actor=actor), self.assertRaises(
                lfg_api_auth.APIAuthError,
            ) as caught:
                lfg_api_auth._require_active_actor(actor)
            self.assertEqual(caught.exception.code, 'account_restricted')
            self.assertEqual(caught.exception.status, 403)

    def test_fluxer_email_requires_explicit_boolean_provider_assertion(self):
        self.assertTrue(views_auth._fluxer_email_verified({'verified': True}))
        self.assertTrue(views_auth._fluxer_email_verified({'email_verified': True}))
        self.assertFalse(views_auth._fluxer_email_verified({'verified': 'true'}))
        self.assertFalse(views_auth._fluxer_email_verified({}))

    def test_verified_email_merge_rejects_unverified_existing_web_user(self):
        django_matches = SimpleNamespace(
            order_by=lambda *_args: SimpleNamespace(
                values_list=lambda *_args, **_kwargs: ['preclaimed'],
            ),
        )
        django_filter = SimpleNamespace(filter=lambda **_kwargs: django_matches)
        unverified = SimpleNamespace(
            username='preclaimed',
            email='victim@example.com',
            email_verified=False,
        )
        db = SimpleNamespace(query=lambda _model: _Query(unverified))

        with patch.object(views_auth.DjangoUser, 'objects', django_filter):
            matched = views_auth._find_web_user_by_verified_email(
                db, 'victim@example.com',
            )

        self.assertIsNone(matched)

    def test_stale_discord_admin_grant_is_refreshed_and_revoked(self):
        request = self.factory.get('/dashboard/discord/123/live-alerts/')
        request.session = _Session({
            'discord_user': {'id': '7', 'access_token': 'oauth-token'},
            'discord_admin_guilds': [{'id': '123', 'permissions': 0x20}],
            'discord_admin_guilds_refreshed_at': 1,
        })

        with patch('app.views.get_discord_guilds', return_value=[]):
            guild, denial = views_bot_dashboard._fresh_discord_admin_guild(
                request, '123',
            )

        self.assertIsNone(guild)
        self.assertEqual(denial, 'forbidden')
        self.assertEqual(request.session['discord_admin_guilds'], [])

    def test_live_manager_role_lookup_uses_provider_roles(self):
        response = SimpleNamespace(
            status_code=200,
            json=lambda: {'roles': ['900', 901]},
        )
        with patch.object(views_admin._requests, 'get', return_value=response) as get:
            with patch.dict('os.environ', {'DISCORD_BOT_TOKEN': 'bot-secret'}):
                roles = views_admin._live_manager_role_ids(
                    'discord', '123', '456',
                )

        self.assertEqual(roles, {'900', '901'})
        self.assertIn('/guilds/123/members/456', get.call_args.args[0])
        self.assertEqual(
            get.call_args.kwargs['headers']['Authorization'],
            'Bot bot-secret',
        )

    def test_manager_provider_outage_fails_closed_but_admin_bypasses(self):
        protected = views_admin.web_admin_or_instance_manager_required(
            lambda _request: JsonResponse({'ok': True}),
        )
        manager_request = self.factory.post(
            '/api/admin/quest-control/action/',
            data={'bot': 'VQuest01'},
            content_type='application/json',
        )
        manager = SimpleNamespace(
            username='manager', is_admin=False, is_mod=True, is_banned=False,
        )
        with patch.object(views_admin, 'get_web_user', return_value=manager), \
                patch.object(
                    views_admin,
                    '_web_user_manages_instance',
                    side_effect=views_admin._ManagerRoleVerificationUnavailable,
                ):
            response = protected(manager_request)
        self.assertEqual(response.status_code, 503)

        admin_request = self.factory.post(
            '/api/admin/quest-control/action/',
            data={'bot': 'VQuest01'},
            content_type='application/json',
        )
        admin = SimpleNamespace(
            username='admin', is_admin=True, is_mod=True, is_banned=False,
        )
        with patch.object(views_admin, 'get_web_user', return_value=admin), \
                patch.object(views_admin, '_web_user_manages_instance') as check:
            response = protected(admin_request)
        self.assertEqual(response.status_code, 200)
        check.assert_not_called()
