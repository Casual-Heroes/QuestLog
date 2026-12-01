"""Bounded, opt-in recording capture client. No model/provider dependencies.

Install beside cc_controller_service.py on the brain host only. QuestLog owns
authorization; this client cannot create, arm, edit, delete or extend a session.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
import re
import time
import uuid

import aiohttp

ORIGIN = 'https://questlog.casual-heroes.com'
ACTIVE_PATH = '/api/v1/creatoros/recordings/active/'
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{8,32}\Z', re.ASCII)
TOKEN = re.compile(r'qlp_[A-Za-z0-9_-]{20,200}\Z', re.ASCII)
ACTION_PATH = re.compile(r'/api/v1/creatoros/recordings/[A-Za-z0-9_-]{8,32}/actions/\Z', re.ASCII)
MAX_RESPONSE_BYTES = 16384
PHRASES = {
    'mark boss': {'action': 'boss_toggle'},
    'mark death': {'action': 'mark', 'category': 'death'},
    'mark item': {'action': 'mark', 'category': 'item'},
    'mark story': {'action': 'mark', 'category': 'story'},
    'mark funny': {'action': 'mark', 'category': 'funny'},
    'mark clip': {'action': 'mark', 'category': 'clip'},
    'mark discovery': {'action': 'mark', 'category': 'discovery'},
    'mark commentary': {'action': 'mark', 'category': 'commentary'},
    'start boss segment': {'action': 'segment_start', 'category': 'boss'},
    'stop boss segment': {'action': 'segment_stop', 'category': 'boss'},
    'start exploration segment': {'action': 'segment_start', 'category': 'exploration'},
    'stop exploration segment': {'action': 'segment_stop', 'category': 'exploration'},
    'start story segment': {'action': 'segment_start', 'category': 'story'},
    'stop story segment': {'action': 'segment_stop', 'category': 'story'},
}


def parse_recording_voice(text):
    if not isinstance(text, str) or len(text) > 100:
        return None
    # Exact fixed phrases only. Never interpret record text, names or model
    # arguments as a command language, URL, permission, or arbitrary payload.
    command = PHRASES.get(' '.join(text.casefold().split()).strip(' .!?'))
    return dict(command) if command is not None else None


@dataclass(frozen=True)
class CaptureResult:
    code: str
    uncertain: bool = False

    def public(self):
        return {'code': self.code, 'uncertain': self.uncertain}


class CaptureFailure(Exception):
    def __init__(self, code, status=None):
        super().__init__(code)  # Never include credentials, bodies or URLs.
        self.code, self.status = code, status


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


class RecordingCaptureClient:
    def __init__(self, *, enabled=False, token=''):
        self.enabled = enabled is True and isinstance(token, str) and TOKEN.fullmatch(token) is not None
        self._token = token if self.enabled else ''
        self._session = None
        self._lock = asyncio.Lock()
        self._suspended = False
        self._retry_after = 0.0

    @classmethod
    def from_environment(cls):
        return cls(enabled=os.getenv('CC_CREATOROS_RECORDING_ENABLED', '').strip().lower() in {'1', 'true', 'yes', 'on'},
                   token=os.getenv('CC_CREATOROS_CAPTURE_TOKEN', '').strip())

    async def close(self):
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def _request(self, method, path, payload=None, request_id=None):
        if not ((method == 'GET' and path == ACTIVE_PATH and payload is None)
                or (method == 'POST' and ACTION_PATH.fullmatch(path))):
            raise CaptureFailure('invalid_destination')
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=3, connect=1, sock_read=2),
                connector=aiohttp.TCPConnector(limit=1), trust_env=False,
                cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False)
        headers = {'Authorization': 'Bearer ' + self._token, 'Accept': 'application/json',
                   'Accept-Encoding': 'identity'}
        if method == 'POST':
            headers.update({'Idempotency-Key': request_id,
                            'X-QuestLog-Request-Timestamp': str(int(time.time()))})
        try:
            async with self._session.request(method, ORIGIN + path, headers=headers,
                    json=payload, allow_redirects=False, ssl=True) as response:
                if response.status != 200:
                    raise CaptureFailure('http_error', response.status)
                if response.headers.get('Content-Encoding', 'identity') != 'identity':
                    raise CaptureFailure('invalid_response')
                if response.content_type != 'application/json':
                    raise CaptureFailure('invalid_response')
                body = bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise CaptureFailure('invalid_response')
                try:
                    result = json.loads(body, object_pairs_hook=_unique_object,
                        parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                except (ValueError, UnicodeError, RecursionError):
                    raise CaptureFailure('invalid_response') from None
                if not isinstance(result, dict):
                    raise CaptureFailure('invalid_response')
                return result
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise CaptureFailure('transport_error') from None

    async def capture(self, command, *, authorized):
        # Only controller-owned fixed commands are accepted. Do not expose this
        # method as a model tool or pass caller-selected endpoint paths to it.
        if not self.enabled:
            return CaptureResult('disabled')
        if not isinstance(command, dict) or command not in PHRASES.values():
            return CaptureResult('invalid_command')
        command = dict(command)
        if self._suspended:
            return CaptureResult('authorization_stopped')
        if time.monotonic() < self._retry_after:
            return CaptureResult('cooldown')
        if self._lock.locked():
            return CaptureResult('busy')  # No queue of stale user intent.
        posted = False
        ambiguous = False
        try:
            async with self._lock:
                async with asyncio.timeout(8):
                    if authorized() is not True:
                        return CaptureResult('local_permission_denied')
                    data = await self._request('GET', ACTIVE_PATH)
                    if data.get('schema') != 'creatoros.recording.v1':
                        raise CaptureFailure('invalid_response')
                    session = data.get('session')
                    if session is None:
                        return CaptureResult('no_active_recording')
                    if not isinstance(session, dict):
                        raise CaptureFailure('invalid_response')
                    session_id, revision = session.get('id'), session.get('revision')
                    if (not isinstance(session_id, str) or not IDENTIFIER.fullmatch(session_id)
                            or type(revision) is not int or revision < 1):
                        raise CaptureFailure('invalid_response')
                    if session.get('status') != 'recording' or session.get('controls_armed') is not True:
                        return CaptureResult('not_armed')
                    contract = data.get('write_contract')
                    if not isinstance(contract, dict) or contract.get('expected_revision') != 'required':
                        return CaptureResult('incompatible_contract')
                    body = {**command, 'expected_revision': revision}
                    key = uuid.uuid4().hex
                    path = f'/api/v1/creatoros/recordings/{session_id}/actions/'
                    for attempt in range(2):
                        if authorized() is not True:
                            return CaptureResult('local_permission_denied', ambiguous)
                        posted = True
                        try:
                            receipt = await self._request('POST', path, body, key)
                            break
                        except CaptureFailure as exc:
                            if exc.code != 'transport_error' or attempt:
                                raise
                            ambiguous = True
                            # Same session, revision, body and key; no rediscovery
                            # or automatic retargeting after a transport failure.
                    result = receipt.get('session')
                    if (not isinstance(result, dict) or result.get('id') != session_id
                            or type(result.get('revision')) is not int or result['revision'] <= revision
                            or result.get('status') not in ('recording', 'paused', 'ended')):
                        raise CaptureFailure('invalid_response')
                    return CaptureResult('saved')
        except (CaptureFailure, asyncio.TimeoutError) as exc:
            status = getattr(exc, 'status', None)
            if status in (401, 403):
                self._suspended = True
                return CaptureResult('authorization_stopped', ambiguous)
            self._retry_after = time.monotonic() + (60 if status == 429 else 5)
            if status == 409:
                return CaptureResult('state_conflict', ambiguous)
            return CaptureResult('outcome_unknown' if posted else 'unavailable', posted)

