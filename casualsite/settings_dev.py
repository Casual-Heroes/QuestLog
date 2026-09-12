"""Isolated settings for local and loopback-only QuestLog development."""

import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F401,F403


if not IS_NON_PRODUCTION:
    raise ImproperlyConfigured(
        "casualsite.settings_dev requires QUESTLOG_ENVIRONMENT=development, "
        "test, or staging."
    )

# TEST now enforces the nonce policy after the full template and runtime-style
# sweep. Standard Alpine still requires JavaScript evaluation, so unsafe-eval
# remains the one explicit compatibility exception until Alpine is replaced by
# its CSP build or removed.
CSP_INCLUDE_NONCE_IN = ("script-src", "style-src")
CSP_SCRIPT_SRC = (
    "'self'",
    "'unsafe-eval'",
    "https://unpkg.com",
    "https://cdn.jsdelivr.net",
    "https://cdnjs.cloudflare.com",
    "https://static.cloudflareinsights.com",
    "https://js.stripe.com",
    "https://challenges.cloudflare.com",
)
CSP_SCRIPT_SRC_ATTR = ("'none'",)
CSP_STYLE_SRC = (
    "'self'",
    "https://cdnjs.cloudflare.com",
    "https://challenges.cloudflare.com",
)
CSP_STYLE_SRC_ATTR = ("'none'",)
CSP_OBJECT_SRC = ("'none'",)
CSP_REPORT_URI = ("/csp-violations/",)
CSP_REPORT_ONLY = False

# Retain the TEST middleware for adding the request nonce to inert Django
# json_script blocks. Its separate report-only header is disabled because the
# strict policy above is now the enforced TEST policy.
MIDDLEWARE = list(MIDDLEWARE)
MIDDLEWARE.insert(
    MIDDLEWARE.index('csp.middleware.CSPMiddleware') + 1,
    'app.csp_report_only_middleware.StrictCSPReportOnlyMiddleware',
)
CSP_STRICT_REPORT_ONLY_POLICY = ""

DEBUG = True

ALLOWED_HOSTS = [
    '127.0.0.1',
    'localhost',
    'testserver',
]
CSRF_TRUSTED_ORIGINS = [
    'http://127.0.0.1:8101',
    'http://localhost:8101',
    'http://127.0.0.1:8001',
    'http://localhost:8001',
    'https://127.0.0.1:5443',
    'https://localhost:5443',
]
CSRF_FAILURE_VIEW = 'app.questlog_web.views_auth.csrf_failure'

SESSION_COOKIE_DOMAIN = None
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_DOMAIN = None
CSRF_COOKIE_SECURE = False

SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
X_FRAME_OPTIONS = 'SAMEORIGIN'
# Staging embeds the local Twitch panel preview inside its authenticated setup
# page. Production keeps the global ``frame-ancestors 'none'`` policy.
CSP_FRAME_ANCESTORS = ("'self'",)

EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
DEFAULT_FROM_EMAIL = 'QuestLog Development <dev-null@localhost>'

_dev_state_root = Path(
    os.getenv('QUESTLOG_DEV_STATE_ROOT', BASE_DIR / '.dev-state')
)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': str(_dev_state_root / 'cache'),
    }
}
STATIC_ROOT = str(_dev_state_root / 'staticfiles')
MEDIA_ROOT = str(_dev_state_root / 'media')

# TEST reads the same immutable, hash-validated game-data releases as the
# production application. Import/activation remains an explicit operator task.
NRFTW_RELEASE_ROOT = os.getenv(
    'NRFTW_RELEASE_ROOT', str(BASE_DIR / 'app' / 'runtime_data' / 'nrftw')
)
MORTAL_SHELL_2_RELEASE_ROOT = os.getenv(
    'MORTAL_SHELL_2_RELEASE_ROOT',
    str(BASE_DIR / 'app' / 'runtime_data' / 'mortal_shell_2'),
)

# Exposed as a single policy flag for new integrations. Existing integrations
# are also neutralized by blank credentials in the base settings module.
OUTBOUND_MUTATIONS_ENABLED = False
