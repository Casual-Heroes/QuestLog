import base64
import json
import time
from importlib.metadata import version

import jwt
from django.test import SimpleTestCase
from packaging.version import Version


class DependencySecurityRegressionTests(SimpleTestCase):
    def test_security_patched_python_dependency_floors(self):
        minimum_versions = {
            'anyio': '4.14.2',
            'PyJWT': '2.15.0',
            'soupsieve': '2.9.0',
            'urllib3': '2.8.0',
        }

        for package, minimum in minimum_versions.items():
            with self.subTest(package=package):
                self.assertGreaterEqual(
                    Version(version(package)),
                    Version(minimum),
                )

    def test_pyjwt_does_not_mutate_reused_decode_options(self):
        options = {'verify_signature': False}
        secret = 'dependency-security-regression-secret'
        token = jwt.encode(
            {'exp': int(time.time()) - 3600, 'subject': 'expired'},
            secret,
            algorithm='HS256',
        )

        jwt.decode(token, options=options)
        self.assertEqual(options, {'verify_signature': False})

        options['verify_signature'] = True
        with self.assertRaises(jwt.ExpiredSignatureError):
            jwt.decode(
                token,
                secret,
                algorithms=['HS256'],
                options=options,
            )

    def test_pyjwt_wraps_recursive_payload_parse_failure(self):
        encode = lambda value: base64.urlsafe_b64encode(value).rstrip(b'=')
        header = encode(json.dumps({'alg': 'HS256'}).encode('utf-8'))
        payload = encode(b'[' * 2000 + b']' * 2000)
        token = b'.'.join((header, payload, encode(b'not-a-signature'))).decode()

        with self.assertRaises(jwt.DecodeError):
            jwt.decode(token, options={'verify_signature': False})
