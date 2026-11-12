"""Unprivileged /tmp fixtures. No real subprocesses, /etc writes or activation."""
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[2]
PATH = REPO/'scripts/security/install_alfador_ai_research.py'
spec = importlib.util.spec_from_file_location('research_installer_test', PATH)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

VHOST = '''server {
    server_name questlog.casual-heroes.com;
    listen 443 ssl;
    ssl_verify_client optional;
    ssl_verify_depth 2;
    ssl_client_certificate /etc/questlog-ai/pki/ca.crt;
    ssl_crl /etc/questlog-ai/pki/ca.crl;
    include /etc/nginx/snippets/questlog-alfador-ai.conf;
    include /etc/nginx/snippets/questlog-alfador-ai-activity.conf;
    access_log /var/log/nginx/access.log questlog_no_query;
    include /etc/nginx/questlog-error-logging.conf;
    location / { proxy_pass http://unix:/run/casualheroes/casualheroes.sock; }
}
server {
    server_name questlog.casual-heroes.com;
    listen 80;
    return 301 https://$host$request_uri;
}
'''


class ResearchRenderTests(TestCase):
    def test_only_https_include_changes_and_everything_else_preserved(self):
        rendered = installer.render(VHOST)
        self.assertEqual(rendered.replace('\n    '+installer.INCLUDE, '', 1), VHOST)
        self.assertEqual(installer.render(rendered), rendered)
        self.assertEqual(rendered.count(installer.INCLUDE), 1)

    def test_conflicts_and_tls_drift_fail_closed(self):
        for value in (VHOST.replace('optional;', 'on;'), VHOST.replace('ssl_verify_depth 2;', 'ssl_verify_depth 5;'),
                      VHOST.replace('questlog.casual-heroes.com', 'other.invalid', 1),
                      VHOST.replace('listen 443 ssl;', 'listen 9443 ssl;'),
                      VHOST.replace('listen 80;', 'listen 80;\n    '+installer.INCLUDE),
                      VHOST.replace('listen 443 ssl;', 'listen 443 ssl;\n    location = /api/v1/alfador-ai/research/end/ { return 403; }'),
                      installer.render(VHOST).replace(installer.INCLUDE, installer.INCLUDE+'\n    '+installer.INCLUDE)):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                installer.render(value)

    def test_root_guard_precedes_helper_loading(self):
        with patch.object(installer.os, 'geteuid', return_value=1234), patch.object(installer, 'transport') as loader:
            with self.assertRaisesRegex(RuntimeError, 'root_and_fixed_installer_required'):
                installer.install()
            with self.assertRaisesRegex(RuntimeError, 'root_and_fixed_installer_required'):
                installer.rollback('/tmp/not-a-receipt', 'a'*64)
            loader.assert_not_called()

    def test_current_candidate_has_disjoint_control_and_execution_routes(self):
        content = installer.candidates()
        self.assertEqual(set(content), {installer.UNIT, installer.CONTROL, installer.SNIPPET})
        self.assertIn(b'research_wsgi:control_application', content[installer.CONTROL])
        for filename, socket in (('research.gunicorn.py', '/run/questlog-ai-research/research.sock'),
                                 ('research-control.gunicorn.py', '/run/questlog-ai-research-control/control.sock')):
            value = (REPO/'deploy/alfador-ai'/filename).read_text()
            self.assertIn('unix:'+socket, value)


