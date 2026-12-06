"""
Django settings for the QuestLog / Casual Heroes web app.
"""

from pathlib import Path
import hashlib
import hmac
import os
import pwd
from django.core.exceptions import ImproperlyConfigured
from casualsite.env_security import (
    UnsafeSecretFile,
    load_secret_env,
    repository_env_allowed,
)

BASE_DIR = Path(__file__).resolve().parent.parent

# An explicit environment file is required for local/staging instances. This
# prevents a test process on the production host from silently inheriting the
# production database and service credentials.
_EXPLICIT_ENV_FILE = os.getenv('QUESTLOG_ENV_FILE', '').strip()
_SECRETS_FILE = Path('/etc/casual-heroes/secrets.env')

# The deployed QuestLog service files are owned by the dedicated ``nobody``
# account. Local tools may use their current UID; root-owned files are accepted
# by the validator independently.
_SECRET_OWNER_UIDS = {os.geteuid()}
try:
    _SECRET_OWNER_UIDS.add(pwd.getpwnam('nobody').pw_uid)
except KeyError:
    pass


def _load_secret_env(path, *, override):
    try:
        load_secret_env(
            path, override=override, allowed_uids=_SECRET_OWNER_UIDS,
        )
    except UnsafeSecretFile as exc:
        raise ImproperlyConfigured(str(exc)) from exc


if _EXPLICIT_ENV_FILE:
    _env_path = Path(_EXPLICIT_ENV_FILE).expanduser()
    if not _env_path.is_absolute():
        _env_path = BASE_DIR / _env_path
    _load_secret_env(_env_path, override=True)
elif _SECRETS_FILE.exists():
    _load_secret_env(_SECRETS_FILE, override=True)
else:
    _local_env = BASE_DIR / '.env'
    if _local_env.exists():
        _bootstrap_environment = os.getenv(
            'QUESTLOG_ENVIRONMENT', 'production'
        ).strip().lower()
        if not repository_env_allowed(_bootstrap_environment):
            raise ImproperlyConfigured(
                'Refusing repository .env in production; configure '
                'QUESTLOG_ENV_FILE or /etc/casual-heroes/secrets.env'
            )
        _load_secret_env(_local_env, override=True)

QUESTLOG_ENVIRONMENT = os.getenv(
    'QUESTLOG_ENVIRONMENT', 'production'
).strip().lower()
IS_NON_PRODUCTION = repository_env_allowed(QUESTLOG_ENVIRONMENT)

# The host-level Warden file contains production credentials. Development,
# test, and staging must never read it, even with override disabled, because a
# key omitted from their explicit environment could otherwise cross the
# environment boundary.
_WARDEN_SECRETS = Path('/etc/casual-heroes/warden.env')
if not IS_NON_PRODUCTION and _WARDEN_SECRETS.exists():
    _load_secret_env(_WARDEN_SECRETS, override=False)

# CreatorOS ships in the shared application but remains a private, URL-only
# workspace. Production access is restricted to signed-in QuestLog admins;
# non-production environments may additionally allow named test accounts.
# Production is the approved incubation environment. It defaults on there,
# remains off by default in TST/dev, and can still be disabled immediately with
# CREATOR_OS_ENABLED=0.
_creator_os_default = '1' if not IS_NON_PRODUCTION else ''
CREATOR_OS_ENABLED = os.getenv('CREATOR_OS_ENABLED', _creator_os_default).strip().lower() in {
    '1', 'true', 'yes', 'on',
}
CREATOR_OS_ALLOWLIST = tuple(
    value.strip().lower()
    for value in os.getenv('CREATOR_OS_ALLOWLIST', '').split(',')
    if value.strip()
)

