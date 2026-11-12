import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

PATH = Path(__file__).resolve().parents[2] / 'scripts/security/install_alfador_ai_transport.py'
spec = importlib.util.spec_from_file_location('ai_transport_installer_test', PATH)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

VHOST = '''server {
    server_name questlog.casual-heroes.com;
    location / { proxy_pass http://unix:/run/casualheroes/casualheroes.sock; }
    listen 443 ssl;
}
server {
    server_name questlog.casual-heroes.com;
    listen 80;
    return 301 https://$host$request_uri;
}
'''


class TransportInstallerTests(SimpleTestCase):
    def test_render_changes_only_https_block_and_keeps_normal_site_proxy(self):
        rendered = installer.render(VHOST)
        self.assertIn('proxy_pass http://unix:/run/casualheroes/casualheroes.sock;', rendered)
        self.assertEqual(rendered.count(installer.INCLUDE), 1)
        for directive in installer.TLS:
            self.assertEqual(rendered.count(directive), 1)
        self.assertEqual(rendered.split('server {')[2], VHOST.split('server {')[2])

    def test_idempotent_and_never_requires_certificates_for_ordinary_visitors(self):
        rendered = installer.render(VHOST)
        self.assertEqual(installer.render(rendered), rendered)
        self.assertIn('ssl_verify_client optional;', rendered)
        self.assertNotIn('ssl_verify_client on;', rendered)

    def test_conflicting_tls_policy_is_not_overwritten(self):
        for directive in ('ssl_verify_client off;', 'ssl_client_certificate /other/ca.crt;',
                          'ssl_crl /other/ca.crl;', 'ssl_verify_depth 5;'):
            with self.subTest(directive=directive), self.assertRaisesRegex(RuntimeError, 'existing_tls_policy_needs_review'):
                installer.render(VHOST.replace('    listen 443 ssl;', '    ' + directive + '\n    listen 443 ssl;'))

    def test_unexpected_layout_and_identity_fail_closed(self):
        for source in (VHOST.replace('server {', 'server { # changed layout', 1),
                       VHOST.replace('questlog.casual-heroes.com', 'other.invalid', 1),
                       VHOST.replace('listen 443 ssl;', 'listen 9443 ssl;')):
            with self.subTest(source=source), self.assertRaises(RuntimeError):
                installer.render(source)

    def test_existing_inline_location_or_duplicate_include_requires_review(self):
        for source in (
            VHOST.replace('    listen 443 ssl;', '    location = /api/v1/alfador-ai/introspect/ { return 403; }\n    listen 443 ssl;'),
            VHOST.replace('    listen 443 ssl;', '    ' + installer.INCLUDE + '\n    ' + installer.INCLUDE + '\n    listen 443 ssl;'),
        ):
            with self.subTest(source=source), self.assertRaises(RuntimeError):
                installer.render(source)

    def test_private_listener_cannot_be_installed_as_public_tcp(self):
        content = (PATH.parents[2] / 'deploy/alfador-ai/introspection.gunicorn.py').read_text()
        self.assertIn("bind = 'unix:/run/questlog-ai/introspect.sock'", content)
        self.assertIn('AI introspection requires its dedicated private Unix listener', content)
        unit = (PATH.parents[2] / 'deploy/alfador-ai/introspection.service').read_text()
        self.assertIn('NoNewPrivileges=true', unit)
        self.assertIn('RuntimeDirectoryMode=0750', unit)
        self.assertIn('MemoryMax=256M', unit)
