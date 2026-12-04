"""Owner-only browser surface for the private Alfador Core web transport."""

import json
import os
import re
from functools import partial, wraps
from hmac import compare_digest
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from sqlalchemy.exc import SQLAlchemyError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from app.questlog_web.helpers import get_web_user
from app.alfador_tracker.database import session as database_session
from questlog_handoff_reviews import ffxiv_assistant, store as review_store

from . import service, web_grant
from .protocol import Denied

SCHEMA = 'alfador.web-body.v1'
IDENTIFIER = re.compile(r'[0-9a-f]{32}')
RESEARCH_REVIEW = re.compile(r'/alfador-ai/research/[A-Za-z0-9_-]{43}/')
MAX_AUDIO = 2 * 1024 * 1024
MAX_REPLY = 8 * 1024 * 1024
MAX_MESSAGE_ID = 2**53 - 1


def configured_owner(request):
    owner = os.environ.get('ALFADOR_WEB_OWNER_ID', '')
    if not re.fullmatch(r'[1-9][0-9]{0,18}', owner):
        return None
    session = getattr(request, 'session', None)
    if session is None or str(session.get('web_user_id', '')) != owner:
        return None
    return owner


def owner_admin(request):
    owner = configured_owner(request)
    if owner is None:
        return None
    user = get_web_user(request)
    if user is not None and str(user.id) == owner and user.is_admin:
        return user
    return None


def owner_only(view=None, *, sign_in=False):
    if view is None:
        return partial(owner_only, sign_in=sign_in)

    @never_cache
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        user = owner_admin(request)
        if user is None and sign_in and (
            re.fullmatch(r'[1-9][0-9]{0,18}', os.environ.get('ALFADOR_WEB_OWNER_ID', ''))
            and not request.session.get('web_user_id')
        ):
            login = reverse('questlog_web_login')
            destination = reverse(sign_in, kwargs=kwargs) if isinstance(sign_in, str) else reverse('alfador_web')
            return redirect(f"{login}?{urlencode({'next': destination})}")
        if user is None:
            raise Http404
        request.web_user = user
        return view(request, *args, **kwargs)
    return wrapped


def ensure_browser_session(request):
    if 'alfador_web_session' not in request.session:
        request.session['alfador_web_session'] = uuid4().hex


@require_GET
@owner_only
@xframe_options_sameorigin
def dock(request):
    ensure_browser_session(request)
    response = render(request, 'alfador_ai/web_body.html')
    response.alfador_web_microphone = True
    response['Referrer-Policy'] = 'no-referrer'
    response['Content-Security-Policy'] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; frame-src 'self'; media-src 'self'; manifest-src 'self'; "
        "form-action 'self'; frame-ancestors 'self'; base-uri 'none'"
    )
    return response


@require_GET
@owner_only
@xframe_options_sameorigin
def character(request):
    from .dashboard_preview import ANIMATED_ASSETS

    response = render(request, 'alfador_ai/web_character.html', {
        'dashboard_style': ANIMATED_ASSETS[0],
    })
    response['Referrer-Policy'] = 'no-referrer'
    response['Content-Security-Policy'] = (
        "default-src 'none'; style-src 'self'; script-src 'self'; "
        "img-src 'self'; frame-ancestors 'self'; base-uri 'none'"
    )
    return response


@require_GET
@owner_only
def manifest(request):
    return JsonResponse({
        'id': reverse('alfador_web'), 'name': 'Alfador', 'short_name': 'Alfador',
        'start_url': reverse('alfador_web'), 'scope': reverse('alfador_web'),
        'display': 'standalone', 'theme_color': '#15101e', 'background_color': '#15101e',
        'icons': [
            {'src': static(f'alfador_ai/web-icon-{size}.png'), 'type': 'image/png',
             'sizes': f'{size}x{size}'}
            for size in (192, 512)
        ],
    }, content_type='application/manifest+json')


