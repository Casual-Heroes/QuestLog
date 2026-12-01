"""Prepare exact Core installer requests from the handoff inbox for owner review."""
import re
import shlex
import time

from sqlalchemy import select, update

from . import context, store as h, transport

RECIPE = 'core-product-install'
PATH = re.compile(r'from-server-b/alfador-core-([A-Za-z0-9][A-Za-z0-9._-]{0,100})-install\.zip')
MAX_ENVELOPE = 260 * 1024 * 1024

# This reads a closed envelope and fixed Core paths. It never extracts or runs
# archive content. The protected installer repeats all host checks at claim.
REMOTE = r'''
import hashlib,json,os,re,stat,sys,zipfile
from pathlib import Path
name,pin,release,size,limit=sys.argv[1:]
size,limit=int(size),int(limit)
root=Path('/srv/alfador-core/releases')
path='/home/ryven/ServerHandoffs/inbox/'+name
directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
try:
 parts=path.strip('/').split('/')
 for part in parts[:-1]:
  child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
  os.close(directory)
  directory=child
 fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
finally:
 os.close(directory)
with os.fdopen(fd,'rb') as f:
 info=os.fstat(f.fileno())
 if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0,os.getuid()) or info.st_mode&2 or info.st_size!=size or not 0<size<=limit:
  raise ValueError('invalid_envelope_file')
 if hashlib.file_digest(f,'sha256').hexdigest()!=pin:raise ValueError('wrong_envelope_digest')
 f.seek(0)
 with zipfile.ZipFile(f) as z:
  if sorted(z.namelist())!=['INSTALL.json','code.zip'] or not 0<z.getinfo('INSTALL.json').file_size<=8192 or not 0<z.getinfo('code.zip').file_size<=256*1024**2:
   raise ValueError('closed_core_envelope_required')
  plan=json.loads(z.read('INSTALL.json'))
 after=os.fstat(f.fileno())
 if (info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
  raise ValueError('changed_envelope')
if set(plan)!={'schema','release_id','baseline_release','baseline_manifest_sha256','archive_sha256'} or plan['schema']!='questlog.core-installation.v1' or plan['release_id']!=release:
 raise ValueError('wrong_core_envelope')
if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,100}',plan['baseline_release']) or plan['baseline_release']==release:
 raise ValueError('invalid_core_baseline')
if not all(re.fullmatch('[a-f0-9]{64}',plan[k]) for k in ('archive_sha256','baseline_manifest_sha256')):
 raise ValueError('invalid_core_digest')
current=Path('/srv/alfador-core/current').resolve(strict=True)
target=root/release
if current.parent!=root:raise ValueError('invalid_current_release')
state='baseline_mismatch'
if current==target:
 state='already_current'
elif target.exists() or target.is_symlink():
 state='target_exists'
elif current.name==plan['baseline_release']:
 with (current/'deploy/release-content.sha256').open('rb') as f:
  if hashlib.file_digest(f,'sha256').hexdigest()==plan['baseline_manifest_sha256']:
   state='worker_artifact_unavailable'
   alias=Path('/home/ryven/ServerHandoffs/inbox')/('executor-candidate-'+pin[:24]+'.zip')
   try:
    afd=os.open(alias,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(afd,'rb') as handle:
     entry=os.fstat(handle.fileno())
     if (stat.S_ISREG(entry.st_mode) and entry.st_uid in (0,os.getuid()) and not entry.st_mode&2
             and entry.st_size==size and hashlib.file_digest(handle,'sha256').hexdigest()==pin):
      state='ready'
   except OSError:
    pass
print(json.dumps({'state':state,'release_id':release,'baseline_release':plan['baseline_release'],
                  'baseline_manifest_sha256':plan['baseline_manifest_sha256'],'artifact_sha256':pin}))
'''


def inspect_envelope(row):
    match = PATH.fullmatch(row['path'])
    if not match or not re.fullmatch(r'[a-f0-9]{64}', row['sha256']) or not 0 < row['bytes'] <= MAX_ENVELOPE:
        raise ValueError('invalid_core_install_identity')
    args = ('python3', '-I', '-c', REMOTE, row['path'], row['sha256'], match[1], str(row['bytes']), str(MAX_ENVELOPE))
    return transport._request(shlex.join(args), timeout=8)


def eligible(value):
    description = (value or {}).get('description') or {}
    return bool(value and value.get('approval_ready') and value.get('kind') == 'action_request'
                and description.get('target') == 'server_b' and description.get('requested_action') == 'install')


