"""One Windows host, three existing roles. Diagnose and return; never activate."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import socket
import sqlite3
import subprocess
import sys
import tempfile
import uuid

ROLES = {'dc35a511-4fd2-44a8-bc44-982e1ac947ff': 'desktop',
         'eae780be-d69d-49b8-91da-9d23d1a33e28': 'ffxiv',
         '520cc8a3-2977-42c7-a9fe-0b65c044bc9d': 'wow'}
DESTINATIONS = {'server_a': ('chcmty', '/home/fulldata/ServerHandoffs/inbox'),
                'server_b': ('alfador', '/home/ryven/ServerHandoffs/inbox')}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def inspect_config(path):
    c = json.loads(path.read_text(encoding='utf-8-sig'))
    worker = c.get('profile', {}).get('worker_id')
    if worker not in ROLES:
        return None
    root = Path(c['state_dir'])
    result = {'role': ROLES[worker], 'worker_id': worker, 'config_path': str(path),
              'config_sha256': sha(path), 'allowed_actions': c['profile']['allowed_actions'],
              'source_roots': c.get('source_roots'), 'required_checks': c.get('required_checks'),
              'declared_checks': sorted(c.get('checks', {})), 'runtime_dir': c['runtime_dir']}
    status = root / 'supervisor-status.json'
    if status.is_file() and not status.is_symlink():
        v = json.loads(status.read_text())
        result['supervisor'] = {k: v.get(k) for k in ['schema', 'state', 'reason']}
    journal = root / 'execution.sqlite3'
    if journal.is_file() and not journal.is_symlink():
        with sqlite3.connect(journal.resolve().as_uri() + '?mode=ro', uri=True) as db:
            row = db.execute("SELECT v FROM state WHERE k='active'").fetchone()
            v = json.loads(row[0]) if row else None
            result['active'] = {'task_id': v.get('task', {}).get('id'), 'phase': v.get('phase')} if v else None
    proof = Path(c['sandbox_proof'])
    if proof.is_file() and not proof.is_symlink():
        p = json.loads(proof.read_text())
        result['proof'] = {'sha256': sha(proof), 'status': p.get('status'),
                           'configuration_matches': p.get('configuration_sha256') == result['config_sha256'],
                           'checks': p.get('checks')}
    return result


def send(path, ssh_config, host, destination, transfer_timeout=30):
    if type(transfer_timeout) is not int or not 1<=transfer_timeout<=300:
        raise ValueError('bounded_transfer_timeout_required')
    suffix = uuid.uuid4().hex
    remote_temp = destination + '/.' + path.name + '.' + suffix + '.partial'
    options = ['-F', str(ssh_config), '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ConnectTimeout=8']
    subprocess.run(['scp', *options, str(path), host + ':' + remote_temp], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=transfer_timeout)
    # Fixed report destination, known UUID name, immutable hash-checked publish.
    code = """import hashlib,os,stat,sys
from pathlib import Path
p=Path(sys.argv[1]);d=Path(sys.argv[2]);expected=sys.argv[3]
fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
with os.fdopen(fd,'rb') as f:
 assert stat.S_ISREG(os.fstat(f.fileno()).st_mode)
 assert hashlib.sha256(f.read()).hexdigest()==expected
try:os.link(p,d)
except FileExistsError:
 assert not d.is_symlink() and hashlib.sha256(d.read_bytes()).hexdigest()==expected
p.unlink()
print(expected)
"""
    expected = sha(path)
    command = 'python3 -I -B -c ' + shlex.quote(code) + ' ' + ' '.join(
        shlex.quote(v) for v in [remote_temp, destination + '/' + path.name, expected])
    output = subprocess.check_output(['ssh', *options, host, command], stderr=subprocess.DEVNULL,
                                     timeout=30, text=True).strip()
    if output != expected:
        raise ValueError('remote_report_hash_mismatch')
    return {'artifact': path.name, 'sha256': expected, 'delivered': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare-only', action='store_true')
    a = parser.parse_args()
    if sys.platform != 'win32':
        raise RuntimeError('run_on_the_existing_windows_host')
    local = Path(os.environ['LOCALAPPDATA'])
    roots = [local / 'QuestLogNativePreparation', local / 'QuestLogNativeExecutor']
    configs = []
    skipped = []
    scanned = 0
    for root in roots:
        if not root.is_dir() or root.is_symlink():
            continue
        for directory, children, files in os.walk(root, followlinks=False):
            scanned += 1
            if scanned > 5000:
                raise RuntimeError('configuration_scan_limit')
            children[:] = [n for n in children if n.lower() not in
                           {'state', 'private', 'keys', '.git', 'node_modules', 'runtime', 'artifacts'}
                           and not (Path(directory) / n).is_symlink()]
            if 'config.json' not in files:
                continue
            p = Path(directory) / 'config.json'
            if p.is_symlink():
                continue
            try:
                value = inspect_config(p)
                if value:
                    configs.append(value)
            except Exception as error:
                skipped.append({'config_path': str(p), 'error_type': type(error).__name__})
    shell = "$ErrorActionPreference='Stop'; Get-ScheduledTask | Where-Object {$_.TaskName -like '*QuestLog*'} | Select-Object TaskName,State,@{n='LastTaskResult';e={($_ | Get-ScheduledTaskInfo).LastTaskResult}} | ConvertTo-Json -Compress"
    task_data = subprocess.check_output(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', shell],
                                        text=True, stderr=subprocess.DEVNULL, timeout=30)
    report = {'schema': 'questlog.three-host.windows-worker-status.v1',
              'physical_host': socket.gethostname(), 'roles_on_this_host': ['desktop', 'ffxiv', 'wow'],
              'observed_at': __import__('time').time(), 'configs': configs, 'skipped': skipped,
              'scheduled_tasks': json.loads(task_data) if task_data.strip() else [],
              'installation_performed': False, 'services_changed': False, 'registration_changed': False,
              'keys_exported': False, 'tasks_replayed': False}
    folder = Path(tempfile.mkdtemp(prefix='QuestLogWorkerStatus-'))
    output = folder / ('WINDOWS-WORKER-STATUS-20261120-' + uuid.uuid4().hex + '.json')
    output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    deliveries = {}
    if not a.prepare_only:
        config = Path(os.environ['USERPROFILE']) / '.ssh/config'
        if not config.is_file():
            raise RuntimeError('existing_ssh_configuration_required_report_preserved')
        for role, (host, destination) in DESTINATIONS.items():
            try:
                deliveries[role] = send(output, config, host, destination)
            except Exception as error:
                deliveries[role] = {'delivered': False, 'error_type': type(error).__name__}
    print(json.dumps({'status': 'windows_worker_status_prepared', 'report': str(output),
                      'sha256': sha(output), 'deliveries': deliveries, 'changes_performed': False}))


if __name__ == '__main__':
    main()
