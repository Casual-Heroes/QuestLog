"""Shared game artwork URL helpers for IGDB and Steam-backed surfaces."""

from urllib.parse import urlparse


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


def steam_portrait_url(steam_app_id):
    """Return a vertical Steam library image for a valid app ID."""
    try:
        app_id = int(steam_app_id)
    except (TypeError, ValueError):
        return ''
    if app_id <= 0:
        return ''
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
    return f'https://cdn.cloudflare.steamstatic.com/steam/apps/{app_id}/header.jpg'


def normalize_game_artwork_url(url, steam_app_id=None, *, landscape=False):
    """Normalize a trusted artwork URL and fall back to Steam when possible."""
    value = str(url or '').strip()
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