# Recording is staged independently of CreatorOS. Both gates default off.
CREATOR_RECORDING_ENABLED = os.getenv('CREATOR_RECORDING_ENABLED', '').lower() in {'1', 'true', 'yes', 'on'}
CREATOR_RECORDING_CAPTURE_ENABLED = os.getenv('CREATOR_RECORDING_CAPTURE_ENABLED', '').lower() in {'1', 'true', 'yes', 'on'}
CREATOR_RECORDING_CAPTURE_CLIENT_KEYS = tuple(
    value.strip() for value in os.getenv('CREATOR_RECORDING_CAPTURE_CLIENT_KEYS', '').split(',') if value.strip()
)

# LearningOS follows the same private-incubation boundary as CreatorOS while
# keeping an independent feature switch and non-production allowlist.
_learning_os_default = '1' if not IS_NON_PRODUCTION else ''
LEARNING_OS_ENABLED = os.getenv('LEARNING_OS_ENABLED', _learning_os_default).strip().lower() in {
    '1', 'true', 'yes', 'on',
}
LEARNING_OS_ALLOWLIST = tuple(
    value.strip().lower()
    for value in os.getenv('LEARNING_OS_ALLOWLIST', '').split(',')
    if value.strip()
)

# Keep production-only integrations unavailable in non-production even when a
# developer's shell exports credentials that are absent from the selected file.
if IS_NON_PRODUCTION:
    for _external_key in (
        'AMP_URL',
        'AMP_USER',
        'AMP_PASSWORD',
        'PALWORLD_REST_URL',
        'PALWORLD_REST_USERNAME',
        'PALWORLD_REST_PASSWORD',
        'DISCORD_BOT_TOKEN',
        'DISCORD_BOT_API_TOKEN',
        'WARDEN_BOT_API_TOKEN',
        'FLUXER_BOT_TOKEN',
        'STRIPE_SECRET_KEY',
        'STRIPE_WEBHOOK_SECRET',
        'EMAIL_HOST_USER',
        'EMAIL_HOST_PASSWORD',
        'DISCORD_CLIENT_ID',
        'DISCORD_CLIENT_SECRET',
        'FLUXER_CLIENT_ID',
        'FLUXER_CLIENT_SECRET',
        'TWITCH_CLIENT_ID',
        'TWITCH_CLIENT_SECRET',
        'TWITCH_EVENTSUB_SECRET',
        'STREAM_ARENA_COMBAT_SECRET',
        'YOUTUBE_CLIENT_ID',
        'YOUTUBE_CLIENT_SECRET',
        'KICK_CLIENT_ID',
        'KICK_CLIENT_SECRET',
        'TURNSTILE_SITE_KEY',
        'TURNSTILE_SECRET_KEY',
    ):
        os.environ[_external_key] = ''

SECRET_KEY = os.getenv('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    raise ValueError("DJANGO_SECRET_KEY is not set. Add it to .env.")

DEBUG = False

# Public ESO pages are archived, not deleted. Keep this disabled in production;
# setting PUBLIC_ESO_ENABLED=true restores the existing routes and APIs.
PUBLIC_ESO_ENABLED = os.getenv(
    'PUBLIC_ESO_ENABLED', 'false'
).strip().lower() in {'1', 'true', 'yes', 'on'}

# Creating a public community is a stewardship unlock, not a first-session
# action. Keep the threshold configurable while Legacy earning is refined.
try:
    COMMUNITY_CREATION_MIN_LEGACY = max(
        0, int(os.getenv('COMMUNITY_CREATION_MIN_LEGACY', '100'))
    )
except (TypeError, ValueError):
    COMMUNITY_CREATION_MIN_LEGACY = 100

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': os.getenv('DJANGO_CACHE_LOCATION', '/srv/ch-webserver/cache/'),
        'OPTIONS': {
            'FILE_CACHE_PERMISSIONS': 0o664,
        },
    }
}

