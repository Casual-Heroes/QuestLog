"""Real local HTTP/WSGI transport; synthetic auth/work, not deployed mTLS proof."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
from socketserver import ThreadingMixIn
from threading import Event, Thread, Semaphore
import time
from unittest import TestCase
from unittest.mock import patch
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

from . import research_wsgi as transport
from .protocol import Denied


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class BoundedServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self.slots = Semaphore(2)
        super().__init__(*args, **kwargs)

    def process_request_thread(self, request, address):
        with self.slots:
            super().process_request_thread(request, address)


@contextmanager
def listener(app):
    server = make_server('127.0.0.1', 0, app, server_class=BoundedServer,
                         handler_class=QuietHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown(); server.server_close(); thread.join(2)


def post(port, operation, sid):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        body = json.dumps({'authorization': {}, 'request': {'session_id': sid}})
        connection.request('POST', transport.broker.ROOT+operation+'/', body,
                           {'Content-Type': 'application/json'})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


class ReservedControlTransportTests(TestCase):
    def test_end_responds_while_both_execute_workers_busy_and_no_late_result(self):
        started = [Event(), Event()]; release = Event(); ended = Event()

        @contextmanager
        def db():
            yield None

        def execute(authorization, request):
            started[int(request['session_id'])].set()
            if not release.wait(3):
                raise RuntimeError('fixture timeout')
            if request['session_id'] == '0' and ended.is_set():
                raise Denied('authorization_changed', 403)
            return {'private': 'must not escape after cancellation'}

        def end(*args):
            ended.set()
            return {'status': 'ended'}

        with patch.object(transport, 'verify_workload'), patch.object(transport, 'session', db), \
                patch.object(transport.service, 'rate'), \
                patch.object(transport.broker, 'authorize', return_value=(1, {'grant_id': 'synthetic'})), \
                patch.object(transport.broker, 'execute', side_effect=execute), \
                patch.object(transport.broker, 'end', side_effect=end), \
                patch.object(transport.broker, 'ready', return_value=False), \
                listener(transport.application) as compute, \
                listener(transport.control_application) as control, \
                ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(post, compute, 'execute', str(i)) for i in range(2)]
            try:
                self.assertTrue(all(event.wait(2) for event in started))
                before = time.monotonic()
                self.assertEqual(post(control, 'end', '0'), (200, {'status': 'ended'}))
                self.assertLess(time.monotonic()-before, 1)
            finally:
                release.set()
            status, response = futures[0].result(timeout=3)
            self.assertEqual(status, 403)
            self.assertEqual(response['error'], 'authorization_changed')
            self.assertNotIn('private', response)
            # Ending one actor's session must not cancel another actor's work.
            self.assertEqual(futures[1].result(timeout=3)[0], 200)

    def test_deployment_reserves_distinct_control_socket(self):
        root = Path(__file__).resolve().parents[2] / 'deploy/alfador-ai'
        nginx = (root/'research.nginx.conf').read_text()
        for operation in ('session-request', 'session-status', 'end'):
            block = nginx.split('location = '+transport.broker.ROOT+operation+'/ {', 1)[1].split('location =', 1)[0]
            self.assertIn('proxy_pass http://unix:/run/questlog-ai-research-control/control.sock;', block)
        block = nginx.split('location = '+transport.broker.ROOT+'execute/ {', 1)[1].split('location =', 1)[0]
        self.assertIn('proxy_pass http://unix:/run/questlog-ai-research/research.sock;', block)
