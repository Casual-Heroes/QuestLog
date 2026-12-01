"""Source install/render tests; never invoke root installation or real services."""
import importlib.util
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

path=Path(__file__).resolve().parents[2]/'scripts/security/install_tracker_gameplay_stream.py'
spec=importlib.util.spec_from_file_location('tracker_stream_installer',path)
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


class GameplayInstallTests(TestCase):
    def source(self):
        return ('server {\n    listen 80;\n    server_name questlog.casual-heroes.com;\n}\n'
            'server {\n    listen 443 ssl;\n    server_name questlog.casual-heroes.com;\n    location / { proxy_pass http://app; }\n}\n')

    def test_exact_https_only_idempotent(self):
        candidate=installer.render(self.source())
        self.assertEqual(candidate.count(installer.INCLUDE),1)
        self.assertEqual(installer.render(candidate),candidate)
        self.assertNotIn(installer.INCLUDE,candidate.split('listen 443')[0].split('server {')[1])

    def test_unexpected_layout_or_identity_rejected(self):
        for source in (self.source().replace('server {','  server {'),
                self.source().replace('questlog.casual-heroes.com','other.invalid'),
                self.source().replace('443','8443')):
            with self.assertRaises(RuntimeError):installer.render(source)

    def test_existing_prefix_duplicate_include_rejected(self):
        for value in (self.source().replace('location /','location /api/v1/alfador-tracker/gameplay/stream/'),
                installer.render(self.source()).replace(installer.INCLUDE,installer.INCLUDE+'\n'+installer.INCLUDE)):
            with self.assertRaises(RuntimeError):installer.render(value)

    def test_nonroot_fails_before_io(self):
        with patch.object(installer.os,'geteuid',return_value=1000),patch.object(installer,'helpers') as helper:
            with self.assertRaisesRegex(RuntimeError,'root_required'):installer.install()
            helper.assert_not_called()

    def test_exact_sidecar_source_has_no_placeholder_and_preserves_sanitizer(self):
        root=path.parents[2]
        unit=(root/'deploy/alfador-tracker/gameplay-stream.service').read_text()
        self.assertNotIn('REPLACE_WITH',unit)
        self.assertIn('User=www-data',unit)
        snippet=(root/'deploy/alfador-tracker/gameplay-stream.nginx.conf').read_text()
        self.assertIn('include /etc/nginx/questlog-error-logging.conf;',snippet)
        self.assertIn('proxy_buffering off;',snippet)
