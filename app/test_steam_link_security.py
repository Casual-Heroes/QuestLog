from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.messages.middleware import MessageMiddleware
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web import views_auth
from app.questlog_web.steam_auth import STEAM_OPENID_URL, verify_steam_login


def _openid_response(return_to):
    return {
        'openid.mode': 'id_res',
        'openid.op_endpoint': STEAM_OPENID_URL,
        'openid.claimed_id': 'https://steamcommunity.com/openid/id/76561198012345678',
        'openid.identity': 'https://steamcommunity.com/openid/id/76561198012345678',
        'openid.return_to': return_to,
        'openid.response_nonce': '2026-08-24T12:00:00Znonce',
        'openid.assoc_handle': 'handle',
        'openid.signed': (
            'op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle'
        ),
        'openid.sig': 'signature',
        'state': 'browser-state',
    }


def _request(path):
    request = RequestFactory().get(path, secure=True)
    SessionMiddleware(lambda incoming: None).process_request(request)
    MessageMiddleware(lambda incoming: None).process_request(request)
    return request


class SteamOpenIDVerificationTests(SimpleTestCase):
    @patch('app.questlog_web.steam_auth.requests.post')
    def test_valid_assertion_is_bound_to_exact_return_to(self, post):
        post.return_value = MagicMock(text='is_valid:true\n')
        return_to = (
            'https://testserver/auth/steam/callback/?state=browser-state'
        )

        success, steam_id = verify_steam_login(
            _openid_response(return_to), expected_return_to=return_to,
        )

        self.assertTrue(success)
        self.assertEqual(steam_id, '76561198012345678')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])

    @patch('app.questlog_web.steam_auth.requests.post')
    def test_mismatched_return_to_is_rejected_before_provider_call(self, post):
        success, steam_id = verify_steam_login(
            _openid_response(
                'https://attacker.test/auth/steam/callback/?state=browser-state'
            ),
            expected_return_to=(
                'https://testserver/auth/steam/callback/?state=browser-state'
            ),
        )

        self.assertFalse(success)
        self.assertIsNone(steam_id)
        post.assert_not_called()

    @patch('app.questlog_web.steam_auth.requests.post')
    def test_unsigned_security_fields_are_rejected(self, post):
        params = _openid_response(
            'https://testserver/auth/steam/callback/?state=browser-state'
        )
        params['openid.signed'] = 'claimed_id,identity'

        success, steam_id = verify_steam_login(
            params,
            expected_return_to=params['openid.return_to'],
        )

        self.assertFalse(success)
        self.assertIsNone(steam_id)
        post.assert_not_called()


class SteamOpenIDStateTests(SimpleTestCase):
    def test_link_start_stores_single_use_state_in_return_to(self):
        request = _request('/auth/steam/link/')

        response = views_auth.steam_link.__wrapped__(request)

        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlsplit(response['Location']).query)
        return_to = query['openid.return_to'][0]
        state = request.session['ql_steam_link_state']
        self.assertIn(f'state={state}', return_to)
        self.assertEqual(
            request.session['ql_steam_link_return_to'], return_to,
        )

    def test_callback_without_matching_state_fails_and_consumes_flow(self):
        request = _request('/auth/steam/callback/?state=wrong')
        request.web_user = MagicMock()
        request.session['ql_steam_link_state'] = 'expected'
        request.session['ql_steam_link_return_to'] = (
            'https://testserver/auth/steam/callback/?state=expected'
        )
        request.session['ql_steam_link_started_at'] = 1

        response = views_auth.steam_link_callback.__wrapped__(request)

        self.assertEqual(response.status_code, 302)
        self.assertNotIn('ql_steam_link_state', request.session)
        self.assertNotIn('ql_steam_link_return_to', request.session)
