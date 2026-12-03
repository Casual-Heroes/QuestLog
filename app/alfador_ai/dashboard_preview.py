"""Owner-only preview with static, synthetic data."""

import json
import re
import time
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django_ratelimit.core import is_ratelimited
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from app.questlog_web.models import WebUser
from questlog_ffxiv_journeys import workspace as ffxiv
from questlog_ffxiv_journeys.labels import label
from . import dashboard_day, dashboard_handoffs, dashboard_personal, dashboard_youtube, market_quotes
from .reminders import browser_panel
from .web_body import ensure_browser_session, owner_admin, owner_only

ANIMATED_ASSETS = (
    'alfador_ai/dashboard-preview.aura-9613a677df58.css',
    'alfador_ai/dashboard-preview.home-830763374413.js',
)
LIVE_BASELINE_ASSETS = (
    'alfador_ai/dashboard-preview.aura-17df41d01a1c.css',
    'alfador_ai/dashboard-preview.home-4fc62a8579a8.js',
)
PREVIOUS_ASSETS = (
    'alfador_ai/dashboard-preview.aura-4a9ceb336915.css',
    'alfador_ai/dashboard-preview.home-7192d3bccca3.js',
)
LEGACY_ASSETS = (
    'alfador_ai/dashboard-preview.energy-77a7b5aad370.css',
    'alfador_ai/dashboard-preview.energy-ad450fcf59d8.js',
)
SECURITY_SNAPSHOT = (
    ('CVE-2026-125160', 'TYPO3 CMS', 'Nov 30'),
    ('CVE-2026-61500', 'Rejetto HTTP File Server', 'Nov 30'),
    ('CVE-2026-120705', 'GeoServer', 'Nov 27'),
    ('CVE-2026-129243', 'GeoServer', 'Nov 27'),
)
SECURITY_CATALOG_PATH = Path(__file__).with_name('dashboard_security_snapshot.json')
REFRESH_ASSETS = ('alfador_ai/dashboard-refresh.785045191a94.css', 'alfador_ai/dashboard-refresh.d38b2a70b52e.js', 'alfador_ai/dashboard-quotes.b15d2816b419.js')
MOTION_ASSETS = ('alfador_ai/dashboard-motion.4934983f4294.css', 'alfador_ai/dashboard-motion.0f263e01dccd.js', 'alfador_ai/dashboard-ribbons.039af38a1e0e.svg')
DASHBOARD_CHAT_ASSET = 'alfador_ai/dashboard-chat.cf2bc6581f96.js'


@lru_cache(maxsize=1)
def security_catalog() -> dict:
    return json.loads(SECURITY_CATALOG_PATH.read_text(encoding='utf-8'))


def latest_youtube_upload(owner_id: int) -> dict | None:
    """Read the owner's existing CreatorOS cache without contacting Google."""
    try:
        with get_db_session() as db:
            row = db.execute(text("""
                SELECT external_id, title, view_count
                FROM creator_media_assets
                WHERE user_id = :owner AND provider = 'youtube'
                  AND state = 'published' AND asset_type IN ('video', 'short')
                ORDER BY occurred_at DESC, id DESC
                LIMIT 1
            """), {'owner': owner_id}).mappings().first()
    except SQLAlchemyError:
        return None
    if row is None or not re.fullmatch(r'[A-Za-z0-9_-]{11}', row['external_id'] or ''):
        return None
    return {
        'title': row['title'],
        'view_count': row['view_count'],
        'thumbnail': dashboard_youtube.thumbnail(row['external_id']),
        'url': f"https://www.youtube.com/watch?v={row['external_id']}",
    }


def ffxiv_journey_summary(user: WebUser) -> dict | None:
    try:
        if not ffxiv.allowed(user):
            return None
        with get_db_session() as db:
            journey = db.execute(text("""
                SELECT id, user_id, session_token, build_name
                FROM sl_collection_sessions
                WHERE user_id = :owner AND game = 'ffxiv' AND ended_at IS NULL
                  AND COALESCE(is_archived, 0) != 2
                ORDER BY started_at DESC, id DESC
                LIMIT 1
            """), {'owner': user.id}).mappings().first()
            if journey is None:
                return None
            result = {
                'name': journey['build_name'],
                'url': reverse('ffxiv_journey', kwargs={'token': journey['session_token']}),
            }
            source = ffxiv.extension(db, journey)
            if source is None:
                return result
            observed = ffxiv.tracker.read_output(db, source, int(time.time()))
    except SQLAlchemyError:
        return None
    state = observed['state']
    context = state['context'] if state['fresh'] else None
    if context:
        result.update(character=observed['character_label'],
                      job=label('ClassJob', context['job_id']),
                      level=context['level'],
                      area=label('TerritoryType', context['territory_id']))
    return result