# ---------------------------------------------------------------------------
# Domain configuration  -  set BASE_DOMAIN in your secrets/env file.
# Defaults to 'localhost' so the project works out of the box for development.
# ---------------------------------------------------------------------------
BASE_DOMAIN      = os.getenv('BASE_DOMAIN', 'localhost')
DASHBOARD_DOMAIN = os.getenv('DASHBOARD_DOMAIN', f'dashboard.{BASE_DOMAIN}')
QUESTLOG_DOMAIN  = os.getenv('QUESTLOG_DOMAIN', f'questlog.{BASE_DOMAIN}')

# Content subdomains used by the main site (informational pages, etc.)
_CONTENT_SUBDOMAINS = [
    'gamesweplay', 'aboutus', 'privacy', 'terms',
    'contactus', 'faq', 'guides', 'reviews', 'questlog',
]

ALLOWED_HOSTS = (
    ['localhost', '127.0.0.1', BASE_DOMAIN, f'www.{BASE_DOMAIN}',
     DASHBOARD_DOMAIN, f'www.{DASHBOARD_DOMAIN}']
    + [f'{s}.{BASE_DOMAIN}' for s in _CONTENT_SUBDOMAINS]
    + [f'www.{s}.{BASE_DOMAIN}' for s in _CONTENT_SUBDOMAINS]
)
# Append any extra hosts supplied at deploy time (comma-separated)
_extra_hosts = os.getenv('EXTRA_ALLOWED_HOSTS', '')
if _extra_hosts:
    ALLOWED_HOSTS += [h.strip() for h in _extra_hosts.split(',') if h.strip()]

# CSRF Trusted Origins (REQUIRED for OAuth2 and cross-subdomain requests)
CSRF_TRUSTED_ORIGINS = (
    [f'https://{BASE_DOMAIN}', f'https://www.{BASE_DOMAIN}',
     f'https://{DASHBOARD_DOMAIN}', f'https://www.{DASHBOARD_DOMAIN}']
    + [f'https://{s}.{BASE_DOMAIN}' for s in _CONTENT_SUBDOMAINS]
)
# Keep CSRF recovery inside the QuestLog experience instead of returning
# Django's generic 403 page when a browser has an expired form open.
CSRF_FAILURE_VIEW = 'app.questlog_web.views_auth.csrf_failure'

INSTALLED_APPS = [
    'admin_tools',
    'admin_tools.theming',
    'admin_tools.menu',
    'admin_tools.dashboard',

    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',

    'csp',
    'app',
    'app.questlink.apps.QuestLinkConfig',
    'app.creator_os.apps.CreatorOSConfig',
    'app.highlight_hunter.apps.HighlightHunterConfig',
    'app.journeys.apps.JourneysConfig',
    'app.discovery_library.apps.DiscoveryLibraryConfig',
    'app.learning_os.apps.LearningOSConfig',
    'app.stream_arena.apps.StreamArenaConfig',
    'app.labs.apps.LabsConfig',
    'app.creator_gateway.apps.CreatorGatewayConfig',
    'app.admin_operations.apps.AdminOperationsConfig',
    'app.lfg.apps.LfgConfig',
    'app.communities_social.apps.CommunitiesSocialConfig',
    'app.warden.apps.WardenConfig',
    'app.helldivers_2.apps.Helldivers2Config',
    'app.fluxer_guild.apps.FluxerGuildConfig',
    'app.ffxiv.apps.FfxivConfig',
    'app.soulslike.apps.SoulslikeConfig',
    'app.elden_ring.apps.EldenRingConfig',
    'app.elden_ring_reforged.apps.EldenRingReforgedConfig',
    'app.enshrouded.apps.EnshroudedConfig',
    'app.dragons_dogma_2.apps.DragonsDogma2Config',
    'app.remnant_2.apps.Remnant2Config',
    'app.mortal_shell_2.apps.MortalShell2Config',
    'app.no_rest_for_the_wicked.apps.NoRestForTheWickedConfig',
    'app.crimson_desert.apps.CrimsonDesertConfig',
    'app.survival_hub.apps.SurvivalHubConfig',
    'app.game_servers.apps.GameServersConfig',
    'app.eso.apps.EsoConfig',
]

