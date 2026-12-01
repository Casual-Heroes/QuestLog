"""Source-only native Tracker SSE sidecar; no Gunicorn route or activation.

Run explicitly with ``python -m app.alfador_tracker.gameplay_stream`` only after
operator review. The synchronous provider owns authorization and all clocks.
"""
import asyncio
import json
import re

from aiohttp import web

from .protocol import TrackerError

PREFIX = '/api/v1/alfador-tracker/gameplay/stream/'
SOCKET = '/run/questlog-tracker/tracker.sock'
MAX_FRAME_BYTES = 128 * 1024
MAX_CONNECTIONS = 32
MAX_OWNER_CONNECTIONS = 2
MAX_PROVIDER_CALLS = 4
CHECK_INTERVAL = 0.5
PROVIDER_TIMEOUT = 0.4
WRITE_TIMEOUT = 3.0
REVISION = re.compile(r'[0-9a-f]{64}', re.ASCII)
JOURNEY = re.compile(r'[A-Za-z0-9_-]{22,80}', re.ASCII)
VERSION = re.compile(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})', re.ASCII)
TOKEN = re.compile(r'Bearer (qata_[A-Za-z0-9_-]{43})', re.ASCII)
HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
           'X-Content-Type-Options': 'nosniff', 'X-Accel-Buffering': 'no'}
RUNTIME = web.AppKey('tracker_stream_runtime', object)
# Only these fixed provider codes may cross the transport boundary. Never echo
# provider messages, arbitrary codes, exception text or authentication context.
PROVIDER_ERRORS = {
    'invalid_token': 401, 'insufficient_scope': 403, 'not_found': 404,
    'enrollment_required_for_this_device': 409, 'revision_conflict': 409,
    'binding_context_changed': 409, 'release_changed': 409,
    'journey_ineligible': 409, 'explicit_resume_required': 409,
    'tracker_not_armed': 409, 'gameplay_disabled': 403,
    'unsupported_version': 426, 'rate_limited': 429,
    'stream_not_activated': 503,
}


def production_provider(raw_token, app_version, protocol, journey_id, after_revision):
    # Lazy fixed import, never caller-selected modules or URLs. Import errors
    # fail closed. Thread-local database cleanup belongs to this sync provider.
    from .gameplay import stream_frame
    return stream_frame(raw_token, app_version, protocol, journey_id, after_revision)


class StreamFailure(Exception):
    def __init__(self, status=503, code='tracker_stream_unavailable', retry_after=None):
        self.status = status
        self.code = code
        self.retry_after = retry_after


def failure_response(error):
    headers = dict(HEADERS)
    if error.retry_after is not None:
        headers['Retry-After'] = str(error.retry_after)
    if error.status == 401:
        headers['WWW-Authenticate'] = 'Bearer realm="alfador-tracker", error="invalid_token"'
    return web.json_response({'error': error.code}, status=error.status, headers=headers)


