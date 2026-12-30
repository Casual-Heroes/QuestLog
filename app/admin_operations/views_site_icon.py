"""Manage the existing QuestLog site icon with the site-admin access gate."""
from hashlib import sha256
import logging
from pathlib import Path
import re

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe
from django_ratelimit.decorators import ratelimit
from sqlalchemy.exc import SQLAlchemyError

from app.questlog_web import site_icon
from app.questlog_web.helpers import web_admin_required

logger = logging.getLogger(__name__)
CHRISTMAS_ICON = Path(__file__).with_name('assets') / 'questlog-christmas.png'


@require_safe
def public_icon(request: HttpRequest, revision: str) -> HttpResponse:
    if not re.fullmatch(r'[0-9a-f]{64}', revision):
        raise Http404
    png = site_icon.active_icon()
    if not png or revision != sha256(png).hexdigest():
        raise Http404
    response = HttpResponse(png, content_type='image/png')
    response['Cache-Control'] = 'public, max-age=31536000, immutable'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@never_cache
@web_admin_required
@csrf_protect
@require_http_methods(['GET', 'POST'])
@ratelimit(key=lambda group, request: str(request.web_user.id), rate='12/m', method='POST', block=True)
def manage(request: HttpRequest) -> HttpResponse:
    if request.method == 'GET':
        return render(request, 'questlog_web/admin_site_icon.html', {
            'web_user': request.web_user, 'current_icon': site_icon.icon_url(),
        })

    action = request.POST.get('action')
    outcome = 'denied'
    try:
        if request.POST.getlist('action') == ['restore'] and not request.FILES:
            png = None
        elif request.POST.getlist('action') == ['christmas'] and not request.FILES:
            png = CHRISTMAS_ICON.read_bytes()
        elif (request.POST.getlist('action') == ['upload'] and set(request.FILES) == {'icon'}
              and len(request.FILES.getlist('icon')) == 1):
            upload = request.FILES['icon']
            if upload.size > site_icon.MAX_UPLOAD:
                raise ValueError('Choose an image up to 4 MB.')
            png = site_icon.normalize_icon(upload.read(site_icon.MAX_UPLOAD + 1))
        else:
            raise ValueError('Choose an icon or restore the standard icon.')
        site_icon.save_icon(png)
        outcome = 'saved'
        messages.success(request, 'QuestLog site icon updated.')
    except ValueError as exc:
        messages.error(request, str(exc))
    except (OSError, SQLAlchemyError):
        outcome = 'unavailable'
        messages.error(request, 'The icon could not be saved. Try again shortly.')
    logger.info('site_icon_change actor=%s target=questlog_site_icon action=%s outcome=%s',
                request.web_user.id, action if action in ('upload', 'restore', 'christmas') else 'invalid', outcome)
    return redirect('questlog_web_admin_site_icon')
