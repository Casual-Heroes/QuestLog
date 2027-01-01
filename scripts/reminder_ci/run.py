"""Run the release checks against this checkout with synthetic settings only."""

import os
import secrets
import sys
import unittest
from importlib import import_module
from pathlib import Path

import django
from django.conf import settings

REQUIRED = {
    "test_exact_google_consent_endpoint",
    "test_exact_callback_owner_browser_and_single_use",
    "test_independent_disconnect_and_same_mailbox",
    "test_sends_one_due_reminder_only_to_verified_mailbox",
    "test_current_owner_can_search_but_send_grant_cannot_read",
    "test_panel_form_and_secure_owner_save",
}


def main() -> int:
    attempts = []

    def offline(event: str, args: tuple) -> None:
        if event == "socket.connect":
            attempts.append(event)
            raise RuntimeError("External connections forbidden in reminder tests")

    sys.addaudithook(offline)
    here = Path(__file__).resolve().parent
    root = here.parents[1]
    sys.path[:0] = [str(here), str(root)]
    settings.configure(
        SECRET_KEY=secrets.token_hex(48),
        ALLOWED_HOSTS=["testserver"],
        ROOT_URLCONF="app.alfador_ai.urls",
        STATIC_URL="/static/",
        TEMPLATES=[
            {
                "BACKEND": "django.template.backends.django.DjangoTemplates",
                "DIRS": [root / "app/questlog_web/templates"],
            }
        ],
    )
    # The imported listener validates configuration at import. Tests use SQLite only.
    os.environ.clear()
    os.environ.update(
        AUDIT_LOG_SALT=secrets.token_hex(32),
        DB_HOST="offline.invalid",
        DB_USERNAME="fixture",
        DB_PASSWORD=secrets.token_hex(32),
    )
    django.setup()
    checks = import_module("test_reminder_release")
    suite = unittest.defaultTestLoader.loadTestsFromModule(checks)
    names = {
        test.id().split(".")[-1]
        for group in suite
        if isinstance(group, unittest.TestSuite)
        for test in group
        if isinstance(test, unittest.TestCase)
    }
    outcome = unittest.TextTestRunner(verbosity=2).run(suite)
    if REQUIRED - names:
        print("Required checks missing:", sorted(REQUIRED - names), file=sys.stderr)
    if attempts:
        print("Connection attempted during offline checks", file=sys.stderr)
    return int(
        bool(
            attempts
            or outcome.testsRun < len(REQUIRED)
            or REQUIRED - names
            or outcome.skipped
            or outcome.expectedFailures
            or not outcome.wasSuccessful()
        )
    )


if __name__ == "__main__":
    sys.exit(main())