def bind(db, identity, revision, context_digest, envelope):
    """Create the exact pending task under the queue lock. Never approve it."""
    from questlog_dispatcher import service, state, workflow

    state.lock(db)
    row = db.execute(select(h.reviews).where(h.reviews.c.id == identity).with_for_update()).mappings().one()
    current = context.latest(db, [identity]).get(identity)
    match = PATH.fullmatch(row['path'])
    h.require(row['status'] == 'pending_review' and row['revision'] == revision
              and eligible(current) and current['context_digest'] == context_digest,
              'core_install_review_changed', 409)
    h.require(match and envelope['state'] == 'ready' and envelope['release_id'] == match[1]
              and envelope['artifact_sha256'] == row['sha256'], 'core_install_envelope_not_ready', 409)
    h.require(not any(meta.get('review_id') == identity for meta in state.all_latest(db, workflow.FAMILY)),
              'core_install_history_preserved', 409)
    policy = service.policy(db)
    h.require(policy['enabled'], 'dispatcher_disabled', 409)
    owner = policy['owner_id']
    workers = [worker for worker in state.all_latest(db, 'dispatcher_worker')
               if worker['team'] == 'server_b' and worker['enabled']
               and 'install' in worker['allowed_actions'] and worker['verification_sha256']
               and worker['recipes'].get(RECIPE)]
    h.require(len(workers) == 1, 'exact_core_installer_registration_required', 409)
    worker = workers[0]
    description = current['description']
    h.require(description['install_location'] == '/srv/alfador-core/releases/' + envelope['release_id'],
              'core_install_target_does_not_match_envelope', 409)
    plan = {'summary': description['summary'], 'action': 'install', 'target': 'server_b',
            'command': description['proposed_command']}
    prepared = h.decision(db, owner, identity, {'action':'prepare', 'expected_revision':revision,
        'sha256':row['sha256'], 'plan':plan}, automated_prepare=True)
    candidate = {'worker_id':worker['id'], 'action':'install', 'artifact_sha256':row['sha256'],
        'instructions':plan['command'], 'checks':['core-installed-bytes'], 'dependencies':[],
        'timeout_seconds':900, 'recipe_id':RECIPE, 'recipe_sha256':worker['recipes'][RECIPE],
        'deployment':{'package_version':envelope['release_id'],
            'prerequisites':[f"Current release {envelope['baseline_release']}",
                             f"Baseline manifest SHA256 {envelope['baseline_manifest_sha256']}",
                             'Target must be absent. Fixed authentication and public-start preflights must pass.'],
            'install_steps':plan['command'],
            'verify_steps':'Verify installed source hashes, unchanged runtime contract and signed installer receipt.',
            'rollback_steps':description['rollback'],
            'restart_impact':'Promotion leaves the running process in place. Restart requires separate owner action.'}}
    task = workflow.bind_review(db, identity, prepared['revision'], prepared['plan_digest'], candidate, owner)
    retire_alias(db, row)
    return task


def retire_alias(db, row):
    # The worker fetch name is transport for the exact named review, not a
    # separate owner decision. Preserve the arrival and its audit history.
    pin = row['sha256']
    alias = f'executor-candidate-{pin[:24]}.zip'
    duplicate = db.execute(select(h.reviews).where(
        h.reviews.c.path == alias, h.reviews.c.sha256 == pin,
        h.reviews.c.status == 'pending_review', h.reviews.c.plan_digest.is_(None))
        .with_for_update()).mappings().first()
    if duplicate is None:
        return False
    changed = {**duplicate, 'status':'superseded', 'revision':duplicate['revision']+1}
    db.execute(update(h.reviews).where(h.reviews.c.id == duplicate['id']).values(
        status='superseded', revision=changed['revision']))
    h.audit(db, changed, 'core_alias_superseded')
    return True


def poll():
    """Bounded preparation on the existing intake timer. No execution authority."""
    from app.alfador_tracker.database import session
    from questlog_dispatcher import state, workflow

    with session() as db:
        policy = state.latest(db, 'dispatcher_policy', state.SEED, required=False)
        if not policy or not policy['enabled'] or not context.enabled(db):
            return {'prepared': 0}
        bindings = {meta['review_id'] for meta in state.all_latest(db, workflow.FAMILY) if meta.get('review_id')}
        rows = db.execute(select(h.reviews).where(
            h.reviews.c.status == 'pending_review', h.reviews.c.created_at >= int(time.time()) - 86400,
            h.reviews.c.path.like('from-server-b/alfador-core-%-install.zip'))
            .order_by(h.reviews.c.created_at.desc()).limit(24)).mappings().all()
        descriptions = context.latest(db, [row['id'] for row in rows])
    selected = [(row, descriptions[row['id']]) for row in rows
                if row['id'] not in bindings and eligible(descriptions.get(row['id']))][:2]
    result = {'prepared': 0, 'blocked': 0}
    for row, value in selected:
        try:
            envelope = inspect_envelope(row)
            if envelope['state'] != 'ready':
                result['blocked'] += 1
                result['last_blocker'] = envelope['state']
                continue
            with session() as db:
                bind(db, row['id'], row['revision'], value['context_digest'], envelope)
            result['prepared'] += 1
        except (h.Rejected, OSError, ValueError, KeyError) as error:
            result['blocked'] += 1
            result['last_blocker'] = error.code if isinstance(error, h.Rejected) else 'core_envelope_unavailable'
    return result
