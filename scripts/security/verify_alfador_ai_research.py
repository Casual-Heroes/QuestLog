#!/usr/bin/env python3
"""Read-only effective research transport checks. Never activate or issue grants."""
import hashlib
import json
import os
import pwd
from pathlib import Path
import stat
import subprocess

ROOT = Path('/srv/ch-webserver')
HOST = 'questlog.casual-heroes.com'
LOGGING_FAILURES = frozenset({
    'old_nginx_workers_still_draining', 'gunicorn_logging_configuration_not_loaded',
    'unexpected_effective_error_sink', 'unexpected_http_probe_status',
    'unexpected_https_probe_status', 'unexpected_public_probe_status',
    'origin_log_receipt_missing', 'logs_rotated_retry_verification',
    'log_volume_exceeds_bounded_probe', 'journal_volume_exceeds_bounded_probe',
    'probe_secret_in_log', 'probe_secret_in_journal', 'public_smoke_check_failed',
})


def run(arguments, *, failure_reason='verification_command_failed', logging_failure=False):
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=45, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError(failure_reason+'_timeout') from None
    except OSError:
        raise RuntimeError(failure_reason+'_unavailable') from None
    if result.returncode:
        # Only fixed child reason codes cross this boundary. Never echo stderr,
        # configuration, command output, exception messages or probe sentinels.
        if logging_failure and len(result.stdout) <= 65536:
            try:
                receipt = json.loads(result.stdout)
                reason = receipt.get('reason') if isinstance(receipt, dict) else None
                if (isinstance(receipt, dict) and receipt.get('status') == 'verification_not_complete'
                        and isinstance(reason, str) and reason in LOGGING_FAILURES):
                    raise RuntimeError('logging_'+reason)
            except (ValueError, AttributeError):
                pass
        raise RuntimeError(failure_reason)
    return result.stdout


def probe(path, method='GET'):
    result = run(['/usr/bin/curl', '--noproxy', '*', '--silent', '--show-error',
        '--max-time', '8', '--resolve', HOST+':443:127.0.0.1', '--request', method,
        '--write-out', '\n%{http_code}', 'https://'+HOST+path],
        failure_reason='origin_tls_probe_failed')
    body, status = result.rsplit('\n', 1)
    return int(status), body


def verify(*, require_disabled=True):
    if os.geteuid() != 0 or Path(__file__).resolve() != ROOT/'scripts/security/verify_alfador_ai_research.py':
        raise RuntimeError('root_and_fixed_verifier_required')
    expected = {
        '/etc/systemd/system/questlog-ai-research.service': 'research.service',
        '/etc/systemd/system/questlog-ai-research-control.service': 'research-control.service',
        '/etc/nginx/snippets/questlog-alfador-ai-research.conf': 'research.nginx.conf',
    }
    for destination, source in expected.items():
        path = Path(destination)
        if (path.is_symlink() or path.stat().st_uid != 0
                or stat.S_IMODE(path.stat().st_mode) != 0o644
                or path.read_bytes() != (ROOT/'deploy/alfador-ai'/source).read_bytes()):
            raise RuntimeError('installed_candidate_mismatch')
    nginx = run(['/usr/sbin/nginx', '-T'], failure_reason='nginx_configuration_check_failed')
    if 'include /etc/nginx/snippets/questlog-alfador-ai-research.conf;' not in nginx:
        raise RuntimeError('research_include_not_effective')
    for unit in ('questlog-ai-research.service', 'questlog-ai-research-control.service', 'questlog-ai-prune.timer'):
        if run(['/usr/bin/systemctl', 'is-active', unit],
               failure_reason='service_not_active_'+unit.removesuffix('.service').removesuffix('.timer').replace('-', '_')).strip() != 'active':
            raise RuntimeError('research_service_not_active')
    for path in ('/run/questlog-ai-research/research.sock', '/run/questlog-ai-research-control/control.sock'):
        socket = Path(path); info = socket.stat(); account = pwd.getpwnam('www-data')
        if (socket.is_symlink() or socket.parent.is_symlink()
                or not stat.S_ISSOCK(info.st_mode) or info.st_mode & 0o007
                or info.st_uid != account.pw_uid or info.st_gid != account.pw_gid):
            raise RuntimeError('research_socket_permissions_invalid')
    logging = json.loads(run(['/usr/bin/python3', '-I', str(ROOT/'scripts/security/verify_tracker_logging.py'), '--verify-active'],
        failure_reason='logging_verifier_failed', logging_failure=True))
    if logging.get('status') != 'live_logging_verified':
        raise RuntimeError('effective_logging_verification_incomplete')
    discovery = {}
    for path in ('/api/v1/alfador-ai/research/manifest/', '/api/v1/alfador-ai/research/openapi/'):
        status, body = probe(path)
        if status != 200:
            raise RuntimeError('origin_discovery_unavailable')
        value = json.loads(body)
        if path.endswith('/manifest/') and require_disabled and value.get('enabled') is not False:
            raise RuntimeError('research_must_remain_disabled_for_compatibility')
        discovery[path] = {'status': status, 'sha256': hashlib.sha256(body.encode()).hexdigest()}
    for operation in ('session-request', 'session-status', 'execute', 'end'):
        if probe('/api/v1/alfador-ai/research/'+operation+'/', 'POST')[0] != 403:
            raise RuntimeError('no_certificate_private_route_not_denied')
    return {'status': 'origin_research_transport_verified',
        'discovery': discovery, 'no_certificate_routes_denied': True,
        'logging_verified': True, 'positive_core_mtls_grant_acceptance': False,
        'registration_changed': False, 'credentials_issued': False, 'services_reloaded': False}


if __name__ == '__main__':
    try:
        print(json.dumps(verify(), sort_keys=True))
    except Exception as error:
        reason = str(error) if type(error) is RuntimeError else type(error).__name__
        print(json.dumps({'status': 'verification_not_complete', 'reason': reason,
            'registration_changed': False, 'credentials_issued': False}))
        raise SystemExit(1)
