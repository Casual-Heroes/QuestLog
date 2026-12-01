"""Build a reviewable patch for the exact uploaded controller; never install it.

Usage: python build_controller_patch.py /path/to/cc_controller_service.py
Outputs a unified diff on stdout. Normalizes CRLF only; other drift fails closed.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
from pathlib import Path
import sys

REVIEWED_SOURCE_SHA256 = 'a26b036abe7b1a0dc04af84f1154803d616f701b7251fef8de9ab55ab3c3de49'

METHODS = '''    async def _capture_recording_voice(self, command, version, wake_authorized):
        def allowed():
            return (self.remote_core is None and self.version == version and not self.muted
                    and (self.mode == 'ACTIVE' or (self.mode == 'WAKE_ONLY' and wake_authorized)))

        try:
            result = await self.recording_capture.capture(command, authorized=allowed)
        except asyncio.CancelledError:
            raise
        except Exception:
            # No exception text, URLs, transcripts, payloads or credentials.
            log.error('CreatorOS recording capture failed locally')
            return
        log.info('CreatorOS recording capture result: code=%s uncertain=%s', result.code, result.uncertain)
        if allowed():
            await self.send({'type': 'RECORDING_CAPTURE_RESULT', 'result': result.public()})

    async def close_recording_capture(self):
        task = self.recording_capture_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.recording_capture.close()

'''

VOICE_HOOK = '''        recording_command = parse_recording_voice(text)
        if self.remote_core is None and recording_command is not None:
            if self.recording_capture_task is not None and not self.recording_capture_task.done():
                await self.send({'type': 'RECORDING_CAPTURE_RESULT',
                                 'result': {'code': 'busy', 'uncertain': False}})
                return
            self.recording_capture_task = asyncio.create_task(
                self._capture_recording_voice(recording_command, self.version, wake_authorized)
            )
            return

'''


def rewrite(source):
    source = source.replace('\r\n', '\n')
    if hashlib.sha256(source.encode('utf-8')).hexdigest() != REVIEWED_SOURCE_SHA256:
        raise ValueError('Controller differs from the reviewed upload; do not apply this patch blindly.')
    edits = [
        ('from alfador_remote_client import RemoteCoreClient\n',
         'from alfador_remote_client import RemoteCoreClient\nfrom creatoros_recording import RecordingCaptureClient, parse_recording_voice\n'),
        ("        self.mode = 'WAKE_ONLY'  # Start silent until addressed by name\n",
         "        self.mode = 'WAKE_ONLY'  # Start silent until addressed by name\n"
         '        self.recording_capture = RecordingCaptureClient.from_environment()\n'
         '        self.recording_capture_task = None\n'),
        ('    async def set_mode(self, mode: str):', METHODS + '    async def set_mode(self, mode: str):'),
        ('        clip_command = text.casefold().strip(" ,.!?") in MELD_CLIP_PHRASES',
         VOICE_HOOK + '        clip_command = text.casefold().strip(" ,.!?") in MELD_CLIP_PHRASES'),
        ('        await controller.steam.stop()', '        await controller.close_recording_capture()\n        await controller.steam.stop()'),
    ]
    for old, new in edits:
        if source.count(old) != 1:
            raise ValueError('A reviewed integration anchor is absent or ambiguous.')
        source = source.replace(old, new, 1)
    compile(source, 'cc_controller_service.py', 'exec')  # Syntax only; no imports or execution.
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--candidate-output', type=Path,
                        help='Optionally create a NEW candidate file; refuses to overwrite any existing path.')
    args = parser.parse_args()
    source = args.source.read_text(encoding='utf-8')
    try:
        revised = rewrite(source)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if args.candidate_output:
        try:
            with args.candidate_output.open('x', encoding='utf-8', newline='\n') as output:
                output.write(revised)
        except FileExistsError:
            raise SystemExit('Candidate output exists; refusing to overwrite it.') from None
    sys.stdout.write(''.join(difflib.unified_diff(source.splitlines(True), revised.splitlines(True),
        fromfile='a/cc_controller_service.py', tofile='b/cc_controller_service.py')))


if __name__ == '__main__':
    main()
