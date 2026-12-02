# QuestLog Web - file uploads & GIF search

import os
import json
import time
import logging

from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from .models import WebUser, WebCommunity
from app.db import get_db_session
from .helpers import (
    web_login_required, web_verified_required, add_web_user_context,
    check_banned, process_uploaded_image, UploadValidationError, _is_valid_giphy_url,
)

logger = logging.getLogger(__name__)


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def api_upload_image(request):
    """POST: Upload an image for use in posts. Max 40MB input (15MB GIF). Always converted to WebP on save."""
    banned = check_banned(request)
    if banned:
        return banned

    if 'image' not in request.FILES:
        return JsonResponse({'error': 'No image file provided'}, status=400)

    try:
        result = process_uploaded_image(request.FILES['image'], dest_subdir='posts')
        return JsonResponse({'success': True, **result})
    except UploadValidationError as e:
        return JsonResponse({'error': e.public_message}, status=400)
    except Exception as e:
        logger.error(f"Image upload error: {e}")
        return JsonResponse({'error': 'Upload failed'}, status=500)


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='5/h', method='POST', block=True)
def api_upload_avatar(request):
    """POST: Upload avatar image. Max 2MB."""
    banned = check_banned(request)
    if banned:
        return banned

    if 'image' not in request.FILES:
        return JsonResponse({'error': 'No image file provided'}, status=400)

    try:
        result = process_uploaded_image(
            request.FILES['image'], dest_subdir='avatars',
            max_size_bytes=2 * 1024 * 1024, max_gif_size=2 * 1024 * 1024
        )
        with get_db_session() as db:
            user = db.query(WebUser).filter_by(id=request.web_user.id).first()
            if user:
                user.avatar_url = result['image_url']
                user.updated_at = int(time.time())
                db.commit()
        # Update session so navbar avatar refreshes without a page reload
        request.session['web_user_avatar'] = result['image_url']
        request.session.modified = True
        return JsonResponse({'success': True, 'avatar_url': result['image_url']})
    except UploadValidationError as e:
        return JsonResponse({'error': e.public_message}, status=400)
    except Exception as e:
        logger.error(f"Avatar upload error: {e}")
        return JsonResponse({'error': 'Upload failed'}, status=500)


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='5/h', method='POST', block=True)
def api_upload_banner(request):
    """POST: Upload banner image. Max 5MB."""
    banned = check_banned(request)
    if banned:
        return banned

    if 'image' not in request.FILES:
        return JsonResponse({'error': 'No image file provided'}, status=400)

    try:
        result = process_uploaded_image(
            request.FILES['image'], dest_subdir='banners',
            max_size_bytes=5 * 1024 * 1024,
            max_gif_size=5 * 1024 * 1024,
        )
        with get_db_session() as db:
            user = db.query(WebUser).filter_by(id=request.web_user.id).first()
            if user:
                user.banner_url = result['image_url']
                user.updated_at = int(time.time())
                db.commit()
        return JsonResponse({'success': True, 'banner_url': result['image_url']})
    except UploadValidationError as e:
        return JsonResponse({'error': e.public_message}, status=400)
    except Exception as e:
        logger.error(f"Banner upload error: {e}")
        return JsonResponse({'error': 'Upload failed'}, status=500)


# =============================================================================
# COMMUNITY IMAGE UPLOADS
# =============================================================================

@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', method='POST', block=True)
def api_upload_community_icon(request, community_id):
    """POST: Upload community icon (avatar). Max 2MB. Owner only."""
    if 'image' not in request.FILES:
        return JsonResponse({'error': 'No image file provided'}, status=400)

    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id).first()
        if not community:
            return JsonResponse({'error': 'Community not found'}, status=404)
        if community.owner_id != request.web_user.id:
            return JsonResponse({'error': 'Not your community'}, status=403)

        try:
            result = process_uploaded_image(
                request.FILES['image'], dest_subdir='community_icons',
                max_size_bytes=2 * 1024 * 1024, max_gif_size=2 * 1024 * 1024
            )
            community.icon_url = result['image_url']
            community.updated_at = int(time.time())
            db.commit()
        except UploadValidationError as e:
            return JsonResponse({'error': e.public_message}, status=400)
        except Exception as e:
            logger.error(f"Community icon upload error: {e}")
            return JsonResponse({'error': 'Upload failed'}, status=500)

    return JsonResponse({'success': True, 'icon_url': result['image_url']})


