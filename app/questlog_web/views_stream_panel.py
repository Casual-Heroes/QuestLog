"""Public, read-only data and setup tools for the QuestLog Twitch panel.

The Twitch extension never receives a QuestLog session key. Twitch supplies the
broadcaster channel ID, which is matched to an explicitly linked Twitch account.
Only public active runs are exposed, and a broadcaster must explicitly select a
run in the Twitch configuration service.
"""
import json
import hashlib
import hmac
import logging
import os

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_db_session
from .helpers import add_web_user_context, get_web_user, web_login_required
from .models import WebUser
from .views_soulslike import api_sl_session_status


logger = logging.getLogger(__name__)
TWITCH_EXTENSION_ORIGIN_SUFFIX = '.ext-twitch.tv'


def _public_run_ref(user_id, session_token):
    """Stable, non-reversible reference safe for Twitch's public configuration."""
    message = f'twitch-panel:{user_id}:{session_token}'.encode('utf-8')
    return hmac.new(
        settings.SECRET_KEY.encode('utf-8'),
        message,
        hashlib.sha256,
    ).hexdigest()[:32]


def _preview_enabled():
    value = (
        os.getenv('QUESTLOG_TWITCH_PANEL_PREVIEW')
        or os.getenv('QUESTLOG_PREVIEW_DOMAIN')
        or ''
    )
    return settings.DEBUG or value.strip().lower() in {'1', 'true', 'yes', 'on'}


def _with_panel_headers(request, response):
    """Allow Twitch-hosted extension assets to read this public endpoint."""
    origin = (request.headers.get('Origin') or '').strip().lower()
    if origin.endswith(TWITCH_EXTENSION_ORIGIN_SUFFIX):
        response['Access-Control-Allow-Origin'] = request.headers.get('Origin')
        response['Vary'] = 'Origin'
    response['Access-Control-Allow-Methods'] = 'GET'
    response['Cache-Control'] = 'public, max-age=3, s-maxage=3, stale-while-revalidate=5'
    return response


def _panel_error(request, message, status):
    return _with_panel_headers(
        request,
        JsonResponse({'ok': False, 'error': message}, status=status),
    )


def _public_panel_user(channel_id, preview_username, preview_user_id=None):
    with get_db_session() as db:
        query = db.query(WebUser).filter(
            WebUser.is_banned == 0,
            WebUser.is_disabled == 0,
        )
        if preview_user_id:
            query = query.filter(WebUser.id == preview_user_id)
        elif channel_id:
            query = query.filter(
                WebUser.twitch_id == channel_id,
                WebUser.is_hidden == 0,
                WebUser.allow_discovery == 1,
            )
        else:
            query = query.filter(
                WebUser.username == preview_username,
                WebUser.is_hidden == 0,
                WebUser.allow_discovery == 1,
            )
        user = query.first()
        if user:
            db.expunge(user)
        return user


def _public_active_runs(user_id):
    """Return public active runs, or an empty list on a fresh staging database."""
    with get_db_session() as db:
        table_exists = db.execute(text("""
            SELECT COUNT(*)
            FROM information_schema.tables
            WHERE table_schema=DATABASE()
              AND table_name='sl_collection_sessions'
        """)).scalar()
        if not table_exists:
            return []
        rows = db.execute(text("""
            SELECT session_token, build_name, game, game_mode, started_at,
                   death_count
            FROM sl_collection_sessions
            WHERE user_id=:uid AND is_public=1 AND ended_at IS NULL
            ORDER BY started_at DESC
            LIMIT 20
        """), {'uid': user_id}).fetchall()
    return [
        {
            'ref': _public_run_ref(user_id, row[0]),
            'name': row[1] or 'Untitled journey',
            'game': row[2] or 'elden_ring',
            'mode': row[3] or 'vanilla',
            'started_at': row[4] or 0,
            'deaths': row[5] or 0,
        }
        for row in rows
    ]