class ResearchInstallerFixtures(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = self.stack.enter_context(tempfile.TemporaryDirectory(prefix='research-install-test-'))
        self.base = Path(self.directory)
        self.root = self.base/'source'
        deploy = self.root/'deploy/alfador-ai'
        deploy.mkdir(parents=True)
        for name in ('research.service', 'research-control.service', 'research.nginx.conf'):
            shutil.copy2(REPO/'deploy/alfador-ai'/name, deploy/name)
        self.unit = self.base/'etc/systemd/system/questlog-ai-research.service'
        self.control = self.unit.with_name('questlog-ai-research-control.service')
        self.snippet = self.base/'etc/nginx/snippets/questlog-alfador-ai-research.conf'
        self.enabled = self.base/'etc/nginx/sites-enabled'
        self.available = self.base/'etc/nginx/sites-available'
        self.backups = self.base/'backups'
        for directory in (self.unit.parent, self.snippet.parent, self.enabled, self.available, self.backups):
            directory.mkdir(parents=True, exist_ok=True)
        self.vhost = self.enabled/'questlog.casual-heroes.com'
        self.target = self.available/self.vhost.name
        self.target.write_text(VHOST)
        self.target.chmod(0o640)
        self.vhost.symlink_to(self.target)
        self.historical = self.vhost.with_name(self.vhost.name+'.backup-20261024')
        self.historical.write_text(VHOST)
        self.original = {self.target: self.target.read_bytes(), self.historical: self.historical.read_bytes()}
        # Real reviewed atomic writer, but no chown or actual command execution.
        self.transport = installer.transport()
        self.helper = self.transport.helpers()
        self.commands = []

        def run(argv):
            self.commands.append(argv)
            if argv[:2] == ['/usr/bin/systemctl', 'show']:
                return 'User=www-data\nGroup=www-data\n'
            if argv == ['/usr/sbin/nginx', '-T']:
                return 'user www-data;\n'
            return ''

        self.helper.run = Mock(side_effect=run)
        self.helper.receiver_probe = Mock()
        self.transport.helpers = lambda: self.helper
        self.transport.validate_pki = Mock()
        for name, value in (('ROOT', self.root), ('UNIT', self.unit), ('CONTROL', self.control),
                            ('SNIPPET', self.snippet), ('VHOST', self.vhost),
                            ('VHOST_BASES', (self.enabled, self.available)), ('BACKUPS', self.backups)):
            self.stack.enter_context(patch.object(installer, name, value))
        self.stack.enter_context(patch.object(installer, 'require_root'))
        self.stack.enter_context(patch.object(installer, 'transport', return_value=self.transport))
        self.stack.enter_context(patch.object(installer.os, 'chown'))
        real_secure = installer.secure

        def fixture_secure(path, helper, private=False, directory=False):
            # Exercise the real permission/type/link guard with only UID adapted.
            info = path.stat()
            if info.st_uid == 0:
                return real_secure(path, helper, private, directory)
            helper.check_parent_links(path)
            if path.is_symlink() or (directory and not path.is_dir()) or (not directory and not path.is_file()):
                raise RuntimeError('fixture_type_or_link')
            mode = stat.S_IMODE(info.st_mode)
            if mode & 0o7022 or (private and mode != (0o700 if directory else 0o600)):
                raise RuntimeError('fixture_permissions')

        self.stack.enter_context(patch.object(installer, 'secure', side_effect=fixture_secure))

    def assert_no_activation(self):
        self.assertFalse(any(command[0] == '/usr/bin/systemctl' and command[1] != 'show'
                             for command in self.commands))
        self.assertFalse(any(command[0] == '/usr/sbin/nginx' and command[1] not in ('-t', '-T')
                             for command in self.commands))

    def test_install_receipt_and_exact_hash_bound_rollback(self):
        result = installer.install()
        self.assertEqual(result['status'], 'installed_not_reloaded')
        receipt_path = Path(result['receipt'])
        self.assertEqual(stat.S_IMODE(receipt_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(receipt_path.parent.stat().st_mode), 0o700)
        self.assertEqual(installer.sha(receipt_path.read_bytes()), result['receipt_sha256'])
        receipt = json.loads(receipt_path.read_text())
        self.assertEqual(len(receipt['files']), 5)
        self.assertTrue(all(item['installed_state']['sha256'] for item in receipt['files']))
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertIn(['/usr/bin/systemd-analyze', 'verify', str(self.unit), str(self.control)], self.commands)
        rolled = installer.rollback(str(receipt_path), result['receipt_sha256'])
        self.assertEqual(rolled['status'], 'rolled_back_not_reloaded')
        for path, value in self.original.items():
            self.assertEqual(path.read_bytes(), value)
        self.assertTrue(self.vhost.is_symlink())
        for path in (self.unit, self.control, self.snippet):
            self.assertFalse(path.exists())
        self.assertEqual(len(list(receipt_path.parent.glob('removed-*'))), 3)
        self.assert_no_activation()

    def test_idempotent_install_does_not_claim_preexisting_files_for_rollback(self):
        installer.install()
        second = installer.install()
        self.assertEqual(json.loads(Path(second['receipt']).read_text())['files'], [])
        installer.rollback(second['receipt'], second['receipt_sha256'])
        self.assertTrue(self.unit.exists())
        self.assertIn(installer.INCLUDE, self.target.read_text())
        self.assert_no_activation()

    def test_existing_candidate_conflict_is_never_overwritten(self):
        self.control.write_text('Concurrent unrelated unit\n')
        with self.assertRaisesRegex(RuntimeError, 'existing_candidate_differs'):
            installer.install()
        self.assertEqual(self.control.read_text(), 'Concurrent unrelated unit\n')
        self.assertFalse(self.unit.exists())
        self.assert_no_activation()

    def test_rollback_rejects_receipt_tampering_before_any_write(self):
        result = installer.install()
        receipt = Path(result['receipt'])
        receipt.write_text(receipt.read_text()+' ')
        with self.assertRaisesRegex(RuntimeError, 'receipt_hash_mismatch'):
            installer.rollback(str(receipt), result['receipt_sha256'])
        self.assertTrue(self.unit.exists())
        self.assert_no_activation()

    def test_rollback_preserves_content_or_metadata_concurrent_edits(self):
        result = installer.install()
        self.control.chmod(0o640)
        with self.assertRaisesRegex(RuntimeError, 'concurrent_edit_preserved'):
            installer.rollback(result['receipt'], result['receipt_sha256'])
        self.assertTrue(self.unit.exists())  # preflight all files before any write
        self.assertIn(installer.INCLUDE, self.target.read_text())
        self.control.chmod(0o644)
        self.target.write_text(self.target.read_text()+'# Concurrent edit\n')
        with self.assertRaisesRegex(RuntimeError, 'concurrent_edit_preserved'):
            installer.rollback(result['receipt'], result['receipt_sha256'])
        self.assertTrue(self.unit.exists())

    def test_rollback_rejects_altered_backup(self):
        result = installer.install()
        receipt = Path(result['receipt'])
        saved = next(receipt.parent.glob('original-*'))
        saved.write_bytes(b'changed backup')
        with self.assertRaisesRegex(RuntimeError, 'backup_hash_or_metadata_mismatch'):
            installer.rollback(str(receipt), result['receipt_sha256'])
        self.assertTrue(self.unit.exists())

    def test_rollback_rejects_changed_vhost_symlink(self):
        result = installer.install()
        alternate = self.available/'alternate'
        alternate.write_text(VHOST)
        self.vhost.unlink()
        self.vhost.symlink_to(alternate)
        with self.assertRaisesRegex(RuntimeError, 'concurrent_vhost_link_edit'):
            installer.rollback(result['receipt'], result['receipt_sha256'])
        self.assertTrue(self.unit.exists())

    def test_receipt_cannot_authorize_an_unrelated_target_even_with_matching_digest(self):
        result = installer.install()
        path = Path(result['receipt'])
        receipt = json.loads(path.read_text())
        receipt['files'][0]['path'] = str(self.base/'unrelated')
        path.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(RuntimeError, 'unexpected_receipt_target'):
            installer.rollback(str(path), installer.sha(path.read_bytes()))
        self.assertTrue(self.unit.exists())

    def test_install_preserves_edit_made_after_candidate_atomic_write(self):
        atomic = self.helper.atomic_write

        def edit_after_write(path, value, metadata=None, expected=None):
            atomic(path, value, metadata, expected=expected)
            if path == self.control:
                path.write_bytes(b'Concurrent operator edit\n')

        self.helper.atomic_write = edit_after_write
        result = installer.install()
        self.assertEqual(result['status'], 'failed_no_reload')
        self.assertEqual(self.control.read_bytes(), b'Concurrent operator edit\n')
        self.assertFalse(self.unit.exists())
        self.assertNotIn('rollback_command', result)
        self.assert_no_activation()

    def test_failed_validation_restores_files_without_daemon_reload(self):
        original = self.helper.run.side_effect
        failed = False

        def fail_once(argv):
            nonlocal failed
            if argv[:2] == ['/usr/bin/systemd-analyze', 'verify'] and not failed:
                failed = True
                raise RuntimeError('synthetic_validation_failure')
            return original(argv)

        self.helper.run.side_effect = fail_once
        result = installer.install()
        self.assertEqual(result['status'], 'failed_no_reload')
        self.assertEqual(result['rollback_status'], 'restored_not_reloaded')
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.control.exists())
        for path, value in self.original.items():
            self.assertEqual(path.read_bytes(), value)
        self.assert_no_activation()
