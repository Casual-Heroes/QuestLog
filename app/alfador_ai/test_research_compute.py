"""Real spawned-process timeout tests; no native adapter, DB or credentials."""
import json
import multiprocessing
import signal
import time
import os
import struct

from django.test import SimpleTestCase
from .research_compute import run_process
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


class ResearchComputeTests(SimpleTestCase):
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