def unavailable():
    return JsonResponse({'error': 'Alfador Core web connection is unavailable.'}, status=503)


def ffxiv_snapshot(owner):
    try:
        with database_session() as db:
            return JsonResponse(ffxiv_assistant.snapshot(db, owner))
    except review_store.Rejected:
        raise Http404 from None
    except Exception:
        return JsonResponse({'error': 'QuestLog handoff status unavailable.'}, status=503)


@require_GET
@owner_only
def ffxiv_handoff(request):
    user = request.user
    if not (user.is_authenticated and user.is_superuser and request.web_user.is_admin):
        raise Http404
    return ffxiv_snapshot(request.web_user.id)


@require_GET
@never_cache
def ffxiv_handoff_core(request):
    """Dedicated read grant for the single pilot projection."""
    owner = os.environ.get('ALFADOR_WEB_OWNER_ID', '')
    token = os.environ.get('ALFADOR_FFXIV_HANDOFF_READ_TOKEN', '')
    authorization = request.headers.get('Authorization', '')
    if (not request.is_secure() or request.GET or not re.fullmatch(r'[1-9][0-9]{0,18}', owner)
            or not token or not compare_digest(authorization.encode(), ('Bearer ' + token).encode())):
        raise Http404
    return ffxiv_snapshot(int(owner))


def upstream(request, method, route, *, limit=256 * 1024, content_type=None, **kwargs):
    origin = os.environ.get('ALFADOR_WEB_CORE_ORIGIN', '')
    credential = os.environ.get('ALFADOR_WEB_CORE_TOKEN', '')
    if not origin or not credential:
        return None
    try:
        url = httpx.URL(origin)
        fixed_loopback = url.scheme == 'http' and url.host == '127.0.0.1' and url.port == 9782
        if (url.path != '/' or url.query or url.fragment or url.userinfo
                or not (url.scheme == 'https' and url.host or fixed_loopback)):
            return None
        headers = {
            'Authorization': f'Bearer {credential}',
            'X-Alfador-Web-Owner': os.environ['ALFADOR_WEB_OWNER_ID'],
            'X-Alfador-Web-Session': request.session['alfador_web_session'],
            'Accept-Encoding': 'identity',
        }
        if content_type:
            headers['Content-Type'] = content_type
        with httpx.Client(timeout=httpx.Timeout(8, connect=2), trust_env=False) as client:
            with client.stream(method, url.copy_with(path=f'/v1/web-body/{route}'),
                               headers=headers, **kwargs) as response:
                conflict = response.status_code == 409 and route in ('session', 'events', 'input')
                if (response.status_code != 200 and not conflict
                        or response.headers.get('Content-Encoding', 'identity') != 'identity'):
                    return None
                body = bytearray()
                for chunk in response.iter_raw():
                    body.extend(chunk)
                    if len(body) > limit:
                        return None
                if conflict:
                    conflict_body = {'schema': SCHEMA, 'code': 'web_session_in_use'}
                    if json.loads(body) != conflict_body:
                        return None
                return response.headers.get('Content-Type', '').split(';')[0], bytes(body)
    except (httpx.HTTPError, ValueError):
        return None


