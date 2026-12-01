"""Verifier uses only fixed origin reads; no live root checks in this fixture."""
import importlib.util
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[2]/'scripts/security/verify_alfador_ai_research.py'
spec = importlib.util.spec_from_file_location('research_verifier_test', PATH)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class ResearchVerifierTests(TestCase):
    def test_probe_is_fixed_origin_no_redirect_proxy_or_credentials(self):
        with patch.object(verifier, 'run', return_value='{}\n403') as run:
            self.assertEqual(verifier.probe('/api/v1/alfador-ai/research/end/', 'POST'), (403, '{}'))
        args = run.call_args.args[0]
        self.assertIn('--noproxy', args)
        self.assertIn(verifier.HOST+':443:127.0.0.1', args)
        self.assertNotIn('--location', args)
        self.assertNotIn('--insecure', args)
        self.assertNotIn('--header', args)
        self.assertNotIn('--data', args)

    def test_no_runtime_install_or_registration_command(self):
        source = PATH.read_text()
        for forbidden in ('systemctl\', \'restart', 'systemctl\', \'reload',
                          "'configure'", "'--enable-build-write'", 'check=False, shell=True'):
            self.assertNotIn(forbidden, source)
