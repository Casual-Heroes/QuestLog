"""Syntax/AST-only integration tests; do not import or start the full controller."""
import ast
import asyncio
import os
from pathlib import Path
import re
import sys
import time
import unittest
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from build_controller_patch import rewrite
from creatoros_recording import CaptureResult, parse_recording_voice


class ControllerPatchTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        source_path = os.getenv('ALFADOR_REVIEW_CONTROLLER_SOURCE', '')
        if not source_path:
            raise unittest.SkipTest('Set ALFADOR_REVIEW_CONTROLLER_SOURCE to test the exact reviewed controller file.')
        cls.source = Path(source_path).read_text(encoding='utf-8')
        cls.revised = rewrite(cls.source)

    def controller(self):
        node = next(n for n in ast.parse(self.revised).body if isinstance(n, ast.ClassDef) and n.name == 'Controller')
        selected = [n for n in node.body if isinstance(n, ast.AsyncFunctionDef)
                    and n.name in {'on_transcript', '_capture_recording_voice', 'close_recording_capture'}]
        module = ast.Module(body=[ast.ClassDef(name='Harness', bases=[], keywords=[], body=selected, decorator_list=[])], type_ignores=[])
        namespace = {'asyncio': asyncio, 're': re, 'time': time, 'MAX_INPUT_CHARS': 4096,
            'COMPANION_NAME': 'Alfador', 'WAKE_WORD': re.compile(r'\balfador\b', re.I),
            'WAKE_CONVERSATION_SECONDS': 60, 'parse_recording_voice': parse_recording_voice,
            'log': Mock(), 'MELD_CLIP_PHRASES': {'clip that'}, 'MELD_VOICE_CLIP_ENABLED': True}
        exec(compile(ast.fix_missing_locations(module), 'controller-test-harness', 'exec'), namespace)
        c = namespace['Harness']()
        c.mode, c.muted, c.version, c.wake_until = 'ACTIVE', False, 1, 0
        c.remote_core, c.recording_capture_task = None, None
        c.recording_capture = Mock()
        c.recording_capture.capture = AsyncMock(return_value=CaptureResult('saved'))
        c.recording_capture.close = AsyncMock()
        c.send = AsyncMock()
        c.interrupt_playback_for_speech = AsyncMock(side_effect=RuntimeError('existing pipeline continues'))
        return c

    async def test_exact_reviewed_source_and_syntax(self):
        compile(self.revised, 'candidate-controller', 'exec')
        with self.assertRaises(ValueError):
            rewrite(self.source + '\n# unreviewed drift\n')

    async def test_manual_voice_routes_before_model(self):
        c = self.controller()
        await c.on_transcript('mark funny')
        await c.recording_capture_task
        command = c.recording_capture.capture.await_args.args[0]
        self.assertEqual(command, {'action': 'mark', 'category': 'funny'})
        self.assertTrue(c.recording_capture.capture.await_args.kwargs['authorized']())
        c.interrupt_playback_for_speech.assert_not_awaited()

    async def test_mute_standby_off_and_unwoken_ignore_speech(self):
        for mode, muted in (('ACTIVE', True), ('STANDBY', False), ('OFF', False), ('WAKE_ONLY', False)):
            c = self.controller()
            c.mode, c.muted = mode, muted
            await c.on_transcript('mark funny')
            self.assertIsNone(c.recording_capture_task)
            c.recording_capture.capture.assert_not_awaited()

    async def test_remote_body_does_not_capture_locally(self):
        c = self.controller()
        c.remote_core = object()
        with self.assertRaisesRegex(RuntimeError, 'existing pipeline continues'):
            await c.on_transcript('mark funny')
        c.recording_capture.capture.assert_not_awaited()
        self.assertIsNone(c.recording_capture_task)

    async def test_wake_authorized_and_version_changes_fail_closed(self):
        c = self.controller()
        c.mode = 'WAKE_ONLY'
        await c.on_transcript('Alfador mark funny')
        await c.recording_capture_task
        allowed = c.recording_capture.capture.await_args.kwargs['authorized']
        self.assertTrue(allowed())
        c.version += 1
        self.assertFalse(allowed())
        c.muted = True
        self.assertFalse(allowed())

    async def test_shutdown_closes_http_client(self):
        c = self.controller()
        await c.close_recording_capture()
        c.recording_capture.close.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