def _selected_run_status(request, user_id, run_ref):
    if not run_ref:
        return None
    with get_db_session() as db:
        candidates = db.execute(text("""
            SELECT session_token
            FROM sl_collection_sessions
            WHERE user_id=:uid AND is_public=1 AND ended_at IS NULL
            LIMIT 20
        """), {'uid': user_id}).fetchall()
    token = next(
        (
            row[0] for row in candidates
            if hmac.compare_digest(_public_run_ref(user_id, row[0]), run_ref)
        ),
        None,
    )
    if not token:
        return None

    # Keep the panel's calculations exactly aligned with the site/app overlay.
    status_response = api_sl_session_status(request, token)
    if status_response.status_code != 200:
        return None
    raw = json.loads(status_response.content.decode('utf-8'))
    return {
        'ref': run_ref,
        'name': raw.get('build_name') or 'Untitled journey',
        'game': raw.get('game') or 'elden_ring',
        'mode': raw.get('game_mode') or 'vanilla',
        'active': bool(raw.get('is_active')),
        'deaths': int(raw.get('deaths') or 0),
        'session_deaths': int(raw.get('session_deaths') or 0),
        'boss': raw.get('last_attempted_boss') or raw.get('last_death') or '',
        'rage_pct': int(raw.get('rage_pct') or 0),
        'rage_name': raw.get('rage_name') or "Maiden's Grace",
        'hollow_streak': int(raw.get('hollow_streak') or 0),
        'session_time': raw.get('session_time_fmt') or '00:00',
        'current_streak': raw.get('current_life_fmt') or '00:00',
        'bosses_defeated': int(raw.get('bosses_defeated') or 0),
        'bosses_total': int(raw.get('bosses_total') or 0),
        'items_collected': int(raw.get('collected') or 0),
        'items_total': int(raw.get('total') or 0),
    }


def _staging_demo_status():
    """Deterministic preview data; never available unless preview mode is enabled."""
    return {
        'ref': '',
        'name': 'The Radahn Fantasy',
        'game': 'elden_ring',
        'mode': 'err',
        'active': True,
        'deaths': 1084,
        'session_deaths': 46,
        'boss': 'Draconic Tree Sentinel',
        'rage_pct': 100,
        'rage_name': 'HOLLOW',
        'hollow_streak': 65,
        'session_time': '02:48:03',
        'current_streak': '00:06:49',
        'bosses_defeated': 24,
        'bosses_total': 251,
        'items_collected': 23,
        'items_total': 32,
        'is_demo': True,
    }


@require_GET
@ratelimit(key='header:cf-connecting-ip', rate='120/m', block=True)
def api_stream_panel_data(request):
    """Public Twitch panel data, scoped to a linked channel and public run."""
    channel_id = (request.GET.get('channel_id') or '').strip()[:50]
    preview_username = (request.GET.get('username') or '').strip()[:100]
    preview_requested = request.GET.get('preview') == '1'
    preview_user = get_web_user(request) if preview_requested else None
    preview_user_id = preview_user.id if preview_user else None
    run_ref = (request.GET.get('run_ref') or '').strip()[:64]
    preview_authorized = bool(preview_user_id)
    use_demo = (
        request.GET.get('demo') == '1'
        and (preview_authorized or _preview_enabled())
    )

    if not channel_id:
        if not preview_authorized and not (_preview_enabled() and preview_username):
            return _panel_error(request, 'A Twitch channel ID is required.', 400)

    try:
        user = _public_panel_user(
            channel_id,
            preview_username,
            preview_user_id=preview_user_id,
        )
    except Exception as exc:
        logger.warning('Twitch panel profile lookup failed: %s', exc)
        return _panel_error(request, 'QuestLog panel data is temporarily unavailable.', 503)
    if not user:
        return _panel_error(
            request,
            'This Twitch channel is not linked to a public QuestLog profile.',
            404,
        )

    try:
        runs = _public_active_runs(user.id)
        selected = _staging_demo_status() if use_demo else _selected_run_status(
            request, user.id, run_ref
        )
    except Exception as exc:
        # A newly provisioned navigation-only staging DB may not include the
        # SoulsLike tables yet. The profile preview remains useful and honest.
        logger.warning('Twitch panel run lookup failed for user %s: %s', user.id, exc)
        runs = []
        selected = None

    payload = {
        'ok': True,
        'profile': {
            'username': user.username,
            'display_name': user.display_name or user.username,
            'initials': (user.display_name or user.username)[:2].upper(),
            'is_live': bool(user.is_live),
            'current_game': user.current_game if user.show_playing_status else '',
            'profile_url': request.build_absolute_uri(f'/u/{user.username}/'),
        },
        'runs': runs,
        # An omitted or invalid run is deliberately not replaced with the
        # newest run. Broadcasters may have several active journeys.
        'selected_run': selected,
        'selection_required': bool(runs) and selected is None,
    }
    response = _with_panel_headers(request, JsonResponse(payload))
    if preview_authorized:
        response['Cache-Control'] = 'private, no-store'
        response['Vary'] = 'Cookie'
    return response


@web_login_required
@add_web_user_context
def stream_panel_setup(request):
    """QuestLog-side preview and setup guide; Twitch configuration is separate."""
    user = request.web_user
    return render(request, 'questlog_web/twitch_panel_setup.html', {
        'web_user': user,
        'active_page': 'stream_panel',
        'panel_setup': {
            'username': user.username,
            'displayName': user.display_name or user.username,
            'twitchLinked': bool(user.twitch_id),
            'twitchUsername': user.twitch_username or '',
            'apiUrl': reverse('questlog_web_api_stream_panel_data'),
        },
    })
