#!/usr/bin/env python3
"""Owner-run root verification + research-only pilot registration. Never restart.

No Windows installation, Core/FFXIV flag changes, token issuance or game writes.
Run only after the owner reloads the reviewed Server A source in the five AI/site
services. Readiness proof is root-owned, short-lived and exact-source bound.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path('/srv/ch-webserver')
EVIDENCE = ROOT/'deploy/alfador-ai/research-pilot-verification-20261111.json'
DESKTOP = Path('/home/fulldata/ServerHandoffs/alfador-desktop-combined-r59-20261111-candidate04.zip')
PRIVATE = Path('/var/lib/questlog-research-activation')
PYTHON = ROOT/'chwebsiteprj/bin/python'
CORE_RECEIPTS = {
    'CORE-R59-INSTALLATION-20261111.json': 'fe6b834cfb1aef31b281c49f5f496385ba450acc5d1deed0f883306936eb83d0',
    'CORE-R59-REVIEW-20261111-response03.json': '46f0eafb42a79c94ab671b06f48753b605167e7eee5673e8612ae657d008352e',
    'CORE-RESEARCH-ACTIVATION-DEPENDENCIES-20261111.json': '2b4f5faf38f11605972f707282dec70442e925e41da4f083b65a38082444a0d3',
    'CORE-RESEARCH-PREFLIGHT-20261111.json': 'da610b5611bd1a0542eb12e332566ca4a9ca1a9159274d29c49da4fec469ad7d',
}
EXCHANGE = Path('/home/fulldata/ServerHandoffs/outbox')


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


def command(argv):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run(argv, cwd=ROOT, env=environment, capture_output=True, text=True, timeout=90)
    require(result.returncode == 0, 'operator_check_failed')
    return result.stdout


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_core_receipts():
    values = {}
    for name, expected in CORE_RECEIPTS.items():
        path = EXCHANGE/name
        require(not path.is_symlink() and path.stat().st_size <= 65536, 'invalid_core_receipt')
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, 'reviewed_core_receipt_changed')
        values[name] = json.loads(raw)
    installed = values['CORE-R59-INSTALLATION-20261111.json']
    require(installed.get('status') == 'passed' and installed.get('installed_release') ==
        '20261111-r59-ffxiv-research-candidate01' and installed.get('v3_supported') is True
        and installed.get('ffxiv_enabled') is False, 'core_installation_not_verified')
    require(values['CORE-RESEARCH-PREFLIGHT-20261111.json'].get('dummy_grant_rejected') is True,
        'core_mtls_negative_probe_required')
    return dict(CORE_RECEIPTS)


def verify_source_loaded(reviewed_at):
    require(type(reviewed_at) is int and 0 <= time.time()-reviewed_at <= 86400,
        'review_evidence_timestamp_invalid')
    threshold = time.monotonic()-(time.time()-reviewed_at)
    for unit in ('casualheroes', 'questlog-ai-research', 'questlog-ai-research-control',
            'questlog-ai-introspection', 'questlog-ai-activity'):
        started = command(['/usr/bin/systemctl', 'show', unit, '-p', 'ExecMainStartTimestampMonotonic', '--value'])
        require(started.strip().isdecimal() and int(started.strip())/1000000 >= threshold,
            'reviewed_source_reload_required_'+unit.replace('-', '_'))


def safe_directory():
    for path in PRIVATE.parents:
        info = path.stat()
        require(not path.is_symlink() and info.st_uid == 0 and not info.st_mode & 0o022,
            'verification_directory_ancestor_permissions')
    require(not PRIVATE.is_symlink(), 'verification_directory_symlink')
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    info = PRIVATE.stat()
    require(info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700, 'verification_directory_permissions')


def write_private(name, value):
    # One root operator owns this directory; O_EXCL prevents replacement attacks.
    path = PRIVATE/name
    fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream, sort_keys=True, indent=2); stream.flush(); os.fsync(stream.fileno())
    return path


def publish_readiness(value):
    """Publish only non-secret metadata, with the publisher running unprivileged."""
    directory = Path(tempfile.mkdtemp(prefix='questlog-research-readiness-'))
    path = directory/('SERVER-A-RESEARCH-READINESS-20261111-'+str(time.time_ns())+'.json')
    try:
        directory.chmod(0o755)
        fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, sort_keys=True, indent=2)
            stream.flush(); os.fsync(stream.fileno())
            owner = pwd.getpwnam('fulldata')
            os.fchown(stream.fileno(), owner.pw_uid, owner.pw_gid)
        result = subprocess.run(['/usr/sbin/runuser', '-u', 'fulldata', '--', str(PYTHON),
            str(ROOT/'scripts/publish_alfador_handoff.py'), str(path), '--team', 'server-a',
            '--recipient', 'server-b', '--recipient', 'desktop', '--source-revision', value['source_fingerprint'],
            '--note', 'Root-verified Server A ER/ERR research pilot; Core service-identity preflight and user acceptance remain.'],
            cwd=ROOT, capture_output=True, text=True, timeout=45)
        if result.returncode == 0 and len(result.stdout) <= 65536:
            return {'status': 'published', 'exchange': json.loads(result.stdout)}
        return {'status': 'publication_pending', 'root_receipt_preserved': True}
    except Exception:
        # Publication failure does not pretend that committed registration rolled
        # back. The authoritative root-owned readiness receipt remains available.
        return {'status': 'publication_pending', 'root_receipt_preserved': True}
    finally:
        path.unlink(missing_ok=True)
        directory.rmdir()


def activate(expected_sha256):
    require(os.geteuid() == 0 and Path(__file__).resolve() == ROOT/'scripts/security/activate_alfador_ai_research.py',
        'root_and_fixed_operator_required')
    require(not EVIDENCE.is_symlink() and EVIDENCE.stat().st_size <= 65536, 'invalid_evidence_file')
    raw = EVIDENCE.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected_sha256, 'reviewed_evidence_hash_mismatch')
    evidence = json.loads(raw)
    require(evidence.get('schema') == 'questlog.research-pilot.review-evidence.v1'
        and evidence.get('status') == 'source_checks_passed_operator_verification_required'
        and evidence.get('core_release') == '20261111-r59-ffxiv-research-candidate01'
        and evidence.get('desktop_version') == '1.0.32'
        and evidence.get('owner_ids') == [1] and evidence.get('games') == ['elden_ring', 'err']
        and evidence.get('ffxiv_enabled') is False
        and all(evidence.get(k) is True for k in ('innodb_verified', 'cancellation_verified',
            'retention_verified', 'compatibility_verified')), 'candidate_evidence_incomplete')
    verify_core_receipts()
    verify_source_loaded(evidence.get('review_completed_at'))
    require(not DESKTOP.is_symlink(), 'desktop_archive_symlink')
    with DESKTOP.open('rb') as stream:
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    require(checksum == '431aeb7028bc9261cd8e4a24e6e98b39d3a033b3f1c111305b99217f52ce521d',
        'desktop_archive_changed')
    with zipfile.ZipFile(DESKTOP) as archive:
        info = archive.getinfo('compatibility-receipt.json')
        require(info.file_size <= 65536, 'desktop_receipt_too_large')
        receipt = json.loads(archive.read(info))
    require(receipt.get('app_version') == '1.0.32' and receipt.get('snapshot_commit') ==
        '747e7f1922df0d87848916151dde1cd6bd680c28' and receipt.get('core', {}).get('packet_sha256') ==
        '0d5c24b57b2d7d976a53d1bcbc9ead377b99ff9394cfb851e90168f94dde04bf', 'desktop_core_compatibility_changed')
    verifier = load_module('research_effective_transport', ROOT/'scripts/security/verify_alfador_ai_research.py')
    transport = verifier.verify(require_disabled=False)
    require(transport.get('logging_verified') is True, 'effective_logging_required')
    status, body = verifier.probe('/api/v1/alfador-ai/research/manifest/')
    manifest = json.loads(body)
    require(status == 200 and manifest.get('private_selection_contract_agreed') is True
        and manifest.get('ffxiv_research_enabled') is False, 'reviewed_source_reload_required')
    prune = command(['/usr/bin/systemctl', 'show', 'questlog-ai-prune.service', '-p', 'User', '-p', 'ExecStart'])
    require('User=www-data' in prune and 'manage_alfador_ai prune' in prune, 'retention_job_not_loaded')

    # Use approved application settings through its interpreter; never read env
    # values into a report or subprocess argv. No native credential is emitted.
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    sys.path.insert(0, str(ROOT))
    require(Path(sys.prefix) == ROOT/'chwebsiteprj', 'use_application_python_interpreter')
    import django
    django.setup()
    from sqlalchemy import select
    from app.alfador_tracker.database import session
    from app.alfador_ai import research_activation as activation, research_schema as policy
    from app.alfador_ai import research_adapters as adapters
    require(evidence.get('source_fingerprint') == activation.source_fingerprint(), 'source_changed_since_checks')
    safe_directory()
    proof = {**evidence, 'schema': 'questlog.research-pilot.root-verification.v1', 'status': 'verified',
        'verified_at': int(time.time()), 'transport_verified': True, 'logging_verified': True,
        'desktop_sha256': checksum}
    with session() as db:
        before = dict(db.execute(select(policy.policy).where(policy.policy.c.id == 'research')).mappings().one())
        bindings = {g: adapters.release(db, g)['binding_digest'] for g in ('elden_ring', 'err')}
    require(bindings == evidence.get('release_bindings'), 'native_release_changed_since_checks')
    backup = write_private('policy-before-'+str(time.time_ns())+'.json', before)
    proof['release_bindings'] = bindings
    temporary = write_private('verification-'+str(time.time_ns())+'.json', proof)
    os.replace(temporary, activation.PROOF)
    with session() as db:
        registration = activation.configure(db, activation.load_proof(), int(time.time()))
    try:
        status, body = verifier.probe('/api/v1/alfador-ai/research/manifest/')
        live = json.loads(body)
        require(status == 200 and live.get('enabled') is True and live.get('schema_installed') is True
            and live.get('enabled_games') == ['elden_ring', 'err'] and live.get('ffxiv_research_enabled') is False,
            'live_research_registration_not_visible')
        status, body = verifier.probe('/api/v1/alfador-ai/manifest/')
        live_ai = json.loads(body)
        require(status == 200 and 'alfador-ai-connect-v3' in live_ai.get('consent_versions_supported', [])
            and 'ai:research' in live_ai.get('scopes_supported', []), 'live_v3_consent_not_visible')
    except Exception:
        with session() as db:
            activation.disable(db, int(time.time()))
        raise RuntimeError('activation_rolled_back_live_confirmation_failed') from None
    result = {'schema': 'questlog.research-pilot.readiness.v1', 'status': 'server_a_pilot_registered',
        'registration': registration, 'effective_transport_and_logging': transport,
        'policy_backup': str(backup), 'source_fingerprint': proof['source_fingerprint'],
        'core_preflight_required': True, 'core_research_flag_changed': False,
        'ffxiv_enabled': False, 'real_user_acceptance': False, 'services_restarted': False,
        'rollback_command': 'sudo /srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/manage.py manage_alfador_ai_research disable'}
    receipt_name = 'readiness-'+str(time.time_ns())+'.json'
    result['root_readiness_receipt'] = str(PRIVATE/receipt_name)
    write_private(receipt_name, result)
    result['publication'] = publish_readiness(result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-evidence-sha256', required=True)
    options = parser.parse_args()
    try:
        print(json.dumps(activate(options.expected_evidence_sha256), sort_keys=True))
    except Exception as error:
        reason = str(error) if type(error) is RuntimeError else type(error).__name__
        print(json.dumps({'status': 'research_pilot_not_ready', 'reason': reason,
            'ffxiv_enabled': False, 'real_user_acceptance': False, 'services_restarted': False}))
        raise SystemExit(1)
