"""Killable per-call computation; caller chooses no executable/module/function."""
import ctypes
from importlib import import_module
import json
import multiprocessing
import os
import signal
import time
import selectors
import struct

from .protocol import Denied


def _native_worker(pipe, parent_pid, owner, row, operation, arguments):
    try:
        # Linux parent-death binding prevents orphan work if Gunicorn kills the
        # request worker. Verify after prctl to close the fork/spawn race.
        if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL) != 0 or os.getppid() != parent_pid:
            return
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
        import django
        django.setup()
        from app.alfador_tracker.database import session
        from app.corvus_gateway.game_services import portable
        from app.corvus_gateway.build_analysis import BuildAnalysisError
        from . import research_adapters as adapters
        # The deployed Python runtime can sit under /srv, which the game-data
        # guard protects. Load the fixed standard-library module before the guard.
        import_module('sqlite3')
        try:
            with session() as db:
                from .research_pins import install_worker_guard, public_lookup
                install_worker_guard(db, row['game'], lookup=public_lookup(row['game'], row.get('mode'), operation))
                data = adapters.output(portable(adapters.execute(db, owner, row, operation, arguments)))
            result = {'ok': True, 'data': data}
        except (Denied, BuildAnalysisError) as exc:
            result = {'ok': False, 'code': exc.code, 'status': exc.status}
        except Exception:
            result = {'ok': False, 'code': 'research_adapter_unavailable', 'status': 503}
        content = json.dumps(result, default=str, allow_nan=False, separators=(',', ':')).encode()
        if len(content) > 512*1024:
            content = b'{"ok":false,"code":"response_too_large_select_field","status":413}'
        pipe.send_bytes(content)
    except Exception:
        try:
            pipe.send_bytes(b'{"ok":false,"code":"research_adapter_unavailable","status":503}')
        except Exception:
            pass
    finally:
        pipe.close()


def run_process(target, args, timeout):
    """Internal testable runner. Production target is always _native_worker."""
    context = multiprocessing.get_context('spawn')
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=target, args=(send, os.getpid(), *args), daemon=True)
    deadline = time.monotonic()+timeout
    try:
        process.start(); send.close()
        # Read the bounded Connection frame ourselves with nonblocking I/O.
        # poll()+recv_bytes() is not sufficient: recv_bytes blocks indefinitely
        # if a sender writes a length header and stalls halfway through its body.
        os.set_blocking(receive.fileno(), False)
        content = bytearray(); expected = None
        with selectors.DefaultSelector() as selector:
            selector.register(receive.fileno(), selectors.EVENT_READ)
            while expected is None or len(content) < expected+4:
                remaining = deadline-time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise Denied('calculation_timeout', 503)
                try:
                    chunk = os.read(receive.fileno(), 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    raise EOFError()
                content.extend(chunk)
                if expected is None and len(content) >= 4:
                    expected = struct.unpack('!i', content[:4])[0]
                    if not 0 < expected <= 512*1024+4096:
                        raise ValueError()
                if len(content) > 512*1024+4100:
                    raise ValueError()
        if len(content) != expected+4 or time.monotonic() >= deadline:
            raise Denied('calculation_timeout', 503)
        content = content[4:]
        result = json.loads(content)
        if not isinstance(result, dict) or result.get('ok') is not True:
            raise Denied(result.get('code', 'research_adapter_unavailable'), result.get('status', 503))
        return result['data']
    except Denied:
        raise
    except (OSError, EOFError, ValueError, KeyError):
        raise Denied('research_adapter_unavailable', 503) from None
    finally:
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=1)
            if process.is_alive():
                process.kill(); process.join(timeout=1)
            if process.is_alive():
                # Do not report success or early-reusable capacity.
                raise Denied('worker_termination_unconfirmed', 503)
            process.close()
        receive.close(); send.close()


def compute(owner, row, operation, arguments, timeout):
    return run_process(_native_worker, (owner, row, operation, arguments), timeout)