def core_json(result, operation):
    if result and result[0] == 'application/json':
        try:
            data = json.loads(result[1])
        except (ValueError, UnicodeError):
            return unavailable()
        if not isinstance(data, dict) or data.get('schema') != SCHEMA:
            return unavailable()
        if data == {'schema': SCHEMA, 'code': 'web_session_in_use'}:
            return JsonResponse(data, status=409)
        if operation == 'session' and data.get('ready') is True:
            result = {'schema': SCHEMA, 'ready': True}
            if data.get('research_enabled') is True:
                result['research_enabled'] = True
                review = data.get('research_review')
                if isinstance(review, str) and RESEARCH_REVIEW.fullmatch(review):
                    result['research_review'] = review
            renew_in = data.get('renew_in')
            if type(renew_in) is int and 5 <= renew_in <= 600:
                result['renew_in'] = renew_in
            cursor = data.get('event_cursor')
            if type(cursor) is int and 0 < cursor <= MAX_MESSAGE_ID:
                result['event_cursor'] = cursor
            return JsonResponse(result)
        if operation == 'input' and data.get('accepted') is True:
            return JsonResponse({'schema': SCHEMA, 'accepted': True, **message_receipt(data)})
        if operation == 'history':
            messages = data.get('messages')
            before = data.get('next_before')
            if not isinstance(messages, list) or len(messages) > 20:
                return unavailable()
            projected = []
            previous = 0
            for item in messages:
                if not isinstance(item, dict):
                    return unavailable()
                key, role, text = item.get('id'), item.get('role'), item.get('text')
                if (type(key) is not int or not previous < key <= MAX_MESSAGE_ID
                        or role not in ('user', 'assistant') or not isinstance(text, str)
                        or not 0 < len(text) <= (4096 if role == 'user' else 12000)):
                    return unavailable()
                projected.append({'id': key, 'role': role, 'text': text})
                previous = key
            if before is not None and (
                type(before) is not int or len(projected) != 20 or before != projected[0]['id']
            ):
                return unavailable()
            return JsonResponse({'schema': SCHEMA, 'messages': projected, 'next_before': before})
        if operation == 'events' and isinstance(data.get('events'), list):
            events = []
            for item in data['events']:
                if not isinstance(item, dict):
                    return unavailable()
                cursor, kind = item.get('cursor'), item.get('type')
                if (type(cursor) is not int or not 0 < cursor <= 2**53 - 1
                        or kind not in ('reply', 'transcript', 'receipt', 'stop_audio', 'error',
                                        'history_saved', 'research_review', 'reply_audio')):
                    return unavailable()
                event = {'cursor': cursor, 'type': kind}
                if kind == 'research_review':
                    review = item.get('review_url')
                    if review is not None and (not isinstance(review, str) or not RESEARCH_REVIEW.fullmatch(review)):
                        return unavailable()
                    event['review_url'] = review
                if kind not in ('stop_audio', 'history_saved', 'research_review', 'reply_audio'):
                    if not isinstance(item.get('text'), str):
                        return unavailable()
                    event['text'] = item['text'][:12000]
                response_id = item.get('response_id')
                if kind in ('reply', 'receipt', 'reply_audio') and isinstance(response_id, str) and IDENTIFIER.fullmatch(response_id):
                    event['response_id'] = response_id
                audio_status = item.get('audio_status')
                if (kind == 'reply' and audio_status in ('text_only', 'pending', 'unavailable')
                        or kind == 'reply_audio' and audio_status in ('text_only', 'unavailable', 'cancelled')):
                    event['audio_status'] = audio_status
                if kind in ('reply', 'transcript', 'history_saved'):
                    event.update(message_receipt(item))
                if kind == 'history_saved' and not {'message_id', 'input_event_id'} <= event.keys():
                    return unavailable()
                events.append(event)
            return JsonResponse({'schema': SCHEMA, 'events': events})
    return unavailable()


def message_receipt(data):
    result = {}
    input_id = data.get('input_event_id')
    if isinstance(input_id, str) and IDENTIFIER.fullmatch(input_id):
        result['input_event_id'] = input_id
    key = data.get('message_id')
    if type(key) is int and 0 < key <= MAX_MESSAGE_ID:
        result['message_id'] = key
    elif data.get('history_unsaved') is True:
        result['history_unsaved'] = True
    return result


