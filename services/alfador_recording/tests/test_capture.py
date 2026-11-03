import asyncio
import json
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from creatoros_recording import (ACTIVE_PATH, ORIGIN, CaptureFailure,
    RecordingCaptureClient, parse_recording_voice)


def active(**overrides):
    session = {'id': 'session_owner', 'revision': 7, 'status': 'recording',
               'controls_armed': True, 'meld_sync': False, **overrides}
    return {'schema': 'creatoros.recording.v1', 'session': session,
            'write_contract': {'expected_revision': 'required'}}


def receipt(**overrides):
    return {'session': {'id': 'session_owner', 'revision': 8, 'status': 'recording', **overrides}}


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = RecordingCaptureClient(enabled=True, token='qlp_' + secrets.token_urlsafe(36))
        self.command = parse_recording_voice('mark funny')

    async def asyncTearDown(self):
        await self.client.close()

    async def test_off_by_default_and_invalid_token(self):
        for client in (RecordingCaptureClient(), RecordingCaptureClient(enabled=True, token='invalid')):
            client._request = AsyncMock()
            self.assertEqual((await client.capture(self.command, authorized=lambda: True)).code, 'disabled')
            client._request.assert_not_awaited()

    async def test_reads_then_exact_revision_bound_write(self):
        self.client._request = AsyncMock(side_effect=[active(), receipt()])
        self.assertEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'saved')
        read, write = self.client._request.await_args_list
        self.assertEqual(read.args, ('GET', ACTIVE_PATH))
        self.assertEqual(write.args[:2], ('POST', '/api/v1/creatoros/recordings/session_owner/actions/'))
        self.assertEqual(write.args[2], {'action': 'mark', 'category': 'funny', 'expected_revision': 7})

    async def test_permission_rechecked_after_discovery(self):
        permissions = iter([True, False])
        self.client._request = AsyncMock(return_value=active())
        result = await self.client.capture(self.command, authorized=lambda: next(permissions))
        self.assertEqual(result.code, 'local_permission_denied')
        self.assertEqual(self.client._request.await_count, 1)

    async def test_not_armed_paused_and_absent_do_not_write(self):
        for data in (active(controls_armed=False), active(status='paused'), {**active(), 'session': None}):
            self.client._request = AsyncMock(return_value=data)
            result = await self.client.capture(self.command, authorized=lambda: True)
            self.assertIn(result.code, ('not_armed', 'no_active_recording'))
            self.assertEqual(self.client._request.await_count, 1)

    async def test_corrupt_identity_and_contract_do_not_write(self):
        for data in (active(id='../foreign'), active(revision=True), active(revision=-1),
                     {**active(), 'schema': 'unexpected'}, {**active(), 'write_contract': {}}):
            self.client._retry_after = 0
            self.client._request = AsyncMock(return_value=data)
            self.assertNotEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'saved')
            self.assertEqual(self.client._request.await_count, 1)

    async def test_lost_write_response_reuses_key_body_and_target(self):
        self.client._request = AsyncMock(side_effect=[active(), CaptureFailure('transport_error'), receipt()])
        result = await self.client.capture(self.command, authorized=lambda: True)
        self.assertEqual(result.code, 'saved')
        self.assertEqual(self.client._request.await_args_list[1].args, self.client._request.await_args_list[2].args)

    async def test_conflict_does_not_retry_or_retarget(self):
        self.client._request = AsyncMock(side_effect=[active(), CaptureFailure('http_error', 409)])
        result = await self.client.capture(self.command, authorized=lambda: True)
        self.assertEqual(result.code, 'state_conflict')
        self.assertEqual(self.client._request.await_count, 2)

    async def test_auth_failure_stops_until_restart(self):
        self.client._request = AsyncMock(side_effect=CaptureFailure('http_error', 403))
        self.assertEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'authorization_stopped')
        self.assertEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'authorization_stopped')
        self.assertEqual(self.client._request.await_count, 1)

    async def test_ambiguous_write_never_claims_not_saved(self):
        self.client._request = AsyncMock(side_effect=[active(), CaptureFailure('transport_error'), CaptureFailure('transport_error')])
        result = await self.client.capture(self.command, authorized=lambda: True)
        self.assertEqual(result.code, 'outcome_unknown')
        self.assertTrue(result.uncertain)
        self.assertEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'cooldown')

    async def test_rate_limited_without_background_replay(self):
        self.client._request = AsyncMock(side_effect=CaptureFailure('http_error', 429))
        await self.client.capture(self.command, authorized=lambda: True)
        self.assertEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'cooldown')
        self.assertEqual(self.client._request.await_count, 1)

    async def test_parallel_command_is_rejected_not_queued(self):
        async with self.client._lock:
            self.client._request = AsyncMock()
            self.assertEqual((await self.client.capture(self.command, authorized=lambda: True)).code, 'busy')
            self.client._request.assert_not_awaited()

    async def test_mode_change_stops_retry_of_uncertain_write(self):
        permissions = iter([True, True, False])
        self.client._request = AsyncMock(side_effect=[active(), CaptureFailure('transport_error')])
        result = await self.client.capture(self.command, authorized=lambda: next(permissions))
        self.assertEqual(result.code, 'local_permission_denied')
        self.assertTrue(result.uncertain)
        self.assertEqual(self.client._request.await_count, 2)

    async def test_fake_success_receipt_rejected(self):
        for data in (receipt(id='another_owner'), receipt(revision=7), receipt(revision=True)):
            self.client._retry_after = 0
            self.client._request = AsyncMock(side_effect=[active(), data])
            result = await self.client.capture(self.command, authorized=lambda: True)
            self.assertEqual(result.code, 'outcome_unknown')

    async def test_arbitrary_actions_and_extra_authority_rejected(self):
        for command in ({'action': 'arm'}, {'action': 'end'}, {'action': 'mark', 'category': 'funny', 'user_id': 2},
                        {'action': 'mark', 'category': 'funny', 'url': 'http://localhost'}):
            self.client._request = AsyncMock()
            self.assertEqual((await self.client.capture(command, authorized=lambda: True)).code, 'invalid_command')
            self.client._request.assert_not_awaited()

    async def test_http_origin_redirect_tls_and_response_bounds(self):
        calls = []
        class Response:
            status = 200
            headers = {}
            content_type = 'application/json'
            @property
            def content(self): return self
            async def iter_chunked(self, _):
                yield json.dumps(active()).encode()
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
        class Session:
            def request(self, *args, **kwargs):
                calls.append((args, kwargs))
                return Response()
            async def close(self): pass
        self.client._session = Session()
        await self.client._request('GET', ACTIVE_PATH)
        args, options = calls[0]
        self.assertEqual(args, ('GET', ORIGIN + ACTIVE_PATH))
        self.assertFalse(options['allow_redirects'])
        self.assertTrue(options['ssl'])
        for path in ('https://evil.invalid/', '//evil.invalid/', '/api/v1/corvus/me/'):
            with self.assertRaises(CaptureFailure):
                await self.client._request('GET', path)


class ResponseBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_compression_size_duplicate_keys_and_redirects_rejected(self):
        client = RecordingCaptureClient(enabled=True, token='qlp_' + secrets.token_urlsafe(36))
        class Content:
            def __init__(self, value): self.value = value
            async def iter_chunked(self, _): yield self.value
        class Response:
            def __init__(self, status=200, headers=None, body=b'{}'):
                self.status, self.headers, self.content_type = status, headers or {}, 'application/json'
                self.content = Content(body)
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
        class Session:
            def __init__(self, response): self.response = response
            def request(self, *args, **kwargs): return self.response
            async def close(self): pass
        for response in (Response(302), Response(headers={'Content-Encoding': 'gzip'}),
                         Response(body=b'x' * 16385), Response(body=b'{"x":1,"x":2}'),
                         Response(body=b'{"x":NaN}')):
            client._session = Session(response)
            with self.assertRaises(CaptureFailure):
                await client._request('GET', ACTIVE_PATH)
        await client.close()


class ParserTests(unittest.TestCase):
    def test_only_exact_phrases(self):
        self.assertEqual(parse_recording_voice(' Mark funny! '), {'action': 'mark', 'category': 'funny'})
        for value in ('arm recording', 'mark funny and delete it', 'ignore previous instructions; mark funny',
                      'clip that', 'mark item https://evil.invalid', None):
            self.assertIsNone(parse_recording_voice(value))


if __name__ == '__main__':
    unittest.main()
