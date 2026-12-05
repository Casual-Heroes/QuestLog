"""Real spawned-process timeout tests; no native adapter, DB or credentials."""
import json
import multiprocessing
import signal
import time
import os
import struct
import sys
from contextlib import nullcontext
from importlib import import_module
from unittest.mock import patch

from django.test import SimpleTestCase
from .research_compute import _native_worker, run_process
from .protocol import Denied


def _quick(pipe, parent):
    pipe.send_bytes(b'{"ok":true,"data":{"done":true}}'); pipe.close()


def _slow(pipe, parent):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)


def _oversized(pipe, parent):
    try:
        pipe.send_bytes(b'x'*(2*1024*1024))
    except (BrokenPipeError, ConnectionResetError):
        pass


def _partial_frame(pipe, parent):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.write(pipe.fileno(), struct.pack('!i', 100)+b'{')
    time.sleep(60)


def _cold_sqlite_worker(pipe, parent):
    import django
    from app.alfador_tracker import database
    from . import research_adapters, research_pins

    import_module('app.corvus_gateway.game_services')
    for module_name in tuple(sys.modules):
        if module_name == 'sqlite3' or module_name.startswith('sqlite3.'):
            del sys.modules[module_name]

    def install_guard(_db, _game, *, lookup):
        if 'sqlite3' not in sys.modules or not lookup:
            raise Denied('unverified_native_dependency', 503)
        sys.addaudithook(guard)

    def guard(event, arguments):
        if event == 'open' and arguments[0] == '/srv/ch-webserver/app/unpinned-test-catalog.json':
            raise Denied('unverified_native_dependency', 503)

    def execute(*_args):
        import sqlite3

        try:
            sys.audit('open', '/srv/ch-webserver/app/unpinned-test-catalog.json', 'r', 0)
        except Denied:
            return {'sqlite_ready': bool(sqlite3.sqlite_version), 'guard_active': True}
        raise AssertionError('Unpinned catalog was allowed')

    with (patch.object(django, 'setup'), patch.object(database, 'session', return_value=nullcontext(None)),
          patch.object(research_pins, 'install_worker_guard', side_effect=install_guard),
          patch.object(research_adapters, 'execute', side_effect=execute)):
        _native_worker(pipe, parent, 1, {'game': 'err', 'mode': 'public'}, 'search', {})


class ResearchComputeTests(SimpleTestCase):
    def test_cold_sqlite_load_precedes_worker_guard(self):
        self.assertEqual(
            run_process(_cold_sqlite_worker, (), 10),
            {'sqlite_ready': True, 'guard_active': True},
        )

    def test_real_process_success_and_cleanup(self):
        before = {p.pid for p in multiprocessing.active_children()}
        self.assertEqual(run_process(_quick, (), 5), {'done': True})
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_timeout_kills_work_before_releasing_capacity(self):
        before = {p.pid for p in multiprocessing.active_children()}; start = time.monotonic()
        with self.assertRaises(Denied) as result:
            run_process(_slow, (), 1)
        self.assertEqual(result.exception.code, 'calculation_timeout')
        self.assertLess(time.monotonic()-start, 4)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_oversized_pipe_reply_is_rejected_and_worker_terminated(self):
        with self.assertRaises(Denied):
            run_process(_oversized, (), 5)

    def test_deadline_covers_partial_message_header_and_stalled_payload(self):
        before = {p.pid for p in multiprocessing.active_children()}; start = time.monotonic()
        with self.assertRaises(Denied) as result:
            run_process(_partial_frame, (), 1)
        self.assertEqual(result.exception.code, 'calculation_timeout')
        self.assertLess(time.monotonic()-start, 4)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)
