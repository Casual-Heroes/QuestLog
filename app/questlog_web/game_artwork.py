"""Shared game artwork URL helpers for IGDB and Steam-backed surfaces."""

from urllib.parse import urlencode, urlparse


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
        return override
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


def normalize_game_artwork_url(url, steam_app_id=None, *, landscape=False):
    """Normalize a trusted artwork URL and fall back to Steam when possible."""
    if not landscape:
        try:
            app_id = int(steam_app_id)
        except (TypeError, ValueError):
            app_id = None
        override = STEAM_PORTRAIT_OVERRIDES.get(app_id)
        if override:
            return override

    value = str(url or '').strip()
    if landscape and steam_app_id and is_legacy_steam_header_url(value):
        value = ''
    if value.startswith('/static/') or value.startswith('/media/'):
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
            return value

    fallback = steam_header_url if landscape else steam_portrait_url
    return fallback(steam_app_id)


def igdb_preferred_portrait_url(name, url='', steam_app_id=None):
    """Return IGDB art directly or the on-demand IGDB resolver for a game.

    Steam library art is useful as a fallback, but its app/name association can
    be stale or represent a different edition.  Discover uses this resolver so
    a saved Steam-library game is matched by its canonical game name in IGDB,
    then the corrected URL is backfilled for later requests.
    """
    normalized = normalize_game_artwork_url(url, steam_app_id)
    value = str(normalized or '').strip()
    if value.startswith('/static/') or value.startswith('/media/'):
        return value
    try:
        hostname = (urlparse(value).hostname or '').lower()
    except ValueError:
        hostname = ''
    if hostname == 'images.igdb.com':
        return value

    game_name = str(name or '').strip()
    if not game_name:
        return value
    params = {'name': game_name}
    try:
        app_id = int(steam_app_id)
    except (TypeError, ValueError):
        app_id = 0
    if app_id > 0:
        params['sid'] = str(app_id)
    return f"/api/library/cover-fallback/?{urlencode(params)}"
