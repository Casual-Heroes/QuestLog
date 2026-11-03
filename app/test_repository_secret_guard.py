import importlib.util
from pathlib import Path
from unittest import TestCase


MODULE_PATH = Path("scripts/security/check_staged_secrets.py")
SPEC = importlib.util.spec_from_file_location("questlog_secret_guard", MODULE_PATH)
secret_guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(secret_guard)


class RepositorySecretGuardTests(TestCase):
    def test_rejects_hardcoded_password_without_returning_value(self):
        value = "not-a-real-password"
        findings = secret_guard.scan_lines([
            ("migration.py", 8, "PASS" + f'WORD = "{value}"'),
        ])
        self.assertEqual(findings[0].rule, "hardcoded-credential")
        self.assertNotIn(value, repr(findings))

    def test_rejects_unquoted_dotenv_secret(self):
        findings = secret_guard.scan_lines([
            (".env", 2, "DB_PASS" + "WORD=actual-secret-value"),
        ])
        self.assertEqual(findings[0].rule, "hardcoded-credential")

    def test_rejects_unquoted_yaml_secret(self):
        findings = secret_guard.scan_lines([
            ("config.yml", 2, "pass" + "word: actual-secret-value"),
        ])
        self.assertEqual(findings[0].rule, "hardcoded-credential")

    def test_rejects_numeric_and_leading_hash_secrets(self):
        findings = secret_guard.scan_lines([
            (".env", 2, "DB_PASS" + "WORD=123456"),
            (".env", 3, "API_" + "KEY=#actual-secret-value"),
        ])
        self.assertEqual(
            [finding.rule for finding in findings],
            ["hardcoded-credential", "hardcoded-credential"],
        )

    def test_rejects_discord_webhook(self):
        findings = secret_guard.scan_lines([
            (
                "template.html",
                43,
                "https://discord.com/api/webhooks/123456789/"
                "abcdefghijklmnopqrstuvwxyz",
            ),
        ])
        self.assertEqual(findings[0].rule, "discord-webhook")

    def test_rejects_matrix_token_prefix(self):
        findings = secret_guard.scan_lines([
            ("script.py", 4, 'TO' + 'KEN = "mct_' + 'abcdefghijklmnopqrstuvwxyz"'),
        ])
        self.assertEqual(
            {finding.rule for finding in findings},
            {"known-token-prefix", "hardcoded-credential"},
        )

    def test_allows_environment_lookup(self):
        findings = secret_guard.scan_lines([
            ("settings.py", 10, 'PASSWORD = os.getenv("DB_PASSWORD")'),
        ])
        self.assertEqual(findings, [])

    def test_allows_empty_example_value(self):
        findings = secret_guard.scan_lines([
            (".env.example", 2, "DB_PASS" + "WORD="),
        ])
        self.assertEqual(findings, [])

    def test_allows_template_variable(self):
        findings = secret_guard.scan_lines([
            ("overlay.html", 5, "const TOKEN = '{{ token }}';"),
        ])
        self.assertEqual(findings, [])

    def test_allows_obvious_url_userinfo_test_fixture(self):
        findings = secret_guard.scan_lines([
            ("test_security.py", 4, "https://admin:password@example.test/path"),
        ])
        self.assertEqual(findings, [])

    def test_rejects_non_placeholder_url_credential(self):
        findings = secret_guard.scan_lines([
            (
                "settings.py", 4,
                "https://service:" + "actual-value@example.test/path",
            ),
        ])
        self.assertEqual(findings[0].rule, "credential-in-url")