@require_POST
@owner_only
@csrf_protect
def session(request):
    takeover = False
    if request.content_type == 'application/json':
        raw = request.read(101)
        try:
            options = json.loads(raw) if len(raw) <= 100 else None
        except (ValueError, UnicodeError):
            options = None
        if (not isinstance(options, dict) or set(options) - {'takeover'}
                or type(options.get('takeover', False)) is not bool):
            return JsonResponse({'error': 'Invalid connection options.'}, status=400)
        takeover = options.get('takeover', False)
    grant_id = request.session.get('alfador_web_grant')
    if not grant_id or 'alfador_web_session' not in request.session:
        return JsonResponse({'schema': SCHEMA, 'consent_required': True})
    owner = request.web_user.id
    device_id = web_grant.device(owner, request.session['alfador_web_session'])
    try:
        with database_session() as db:
            service.rate(db, f'web-connect:{owner}', 12)
            credential = web_grant.access(db, owner, device_id, grant_id)
    except Denied as exc:
        if exc.code == 'web_consent_required':
            request.session.pop('alfador_web_grant', None)
            request.session.pop('alfador_web_research', None)
            return JsonResponse({'schema': SCHEMA, 'consent_required': True})
        return unavailable()
    except SQLAlchemyError:
        return unavailable()
    if takeover:
        credential['takeover'] = True
    return core_json(upstream(request, 'POST', 'session', json=credential), 'session')


@require_POST
@owner_only
@csrf_protect
def consent(request):
    if request.content_type != 'application/json':
        return JsonResponse({'error': 'Explicit conversation consent is required.'}, status=400)
    raw = request.read(101)
    try:
        value = json.loads(raw) if len(raw) <= 100 else None
    except (ValueError, UnicodeError):
        value = None
    if (not isinstance(value, dict) or set(value) - {'approve', 'research'}
            or value.get('approve') is not True or type(value.get('research', False)) is not bool):
        return JsonResponse({'error': 'Explicit conversation consent is required.'}, status=400)
    if not os.environ.get('ALFADOR_WEB_CORE_ORIGIN') or not os.environ.get('ALFADOR_WEB_CORE_TOKEN'):
        return unavailable()
    if 'alfador_web_session' not in request.session:
        request.session['alfador_web_session'] = uuid4().hex
    research = value.get('research', False)
    if 'alfador_web_grant' not in request.session or (
        research and request.session.get('alfador_web_research') is not True
    ):
        owner = request.web_user.id
        device_id = web_grant.device(owner, request.session['alfador_web_session'])
        try:
            with database_session() as db:
                service.rate(db, f'web-consent:{owner}', 4)
                grant = web_grant.create(db, owner, device_id, research=research)
        except Denied as exc:
            if exc.code == 'web_research_unavailable':
                return JsonResponse({'code': exc.code}, status=403)
            return unavailable()
        except SQLAlchemyError:
            return unavailable()
        request.session['alfador_web_grant'] = grant
        request.session['alfador_web_research'] = research
    return JsonResponse({'schema': SCHEMA, 'accepted': True})


@require_GET
@owner_only
def events(request):
    cursor = request.GET.get('after', '0')
    if not re.fullmatch(r'[0-9]{1,16}', cursor):
        return JsonResponse({'error': 'Invalid cursor.'}, status=400)
    if 'alfador_web_session' not in request.session:
        return unavailable()
    return core_json(upstream(request, 'GET', 'events', params={'after': cursor},
                              limit=2 * 1024 * 1024), 'events')


@require_GET
@owner_only
def history(request):
    before = request.GET.get('before')
    if (set(request.GET) - {'before'} or before is not None and (
        len(request.GET.getlist('before')) != 1 or not re.fullmatch(r'[1-9][0-9]{0,15}', before)
        or int(before) > MAX_MESSAGE_ID + 1
    )):
        return JsonResponse({'error': 'Invalid history cursor.'}, status=400)
    if 'alfador_web_session' not in request.session:
        request.session['alfador_web_session'] = uuid4().hex
    params = {'before': before} if before is not None else {}
    return core_json(upstream(request, 'GET', 'history', params=params,
                              limit=3 * 1024 * 1024), 'history')