@require_GET
@owner_only(sign_in=True)
def dashboard_home(request: HttpRequest) -> HttpResponse:
    static_root = Path(settings.STATIC_ROOT)
    assets = next((pair for pair in (ANIMATED_ASSETS, LIVE_BASELINE_ASSETS)
                   if all((static_root / name).is_file() for name in (*pair, DASHBOARD_CHAT_ASSET))), None)
    if assets is None:
        response = HttpResponse('Alfador is temporarily unavailable. Please try again shortly.',
                                status=503, content_type='text/plain; charset=utf-8')
        response['Retry-After'] = '60'
        return protect_dashboard(response)
    refresh_enabled = all((static_root / name).is_file() for name in REFRESH_ASSETS)
    motion_enabled = refresh_enabled and all((static_root / name).is_file() for name in MOTION_ASSETS)
    if motion_enabled:
        assets = MOTION_ASSETS[:2]
    elif refresh_enabled:
        assets = REFRESH_ASSETS[:2]
    ensure_browser_session(request)
    owner_id = request.web_user.id
    view = request.GET.get('view')
    if view not in ('overview', 'personal', 'creator', 'security'):
        view = 'overview'
    reminders = browser_panel(owner_id)
    video, report = dashboard_youtube.dashboard(owner_id)
    personal = dashboard_personal.panel(owner_id)
    stock_quotes = (market_quotes.panel(personal['tickers'])
                    if view in ('overview', 'personal') and personal is not None else None)
    watchlist_quotes = [(symbol, stock_quotes['rows'].get(symbol)) for symbol in personal['tickers']] \
        if stock_quotes and stock_quotes['rows'] else []
    response = render(request, 'alfador_ai/dashboard_preview.html', {
        'preview_assets': assets,
        'live_home': True,
        'dashboard_view': view,
        'extended_preview': True,
        'energy_preview': True,
        'organized_preview': True,
        'overview_preview': True,
        'targeted_preview': True,
        'dashboard_chat_asset': DASHBOARD_CHAT_ASSET,
        'alfador_reminder_url': reverse('alfador_web_reminders'),
        'security_catalog': security_catalog(),
        'alfador_reminders': reminders,
        'due_reminders': [item for item in (reminders or {}).get('items', ()) if item['status'] == 'due'],
        'latest_video': video or latest_youtube_upload(owner_id),
        'youtube_report': report,
        'handoff_mailbox': dashboard_handoffs.mailbox(request),
        'personal': personal,
        'market_quotes': stock_quotes,
        'watchlist_quotes': watchlist_quotes,
        'workout_days': dashboard_day.DAYS,
        'weather_enabled': dashboard_day.weather_enabled(),
        'weather_credit': dashboard_day.weather_credit(),
        'day_script': 'alfador_ai/dashboard-day.b60284d4eba6.js',
        'quote_refresh_script': REFRESH_ASSETS[2] if refresh_enabled else None,
        'motion_control': motion_enabled,
        'personal_notice': dashboard_personal.MESSAGES.get(request.GET.get('personal')),
        'ffxiv_journey': ffxiv_journey_summary(request.web_user),
    })
    return protect_dashboard(response, live=True)


@never_cache
@require_GET
def dashboard_quotes(request: HttpRequest) -> HttpResponse:
    owner = owner_admin(request)
    if owner is None:
        return JsonResponse({'status': 'denied'}, status=404)
    if is_ratelimited(request, group='alfador-dashboard-quotes', key=lambda _group, _request: str(owner.id),
                      rate='8/m', method='GET', increment=True):
        response = JsonResponse({'status': 'limited'}, status=429)
        response['Retry-After'] = '60'
        return response
    personal = dashboard_personal.panel(owner.id)
    if personal is None:
        return JsonResponse({'status': 'unavailable'}, status=503)
    tickers = personal['tickers']
    quotes = market_quotes.panel(tickers)
    if quotes['status'] != 'ready':
        return JsonResponse({'status': quotes['status']}, status=503)
    return JsonResponse({
        'status': 'ready', 'feed': quotes['feed'],
        'rows': [{'symbol': symbol, 'quote': quotes['rows'].get(symbol)} for symbol in tickers],
    })


@require_GET
@owner_only(sign_in=True)
def chat_redirect(request: HttpRequest) -> HttpResponse:
    return redirect('alfador_web')


@owner_only
@require_GET
def dashboard_preview(request: HttpRequest) -> HttpResponse:
    static_root = Path(settings.STATIC_ROOT)
    assets = next(
        (pair for pair in (ANIMATED_ASSETS, PREVIOUS_ASSETS, LEGACY_ASSETS)
         if all((static_root / path).is_file() for path in pair)),
        None,
    )
    if assets is None:
        return HttpResponse('The dashboard preview is temporarily unavailable.', status=503)
    targeted_preview = assets != LEGACY_ASSETS
    response = render(request, 'alfador_ai/dashboard_preview.html', {
        'preview_assets': assets,
        'extended_preview': True,
        'organized_preview': True,
        'overview_preview': True,
        'energy_preview': True,
        'targeted_preview': targeted_preview,
        'security_snapshot': SECURITY_SNAPSHOT,
        'security_catalog': security_catalog() if targeted_preview else None,
        'latest_video': {'title': 'Getting ready for Evercold', 'views': '2,480', 'earnings': '$8.42'},
    })
    return protect_dashboard(response)


def protect_dashboard(response: HttpResponse, *, live: bool = False, owner_forms: bool = False) -> HttpResponse:
    response['Referrer-Policy'] = 'same-origin' if live else 'no-referrer'
    response.alfador_web_microphone = live
    response.alfador_web_geolocation = live and dashboard_day.weather_enabled()
    response['Permissions-Policy'] = (
        f"microphone=({'self' if live else ''}), camera=(), "
        f"geolocation=({'self' if response.alfador_web_geolocation else ''})"
    )
    images = "img-src 'self' https://i.ytimg.com;" if live else "img-src 'self';"
    network = "connect-src 'self'; media-src 'self';" if live else "connect-src 'none';"
    forms = "'self'" if live or owner_forms else "'none'"
    response['Content-Security-Policy'] = (
        f"default-src 'none'; script-src 'self'; style-src 'self'; {images} font-src 'self'; "
        f"{network} frame-ancestors 'none'; form-action {forms}; base-uri 'none'"
    )
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response