SITE_ID = 1

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
]

ADMIN_TOOLS_INDEX_DASHBOARD = 'core.dashboard.CustomIndexDashboard'

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'app.security_middleware.SecurityMiddleware',
    'csp.middleware.CSPMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'app.middleware.DashboardDomainMiddleware',
    'django.middleware.common.CommonMiddleware',
    'app.csrf_cookie_middleware.HostOnlyCsrfCookieMigrationMiddleware',
    'app.alfador_tracker.middleware.TrackerBoundaryMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'app.alfador_ai.launcher.AlfadorLauncherMiddleware',
    'app.account_ban_middleware.AccountBanMiddleware',
    'app.warden_observability_middleware.WardenObservabilityMiddleware',
    'app.discord_protection_middleware.DiscordProtectionMiddleware',
    'app.security_middleware.ScrapingProtectionMiddleware',
    'app.security_middleware.MaintenanceMiddleware',
    'questlog_ffxiv_journeys.middleware.FFXIVJourneyHubAccessMiddleware',
    'app.pageview_middleware.PageViewMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'casualsite.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            os.path.join(BASE_DIR, 'app', 'templates'),
            os.path.join(BASE_DIR, 'app', 'questlog_web', 'templates'),
        ],
        'APP_DIRS': True,
        'OPTIONS': {
            'builtins': [
                'app.templatetags.questlog_ui',
            ],
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'django.template.context_processors.debug',
                'django.template.context_processors.media',
                'django.template.context_processors.static',
                'app.context_processors.subscription_info',
            ],
        },
    },
]

WSGI_APPLICATION = 'casualsite.wsgi.application'


_DJANGO_DB_PASSWORD = os.getenv('DJANGO_DB_PASSWORD')
if not _DJANGO_DB_PASSWORD:
    raise ValueError("DJANGO_DB_PASSWORD is not set. Add it to .env - refusing to fall back to an empty-password DB connection.")

_WARDEN_DB_PASSWORD = os.getenv('WARDEN_DB_PASSWORD')
if not _WARDEN_DB_PASSWORD:
    raise ValueError("WARDEN_DB_PASSWORD is not set. Add it to warden.env/.env - refusing to fall back to an empty-password DB connection.")

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': os.getenv('DJANGO_DB_NAME', 'questlog_web'),
        'USER': os.getenv('DJANGO_DB_USER', 'django_user'),
        'PASSWORD': _DJANGO_DB_PASSWORD,
        'HOST': os.getenv('DJANGO_DB_HOST', 'localhost'),
        'PORT': os.getenv('DJANGO_DB_PORT', '3306'),
        'OPTIONS': {
            'charset': 'utf8mb4',
            'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
        },
    },
    'warden': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': os.getenv('WARDEN_DB_NAME', 'warden_db'),
        # Never silently elevate to the MySQL superuser when deployment
        # configuration is incomplete.
        'USER': os.getenv('WARDEN_DB_USER', 'warden'),
        'PASSWORD': _WARDEN_DB_PASSWORD,
        'HOST': os.getenv('WARDEN_DB_HOST', 'localhost'),
        'PORT': os.getenv('WARDEN_DB_PORT', '3306'),
        'OPTIONS': {
            'charset': 'utf8mb4',
        },
    }
}

if str(DATABASES['warden']['USER']).strip().casefold() == 'root':
    raise ImproperlyConfigured(
        "WARDEN_DB_USER must be a least-privilege application account, never root."
    )

