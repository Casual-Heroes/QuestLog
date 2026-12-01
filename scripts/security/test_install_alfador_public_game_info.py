"""Source-only transport safety tests; never install/reload or invoke sudo."""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT=Path('/srv/ch-webserver')
spec=importlib.util.spec_from_file_location('public_info_installer',ROOT/'scripts/security/install_alfador_public_game_info.py')
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def test_only_exact_managed_files(self):
        content=installer.candidates()
        self.assertEqual(set(content),{installer.UNIT,installer.CONTROL,installer.TIMER,installer.CONFIG,installer.SNIPPET})
    def test_config_installs_disabled_without_refresh(self):
        config=json.loads(installer.candidates()[installer.CONFIG])
        self.assertFalse(config['enabled']);self.assertFalse(config['refresh_enabled'])
        self.assertFalse(config['shared_budget_verified']);self.assertEqual(config['watchlist'],[])
    def test_execute_requires_mtls_and_strips_headers(self):
        snippet=installer.candidates()[installer.SNIPPET].decode()
        execute=snippet.split('location = /api/v1/alfador-ai/game-info/execute/ {')[1]
        for line in ('if ($ssl_client_verify != SUCCESS) { return 403; }','proxy_pass_request_headers off;',
            'client_max_body_size 16k;','proxy_next_upstream off;'):
            self.assertIn(line,execute)
    def test_not_native_workers_or_activity(self):
        unit=installer.candidates()[installer.UNIT].decode()
        self.assertIn('--workers 2 --threads 1 --timeout 12',unit)
        self.assertNotIn('research_wsgi',unit);self.assertNotIn('activity_wsgi',unit)
    def test_vhost_render_https_only_with_existing_trust(self):
        raw='server {\n    listen 80;\n    server_name questlog.casual-heroes.com;\n}\nserver {\n    listen 443 ssl;\n    server_name questlog.casual-heroes.com;\n    ssl_verify_client optional;\n    ssl_verify_depth 2;\n    ssl_client_certificate /etc/questlog-ai/pki/ca.crt;\n    ssl_crl /etc/questlog-ai/pki/ca.crl;\n}\n'
        raw=raw.replace('    ssl_verify_client optional;',
            '    include /etc/nginx/snippets/questlog-alfador-ai.conf;\n    ssl_verify_client optional;')
        rendered=installer.render(raw)
        self.assertEqual(rendered.count(installer.INCLUDE),1)
        self.assertNotIn(installer.INCLUDE,rendered.split('server {')[1])
    def test_unreviewed_vhost_rejected(self):
        with self.assertRaises(RuntimeError):installer.render('server {\n    listen 443 ssl;\n}\n')
    def test_private_data_and_tokens_not_in_nginx_logging(self):
        snippet=installer.candidates()[installer.SNIPPET].decode()
        self.assertNotIn('$request_body',snippet);self.assertNotIn('$http_authorization;',snippet)
        self.assertIn('include /etc/nginx/questlog-error-logging.conf;',snippet)


if __name__=='__main__':unittest.main()
