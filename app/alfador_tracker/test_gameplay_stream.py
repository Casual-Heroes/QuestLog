"""Standalone fake-provider transport tests; no Django setup or database."""
import asyncio
import json
import threading
import unittest
from unittest.mock import patch

from aiohttp import ClientPayloadError
from aiohttp.test_utils import TestClient, TestServer

from . import gameplay_stream as s
from .protocol import TrackerError


REV = 'a' * 64
NEXT = 'b' * 64
OWNER = 'synthetic-owner-hash-0000000001'
JOURNEY = 'synthetic-journey-0000000001'
# Synthetic format-only credential, never issued by any service.
TOKEN = 'qata_' + 'x' * 43
HEADERS = {'Authorization': 'Bearer ' + TOKEN, 'X-App-Version': '1.0.24',
           'X-QuestLog-Protocol': '1'}


def frame(revision=REV, owner=OWNER, **state):
    return {'revision': revision, 'owner_key': owner,
            'state': {'session_sec': 10, **state}}


async def event(response):
    block = await asyncio.wait_for(response.content.readuntil(b'\n\n'), 1)
    fields = dict(line.split(': ', 1) for line in block.decode().strip().splitlines())
    fields['data'] = json.loads(fields['data'])
    return fields


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.value = frame()
        self.failure = None

        def provider(*args):
            self.calls.append(args)
            if self.failure:
                raise self.failure
            return self.value

        self.provider = provider
        self.app = s.create_app(provider)
        self.runtime = self.app[s.RUNTIME]
        self.client = TestClient(TestServer(self.app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.interval = patch.object(s, 'CHECK_INTERVAL', 0.025)
        self.interval.start()

    async def asyncTearDown(self):
        await self.client.close()
        self.interval.stop()

    async def get(self, headers=None, suffix='', method='GET'):
        return await self.client.request(method, s.PREFIX + JOURNEY + '/' + suffix,
                                         headers=HEADERS if headers is None else headers)

    async def test_snapshot_revision_and_authoritative_ticks(self):
        response = await self.get()
        first = await event(response)
        self.assertEqual(first['event'], 'snapshot')
        self.assertEqual(first['data'], {'revision': REV, 'state': {'session_sec': 10}})
        self.value = frame(session_sec=11)
        tick = await event(response)
        self.assertEqual(tick['event'], 'tick')
        self.assertEqual(tick['data']['state']['session_sec'], 11)
        self.value = frame(NEXT, session_sec=12)
        changed = await event(response)
        self.assertEqual(changed['event'], 'revision')
        self.assertEqual(changed['id'], NEXT)
        self.assertNotIn(OWNER, json.dumps(changed))
        self.assertEqual(self.calls[0], (TOKEN, '1.0.24', '1', JOURNEY, None))
        self.assertEqual(self.calls[1][-1], REV)
        for header, value in s.HEADERS.items():
            self.assertEqual(response.headers[header], value)
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)
        response.close()

    async def test_reconnect_always_full_resync_even_same_revision(self):
        response = await self.get({**HEADERS, 'Last-Event-ID': REV})
        result = await event(response)
        self.assertEqual(result['event'], 'resync')
        self.assertEqual(result['data']['state'], {'session_sec': 10})
        self.assertEqual(self.calls[0][-1], REV)
        response.close()

    async def test_forbidden_selectors_and_credentials_never_reach_provider(self):
        cases = [{}, {**HEADERS, 'Cookie': ''}, {**HEADERS, 'Origin': 'null'},
                 {**HEADERS, 'X-Owner-ID': '1'}, {**HEADERS, 'Owner': '1'},
                 {**HEADERS, 'X-User-ID': '1'},
                 {**HEADERS, 'Authorization': 'Bearer legacy'},
                 {**HEADERS, 'X-QuestLog-Protocol': '2'},
                 {**HEADERS, 'X-App-Version': 'spoof'},
                 {**HEADERS, 'Last-Event-ID': 'bad\nid'}]
        # Newlines cannot be transmitted by aiohttp itself; test other malformed IDs.
        cases[-1]['Last-Event-ID'] = 'invalid'
        for headers in cases:
            with self.subTest(headers=list(headers)):
                response = await self.get(headers)
                self.assertIn(response.status, (400, 401, 426))
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                await response.read()
        for suffix in ('?owner=1', '?access_token=synthetic', '?unused=1'):
            response = await self.get(suffix=suffix)
            self.assertEqual(response.status, 400)
            await response.read()
        self.assertEqual(self.calls, [])

    async def test_duplicate_auth_headers_rejected(self):
        headers = list(HEADERS.items()) + [('Authorization', 'Bearer ' + TOKEN)]
        response = await self.get(headers)
        self.assertEqual(response.status, 400)
        self.assertFalse(self.calls)

    async def test_only_fixed_get_route(self):
        for method in ('POST', 'HEAD', 'OPTIONS', 'DELETE'):
            response = await self.get(method=method)
            self.assertEqual(response.status, 405)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            await response.read()
        response = await self.client.get(s.PREFIX + 'short/', headers=HEADERS)
        self.assertEqual(response.status, 404)
        self.assertFalse(self.calls)

    async def test_provider_errors_are_sanitized(self):
        self.failure = TrackerError('private-code', TOKEN, 403)
        response = await self.get()
        self.assertEqual(response.status, 403)
        body = await response.text()
        self.assertNotIn(TOKEN, body)
        self.assertNotIn('private-code', body)
        self.assertEqual(self.runtime.connections, 0)
        self.assertFalse(self.runtime.owners)

    async def test_revocation_closes_stream_without_error_payload(self):
        response = await self.get()
        await event(response)
        self.failure = TrackerError('revoked', TOKEN, 401)
        with self.assertRaises(ClientPayloadError):
            await asyncio.wait_for(response.read(), 0.5)
        self.assertEqual(self.runtime.connections, 0)
        self.assertFalse(self.runtime.owners)

    async def test_owner_switch_closes_stream(self):
        response = await self.get()
        await event(response)
        self.value = frame(owner='another-owner-hash-0000000001')
        with self.assertRaises(ClientPayloadError):
            await asyncio.wait_for(response.read(), 0.5)

    async def test_two_per_owner_and_global_admission(self):
        first, second = await self.get(), await self.get()
        await event(first)
        await event(second)
        denied = await self.get()
        self.assertEqual(denied.status, 429)
        await denied.read()
        self.assertEqual(self.runtime.connections, 2)
        self.assertEqual(self.runtime.owners, {OWNER: 2})
        with patch.object(s, 'MAX_CONNECTIONS', 2):
            previous = len(self.calls)
            denied = await self.get()
            self.assertEqual(denied.status, 429)
            self.assertEqual(len(self.calls), previous)
        first.close()
        second.close()

    async def test_frame_limits_and_invalid_provider_contract(self):
        cases = [frame(blob='x' * s.MAX_FRAME_BYTES), frame(number=float('nan')),
                 {**frame(), 'revision': 'bad'}, {**frame(), 'state': []},
                 {**frame(), 'owner_key': ''}, {**frame(), 'secret': 'not allowed'}]
        for value in cases:
            self.value = value
            response = await self.get()
            self.assertEqual(response.status, 503)
            await response.read()
            self.assertEqual(self.runtime.connections, 0)
            self.assertFalse(self.runtime.owners)

    async def test_cancelled_provider_keeps_capacity_until_thread_finishes(self):
        entered, release = threading.Event(), threading.Event()

        def blocked(*args):
            entered.set()
            release.wait(2)
            return frame()

        runtime = s.Runtime(blocked)
        try:
            with patch.object(s, 'MAX_PROVIDER_CALLS', 1), patch.object(s, 'PROVIDER_TIMEOUT', 0.02):
                with self.assertRaises(s.StreamFailure):
                    await runtime.frame(TOKEN)
                self.assertTrue(entered.is_set())
                self.assertEqual(len(runtime.calls), 1)
                with self.assertRaises(s.StreamFailure):
                    await runtime.frame(TOKEN)
        finally:
            release.set()
            await asyncio.gather(*runtime.calls)
        await asyncio.sleep(0)
        self.assertFalse(runtime.calls)

    async def test_revocation_checked_while_writer_stalled(self):
        entered = asyncio.Event()

        async def stalled(response, queue):
            entered.set()
            await asyncio.Event().wait()

        with patch.object(s, 'consume', stalled):
            response = await self.get()
            await asyncio.wait_for(entered.wait(), 0.5)
            self.failure = TrackerError('revoked', status=401)
            with self.assertRaises(ClientPayloadError):
                await asyncio.wait_for(response.read(), 0.5)
            self.assertGreaterEqual(len(self.calls), 2)
            self.assertEqual(self.runtime.connections, 0)

    async def test_no_provider_diagnostics_when_import_missing(self):
        def missing(*args):
            raise ImportError('sensitive internal path')

        self.runtime.provider = missing
        response = await self.get()
        self.assertEqual(response.status, 503)
        self.assertNotIn('sensitive', await response.text())

    async def test_latest_frame_queue_is_coalesced(self):
        queue = asyncio.Queue(maxsize=1)
        for value in range(100):
            s.offer(queue, value)
        self.assertEqual(queue.qsize(), 1)
        self.assertEqual(await queue.get(), 99)

    async def test_slow_write_timeout(self):
        class Slow:
            async def write(self, data):
                await asyncio.Event().wait()

        queue = asyncio.Queue(maxsize=1)
        s.offer(queue, b'synthetic')
        with patch.object(s, 'WRITE_TIMEOUT', 0.025):
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(s.consume(Slow(), queue), 0.5)

    async def test_production_safety_constants(self):
        self.assertEqual(s.MAX_FRAME_BYTES, 131072)
        self.assertEqual(s.MAX_CONNECTIONS, 32)
        self.assertEqual(s.MAX_OWNER_CONNECTIONS, 2)
        self.assertLessEqual(0.5 + s.PROVIDER_TIMEOUT, 1)
        self.assertEqual(s.WRITE_TIMEOUT, 3)

    async def test_real_global_limit_across_distinct_authenticated_owners(self):
        count = 0

        def distinct(*args):
            nonlocal count
            count += 1
            return frame(owner=f'synthetic-owner-hash-{count:010}')

        self.runtime.provider = distinct
        responses = []
        # Keep established streams quiet only for this admission test.
        with patch.object(s, 'CHECK_INTERVAL', 60):
            for _ in range(32):
                response = await self.get()
                self.assertEqual(response.status, 200)
                await event(response)
                responses.append(response)
            denied = await self.get()
            self.assertEqual(denied.status, 429)
            self.assertEqual(count, 32)
            self.assertEqual(self.runtime.connections, 32)
        for response in responses:
            response.close()

    async def test_client_disconnect_releases_owner_and_global_capacity(self):
        response = await self.get()
        await event(response)
        response.close()
        for _ in range(30):
            if not self.runtime.connections:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.runtime.connections, 0)
        self.assertFalse(self.runtime.owners)

    async def test_four_provider_calls_bound_even_if_cancelled(self):
        release = threading.Event()

        def blocked(*args):
            release.wait(2)
            return frame()

        runtime = s.Runtime(blocked)
        pending = [asyncio.create_task(runtime.frame(TOKEN)) for _ in range(4)]
        try:
            await asyncio.sleep(0.01)
            self.assertEqual(len(runtime.calls), 4)
            with self.assertRaises(s.StreamFailure):
                await runtime.frame(TOKEN)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            self.assertEqual(len(runtime.calls), 4)
        finally:
            release.set()
            await asyncio.gather(*runtime.calls)
        await asyncio.sleep(0)
        self.assertFalse(runtime.calls)

    async def test_oversized_update_closes_previously_valid_stream(self):
        response = await self.get()
        await event(response)
        self.value = frame(blob='x' * s.MAX_FRAME_BYTES)
        with self.assertRaises(ClientPayloadError):
            await asyncio.wait_for(response.read(), 0.5)
        self.assertEqual(self.runtime.connections, 0)

    async def test_json_notes_cannot_inject_sse_events(self):
        text = 'note\nevent: fake\nid: other\ndata: {}\n\n'
        data = s.encode_frame(frame(notes=text), 'snapshot')
        self.assertEqual(data.count(b'\n\n'), 1)
        self.assertEqual(data.count(b'\nevent:'), 0)
        self.assertNotIn(OWNER.encode(), data)

    async def test_exact_encoded_frame_boundary(self):
        overhead = len(s.encode_frame(frame(blob=''), 'snapshot'))
        exact = frame(blob='x' * (s.MAX_FRAME_BYTES - overhead))
        self.assertEqual(len(s.encode_frame(exact, 'snapshot')), s.MAX_FRAME_BYTES)
        with self.assertRaises(s.StreamFailure):
            s.encode_frame(frame(blob=exact['state']['blob'] + 'x'), 'snapshot')

    async def test_rate_limit_preserves_safe_reason_and_minute_retry_window(self):
        self.failure = TrackerError('rate_limited', TOKEN, 429, persist=True)
        response = await self.get()
        self.assertEqual(response.status, 429)
        self.assertEqual(response.headers['Retry-After'], '60')
        self.assertEqual(await response.json(), {'error': 'rate_limited'})
        self.assertNotIn(TOKEN, json.dumps(dict(response.headers)))

    async def test_enrollment_conflict_is_actionable_not_rate_limited(self):
        self.failure = TrackerError('enrollment_required_for_this_device', TOKEN, 409)
        response = await self.get()
        self.assertEqual(response.status, 409)
        self.assertEqual(await response.json(), {'error': 'enrollment_required_for_this_device'})
        self.assertNotIn('Retry-After', response.headers)

    async def test_allowlisted_reason_requires_matching_status(self):
        self.failure = TrackerError('rate_limited', TOKEN, 409)
        response = await self.get()
        self.assertEqual(response.status, 409)
        self.assertEqual(await response.json(), {'error': 'tracker_stream_unavailable'})
        self.assertNotIn('Retry-After', response.headers)

    async def test_non_retryable_activation_and_revocation_errors(self):
        for code, status in (('stream_not_activated', 503), ('invalid_token', 401),
                             ('insufficient_scope', 403), ('release_changed', 409)):
            with self.subTest(code=code):
                self.failure = TrackerError(code, TOKEN, status)
                response = await self.get()
                self.assertEqual(response.status, status)
                self.assertEqual(await response.json(), {'error': code})
                self.assertNotIn('Retry-After', response.headers)
                if status == 401:
                    self.assertIn('Bearer', response.headers['WWW-Authenticate'])

    async def test_capacity_errors_not_misreported_as_provider_rate_limit(self):
        with patch.object(s, 'MAX_CONNECTIONS', 0):
            response = await self.get()
            self.assertEqual(response.status, 429)
            self.assertEqual(await response.json(), {'error': 'stream_connection_limit'})
            self.assertEqual(response.headers['Retry-After'], '3')
        first, second = await self.get(), await self.get()
        await event(first)
        await event(second)
        response = await self.get()
        self.assertEqual(response.status, 429)
        self.assertEqual(await response.json(), {'error': 'stream_owner_connection_limit'})
        self.assertEqual(response.headers['Retry-After'], '3')
        first.close()
        second.close()

    async def test_provider_capacity_and_timeout_have_bounded_retry_hints(self):
        with patch.object(s, 'MAX_PROVIDER_CALLS', 0):
            response = await self.get()
            self.assertEqual(response.status, 503)
            self.assertEqual(await response.json(), {'error': 'stream_provider_busy'})
            self.assertEqual(response.headers['Retry-After'], '3')
        release = threading.Event()

        def blocked(*args):
            release.wait(2)
            return frame()

        self.runtime.provider = blocked
        try:
            with patch.object(s, 'PROVIDER_TIMEOUT', 0.02):
                response = await self.get()
            self.assertEqual(response.status, 503)
            self.assertEqual(await response.json(), {'error': 'stream_provider_timeout'})
            self.assertEqual(response.headers['Retry-After'], '3')
            self.assertEqual(len(self.runtime.calls), 1)
        finally:
            release.set()
            await asyncio.gather(*self.runtime.calls)


if __name__ == '__main__':
    unittest.main()
