"""Shared game artwork URL helpers for IGDB and Steam-backed surfaces."""

import os
import re
import tempfile
from urllib.parse import urlencode, urlparse

import requests
from django.conf import settings
from PIL import Image


TRUSTED_GAME_ARTWORK_HOSTS = {
    'images.igdb.com',
    'shared.steamstatic.com',
    'shared.akamai.steamstatic.com',
    'shared.cloudflare.steamstatic.com',
    'cdn.akamai.steamstatic.com',
    'cdn.cloudflare.steamstatic.com',
    'steamcdn-a.akamaihd.net',
    'media.steampowered.com',
}

_IGDB_IMAGE_PATH_RE = re.compile(
    r'^/igdb/image/upload/(?P<variant>t_[a-z0-9_]+)/'
    r'(?P<image_id>[a-z0-9_-]+)\.(?P<extension>jpe?g|png|webp)$',
    re.IGNORECASE,
)
_IGDB_VARIANT_RE = re.compile(r'^t_[a-z0-9_]{1,40}$')
_IGDB_IMAGE_ID_RE = re.compile(r'^[a-z0-9_-]{1,80}$')
_IGDB_EXTENSIONS = {'jpg', 'jpeg', 'png', 'webp'}
_IGDB_MAX_IMAGE_BYTES = 6 * 1024 * 1024
_IGDB_CACHE_MAX_AGE = 31536000


def _igdb_image_parts(url):
    """Return safe IGDB image path components for a canonical CDN URL."""
    value = str(url or '').strip()
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if parsed.scheme != 'https' or (parsed.hostname or '').lower() != 'images.igdb.com':
        return None
    match = _IGDB_IMAGE_PATH_RE.fullmatch(parsed.path)
    if not match:
        return None
    return tuple(part.lower() for part in match.group(
        'variant', 'image_id', 'extension'
    ))


def igdb_artwork_cache_url(url):
    """Map a trusted IGDB CDN image to QuestLog's persistent cache route."""
    parts = _igdb_image_parts(url)
    if not parts:
        return ''
    variant, image_id, extension = parts
    return (
        f'/api/game-artwork/igdb/{variant}/{image_id}.{extension}'
    )


def _safe_igdb_cache_parts(variant, image_id, extension):
    variant = str(variant or '').strip().lower()
    image_id = str(image_id or '').strip().lower()
    extension = str(extension or '').strip().lower()
    if not _IGDB_VARIANT_RE.fullmatch(variant):
        return None
    if not _IGDB_IMAGE_ID_RE.fullmatch(image_id):
        return None
    if extension not in _IGDB_EXTENSIONS:
        return None
    return variant, image_id, extension


def confined_artwork_path(root, relative_path):
    """Keep cache reads and writes below the configured artwork directory."""
    base = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(base, relative_path))
    if not candidate.startswith(base.rstrip(os.sep) + os.sep):
        return None
    return candidate