@web_login_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', method='POST', block=True)
def api_upload_community_banner(request, community_id):
    """POST: Upload community banner. Max 5MB. Owner only."""
    if 'image' not in request.FILES:
        return JsonResponse({'error': 'No image file provided'}, status=400)

    with get_db_session() as db:
        community = db.query(WebCommunity).filter_by(id=community_id).first()
        if not community:
            return JsonResponse({'error': 'Community not found'}, status=404)
        if community.owner_id != request.web_user.id:
            return JsonResponse({'error': 'Not your community'}, status=403)

        try:
            result = process_uploaded_image(
                request.FILES['image'], dest_subdir='community_banners',
                max_size_bytes=5 * 1024 * 1024
            )
            community.banner_url = result['image_url']
            community.updated_at = int(time.time())
            db.commit()
        except UploadValidationError as e:
            return JsonResponse({'error': e.public_message}, status=400)
        except Exception as e:
            logger.error(f"Community banner upload error: {e}")
            return JsonResponse({'error': 'Upload failed'}, status=500)

    return JsonResponse({'success': True, 'banner_url': result['image_url']})


# =============================================================================
# GIF SEARCH API (GIPHY proxy)
# =============================================================================

_GIPHY_PAGE_SIZE = 20
_GIPHY_MAX_OFFSETS = {'trending': 499, 'search': 4999}


def _giphy_page(request, endpoint, **filters):
    import urllib.parse
    import urllib.request

    raw_offset = request.GET.get('offset')
    paged = raw_offset is not None
    max_offset = _GIPHY_MAX_OFFSETS[endpoint]
    if paged and (
        not raw_offset.isascii() or not raw_offset.isdecimal()
        or len(raw_offset) > 4 or int(raw_offset) > max_offset
    ):
        return JsonResponse({'results': [], 'error': 'Invalid GIF page'}, status=400)
    offset = int(raw_offset) if paged else 0
    api_key = os.getenv('GIPHY_API_KEY', '')
    if not api_key:
        if paged or endpoint == 'search':
            return JsonResponse({'results': [], 'error': 'GIF search not configured'}, status=503)
        return JsonResponse({'results': []})

    try:
        params = urllib.parse.urlencode({
            'api_key': api_key,
            'limit': _GIPHY_PAGE_SIZE,
            'offset': offset,
            'rating': 'pg-13',
            **filters,
        })
        req = urllib.request.Request(
            f'https://api.giphy.com/v1/gifs/{endpoint}?{params}',
            headers={'User-Agent': 'QuestLog/1.0'},
        )
        with urllib.request.urlopen(req, timeout=5) as response:
            payload = json.loads(response.read())

        entries = payload.get('data', [])
        results = []
        for entry in entries:
            images = entry.get('images', {})
            original = images.get('original', {})
            url = original.get('url')
            if not _is_valid_giphy_url(url):
                continue
            preview = (images.get('fixed_width_small') or {}).get('url')
            if not _is_valid_giphy_url(preview):
                preview = (images.get('preview_gif') or {}).get('url')
            results.append({
                'id': entry.get('id'),
                'url': url,
                'preview': preview if _is_valid_giphy_url(preview) else url,
                'width': int(original.get('width', 0)),
                'height': int(original.get('height', 0)),
                'title': entry.get('title', ''),
            })

        data = {'results': results}
        if paged:
            next_offset = offset + len(entries)
            total = payload.get('pagination', {}).get('total_count')
            has_more = next_offset > offset and next_offset <= max_offset and (
                next_offset < total if isinstance(total, int) else len(entries) == _GIPHY_PAGE_SIZE
            )
            data['next_offset'] = next_offset if has_more else None
        return JsonResponse(data)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # Exception strings can include the provider URL and API key.
        logger.warning('GIPHY %s request failed (%s)', endpoint, type(exc).__name__)
        if paged:
            return JsonResponse({'results': [], 'error': 'GIFs unavailable'}, status=502)
        return JsonResponse({'results': [], **({'error': 'Search failed'} if endpoint == 'search' else {})})


@web_login_required
@add_web_user_context
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', method='GET', block=True)
def api_gif_search(request):
    """GET: Search GIPHY without exposing the API key."""
    query = request.GET.get('q', '').strip()
    if len(query) < 2:
        return JsonResponse({'results': []})
    return _giphy_page(request, 'search', q=query, lang='en')


@web_login_required
@add_web_user_context
@require_http_methods(["GET"])
@ratelimit(key='ip', rate='60/m', method='GET', block=True)
def api_gif_trending(request):
    """GET: Trending GIFs from GIPHY."""
    return _giphy_page(request, 'trending')


@require_http_methods(["GET"])
def api_custom_emoji_list(request):
    """GET: public list of all custom emoji and stickers."""
    from .models import WebCustomEmoji
    with get_db_session() as db:
        rows = db.query(WebCustomEmoji).order_by(WebCustomEmoji.is_sticker, WebCustomEmoji.shortcode).all()
        return JsonResponse({'emoji': [
            {'shortcode': e.shortcode, 'image_url': e.image_url, 'is_sticker': bool(e.is_sticker), 'is_animated': bool(e.is_animated)}
            for e in rows
        ]})
