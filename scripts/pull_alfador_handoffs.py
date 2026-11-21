#!/usr/bin/env python3
"""Bounded immutable B -> A transport. Received files never execute."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import subprocess
import tempfile
import time

REMOTE = 'ryven@192.168.2.154'
SOURCE = '/home/ryven/ServerHandoffs/outbox'
SAFE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,239}\Z')
FORBIDDEN = ('.env', 'credential', 'private-key', 'private_key', 'password', 'secret', 'token')
CONTROL_LIMIT = 1024 * 1024
CONTROL_RESERVE = 512 * 1024 * 1024
BULK_RESERVE = 2 * 1024 * 1024 * 1024
PROGRAM = r'''
import os,sys,json,stat,hashlib,re
from pathlib import Path
root=Path('/home/ryven/ServerHandoffs/outbox')
assert root.is_dir() and not root.is_symlink()
mode=sys.argv[1]; names=json.loads(sys.argv[2])
safe=re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,239}\Z')
def allowed(name):
 return bool(safe.fullmatch(name)) and not any(x in name.lower() for x in
  ('.env','credential','private-key','private_key','password','secret','token'))
if mode=='inventory':
 result=[]
 for p in root.iterdir():
  s=p.lstat()
  if allowed(p.name) and stat.S_ISREG(s.st_mode):
   result.append({'name':p.name,'bytes':s.st_size,'mtime_ns':s.st_mtime_ns})
  if len(result)>20000:raise SystemExit('inventory_limit')
 print(json.dumps(result))
elif mode=='hash':
 result=[]
 assert len(names)<=50
 for name in names:
  assert allowed(name)
  fd=os.open(root/name,os.O_RDONLY|os.O_NOFOLLOW)
  with os.fdopen(fd,'rb') as f:
   before=os.fstat(f.fileno());assert stat.S_ISREG(before.st_mode)
   h=hashlib.sha256()
   for block in iter(lambda:f.read(1048576),b''):h.update(block)
   after=os.fstat(f.fileno());assert (before.st_size,before.st_mtime_ns)==(after.st_size,after.st_mtime_ns)
  result.append({'name':name,'bytes':after.st_size,'mtime_ns':after.st_mtime_ns,'sha256':h.hexdigest()})
 print(json.dumps(result))
elif mode=='download':
 assert len(names)==1
 item=names[0];name=item['name'];assert allowed(name)
 assert 0<=item['bytes']<=268435456
 fd=os.open(root/name,os.O_RDONLY|os.O_NOFOLLOW)
 with os.fdopen(fd,'rb') as f:
  before=os.fstat(f.fileno());assert stat.S_ISREG(before.st_mode) and before.st_size==item['bytes']
  h=hashlib.sha256()
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
  assert h.hexdigest()==item['sha256']
  f.seek(0)
  for block in iter(lambda:f.read(65536),b''):sys.stdout.buffer.write(block)
else:raise SystemExit('invalid_mode')
'''


def allowed(name):
    return isinstance(name, str) and bool(SAFE.fullmatch(name)) and not any(x in name.lower() for x in FORBIDDEN)


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            result.update(block)
    return result.hexdigest()


def remote_command(mode, names):
    command = 'python3 -I -B -c ' + shlex.quote(PROGRAM) + ' ' + shlex.quote(mode) + ' ' + shlex.quote(json.dumps(names))
    return ['ssh', '-p', '2222', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=8', REMOTE, command]


def remote(mode, names):
    result = subprocess.run(remote_command(mode, names),
                            capture_output=True, timeout=90, check=True)
    if len(result.stdout) > 8 * 1024 * 1024:
        raise ValueError('inventory_too_large')
    return json.loads(result.stdout)


def download(item, staged):
    process = subprocess.Popen(remote_command('download', [item]), stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 90
    total = 0
    try:
        with staged.open('xb') as target, selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise ValueError('download_timeout')
                block = os.read(process.stdout.fileno(), 65536)
                if not block:
                    break
                total += len(block)
                if total > item['bytes']:
                    raise ValueError('download_size_mismatch')
                target.write(block)
        process.wait(timeout=max(0.1, deadline - time.monotonic()))
        if process.returncode or total != item['bytes']:
            raise ValueError('download_incomplete')
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def select_batch(inventory, cache, destination, max_files, max_bytes, free_bytes=None):
    candidates = []
    for item in inventory:
        if not allowed(item.get('name')) or type(item.get('bytes')) is not int or item['bytes'] < 0:
            raise ValueError('invalid_inventory')
        name = item['name']
        old = cache.get(name, {})
        target = destination / name
        if target.is_symlink():
            raise ValueError('linked_destination')
        unchanged = (old.get('bytes') == item['bytes'] and old.get('mtime_ns') == item['mtime_ns']
                     and target.is_file() and target.stat().st_size == item['bytes']
                     and target.stat().st_mtime_ns == old.get('local_mtime_ns'))
        if not unchanged:
            candidates.append(item)
    candidates.sort(key=lambda item: ((destination / item['name']).exists(), -item['mtime_ns'], item['name']))
    selected = []
    total = 0
    for item in candidates:
        if len(selected) >= max_files:
            break
        if item['bytes'] > max_bytes - total:
            continue
        reserve = CONTROL_RESERVE if item['bytes'] <= CONTROL_LIMIT else BULK_RESERVE
        if free_bytes is not None and free_bytes - total - item['bytes'] < reserve:
            continue
        selected.append(item)
        total += item['bytes']
    return selected, len(candidates)


def publish(staged, destination, expected):
    if staged.is_symlink() or digest(staged) != expected:
        raise ValueError('download_checksum_mismatch')
    if destination.is_symlink():
        raise ValueError('linked_destination')
    try:
        os.link(staged, destination)
        return 'downloaded'
    except FileExistsError:
        if destination.is_symlink() or not destination.is_file() or digest(destination) != expected:
            raise ValueError('immutable_destination_collision')
        return 'already_present'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--max-files', type=int, default=30)
    parser.add_argument('--max-bytes', type=int, default=128 * 1024 * 1024)
    args = parser.parse_args()
    if not 1 <= args.max_files <= 50 or not 1 <= args.max_bytes <= 256 * 1024 * 1024:
        raise ValueError('invalid_batch_limit')
    for path in (args.destination, args.state):
        if not path.is_absolute() or any(parent.is_symlink() for parent in (path, *path.parents)):
            raise ValueError('real_absolute_directories_required')
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.state / 'sync.lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state_path = args.state / 'files.json'
        if state_path.is_symlink():
            raise ValueError('linked_state')
        cache = json.loads(state_path.read_text()) if state_path.exists() else {}
        inventory = remote('inventory', [])
        free_bytes = shutil.disk_usage(args.destination).free
        batch, pending = select_batch(inventory, cache, args.destination, args.max_files, args.max_bytes, free_bytes)
        hashes = remote('hash', [item['name'] for item in batch]) if batch else []
        if {h['name'] for h in hashes} != {h['name'] for h in batch}:
            raise ValueError('source_inventory_changed')
        outcomes = []
        with tempfile.TemporaryDirectory(prefix='.return-sync-', dir=args.destination) as temporary:
            for item in hashes:
                original = next(i for i in batch if i['name'] == item['name'])
                if any(item[key] != original[key] for key in ('bytes', 'mtime_ns')):
                    raise ValueError('source_changed_during_snapshot')
                name = item['name']
                staged = Path(temporary) / name
                download(item, staged)
                if staged.stat().st_size != item['bytes']:
                    raise ValueError('download_size_mismatch')
                target = args.destination / name
                status = publish(staged, target, item['sha256'])
                cache[name] = {**item, 'local_mtime_ns': target.stat().st_mtime_ns}
                outcomes.append({'name': name, 'sha256': item['sha256'], 'state': status})
        temporary_state = args.state / 'files.prepared'
        if temporary_state.is_symlink():
            raise ValueError('linked_state')
        temporary_state.write_text(json.dumps(cache, sort_keys=True) + '\n')
        os.replace(temporary_state, state_path)
        print(json.dumps({'direction': 'server_b_to_server_a', 'files': outcomes,
                          'remaining_candidates': pending - len(batch), 'free_bytes_before': free_bytes,
                          'bulk_reserve_bytes': BULK_RESERVE, 'control_reserve_bytes': CONTROL_RESERVE,
                          'execution_performed': False}))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Transport diagnostics never print remote stderr, environment or payloads.
        print(json.dumps({'state': 'blocked', 'reason': str(error) if isinstance(error, ValueError)
                          else type(error).__name__, 'execution_performed': False}))
        raise SystemExit(1)
