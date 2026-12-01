"""Serve content-addressed icons extracted from the matched Convergence atlas."""
from functools import lru_cache
from hashlib import sha256
import re
from zipfile import BadZipFile, ZipFile

from django.http import Http404, HttpResponse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from .links import route
from . import views as game

INDEX_SHA256 = 'c19d4f2d200f0c091222feb17ebde2ffb05b8c3a74a0662941b43efe8445a569'
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


@lru_cache(maxsize=1)
def icon_index():
    return game.checked_extension('native-icon-index.json.gz', INDEX_SHA256)['icons']


@lru_cache(maxsize=1)
def known_assets():
    return frozenset(asset for rows in icon_index().values() for asset in rows.values())


def native_icon_url(category, identifier):
    if asset := icon_index().get(category, {}).get(str(identifier)):
        return route('questlog_web_convergence_icon', args=[asset])
    return ''


@lru_cache(maxsize=1)
def icon_archive():
    return ZipFile(game.DATA / 'native-icons.zip')


@ratelimit(key='ip', rate='600/m', block=True)
@require_GET
def icon(request, asset):
    if not DIGEST.fullmatch(asset) or asset not in known_assets():
        raise Http404('Unknown Convergence icon')
    try:
        archive = icon_archive()
        member = archive.getinfo(f'{asset}.webp')
        if not 0 < member.file_size <= 512 * 1024:
            raise Http404('Convergence icon unavailable')
        body = archive.read(member)
    except (BadZipFile, KeyError, OSError) as error:
        raise Http404('Convergence icon unavailable') from error
    if sha256(body).hexdigest() != asset:
        raise Http404('Convergence icon unavailable')
    from app.questlog_web.views_soulslike_data import _etag_matches
    response = HttpResponse(status=304) if _etag_matches(request, asset) else HttpResponse(body, content_type='image/webp')
    response['ETag'] = f'"{asset}"'
    response['Cache-Control'] = 'private, max-age=31536000, immutable'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