class Runtime:
    def __init__(self, provider):
        self.provider = provider
        self.connections = 0
        self.owners = {}
        self.calls = set()

    async def frame(self, *args):
        # No semaphore wait queue. Timed-out threads retain their slot until
        # genuinely finished; cancellation must never make concurrency unbounded.
        if len(self.calls) >= MAX_PROVIDER_CALLS:
            raise StreamFailure(503, 'stream_provider_busy', 3)
        task = asyncio.create_task(asyncio.to_thread(self.provider, *args))
        self.calls.add(task)

        def finished(done):
            self.calls.discard(done)
            if not done.cancelled():
                done.exception()  # Retrieve, never log provider messages/tokens.

        task.add_done_callback(finished)
        try:
            result = await asyncio.wait_for(asyncio.shield(task), PROVIDER_TIMEOUT)
        except TrackerError as error:
            status = error.status if error.status in (400, 401, 403, 404, 409, 426, 429) else 503
            code = error.code if PROVIDER_ERRORS.get(error.code) == status else 'tracker_stream_unavailable'
            # The provider's rate window is 60 seconds. Do not turn every 409
            # into a retry hint, nor expose private provider error messages.
            retry = 60 if status == 429 else 3 if status == 503 and code != 'stream_not_activated' else None
            raise StreamFailure(status, code, retry) from None
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            raise StreamFailure(503, 'stream_provider_timeout', 3) from None
        except Exception:
            raise StreamFailure(503, retry_after=3) from None
        if (not isinstance(result, dict) or set(result) != {'revision', 'state', 'owner_key'}
                or not isinstance(result['revision'], str)
                or not REVISION.fullmatch(result['revision'])
                or not isinstance(result['state'], dict)
                or not isinstance(result['owner_key'], str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{22,128}', result['owner_key'], re.ASCII)):
            raise StreamFailure()
        return result


def encode_frame(frame, event):
    # Explicit projection: owner_key and provider diagnostic fields never leave.
    try:
        payload = json.dumps({'revision': frame['revision'], 'state': frame['state']},
                             ensure_ascii=True, allow_nan=False, separators=(',', ':'))
        data = f"event: {event}\nid: {frame['revision']}\ndata: {payload}\n\n".encode('ascii')
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise StreamFailure() from None
    if len(data) > MAX_FRAME_BYTES:
        raise StreamFailure()
    return data


def credentials(request):
    # Native-only. Reject even empty cookie/Origin/query, duplicate security
    # headers and caller-supplied owner selectors before invoking the provider.
    forbidden = {'cookie', 'origin', 'owner', 'owner-id', 'user-id',
                 'x-user-id', 'x-questlog-user', 'x-actor-id'}
    for name in request.headers:
        lower = name.lower()
        if lower in forbidden or 'owner' in lower or lower.startswith('x-steam'):
            raise StreamFailure(400)
    if '?' in request.raw_path or request.content_length or request.headers.get('Transfer-Encoding'):
        raise StreamFailure(400)
    for name in ('Authorization', 'X-App-Version', 'X-QuestLog-Protocol', 'Last-Event-ID'):
        if len(request.headers.getall(name, [])) > 1:
            raise StreamFailure(400)
    match = TOKEN.fullmatch(request.headers.get('Authorization', ''))
    if not match:
        raise StreamFailure(401)
    version = request.headers.get('X-App-Version', '')
    protocol = request.headers.get('X-QuestLog-Protocol', '')
    if not VERSION.fullmatch(version) or protocol != '1':
        raise StreamFailure(426)
    journey = request.match_info['journey_id']
    if not JOURNEY.fullmatch(journey):
        raise StreamFailure(404)
    after = request.headers.get('Last-Event-ID')
    if after is not None and not REVISION.fullmatch(after):
        raise StreamFailure(400)
    return match.group(1), version, protocol, journey, after


def offer(queue, data):
    # One pending, latest frame only. No unbounded event/history replay buffer.
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(data)


async def produce(runtime, args, initial, queue):
    previous = initial['revision']
    while True:
        await asyncio.sleep(CHECK_INTERVAL)
        frame = await runtime.frame(*args[:4], previous)
        if frame['owner_key'] != initial['owner_key']:
            raise StreamFailure(403)
        event = 'revision' if frame['revision'] != previous else 'tick'
        offer(queue, encode_frame(frame, event))
        previous = frame['revision']


async def consume(response, queue):
    while True:
        data = await queue.get()
        await asyncio.wait_for(response.write(data), WRITE_TIMEOUT)


async def stream(request):
    runtime = request.app[RUNTIME]
    reserved = False
    owner = None
    response = None
    tasks = []
    try:
        args = credentials(request)
        if runtime.connections >= MAX_CONNECTIONS:
            raise StreamFailure(429, 'stream_connection_limit', 3)
        runtime.connections += 1
        reserved = True
        initial = await runtime.frame(*args)
        owner = initial['owner_key']
        if runtime.owners.get(owner, 0) >= MAX_OWNER_CONNECTIONS:
            owner = None
            raise StreamFailure(429, 'stream_owner_connection_limit', 3)
        runtime.owners[owner] = runtime.owners.get(owner, 0) + 1
        data = encode_frame(initial, 'resync' if args[4] is not None else 'snapshot')
        response = web.StreamResponse(headers={**HEADERS, 'Content-Type': 'text/event-stream; charset=utf-8'})
        if request.transport is not None:
            request.transport.set_write_buffer_limits(high=16384, low=4096)
        await response.prepare(request)
        queue = asyncio.Queue(maxsize=1)
        offer(queue, data)
        tasks = [asyncio.create_task(produce(runtime, args, initial, queue)),
                 asyncio.create_task(consume(response, queue))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        # Deliberately do not serialize/log exceptions after SSE headers. A
        # revoked/failed stream ends; reconnect must reauthorize and resnapshot.
    except StreamFailure as error:
        if response is None:
            return failure_response(error)
    except asyncio.CancelledError:
        raise
    except Exception:
        if response is None:
            return failure_response(StreamFailure(503, retry_after=3))
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if owner is not None:
            runtime.owners[owner] -= 1
            if not runtime.owners[owner]:
                del runtime.owners[owner]
        if reserved:
            runtime.connections -= 1
        if response is not None and request.transport is not None:
            request.transport.close()
    return response


def create_app(provider=production_provider):
    @web.middleware
    async def private_errors(request, handler):
        try:
            return await handler(request)
        except web.HTTPException as error:
            return web.json_response({'error': 'tracker_stream_unavailable'}, status=error.status, headers=HEADERS)

    app = web.Application(client_max_size=1024, middlewares=[private_errors], handler_args={'handler_cancellation': True})
    app[RUNTIME] = Runtime(provider)
    app.router.add_get(PREFIX + '{journey_id}/', stream, allow_head=False)
    return app


def main():
    import django
    # Use the approved deployment environment; no alternate settings, socket,
    # provider or outbound destination is accepted from a client/CLI argument.
    django.setup()
    # Complete fixed public-data initialization before accepting sockets.
    # First-use regulation loading exceeds the 400ms authorized provider budget;
    # it is not a reason to relax per-request deadlines or authorization.
    from .enrollment import release
    for game in ('elden_ring', 'err'):
        release(game)
    web.run_app(create_app(), path=SOCKET, access_log=None, print=None,
                shutdown_timeout=3, backlog=32, max_line_size=2048, max_field_size=2048)


if __name__ == '__main__':
    main()
