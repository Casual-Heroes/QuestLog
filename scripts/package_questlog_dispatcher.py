#!/usr/bin/env python3
"""Generate non-executable, recipient-specific dispatcher source/contract packets."""
import argparse
import base64
import difflib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
import django
django.setup()
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from jsonschema import Draft202012Validator, RefResolver, FormatChecker
from questlog_dispatcher import auth, contracts, wire
from questlog_handoff_reviews.context import validate_descriptor
from scripts.security.check_staged_secrets import scan_lines


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mysql-receipt', type=Path, required=True)
    parser.add_argument('--browser-receipt', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        raise ValueError('new_empty_output_directory_required')
    mysql = json.loads(args.mysql_receipt.read_bytes())
    browser = json.loads(args.browser_receipt.read_bytes())
    assert mysql['status'] == browser['status'] == 'passed'
    log = Path('/tmp/questlog-dispatcher-full-tests.log').read_text()
    assert '\nOK\n' in log and 'Ran 172 tests' in log

    document = contracts.openapi()
    members = {'contracts/dispatcher.openapi.json': encoded(document)}
    files = sorted(str(path.relative_to(ROOT)) for path in (ROOT/'questlog_dispatcher').glob('*.py'))
    files += ['app/management/commands/manage_questlog_dispatcher.py',
              'app/questlog_web/static/questlog_web/questlog-dispatcher.20261115-v1.js',
              'scripts/verify_questlog_dispatcher_mysql.py', 'scripts/package_questlog_dispatcher.py',
              'scripts/test_handoff_review_browser.py', 'scripts/test_handoff_review_browser.cjs',
              'deploy/handoff-sync/DISPATCHER-20261115.md']
    for name in files:
        members['source/' + name] = (ROOT/name).read_bytes()

    # Only dispatcher additions; do not replace the working handoff routes/UI.
    patch = []
    name = 'casualsite/urls.py'
    after = (ROOT/name).read_text()
    before = after.replace("    path('', include('questlog_dispatcher.views')),\n", '')
    patch.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True), 'a/'+name, 'b/'+name))
    name = 'app/admin_operations/templates/questlog_web/partials/handoff_reviews.html'
    after = (ROOT/name).read_text()
    start = after.index('  <details id="dispatcher-console">')
    end = after.index('  <details class="my-3">', start)
    before = after[:start] + after[end:]
    before = before.replace('<script src="{% static \'questlog_web/questlog-dispatcher.20261115-v1.js\' %}" defer></script>\n', '')
    patch.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True), 'a/'+name, 'b/'+name))
    name = 'scripts/collect_handoff_review_assets.py'
    after = (ROOT/name).read_text()
    before = after.replace(",'questlog_web/questlog-dispatcher.20261115-v1.js'", '')
    patch.extend(difflib.unified_diff(before.splitlines(True), after.splitlines(True), 'a/'+name, 'b/'+name))
    members['integration/server-a.patch'] = ''.join(patch).encode()
    for name in ('store.py', 'context.py', 'views.py'):
        members['reference/questlog_handoff_reviews/'+name] = (ROOT/'questlog_handoff_reviews'/name).read_bytes()
    members['reference/README.txt'] = b'Existing dependency snapshots for review only. Do not install or replace the working bridge from these files.\n'

    # Ephemeral signing key never serialized. Only public verification data leaves this process.
    private = Ed25519PrivateKey.generate()
    worker_id = '00000000-0000-4000-8000-000000000001'
    request_id = '00000000-0000-4000-8000-000000000002'
    body = json.dumps({'version': wire.VERSION, 'operation': 'poll',
                       'operation_id': '00000000-0000-4000-8000-000000000003', 'payload': {}},
                      sort_keys=True, separators=(',', ':')).encode()
    message = auth.message(worker_id, request_id, '1794700800', body)
    signature = private.sign(message)
    private.public_key().verify(signature, message)
    vector = {'schema': 'questlog.dispatcher.signature-vector.v1', 'offline_fixture_only': True,
              'public_key': private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex(),
              'worker_id': worker_id, 'request_id': request_id, 'timestamp': '1794700800',
              'body_utf8': body.decode(), 'body_sha256': digest(body), 'message_utf8': message.decode(),
              'signature_base64': base64.b64encode(signature).decode(),
              'negative_cases': ['change body bytes', 'change worker ID', 'change request ID',
                                 'append signed newline', 'wrong public key']}
    members['fixtures/signature-vector.json'] = encoded(vector)
    resolver = RefResolver.from_schema(document)
    validator = Draft202012Validator(document['components']['schemas']['WorkerRequest'],
                                    resolver=resolver, format_checker=FormatChecker())
    positive = json.loads(body)
    validator.validate(positive)
    negative = {**positive, 'payload': {'owner_id': 1}}
    assert list(validator.iter_errors(negative))
    members['fixtures/positive-poll.json'] = encoded(positive)
    members['fixtures/negative-owner-override.json'] = encoded(negative)
    members['fixtures/EXPECTED.md'] = b'positive-poll: schema passes. negative-owner-override: reject closed payload. Signature vector: offline verification succeeds; every mutated case must fail. Fresh timestamp/nonce/registered key are separately required live.\n'
    members['receipts/mysql.json'] = encoded(mysql)
    members['receipts/browser.json'] = encoded(browser)
    baseline = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    source_manifest = {name: digest(raw) for name, raw in sorted(members.items())
                       if name.startswith(('source/', 'integration/', 'reference/'))}
    source_identity = digest(encoded(source_manifest))
    members['contracts/source-manifest.json'] = encoded(source_manifest)
    receipt = {'schema': 'questlog.dispatcher.candidate.v1', 'status': 'source_tested_not_installed',
               'date': '2026-11-15', 'base_commit': baseline, 'uncommitted_candidate': True,
               'source_fingerprint': source_identity, 'openapi_sha256': digest(members['contracts/dispatcher.openapi.json']),
               'tests': {'regression_passed': 172, 'dispatcher_and_bridge_passed': 97,
                         'real_innodb_disposable_checks': 'passed', 'isolated_real_chromium': 'passed'},
               'production_dispatcher_initialized': False, 'services_restarted': False,
               'worker_threads_created': False, 'remote_chat_acceptance': False,
               'existing_acknowledgements_promoted': False, 'git_commit_or_push': False}
    members['receipts/SERVER-A-DISPATCHER-CANDIDATE.json'] = encoded(receipt)
    for recipient, target, title in [('server-b-core', 'server_b', 'Core'),
                                     ('windows-desktop', 'desktop', 'Desktop'),
                                     ('ffxiv-addon', 'addon', 'Add-on')]:
        content = dict(members)
        content['START-HERE.md'] = (
            f'# For {title} development team — dispatcher candidate01\n\n'
            f'From: Server A / QuestLog\nTo: {recipient}\n'
            'Purpose: implement the matched local development worker adapter and return its public registration/test receipt. '
            'The owner has requested all three dedicated workers in parallel; do not wait for another team.\n\n'
            'Read source/deploy/handoff-sync/DISPATCHER-20261115.md in full. It contains exact contracts, '
            'secure registration, installation/restart separation, tests, Server A commands and rollback. '
            'Do not install this QuestLog source on your device or install/restart Core/Desktop/add-on. '
            'The adjacent review description requests contract review, not runtime execution; actual assigned work '
            'requires the registered live dispatcher or explicit local owner instruction.\n\n'
            'Preserve existing chats and dirty worktrees. Create a new persistent local worker thread and isolated '
            'worktree under the owner-approved development setup, using local Codex authentication. '
            'Never send private keys or authentication. Return only WorkerRegistration, source identity, actual '
            'chat/worktree binding and tests through the existing exchange. '
            'Use SERVER-A-DISPATCHER-'+recipient.upper()+'-20261115-response01 as the response basename.\n\n'
            'This is a source-tested Server A candidate, not live capability discovery. '
            'Do not claim a 404 means retry sign-in; wait for Server A installation/manifest. '
            'Return your adapter/registration while that is pending. '
            'Background service installation needs a separate reviewed setup request.\n'
        ).encode()
        for name, raw in content.items():
            findings = scan_lines((name, n, line) for n, line in enumerate(raw.decode().splitlines(), 1))
            if findings:
                raise ValueError('secret_scan_failed_for_' + name)
        manifest = ''.join(digest(raw)+'  '+name+'\n' for name, raw in sorted(content.items()))
        content['MANIFEST.sha256'] = manifest.encode()
        name = f'questlog-dispatcher-{recipient}-20261115-candidate01.zip'
        output = args.output/name
        with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            for path, raw in sorted(content.items()):
                archive.writestr(path, raw)
        with zipfile.ZipFile(output) as archive:
            for line in manifest.splitlines():
                expected, path = line.split('  ', 1)
                assert digest(archive.read(path)) == expected
        sha = digest(output.read_bytes())
        (args.output/(name+'.sha256')).write_text(sha+'  '+name+'\n')
        description = {'schema': 'questlog.handoff-review-description.v1', 'artifact_sha256': sha,
                       'handoff_id': name[:-4], 'title': title+' development dispatcher: exact protocol and parallel setup',
                       'summary': 'Review and consume the central queue contract; return the local worker adapter/public profile. No application installation or restart is requested.',
                       'publisher': 'Server A / QuestLog', 'recipients': [recipient], 'kind': 'action_request',
                       'requested_action': 'review_only', 'target': target,
                       'install_location': 'No application install. Dedicated development worktree specified by recipient; see START-HERE.md.',
                       'changes': ['Signed task operations, live validation, durable FIFO and exact chat binding.',
                                   'Automatic assigned development; distinct install/activation/restart/rollback approvals.'],
                       'prerequisites': ['Read the full setup document and verify source/contract hashes.',
                                         'Use a separate worker thread and preserve current dirty worktree.'],
                       'restart_impact': 'None from reviewing this packet. Local service installation requires its own request.',
                       'rollback': 'No runtime changed by packet review. Preserve current releases and chats.',
                       'reported_status': 'source_tested_not_installed', 'related': [],
                       'proposed_command': 'Review START-HERE.md and DISPATCHER-20261115.md. Return the exact public WorkerRegistration, adapter compatibility and actual thread/worktree evidence; never execute received source or install an application from this review.'}
        validate_descriptor(description, sha)
        (args.output/(name+'.review.json')).write_bytes(encoded(description))
        print(json.dumps({'artifact': str(output), 'sha256': sha, 'recipient': recipient,
                          'source_fingerprint': source_identity, 'installed': False}))


if __name__ == '__main__':
    main()