if IS_NON_PRODUCTION:
    for _alias, _config in DATABASES.items():
        _database_name = str(_config.get('NAME') or '').lower()
        if not any(
            marker in _database_name
            for marker in ('_dev', '-dev', '_test', '-test', '_staging', '-staging')
        ):
            raise ImproperlyConfigured(
                f"Refusing to start {QUESTLOG_ENVIRONMENT}: database "
                f"{_alias!r} must contain dev, test, or staging in its name."
            )

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/ql/'
# =============================================================================
# EMAIL (Gmail SMTP via app password)
# =============================================================================
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_USE_TLS = True
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', f'QuestLog <noreply@{BASE_DOMAIN}>')


AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 12},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'America/New_York'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
MEDIA_URL = '/media/'

STATICFILES_DIRS = [
    # Feature-owned assets stay versioned with their QuestLog code instead of
    # being written into the shared deployment static directory. ``app/static``
    # is already discovered by Django's AppDirectoriesFinder because ``app``
    # is installed, so listing it here would collect the same files twice.
    os.path.join(BASE_DIR, 'app', 'questlog_web', 'static'),
    ('questlog_web/crimson_desert/1_0_0_3479_r11',
     '/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11/media/webp'),
]

STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

STATICFILES_STORAGE = "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Session  -  cross-subdomain (leading dot covers all *.BASE_DOMAIN)
# Set SESSION_COOKIE_DOMAIN='' in your env to disable cross-subdomain cookies (e.g. local dev)
_cookie_domain = None if BASE_DOMAIN == 'localhost' else f'.{BASE_DOMAIN}'
SESSION_ENGINE = 'django.contrib.sessions.backends.db'
SESSION_COOKIE_NAME = 'casualheroes_session'
SESSION_COOKIE_DOMAIN = os.getenv('SESSION_COOKIE_DOMAIN', _cookie_domain)
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 86400 * 3  # 3 days sliding window (resets on every request via SAVE_EVERY_REQUEST)
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_PATH = '/'

# A domain-wide ``csrftoken`` can be overwritten by any Casual Heroes
# subdomain while a form is open in another tab. CSRF does not need to be
# shared across hosts, so keep Django's widely used cookie name but scope it
# to the current host. The migration middleware clears the old domain cookie.
CSRF_COOKIE_NAME = 'csrftoken'
CSRF_COOKIE_DOMAIN = os.getenv('CSRF_COOKIE_DOMAIN') or None
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Nginx overwrites X-QuestLog-Client-IP with its validated client address.
# X-Real-IP remains caller-controlled in some proxy locations and is ignored.
def get_client_ip(group, request):
    return (
        request.META.get('HTTP_X_QUESTLOG_CLIENT_IP')
        or request.META.get('REMOTE_ADDR', '')
    )

RATELIMIT_KEY = get_client_ip
RATELIMIT_IP_META_KEY = lambda r: (
    r.META.get('HTTP_X_QUESTLOG_CLIENT_IP')
    or r.META.get('REMOTE_ADDR', '')
)

# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'root': {'handlers': ['console'], 'level': 'WARNING'},
    'formatters': {
        'verbose': {
            '()': 'app.security_logging.RequestRedactingFormatter',
            'format': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'level': 'DEBUG',
            'class': 'app.security_logging.RequestStreamHandler',
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
        'django.server': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        'app': {
            'handlers': ['console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
            'propagate': False,
        },
    },
}

# Non-file POST field size cap (JSON bodies, form fields  -  NOT multipart file data)
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024   # 10MB  -  sufficient for any JSON payload
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024    # 5MB  -  spool to temp file above this

# ==============================================================================
# Content Security Policy
# ==============================================================================
# Inline scripts and styles require request-scoped nonces. Alpine uses its
# locally vendored CSP build and Tailwind is compiled locally.

CSP_DEFAULT_SRC = ("'self'",)
CSP_INCLUDE_NONCE_IN = ("script-src", "style-src")

CSP_SCRIPT_SRC = (
    "'self'",
    "https://cdn.jsdelivr.net",  # DOMPurify
    "https://static.cloudflareinsights.com",  # Cloudflare analytics
)
CSP_SCRIPT_SRC_ATTR = ("'none'",)
CSP_OBJECT_SRC = ("'none'",)

CSP_STYLE_SRC = (
    "'self'",
    "https://cdnjs.cloudflare.com",
)
CSP_STYLE_SRC_ATTR = ("'none'",)

CSP_REPORT_URI = '/csp-violations/'
CSP_REPORT_ONLY = False
CSP_IMG_SRC = (
    "'self'",
    "data:",
    "https:",
)
CSP_FONT_SRC = (
    "'self'",
    "https://cdnjs.cloudflare.com",
)
CSP_CONNECT_SRC = (
    "'self'",
    "https://cdn.jsdelivr.net",
    "https://www.youtube.com",
    "https://www.youtube-nocookie.com",
    "https://www.google.com",
    "https://docs.google.com",
)
CSP_FRAME_SRC = (
    "'self'",
    "https://www.youtube.com",
    "https://www.youtube-nocookie.com",
    "https://player.twitch.tv",
    "https://discord.com",
    "https://store.steampowered.com",
    "https://docs.google.com",
    "https://drive.google.com",
)
CSP_CHILD_SRC = (
    "'self'",
    "https://www.youtube.com",
    "https://www.youtube-nocookie.com",
    "https://player.twitch.tv",
    "https://discord.com",
    "https://store.steampowered.com",
    "https://docs.google.com",
    "https://drive.google.com",
)
CSP_MEDIA_SRC = (
    "'self'",
    "https://www.youtube.com",
    "https://www.youtube-nocookie.com",
    "https:",  # Allow media from any HTTPS source
)
CSP_FRAME_ANCESTORS = ("'none'",)
CSP_BASE_URI = ("'self'",)
CSP_FORM_ACTION = ("'self'", "https://billing.stripe.com", "https://checkout.stripe.com")

# ============================================================================
# Stripe
# ============================================================================
STRIPE_PUBLISHABLE_KEY = os.getenv('STRIPE_PUBLISHABLE_KEY', '')
STRIPE_SECRET_KEY = os.getenv('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.getenv('STRIPE_WEBHOOK_SECRET', '')
STRIPE_TEST_MODE = os.getenv('STRIPE_TEST_MODE', 'True').lower() == 'true'
# Hero subscription: set STRIPE_HERO_PRICE_ID to the price_... ID from Stripe dashboard ($5/mo)
STRIPE_HERO_PRICE_ID = os.getenv('STRIPE_HERO_PRICE_ID', '')

CSP_SCRIPT_SRC = CSP_SCRIPT_SRC + ("https://js.stripe.com",)
CSP_FRAME_SRC = CSP_FRAME_SRC + ("https://js.stripe.com", "https://hooks.stripe.com")
CSP_CONNECT_SRC = CSP_CONNECT_SRC + ("https://api.stripe.com",) if hasattr(CSP_CONNECT_SRC, '__add__') else ("'self'", "https://api.stripe.com")

# ============================================================================
# Cloudflare Turnstile (CAPTCHA)
# ============================================================================
TURNSTILE_SITE_KEY   = os.getenv('TURNSTILE_SITE_KEY', '')
TURNSTILE_SECRET_KEY = os.getenv('TURNSTILE_SECRET_KEY', '')

# Discord identities used to create a new QuestLog account must pre-date this many days.
DISCORD_MIN_ACCOUNT_AGE_DAYS = int(os.getenv('DISCORD_MIN_ACCOUNT_AGE_DAYS', '60'))

CSP_SCRIPT_SRC  = CSP_SCRIPT_SRC  + ("https://challenges.cloudflare.com",)
CSP_FRAME_SRC   = CSP_FRAME_SRC   + ("https://challenges.cloudflare.com",)
CSP_STYLE_SRC   = CSP_STYLE_SRC   + ("https://challenges.cloudflare.com",)
CSP_CONNECT_SRC = CSP_CONNECT_SRC + ("https://challenges.cloudflare.com",)

# ============================================================================
# YouTube
# ============================================================================
YOUTUBE_CLIENT_ID = os.getenv('YOUTUBE_CLIENT_ID', '')
YOUTUBE_CLIENT_SECRET = os.getenv('YOUTUBE_CLIENT_SECRET', '')
YOUTUBE_API_KEY = os.getenv('YOUTUBE_API_KEY', '')
YOUTUBE_CHANNEL_ID = os.getenv('YOUTUBE_CHANNEL_ID', 'UC1vrFvt7vjmRLIhOF6umSHw')
YOUTUBE_OAUTH_SCOPES = [
    'https://www.googleapis.com/auth/youtube.readonly',
]
YOUTUBE_REDIRECT_URI = os.getenv('YOUTUBE_REDIRECT_URI', f'https://{BASE_DOMAIN}/api/youtube/oauth/callback')
YOUTUBE_REDIRECT_URI_QL = os.getenv('YOUTUBE_REDIRECT_URI_QL', f'https://{BASE_DOMAIN}/ql/auth/youtube/callback/')

CSP_CONNECT_SRC = CSP_CONNECT_SRC + ("https://www.googleapis.com", "https://youtube.googleapis.com")
CSP_FRAME_SRC = CSP_FRAME_SRC + ("https://www.youtube.com", "https://www.youtube-nocookie.com")

# ============================================================================
# Discord (account linking for QuestLog web - separate from dashboard OAuth)
# ============================================================================
DISCORD_CLIENT_ID          = os.getenv('DISCORD_CLIENT_ID', '')
DISCORD_CLIENT_SECRET      = os.getenv('DISCORD_CLIENT_SECRET', '')
DISCORD_REDIRECT_URI_QL        = os.getenv('DISCORD_REDIRECT_URI_QL',        f'https://{BASE_DOMAIN}/ql/auth/discord/link/callback/')
DISCORD_REDIRECT_URI_DASHBOARD = os.getenv('DISCORD_REDIRECT_URI_DASHBOARD', f'https://{BASE_DOMAIN}/ql/auth/discord/dashboard/callback/')

# Fluxer (account linking for QuestLog web)
# ============================================================================
FLUXER_CLIENT_ID           = os.getenv('FLUXER_CLIENT_ID', '')
FLUXER_CLIENT_SECRET       = os.getenv('FLUXER_CLIENT_SECRET', '')
FLUXER_REDIRECT_URI_QL         = os.getenv('FLUXER_REDIRECT_URI_QL',         f'https://{BASE_DOMAIN}/ql/auth/fluxer/link/callback/')
FLUXER_REDIRECT_URI_DASHBOARD  = os.getenv('FLUXER_REDIRECT_URI_DASHBOARD',  f'https://{BASE_DOMAIN}/ql/auth/fluxer/dashboard/callback/')

# Twitch
# ============================================================================
TWITCH_CLIENT_ID = os.getenv('TWITCH_CLIENT_ID', '')
TWITCH_CLIENT_SECRET = os.getenv('TWITCH_CLIENT_SECRET', '')
TWITCH_EVENTSUB_SECRET = os.getenv('TWITCH_EVENTSUB_SECRET', '')
STREAM_ARENA_COMBAT_SECRET = os.getenv('STREAM_ARENA_COMBAT_SECRET', '')
if not IS_NON_PRODUCTION:
    # Domain-separated derivation keeps arena keys distinct even when operators
    # have not yet rotated them into dedicated environment variables.
    TWITCH_EVENTSUB_SECRET = TWITCH_EVENTSUB_SECRET or hmac.new(
        SECRET_KEY.encode('utf-8'), b'questlog:twitch-eventsub:v1', hashlib.sha256
    ).hexdigest()
    STREAM_ARENA_COMBAT_SECRET = STREAM_ARENA_COMBAT_SECRET or hmac.new(
        SECRET_KEY.encode('utf-8'), b'questlog:stream-arena-combat:v1', hashlib.sha256
    ).hexdigest()
TWITCH_REDIRECT_URI = os.getenv('TWITCH_REDIRECT_URI', f'https://{BASE_DOMAIN}/api/twitch/oauth/callback')
TWITCH_REDIRECT_URI_QL = os.getenv('TWITCH_REDIRECT_URI_QL', f'https://{BASE_DOMAIN}/ql/auth/twitch/callback/')

CSP_CONNECT_SRC = CSP_CONNECT_SRC + ("https://id.twitch.tv", "https://api.twitch.tv")
CSP_FRAME_SRC = CSP_FRAME_SRC + (
    "https://player.twitch.tv", "https://www.twitch.tv", "https://clips.twitch.tv",
)
CSP_CHILD_SRC = CSP_CHILD_SRC + ("https://clips.twitch.tv",)

KICK_CLIENT_ID = os.getenv('KICK_CLIENT_ID', '')
KICK_CLIENT_SECRET = os.getenv('KICK_CLIENT_SECRET', '')
KICK_REDIRECT_URI_QL = os.getenv('KICK_REDIRECT_URI_QL', f'https://{BASE_DOMAIN}/ql/auth/kick/callback/')

CSP_CONNECT_SRC = CSP_CONNECT_SRC + ("https://id.kick.com", "https://api.kick.com")

# Social video embeds (TikTok, Instagram, Kick, X/Twitter)
CSP_FRAME_SRC = CSP_FRAME_SRC + (
    "https://www.tiktok.com",
    "https://www.instagram.com",
    "https://kick.com",
    "https://player.kick.com",
    "https://platform.twitter.com",
    "https://twitter.com",
    "https://x.com",
    "https://clips.twitch.tv",
)

# ============================================================================
# Encryption (Fernet, used for OAuth token storage)
# ============================================================================
# Required. App will refuse to start if missing.
# Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Shared secret for bot <-> web internal API authentication
BOT_INTERNAL_SECRET = os.getenv('BOT_INTERNAL_SECRET', '')
if not BOT_INTERNAL_SECRET:
    raise ImproperlyConfigured(
        "BOT_INTERNAL_SECRET is not set. Set it in /etc/casual-heroes/secrets.env."
    )
# Quest Control crosses two independent bot/platform trust domains. These
# credentials intentionally do not fall back to BOT_INTERNAL_SECRET: a shared
# fallback would let either bot claim the other platform.
QUEST_CONTROL_DISCORD_SECRET = os.getenv('QUEST_CONTROL_DISCORD_SECRET', '')
QUEST_CONTROL_FLUXER_SECRET = os.getenv('QUEST_CONTROL_FLUXER_SECRET', '')
FFXIV_TIMER_RELAY_SECRET = os.getenv('FFXIV_TIMER_RELAY_SECRET', '')
FLUXER_BOT_TOKEN   = os.getenv('FLUXER_BOT_TOKEN', '')

# Early access gate  -  set EARLY_ACCESS_ENABLED=1 in secrets.env to require invite codes at registration
EARLY_ACCESS_ENABLED = os.getenv('EARLY_ACCESS_ENABLED', '') in ('1', 'true', 'yes', 'True')
FLUXER_API_BASE    = os.getenv('FLUXER_API_BASE', 'https://api.fluxer.app')
FLUXER_API_VERSION = os.getenv('FLUXER_API_VERSION', '1')

ENCRYPTION_KEY = os.getenv('ENCRYPTION_KEY', '')
if not ENCRYPTION_KEY:
    raise ImproperlyConfigured(
        "ENCRYPTION_KEY is not set. Set it in /etc/casual-heroes/secrets.env. "
        "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
    )
