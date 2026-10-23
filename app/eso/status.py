import logging

import requests
from django.http import JsonResponse

from app.discord_cache import get_cache


logger = logging.getLogger(__name__)


_ESO_STATUS_CACHE_KEY = 'eso_server_status'
_ESO_STATUS_TTL = 300
_ESO_STATUS_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                  'AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9',
}



def api_eso_server_status(request):
    """GET /api/eso/server-status/ - ESO server status from official ZOS realms API."""
    cache = get_cache()
    cached = cache.get(_ESO_STATUS_CACHE_KEY)
    if cached is not None:
        return JsonResponse(cached)

    servers = {'PC NA': 'unknown', 'PC EU': 'unknown'}
    try:
        resp = requests.get(
            'https://live-services.elderscrollsonline.com/status/realms',
            headers=_ESO_STATUS_HEADERS, timeout=8
        )
        resp.raise_for_status()
        data = resp.json()
        realms = data.get('zos_platform_response', {}).get('response', {})
        # Keys: "The Elder Scrolls Online (NA)", "The Elder Scrolls Online (EU)", PS4/XBox/PTS variants
        na_key = 'The Elder Scrolls Online (NA)'
        eu_key = 'The Elder Scrolls Online (EU)'
        if na_key in realms:
            servers['PC NA'] = 'up' if realms[na_key] == 'UP' else 'down'
        if eu_key in realms:
            servers['PC EU'] = 'up' if realms[eu_key] == 'UP' else 'down'
        result = {'ok': True, 'servers': servers}
    except Exception as e:
        logger.warning(f'ESO server status fetch failed: {e}')
        result = {'ok': False, 'servers': servers}

    cache.set(_ESO_STATUS_CACHE_KEY, result, ttl=_ESO_STATUS_TTL)
    return JsonResponse(result)