@require_GET
@owner_only
def settings_page(request):
    from .reminders import browser_panel

    ensure_browser_session(request)

    context = {'alfador_reminders': browser_panel(request.web_user.id),
               'timing_saved': request.GET.get('saved') == 'timing'}
    from . import gmail_views

    context['alfador_gmail'] = gmail_views.panel(request.web_user.id)
    context['alfador_gmail_notice'] = gmail_views.ERRORS.get(request.GET.get('gmail'))
    from . import calendar_sync

    calendar = calendar_sync.panel(request.web_user.id)
    context['alfador_calendar'] = calendar
    if calendar and calendar['connected'] and request.GET.get('calendar') == 'choose':
        context['calendar_picker_open'] = True
        context['reminder_calendar_choices'] = calendar_sync.picker_choices(request.web_user.id)
    context['alfador_calendar_configured'] = gmail_views.config('calendar') is not None
    context['alfador_calendar_callback'] = gmail_views.CALENDAR_CALLBACK
    from . import personal_agenda, personal_read

    from . import market_quotes

    context['market_configured'] = market_quotes.configured()
    context['alfador_personal_access'] = personal_read.panel(request.web_user.id)
    context['alfador_agenda'] = personal_agenda.panel(request.web_user.id, context['alfador_personal_access'])
    if context['alfador_agenda'].get('connected') and request.GET.get('agenda') == 'choose':
        context['agenda_picker_open'] = True
        context['agenda_calendar_choices'] = personal_agenda.picker_choices(request.web_user.id)
    context['alfador_agenda_callback'] = gmail_views.AGENDA_CALLBACK
    context['alfador_agenda_notice'] = {
        'saved': 'Agenda calendar saved.',
        'expired': 'The agenda connection expired. Try again.',
        'denied': 'Calendar read access was not granted.',
        'failed': 'The agenda calendar could not be connected right now.',
    }.get(request.GET.get('agenda'))
    context['alfador_personal_notice'] = {
        'saved': 'Personal access preference saved.',
        'unavailable': 'Personal access could not be saved.',
    }.get(request.GET.get('personal_access'))
    from .dashboard_youtube import connection as youtube_connection

    context['alfador_youtube'] = youtube_connection(request.web_user.id)
    from .dashboard_preview import ANIMATED_ASSETS

    context['dashboard_style'] = ANIMATED_ASSETS[0]
    context['alfador_youtube_callback'] = gmail_views.YOUTUBE_CALLBACK
    context['alfador_youtube_notice'] = {
        'expired': 'The YouTube connection attempt expired. Try again.',
        'denied': 'YouTube access was not granted.',
        'failed': 'YouTube could not be connected right now.',
    }.get(request.GET.get('youtube'))
    context['calendar_selection_failed'] = request.GET.get('calendar') == 'failed'
    context['alfador_calendar_notice'] = {
        'saved': 'Reminder calendar saved.',
        'expired': 'This Calendar connection expired. Try again.',
        'denied': 'Google Calendar access was not granted.',
        'failed': 'Google Calendar could not be connected right now.',
    }.get(request.GET.get('calendar'))
    response = render(request, 'alfador_ai/settings.html', context)
    # Chromium keeps a usable Origin for same-origin forms with this policy.
    response['Referrer-Policy'] = 'same-origin'
    response['Content-Security-Policy'] = (
        "default-src 'none'; style-src 'self'; font-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    )
    response['X-Frame-Options'] = 'DENY'
    return response


@require_http_methods(['GET', 'POST'])
@owner_only
@csrf_protect
def reminder_timing(request):
    if request.method == 'GET':
        return redirect('alfador_web_settings')
    from .reminders import owner_setting
    from .reminder_announcements import save

    if request.web_user.id != owner_setting():
        raise Http404
    if request.content_type != 'application/x-www-form-urlencoded':
        return JsonResponse({'error': 'Invalid reminder setting.'}, status=400)
    entries = request.POST.getlist('lead_minutes')
    if (len(entries) != 1 or not re.fullmatch(r'(?:0|[1-9][0-9]{0,2})', entries[0])
            or int(entries[0]) > 120):
        return JsonResponse({'error': 'Enter 0 to 120 minutes.'}, status=400)
    try:
        with database_session() as db:
            save(db, request.web_user.id, int(entries[0]))
    except ValueError:
        return JsonResponse({'error': 'Enter 0 to 120 minutes.'}, status=400)
    except SQLAlchemyError:
        return JsonResponse({'error': 'Reminder settings are unavailable.'}, status=503)
    response = redirect('alfador_web_settings')
    response['Location'] += '?saved=timing'
    return response


@require_GET
@owner_only
def reminder_panel(request):
    from .reminders import browser_panel

    data = browser_panel(request.web_user.id)
    if data is None:
        raise Http404
    return JsonResponse({'schema': SCHEMA, **data}, status=503 if data.get('unavailable') else 200)


@require_POST
@owner_only
@csrf_protect
def submit(request):
    if 'alfador_web_session' not in request.session:
        return unavailable()
    if request.content_type == 'application/json':
        body = request.read(20_001)
        if len(body) > 20_000:
            return JsonResponse({'error': 'Input too large.'}, status=413)
        try:
            data = json.loads(body)
        except (ValueError, UnicodeError):
            data = None
        if not isinstance(data, dict):
            return JsonResponse({'error': 'Invalid input.'}, status=400)
        kind = data.get('type')
        if kind == 'text' and isinstance(data.get('text'), str) and 0 < len(data['text'].strip()) <= 4000:
            payload = {'type': 'text', 'text': data['text'].strip()}
        elif kind in ('interrupt', 'speech.started', 'speech.ended'):
            payload = {'type': kind}
        elif (kind in ('playback.started', 'playback.completed', 'playback.stopped')
              and IDENTIFIER.fullmatch(str(data.get('response_id', '')))):
            payload = {'type': kind, 'response_id': data['response_id']}
        else:
            return JsonResponse({'error': 'Invalid input.'}, status=400)
        return core_json(upstream(request, 'POST', 'input', json=payload), 'input')

    if request.content_type not in ('audio/webm', 'audio/mp4', 'audio/wav', 'audio/ogg'):
        return JsonResponse({'error': 'Unsupported recording format.'}, status=415)
    # Read at most the allowed size even when a client omits Content-Length.
    recording = request.read(MAX_AUDIO + 1)
    if not recording or len(recording) > MAX_AUDIO:
        return JsonResponse({'error': 'Invalid recording length.'}, status=413)
    return core_json(upstream(request, 'POST', 'input', content=recording,
                              content_type=request.content_type), 'input')


@require_GET
@owner_only
def audio(request, response_id):
    if 'alfador_web_session' not in request.session or not IDENTIFIER.fullmatch(response_id):
        raise Http404
    result = upstream(request, 'GET', f'audio/{response_id}', limit=MAX_REPLY)
    if not result or result[0] not in ('audio/mpeg', 'audio/wav') or not result[1]:
        raise Http404
    mime, content = result
    headers = {'Accept-Ranges': 'bytes'}
    header = request.headers.get('Range', '')
    span = re.fullmatch(r'bytes=([0-9]{0,12})-([0-9]{0,12})', header)
    if not span or not any(span.groups()):
        return HttpResponse(content, content_type=mime, headers=headers)
    first, last = span.groups()
    length = len(content)
    start = int(first) if first else max(length - int(last), 0)
    end = min(int(last), length - 1) if first and last else length - 1
    if start > end:
        headers['Content-Range'] = f'bytes */{length}'
        return HttpResponse(status=416, headers=headers)
    headers['Content-Range'] = f'bytes {start}-{end}/{length}'
    headers['Content-Length'] = str(end - start + 1)
    return HttpResponse(content[start:end + 1], status=206, content_type=mime, headers=headers)
