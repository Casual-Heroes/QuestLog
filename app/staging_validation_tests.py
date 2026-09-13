import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values

from app.staging_validation import validate_staging_environment


class StagingValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.env_file = Path(self.temp_directory.name) / "staging.env"
        self.env_file.write_text("QUESTLOG_ENVIRONMENT=staging\n")
        self.env_file.chmod(0o600)
        self.settings = SimpleNamespace(
            QUESTLOG_ENVIRONMENT="staging",
            STAGING_HOSTNAME="staging.questlog.casual-heroes.com",
            BASE_DIR=Path("/srv/ch-webserver-staging"),
            DATABASES={
                "default": {
                    "NAME": "questlog_app_staging", "USER": "questlog_app_staging",
                },
                "warden": {
                    "NAME": "warden_staging", "USER": "warden_staging",
                },
            },
        )
        self.environment = {
            "DJANGO_SETTINGS_MODULE": "casualsite.settings_staging",
            "QUESTLOG_ENV_FILE": str(self.env_file),
            "QUESTLOG_STAGING_STATE_ROOT": "/var/lib/casualheroes-staging",
        }

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_accepts_isolated_staging_configuration(self):
        report = validate_staging_environment(self.settings, self.environment)
        self.assertEqual(report["environment"], "staging")
        self.assertFalse(report["agents_enabled"])

    def test_rejects_production_code_directory(self):
        self.settings.BASE_DIR = Path("/srv/ch-webserver")
        with self.assertRaisesRegex(ImproperlyConfigured, "production code"):
            validate_staging_environment(self.settings, self.environment)

    def test_rejects_code_nested_inside_production_checkout(self):
        self.settings.BASE_DIR = Path("/srv/ch-webserver/staging")
        with self.assertRaisesRegex(ImproperlyConfigured, "production code"):
            validate_staging_environment(self.settings, self.environment)

    def test_rejects_shared_or_non_staging_database(self):
        self.settings.DATABASES["warden"]["NAME"] = "questlog_app_staging"
        self.settings.DATABASES["warden"]["USER"] = "root"
        with self.assertRaises(ImproperlyConfigured):
            validate_staging_environment(self.settings, self.environment)

    def test_rejects_agent_or_role_execution(self):
        for key in (
            "WARDEN_USER_AGENTS_AVAILABLE",
            "WARDEN_ROLE_EXECUTION_AVAILABLE",
        ):
            environment = dict(self.environment, **{key: "true"})
            with self.subTest(key=key):
                with self.assertRaisesRegex(ImproperlyConfigured, key):
                    validate_staging_environment(self.settings, environment)

    def test_accepts_explicit_zero_token_platform_monitoring(self):
        environment = dict(self.environment, **{
            "WARDEN_STAGING_PLATFORM_MONITORING_APPROVED": "true",
            "WARDEN_OBSERVABILITY_CAPTURE_ENABLED": "true",
            "WARDEN_PLATFORM_OBSERVERS_AVAILABLE": "true",
            "WARDEN_TRAFFIC_CAPTURE_PERCENT": "0",
        })
        report = validate_staging_environment(self.settings, environment)
        self.assertTrue(report["platform_observers_enabled"])
        self.assertTrue(report["observability_capture_enabled"])
        self.assertEqual(report["routine_traffic_sample_percent"], 0)
        self.assertFalse(report["ai_provider_configured"])

    def test_rejects_unapproved_or_partial_platform_monitoring(self):
        environments = (
            dict(self.environment, WARDEN_PLATFORM_OBSERVERS_AVAILABLE="true"),
            dict(
                self.environment,
                WARDEN_STAGING_PLATFORM_MONITORING_APPROVED="true",
                WARDEN_OBSERVABILITY_CAPTURE_ENABLED="true",
                WARDEN_PLATFORM_OBSERVERS_AVAILABLE="false",
            ),
            dict(
                self.environment,
                WARDEN_STAGING_PLATFORM_MONITORING_APPROVED="true",
                WARDEN_OBSERVABILITY_CAPTURE_ENABLED="true",
                WARDEN_PLATFORM_OBSERVERS_AVAILABLE="true",
                WARDEN_TRAFFIC_CAPTURE_PERCENT="1",
            ),
        )
        for environment in environments:
            with self.subTest(environment=environment):
                with self.assertRaises(ImproperlyConfigured):
                    validate_staging_environment(self.settings, environment)

    def test_rejects_provider_or_production_service_secret(self):
        for key in (
            "WARDEN_OPENAI_API_KEY",
            "STRIPE_SECRET_KEY",
            "TWITCH_CLIENT_ID",
            "YOUTUBE_CLIENT_SECRET",
        ):
            environment = dict(self.environment, **{key: "secret"})
            with self.subTest(key=key):
                with self.assertRaisesRegex(ImproperlyConfigured, key):
                    validate_staging_environment(self.settings, environment)

    def test_rejects_world_readable_environment_file(self):
        self.env_file.chmod(0o644)
        with self.assertRaisesRegex(ImproperlyConfigured, "permissions"):
            validate_staging_environment(self.settings, self.environment)

    def test_deployment_templates_use_isolated_paths_and_disabled_flags(self):
        project_root = Path(__file__).resolve().parent.parent
        values = dotenv_values(
            project_root / "deploy/systemd/questlog-staging.env.example"
        )
        self.assertEqual(values["QUESTLOG_ENVIRONMENT"], "staging")
        self.assertEqual(values["DJANGO_DB_NAME"], "questlog_app_staging")
        self.assertEqual(values["WARDEN_DB_NAME"], "warden_staging")
        self.assertEqual(values["WARDEN_USER_AGENTS_AVAILABLE"], "false")
        self.assertEqual(
            values["WARDEN_STAGING_PLATFORM_MONITORING_APPROVED"], "false"
        )
        self.assertEqual(values["WARDEN_PLATFORM_OBSERVERS_AVAILABLE"], "false")
        self.assertEqual(values["WARDEN_ROLE_EXECUTION_AVAILABLE"], "false")
        service = (
            project_root / "deploy/systemd/casualheroes-staging.service"
        ).read_text()
        self.assertIn("WorkingDirectory=/srv/ch-webserver-staging", service)
        self.assertIn("/run/casualheroes-staging/", service)
        self.assertNotIn("/run/casualheroes/casualheroes.sock", service)
        self.assertIn("PrivateNetwork=true", service)
        self.assertIn("RestrictAddressFamilies=AF_UNIX", service)
        self.assertIn("ProtectProc=invisible", service)
        self.assertIn("--no-control-socket", service)

        staging_settings = (
            project_root / "casualsite/settings_staging.py"
        ).read_text()
        base_settings = (
            project_root / "casualsite/settings.py"
        ).read_text()
        self.assertIn("STATICFILES_DIRS = _staging_static_dirs", staging_settings)
        self.assertIn(
            "Staging static sources cannot reference the production checkout",
            staging_settings,
        )

        self.assertIn(
            "if not IS_NON_PRODUCTION and _WARDEN_SECRETS.exists()",
            base_settings,
        )
        self.assertNotIn("os.path.join(BASE_DIR, 'app/static')", base_settings)

        code_preparer = (
            project_root / "deploy/bin/prepare-questlog-staging-code"
        ).read_text()
        self.assertIn("git@github.com:Casual-Heroes/QuestLog.git", code_preparer)
        self.assertIn("checkout --detach", code_preparer)
        self.assertIn('cat-file -e "$COMMIT^{commit}"', code_preparer)
        self.assertIn('python3 -m venv "$TARGET/chwebsiteprj"', code_preparer)
        self.assertNotIn('python3 -m venv "$BUILD_ROOT/chwebsiteprj"', code_preparer)
        self.assertIn("refusing to overwrite it", code_preparer)
        self.assertIn("Service activation: not included", code_preparer)
        self.assertNotIn("systemctl enable", code_preparer)
        self.assertNotIn("WARDEN_PLATFORM_OBSERVERS_AVAILABLE=true", code_preparer)

        data_preparer = (
            project_root / "deploy/bin/prepare-questlog-staging-data"
        ).read_text()
        self.assertIn("refusing to overwrite it", data_preparer)
        self.assertIn("WARDEN_PLATFORM_OBSERVERS_AVAILABLE=false", data_preparer)
        self.assertIn(
            "WARDEN_STAGING_PLATFORM_MONITORING_APPROVED=false", data_preparer
        )
        self.assertIn("WARDEN_OBSERVABILITY_CAPTURE_ENABLED=false", data_preparer)
        self.assertIn("WARDEN_TRAFFIC_CAPTURE_PERCENT=0", data_preparer)
        self.assertIn("GRANT ALL PRIVILEGES ON $DJANGO_DATABASE.*", data_preparer)
        self.assertIn("GRANT ALL PRIVILEGES ON $WARDEN_DATABASE.*", data_preparer)
        self.assertNotIn("GRANT ALL PRIVILEGES ON *.*", data_preparer)
        self.assertIn('--defaults-extra-file="$MYSQL_AUTH_FILE"', data_preparer)
        self.assertIn("--prompt-db-password", data_preparer)
        self.assertNotIn("mysql --protocol=socket", data_preparer)
        self.assertNotIn("systemctl enable", data_preparer)

        monitoring_control = (
            project_root / "deploy/bin/set-questlog-staging-monitoring"
        ).read_text()
        self.assertIn("ENABLE-ZERO-TOKEN-STAGING-MONITORING", monitoring_control)
        self.assertIn("DISABLE-STAGING-MONITORING", monitoring_control)
        self.assertIn("WARDEN_OPENAI_API_KEY", monitoring_control)
        self.assertIn("WARDEN_TRAFFIC_CAPTURE_PERCENT", monitoring_control)
        self.assertNotIn("systemctl enable", monitoring_control)

    def test_production_monitoring_has_guarded_operator_control(self):
        project_root = Path(__file__).resolve().parent.parent
        control = (
            project_root / "deploy/bin/set-questlog-production-monitoring"
        ).read_text(encoding="utf-8")
        self.assertIn("ENABLE-ZERO-TOKEN-PRODUCTION-MONITORING", control)
        self.assertIn("DISABLE-PRODUCTION-MONITORING", control)
        self.assertIn("WARDEN_TRAFFIC_CAPTURE_PERCENT=0", control)
        self.assertIn("WARDEN_OPENAI_API_KEY=", control)
        self.assertIn("validate_warden_production_monitoring", control)
        self.assertIn("mariadb-dump", control)


if __name__ == "__main__":
    unittest.main()
