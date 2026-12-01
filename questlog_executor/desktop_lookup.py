"""One fixed Desktop check, outside the model's command interface."""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import UUID

from .state import Halt, file_sha, regular

TRANSPORT = 'desktop-reforged-lookup-v1'
CHECK = 'desktop-reforged-public-lookup'
WORKER = 'dc35a511-4fd2-44a8-bc44-982e1ac947ff'
REQUIRED = frozenset({'binding', 'artifact', 'terminal', 'result', 'no_tools', CHECK})
FIELDS = {'transport', 'cwd', 'pins', 'timeout_seconds'}
PROBE = 'Invoke-QuestLogReforgedLookup.ps1'


def executable():
    return Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'


def validate(config, step):
    profile = config['profile']
    if (os.name != 'nt' or set(step) != FIELDS or step['transport'] != TRANSPORT
            or profile['worker_id'] != WORKER or profile['team'] != 'desktop'
            or Path(step['cwd']).resolve() != Path(profile['worktree']).resolve()
            or step['timeout_seconds'] != 100):
        raise Halt('fixed_desktop_lookup_required')
    probe = Path(config['runtime_dir']) / 'desktop-lookup' / PROBE
    expected = {str(executable()), str(probe)}
    if set(step['pins']) != expected or config['runtime_manifest'].get(str(probe)) != step['pins'][str(probe)]:
        raise Halt('exact_desktop_lookup_pins_required')
    for name, pin in step['pins'].items():
        if file_sha(regular(name)) != pin:
            raise Halt('desktop_lookup_pin_changed')
    return probe


def authorize(task):
    if (task['worker_id'] != WORKER or task['team'] != 'desktop' or task['action'] != 'test'
            or len(task['checks']) != len(REQUIRED) or set(task['checks']) != REQUIRED
            or task.get('approval_revision') is None
            or (task.get('approval_expires_at') or 0) <= time.time()):
        raise Halt('exact_desktop_lookup_approval_required')


def public_result(raw):
    if len(raw.encode()) > 4096:
        raise Halt('invalid_desktop_lookup_result')
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError
        if value['schema'] != 'questlog.desktop-reforged-lookup.v1':
            raise ValueError
        probe_id = str(UUID(value['probe_id']))
        if value['result'] == 'blocked':
            code = value.get('code')
            if code in ('chat_not_ready', 'chat_not_idle_or_user_draft_present', 'one_existing_detached_chat_required',
                        'chat_send_not_ready', 'chat_draft_changed_before_send', 'chat_draft_not_reflected',
                        'chat_send_disabled', 'chat_left_ready_before_send', 'chat_composer_not_editable', 'chat_user_draft_present',
                        'chat_composer_cannot_focus', 'chat_composer_focus_unverified',
                        'matching_recent_request_requires_reconciliation', 'new_public_reply_missing_or_unverified',
                        'public_answer_not_verified'):
                raise Halt('desktop_lookup_' + code)
            raise Halt('native_desktop_lookup_blocked')
        if (value['result'] != 'user_interface_reply_verified' or value['submitted'] is not True
                or value['desktop_version'] != '1.0.71' or value['target'] != 'Reforged Greatsword'
                or value['expected_release'] != '2.3.8.1'):
            raise ValueError
        submitted, finished = (datetime.fromisoformat(value[key]) for key in ('submitted_utc', 'finished_utc'))
        if submitted.utcoffset() is None or finished.utcoffset() is None or not 0 <= (finished - submitted).total_seconds() <= 100:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise Halt('invalid_desktop_lookup_result') from None
    return {'probe_id':probe_id, 'desktop_version':'1.0.71', 'target':'Reforged Greatsword',
        'release_reported_in_reply':'2.3.8.1', 'submitted_utc':submitted.isoformat(), 'finished_utc':finished.isoformat(),
        'status':'user_interface_reply_verified', 'broker_correlation_required':True}


def execute(config, step, task, tick):
    probe = validate(config, step)
    authorize(task)
    tick()
    command = [str(executable()), '-NoLogo', '-NoProfile', '-NonInteractive', '-File', str(probe), '-RunLookup']
    env = {key:os.environ[key] for key in ('SystemRoot','TEMP','TMP') if key in os.environ}
    deadline = time.monotonic() + step['timeout_seconds']
    with subprocess.Popen(command, cwd=step['cwd'], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, encoding='utf-8', errors='replace') as process:
        try:
            while True:
                if time.monotonic() >= deadline:
                    raise Halt('desktop_lookup_timeout_reconcile_before_retry')
                try:
                    output, _ = process.communicate(timeout=.5)
                    break
                except subprocess.TimeoutExpired:
                    tick()
            return {'exitCode':process.returncode,'stdout':output,'stderr':''}
        finally:
            if process.poll() is None:
                process.kill()
