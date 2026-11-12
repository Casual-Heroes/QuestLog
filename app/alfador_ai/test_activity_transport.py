"""Fixed transport rendering and isolated TLS boundary; no production reload."""
from datetime import datetime, timedelta, timezone
import importlib.util
import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.test import SimpleTestCase
import requests

from .test_transport_install import VHOST, installer as original

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('activity_installer_test', ROOT / 'scripts/security/install_alfador_ai_activity.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ActivityTransportTests(SimpleTestCase):
    def test_render_is_additive_idempotent_and_preserves_existing_identity_and_http(self):
        before = original.render(VHOST)
        after = installer.render(before)
        self.assertEqual(after.count(installer.INCLUDE), 1)
        self.assertEqual(installer.render(after), after)
        self.assertEqual(after.replace('\n    ' + installer.INCLUDE, ''), before)

    def test_missing_or_conflicting_trust_and_inline_activity_require_review(self):
        before = original.render(VHOST)
        for value in (VHOST, before.replace('ssl_verify_client optional;', 'ssl_verify_client off;'),
                before.replace('server_name questlog.casual-heroes.com;', 'server_name other.invalid;'),
                before.replace('listen 443 ssl;', 'listen 443 ssl;\n location = /api/v1/alfador-ai/steam-activity/ { return 403; }')):
            with self.assertRaises(RuntimeError):
                installer.render(value)

    def test_private_worker_and_nginx_bounds_are_isolated(self):
        activity = (ROOT / 'deploy/alfador-ai/activity.gunicorn.py').read_text()
        introspection = (ROOT / 'deploy/alfador-ai/introspection.gunicorn.py').read_text()
        self.assertIn('backlog = 32', activity)
        self.assertIn('timeout = 10', activity)
        self.assertIn('timeout = 5', introspection)
        self.assertIn("bind = 'unix:/run/questlog-ai-activity/activity.sock'", activity)
        nginx = (ROOT / 'deploy/alfador-ai/activity.nginx.conf').read_text()
        for directive in ('proxy_pass_request_headers off;', 'proxy_cache off;', 'proxy_next_upstream off;',
                'proxy_read_timeout 8s;', 'if ($ssl_client_verify != SUCCESS) { return 403; }'):
            self.assertIn(directive, nginx)

    @unittest.skipUnless(os.environ.get('QUESTLOG_TEST_NGINX_LOGGING') == '1', 'Explicit isolated local nginx integration gate')
    def test_real_nginx_certificate_boundary_and_header_stripping(self):
        # A disposable TLS listener and ephemeral CA. Only the test upstream is
        # replaced; the candidate location's access/header directives are real.
        from http.server import HTTPServer, BaseHTTPRequestHandler
        from threading import Thread
        received = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                received.append(dict(self.headers))
                self.send_response(200)
                self.send_header('Content-Length', '2')
                self.end_headers()
                self.wfile.write(b'{}')
        backend = HTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=backend.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(backend.server_close)
        self.addCleanup(backend.shutdown)
        with tempfile.TemporaryDirectory(prefix='ql-ai-activity-tls-') as directory:
            root = Path(directory)
            now = datetime.now(timezone.utc)
            ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Ephemeral activity test CA')])
            ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(hours=1)).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
                .sign(ca_key, hashes.SHA256()))
            (root / 'ca.crt').write_bytes(ca.public_bytes(serialization.Encoding.PEM))
            for role, usage in (('server', ExtendedKeyUsageOID.SERVER_AUTH), ('client', ExtendedKeyUsageOID.CLIENT_AUTH)):
                key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                builder = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, role)]))
                    .issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
                    .add_extension(x509.ExtendedKeyUsage([usage]), False)
                    .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]) if role == 'server'
                        else x509.SubjectAlternativeName([x509.UniformResourceIdentifier('urn:alfador:workload:alfador-core-server-b')]), False))
                (root / (role + '.crt')).write_bytes(builder.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
                path = root / (role + '.key')
                path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
                path.chmod(0o600)
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                port = reservation.getsockname()[1]
            location = (ROOT / 'deploy/alfador-ai' / getattr(self, 'transport_source', 'activity.nginx.conf')).read_text().replace(
                getattr(self, 'transport_upstream', 'http://unix:/run/questlog-ai-activity/activity.sock'),
                'http://127.0.0.1:' + str(backend.server_port))
            if getattr(self, 'control_upstream', None):
                location = location.replace(self.control_upstream, 'http://127.0.0.1:' + str(backend.server_port))
            # Temporary test config has no production error receiver dependency.
            location = location.replace('include /etc/nginx/questlog-error-logging.conf;', 'error_log /dev/null;')
            config = root / 'nginx.conf'
            config.write_text(f'''pid {root}/nginx.pid;
daemon off;
master_process off;
error_log /dev/null;
events {{ worker_connections 32; }}
http {{ access_log off; client_body_temp_path {root}/body; proxy_temp_path {root}/proxy;
server {{ listen 127.0.0.1:{port} ssl; ssl_certificate {root}/server.crt; ssl_certificate_key {root}/server.key;
ssl_client_certificate {root}/ca.crt; ssl_verify_client optional;
location = / {{ return 200 "public"; }}
{location}
}} }}
''')
            process = subprocess.Popen(['/usr/sbin/nginx', '-p', str(root) + '/', '-c', str(config), '-e', '/dev/null'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        self.fail('Isolated activity nginx startup failed')
                    try:
                        with socket.create_connection(('127.0.0.1', port), timeout=.1):
                            break
                    except OSError:
                        time.sleep(.02)
                else:
                    self.fail('Isolated activity TLS listener unavailable')
                with requests.Session() as client:
                    client.trust_env = False
                    base = 'https://127.0.0.1:' + str(port)
                    options = {'verify': str(root / 'ca.crt'), 'timeout': 3}
                    route = base + getattr(self, 'transport_route', '/api/v1/alfador-ai/steam-activity/')
                    self.assertEqual(client.get(base + '/', **options).status_code, 200)
                    self.assertEqual(client.post(route, json={}, headers={'X-QuestLog-MTLS-Verify': 'SUCCESS'}, **options).status_code, 403)
                    options['cert'] = (str(root / 'client.crt'), str(root / 'client.key'))
                    for header in ('Cookie', 'Authorization', 'Origin', 'X-Owner-User', 'X-Listener-Key', 'X-User-Id', 'X-QuestLog-Actor-User'):
                        self.assertEqual(client.post(route, json={}, headers={header: 'forbidden'}, **options).status_code, 400)
                    self.assertEqual(client.post(route, json={}, headers={'X-QuestLog-MTLS-Verify': 'FAILURE',
                        'X-QuestLog-MTLS-Cert': 'spoofed', 'X-Untrusted': 'not-forwarded'}, **options).status_code, 200)
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0]['X-QuestLog-MTLS-Verify'], 'SUCCESS')
                self.assertNotIn('X-Untrusted', received[0])
                self.assertNotEqual(received[0]['X-QuestLog-MTLS-Cert'], 'spoofed')
            finally:
                process.terminate()
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=3)