def cache_igdb_artwork(variant, image_id, extension, *, download=True):
    """Persist one validated IGDB image and return its QuestLog media URL.

    The caller supplies only constrained IGDB path components, never an
    arbitrary remote URL. Existing files are reused without any network call.
    """
    parts = _safe_igdb_cache_parts(variant, image_id, extension)
    if not parts:
        return ''
    variant, image_id, extension = parts
    relative_path = os.path.join(
        'game_artwork', 'igdb', variant, f'{image_id}.{extension}'
    )
    local_path = confined_artwork_path(settings.MEDIA_ROOT, relative_path)
    if local_path is None:
        return ''
    media_url = f'{settings.MEDIA_URL.rstrip("/")}/{relative_path.replace(os.sep, "/")}'
    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        return media_url
    if not download:
        return ''

    remote_url = (
        'https://images.igdb.com/igdb/image/upload/'
        f'{variant}/{image_id}.{extension}'
    )
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    temporary_path = ''
    response = None
    try:
        response = requests.get(
            remote_url,
            headers={'Accept': 'image/avif,image/webp,image/png,image/jpeg'},
            timeout=(3, 12),
            stream=True,
            allow_redirects=False,
        )
        if response.status_code != 200:
            return ''
        content_type = str(response.headers.get('Content-Type') or '').split(';', 1)[0].lower()
        if content_type not in {'image/jpeg', 'image/png', 'image/webp'}:
            return ''
        declared_size = response.headers.get('Content-Length')
        if declared_size and int(declared_size) > _IGDB_MAX_IMAGE_BYTES:
            return ''

        with tempfile.NamedTemporaryFile(
            mode='wb',
            prefix='.igdb-',
            suffix=f'.{extension}',
            dir=os.path.dirname(local_path),
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
            total = 0
            for chunk in response.iter_content(64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > _IGDB_MAX_IMAGE_BYTES:
                    return ''
                temporary.write(chunk)
        if total == 0:
            return ''
        with Image.open(temporary_path) as image:
            image.verify()
        os.replace(temporary_path, local_path)
        temporary_path = ''
        return media_url
    except (OSError, ValueError, requests.RequestException):
        return ''
    finally:
        if response is not None:
            response.close()
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass


# Steam can retain obsolete library artwork after a game is renamed. Keep
# narrow, app-ID-specific portrait overrides here so every QuestLog surface
# resolves the same corrected cover without changing the game's Steam identity.
STEAM_PORTRAIT_OVERRIDES = {
    # An older loose IGDB search backfilled The Darkside Detective artwork for
    # the original Darksiders release.  App 50620 maps exactly to IGDB 1270.
    50620: 'https://images.igdb.com/igdb/image/upload/t_cover_big/co29t0.jpg',
    # Crosswind was renamed to Windrose, but its unversioned Steam portrait
    # still uses the old Crosswind title and key art.
    3041230: 'https://images.igdb.com/igdb/image/upload/t_cover_big/cobwn8.jpg',
}


def steam_portrait_url(steam_app_id):
    """Return a vertical Steam library image for a valid app ID."""
    try:
        app_id = int(steam_app_id)
    except (TypeError, ValueError):
        return ''
    if app_id <= 0:
        return ''
    override = STEAM_PORTRAIT_OVERRIDES.get(app_id)
    if override:
        return igdb_artwork_cache_url(override)
    return (
        'https://shared.steamstatic.com/store_item_assets/steam/apps/'
        f'{app_id}/library_600x900.jpg'
    )


def steam_header_url(steam_app_id):
    """Return a landscape Steam header image for a valid app ID."""
    try:
        app_id = int(steam_app_id)
    except (TypeError, ValueError):
        return ''
    if app_id <= 0:
        return ''
    # Steam's older /steam/apps/<id>/header.jpg path can remain pinned to an
    # obsolete campaign image after a store refresh. The store_item_assets
    # path is Steam's current asset namespace and is also the namespace used
    # by the content-versioned URLs returned from appdetails.
    return (
        'https://shared.steamstatic.com/store_item_assets/steam/apps/'
        f'{app_id}/header.jpg'
    )


def is_legacy_steam_header_url(url):
    """Return whether a URL uses Steam's stale, unversioned header namespace."""
    value = str(url or '').strip().lower()
    return bool(
        value
        and '/steam/apps/' in value
        and '/store_item_assets/' not in value
        and value.split('?', 1)[0].endswith('/header.jpg')
    )


def normalize_game_artwork_url(
    url, steam_app_id=None, *, landscape=False, name=None,
):
    """Normalize a trusted artwork URL, falling back to Steam, then to ours.

    With ``name``, a game that has no stored or Steam artwork uses the local
    QuestLog cover. IGDB has no cover for some hub games, such as WoW Forever.
    """
    if not landscape:
        try:
            app_id = int(steam_app_id)
        except (TypeError, ValueError):
            app_id = None
        override = STEAM_PORTRAIT_OVERRIDES.get(app_id)
        if override:
            url = override

    value = str(url or '').strip()
    if landscape and steam_app_id and is_legacy_steam_header_url(value):
        value = ''
    if (
        value.startswith('/static/')
        or value.startswith('/media/')
        or value.startswith('/api/game-artwork/igdb/')
    ):
        return value
    if value.startswith('//'):
        value = f'https:{value}'
    elif value.startswith('http://'):
        value = f'https://{value[7:]}'

    if value:
        try:
            parsed = urlparse(value)
        except ValueError:
            parsed = None
        if (
            parsed
            and parsed.scheme == 'https'
            and (parsed.hostname or '').lower() in TRUSTED_GAME_ARTWORK_HOSTS
        ):
            if (parsed.hostname or '').lower() == 'images.igdb.com':
                return igdb_artwork_cache_url(value)
            return value

    fallback = steam_header_url if landscape else steam_portrait_url
    artwork = fallback(steam_app_id)
    if artwork or not name:
        return artwork
    from .game_identity import game_cover
    return game_cover(name)


def igdb_preferred_portrait_url(name, url='', steam_app_id=None):
    """Return cached IGDB art or the on-demand IGDB resolver for a game.

    Steam library art is useful as a fallback, but its app/name association can
    be stale or represent a different edition.  Discover uses this resolver so
    a saved Steam-library game is matched by its canonical game name in IGDB,
    then the corrected URL is backfilled for later requests.
    """
    normalized = normalize_game_artwork_url(url, steam_app_id)
    value = str(normalized or '').strip()
    if value.startswith('/static/') or value.startswith('/media/'):
        return value
    if value.startswith('/api/game-artwork/igdb/'):
        return value
    try:
        hostname = (urlparse(value).hostname or '').lower()
    except ValueError:
        hostname = ''
    if hostname == 'images.igdb.com':
        return igdb_artwork_cache_url(value)

    game_name = str(name or '').strip()
    if not game_name:
        return value
    # Games with a QuestLog hub never depend on a remote title search.
    from .game_identity import game_cover
    local_cover = game_cover(game_name)
    if local_cover:
        return local_cover
    params = {'name': game_name}
    try:
        app_id = int(steam_app_id)
    except (TypeError, ValueError):
        app_id = 0
    if app_id > 0:
        params['sid'] = str(app_id)
    return f"/api/library/cover-fallback/?{urlencode(params)}"
