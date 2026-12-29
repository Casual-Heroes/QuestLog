"""On-demand, owner-approved Personal reads for the authenticated Core."""
from datetime import date, datetime, timedelta
from hmac import compare_digest
import json
import os
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_POST
from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from . import dashboard_personal, reminders, service, steam_library, weather_alerts as feeds, weather_week
from .dashboard_day import DAYS
from .protocol import DEVICE_RE, TOKEN_RE, Denied
from .web_body import owner_only

SCHEMA = 'alfador.personal-read.v1'
WEATHER_READER_RELEASED = True
consents = Table(
    'web_alfador_personal_consents', MetaData(),
    Column('owner_id', BigInteger, primary_key=True),
    Column('personal_enabled', Boolean, nullable=False),
    Column('calendar_id', String(768)),
    Column('calendar_name', String(240)),
    Column('calendar_grant', String(64)),
    mysql_engine='InnoDB', mysql_charset='utf8mb4',
)
OPERATIONS = frozenset({
    'read_watchlist', 'read_trip_goal', 'read_day_settings',
    'read_workout', 'read_agenda', 'read_alert_permission', steam_library.OP,
})


alerts = Table(
    'web_alfador_weather_consent', MetaData(),
    Column('owner_id', BigInteger, primary_key=True),
    Column('enabled', Boolean, nullable=False),
    Column('revision', BigInteger, nullable=False),
    mysql_engine='InnoDB', mysql_charset='utf8mb4',
)


def alert_revision(db, owner: int) -> int:
    return db.execute(select(alerts.c.revision).where(
        alerts.c.owner_id == owner, alerts.c.enabled.is_(True))).scalar_one_or_none() or 0


def set_alerts(db, owner: int, enabled: bool) -> None:
    service.account(db, owner)
    if enabled and not (selection(db, owner) or {}).get('personal_enabled'):
        reminders.fail('permission_denied', 403)
    row = db.execute(select(alerts).where(alerts.c.owner_id == owner).with_for_update()).mappings().first()
    if row is None:
        if not enabled:
            return
        db.execute(insert(alerts).values(owner_id=owner, enabled=True, revision=1))
    elif row['enabled'] != enabled:
        db.execute(update(alerts).where(alerts.c.owner_id == owner).values(
            enabled=enabled, revision=row['revision'] + 1))
    else:
        return
    service.audit(db, 'weather_alerts', 'allow' if enabled else 'revoke', owner=owner)


def selection(db, owner):
    return db.execute(select(consents).where(consents.c.owner_id == owner)).mappings().first()


def save_selection(db, owner, **values):
    service.account(db, owner)
    statement = (update(consents).where(consents.c.owner_id == owner) if selection(db, owner)
                 else insert(consents).values(owner_id=owner, personal_enabled=False))
    db.execute(statement.values(**values))
    if values.get('personal_enabled') is False:
        set_alerts(db, owner, False)


def weather_reader_enabled() -> bool:
    return WEATHER_READER_RELEASED and os.environ.get('ALFADOR_WEATHER_ALERTS_ENABLED') == 'true'


def panel(owner):
    try:
        with session() as db:
            state = dict(selection(db, owner) or {})
            state['weather_reader_enabled'] = weather_reader_enabled()
            state['weather_alerts'] = bool(state.get('personal_enabled') and alert_revision(db, owner))
    except SQLAlchemyError:
        return None
    try:
        with session() as db:
            saved = steam_library.saved_opt_in(db, owner)
            if not steam_library.enabled():
                state["library_withdrawal"] = saved
            elif not saved:
                state.update(library_available=True, library_on=False)
            else:
                # A saved choice can be withdrawn even when it cannot authorize reads.
                try:
                    sid, _, revision = steam_library.binding(db, owner)
                except Denied as exc:
                    if exc.code != "permission_denied":
                        raise
                    sid, revision = None, 0
                if sid and revision:
                    state.update(library_available=True, library_on=True)
                else:
                    state.update(library_withdrawal=True, library_inactive_link=True)
    except (Denied, SQLAlchemyError):
        state["library_available"] = False
    return state


@require_POST
@never_cache
@owner_only
@csrf_protect
def manage(request):
    if "steam_library" in request.POST:
        choices = request.POST.getlist("steam_library")
        if choices not in (["yes"], ["no"]) or set(request.POST) - {"csrfmiddlewaretoken", "steam_library"}:
            return HttpResponseBadRequest("Choose one library setting.")
        try:
            with session() as db:
                steam_library.save(db, request.web_user.id, choices == ["yes"])
        except (Denied, SQLAlchemyError):
            return redirect("/alfador/settings/?personal_access=unavailable#steam-library")
        return redirect("/alfador/settings/#steam-library")
    if 'weather_alerts' in request.POST:
        choice = request.POST.getlist('weather_alerts')
        if choice not in (['yes'], ['no']) or set(request.POST) - {'csrfmiddlewaretoken', 'weather_alerts'}:
            return HttpResponseBadRequest('Choose one weather alert setting.')
        try:
            with session() as db:
                set_alerts(db, request.web_user.id, choice == ['yes'])
        except (Denied, SQLAlchemyError):
            return redirect('/alfador/settings/?personal_access=unavailable#weather-alerts')
        return redirect('/alfador/settings/#weather-alerts')
    enabled = request.POST.getlist('enabled')
    if enabled not in (['yes'], ['no']):
        return HttpResponseBadRequest('Choose whether to share Personal settings.')
    try:
        with session() as db:
            save_selection(db, request.web_user.id, personal_enabled=enabled == ['yes'])
            service.audit(db, 'personal_access', 'allow' if enabled == ['yes'] else 'revoke',
                          owner=request.web_user.id)
    except (Denied, SQLAlchemyError):
        return redirect('/alfador/settings/?personal_access=unavailable')
    return redirect('/alfador/settings/?personal_access=saved')


def unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        reminders.fail()
    return result


def local_date(value, today):
    if value in ('today', 'tomorrow'):
        return today + timedelta(days=value == 'tomorrow')
    if type(value) is not str or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        reminders.fail()
    try:
        chosen = date.fromisoformat(value)
    except ValueError:
        reminders.fail()
    if abs((chosen - today).days) > 366:
        reminders.fail()
    return chosen


def window(saved, args, operation, now):
    applicable = {'time_zone'}
    if operation in ('read_workout', 'read_agenda'):
        applicable.add('date')
    if operation == 'read_agenda':
        applicable.add('days')
    if type(args) is not dict or set(args) - applicable:
        reminders.fail()
    day = saved.get('day') or {}
    fallback = args.get('time_zone')
    if fallback is not None and (type(fallback) is not str or not 1 <= len(fallback) <= 64):
        reminders.fail()
    name = day.get('zone') or fallback
    if not name:
        reminders.fail('time_zone_required')
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        reminders.fail()
    today = datetime.fromtimestamp(now, zone).date()
    chosen = local_date(args.get('date', 'today'), today)
    days = args.get('days', 1)
    if type(days) is not int or not 1 <= days <= 7:
        reminders.fail()
    return zone, chosen, days


def project(saved, operation, args, now):
    if operation == 'read_watchlist':
        reminders.fields(args, ())
        return {'tickers': saved.get('tickers', [])}
    if operation == 'read_trip_goal':
        reminders.fields(args, ())
        trip = saved.get('trip')
        return {'trip': {key: trip[key] for key in ('name', 'target', 'saved')} if trip else None}
    zone, chosen, _ = window(saved, args, operation, now)
    if operation == 'read_workout':
        workout = (saved.get('workouts') or {}).get(DAYS[chosen.weekday()])
        return {'date': chosen.isoformat(), 'time_zone': zone.key,
                'workout': {key: workout[key] for key in ('title', 'plan')} if workout else None}
    day = saved.get('day') or {}
    return {'time_zone': zone.key, 'units': day.get('units', 'fahrenheit'),
            'city': (day.get('place') or {}).get('label')}


def authenticate(request):
    owner = os.environ.get('ALFADOR_WEB_OWNER_ID', '')
    configured = os.environ.get('ALFADOR_PERSONAL_CORE_TOKEN', '')
    if (not request.is_secure() or request.GET or request.headers.get('Cookie')
            or not re.fullmatch(r'[1-9][0-9]{0,18}', owner) or len(configured) < 43
            or not compare_digest(request.headers.get('Authorization', '').encode(),
                                  ('Bearer ' + configured).encode())):
        raise Http404
    return int(owner)


@require_POST
@never_cache
@csrf_exempt
def core_api(request):
    started = time.monotonic()
    owner = authenticate(request)
    try:
        if request.content_type != 'application/json':
            reminders.fail()
        raw = request.read(4097)
        if len(raw) > 4096:
            reminders.fail('request_too_large', 413)
        data = json.loads(raw)
        reminders.fields(data, ('token', 'device_id', 'operation', 'args'))
        token, device, operation, args = (data[key] for key in ('token', 'device_id', 'operation', 'args'))
        if (type(token) is not str or not TOKEN_RE.fullmatch(token)
                or type(device) is not str or not DEVICE_RE.fullmatch(device)):
            reminders.fail('not_authorized', 403)
        weather_ops = feeds.READS
        if os.environ.get('ELRIC_NWS_WEEK_ENABLED') == 'true':
            weather_ops |= weather_week.READS
        if type(operation) is not str or (operation not in OPERATIONS and not (
                operation in weather_ops and weather_reader_enabled())):
            reminders.fail()
        if operation == steam_library.OP:
            json.loads(raw, object_pairs_hook=unique_fields)
            query = steam_library.options(args)
        if operation == 'read_alert_permission' or operation in weather_ops:
            json.loads(raw, object_pairs_hook=unique_fields)
            if operation == weather_week.WEEK:
                if type(args) is not dict or set(args) - {'days'}:
                    reminders.fail()
                count = args.get('days', 1)
                if type(count) is not int or not 1 <= count <= 7:
                    reminders.fail()
            else:
                reminders.fields(args, ())
        now = int(time.time())
        with session() as db:
            reminders.require_current_owner(db, token, device, owner, now)
            consent = None if operation == steam_library.OP else selection(db, owner)
            if operation == steam_library.OP:
                bound = steam_library.binding(db, owner)
                if not bound[2]:
                    reminders.fail('permission_denied', 403)
                service.rate(db, f'personal:steam-library:{owner}', 12, now)
            elif operation == 'read_alert_permission':
                service.rate(db, f'personal:alert-permission:{owner}', 12, now)
                enabled = bool(consent and consent['personal_enabled'] and alert_revision(db, owner))
                result = {'status': 'ready', 'weather_alerts': enabled}
            elif operation in weather_ops:
                if not consent or not consent['personal_enabled']:
                    reminders.fail('permission_denied', 403)
                revision = alert_revision(db, owner)
                if not revision:
                    reminders.fail('permission_denied', 403)
                values = feeds.inputs(dashboard_personal.read(db, owner) or {})
                if operation == weather_week.WEEK:
                    service.rate(db, f'personal:weather-week:{owner}', 12, now)
                elif operation in (feeds.HOURLY, weather_week.AMOUNTS):
                    service.rate(db, f'personal:weather-hourly:{owner}', 12, now)
                else:
                    feeds.admission(db, owner, now)
            elif operation != 'read_agenda':
                if not consent or not consent['personal_enabled']:
                    reminders.fail('permission_denied', 403)
                saved = dashboard_personal.read(db, owner) or {}
                result = project(saved, operation, args, now)
            else:
                from . import personal_agenda

                source = personal_agenda.source(db, owner, consent)
                service.rate(db, f'personal-agenda:{owner}', 12, now)
                # Core supplies the current zone for agenda-only reads.
                zone, chosen, days = window({}, args, operation, now)
        if operation == steam_library.OP:
            result = steam_library.load(bound, query, started)
            if authenticate(request) != owner:
                raise Http404
            with session() as db:
                reminders.require_current_owner(db, token, device, owner, int(time.time()))
                if steam_library.binding(db, owner) != bound:
                    reminders.fail("permission_denied", 403)
                if time.monotonic() - started >= 10 or len(json.dumps(result)) > 63500:
                    result = {"status": "unavailable"}
        if operation in weather_ops:
            query = dict(values, requested_days=count) if operation == weather_week.WEEK else values
            result = feeds.load(operation, query, now, started)
            if authenticate(request) != owner:
                raise Http404
            with session() as db:
                final = int(time.time())
                reminders.require_current_owner(db, token, device, owner, final)
                consent = selection(db, owner)
                if not consent or not consent['personal_enabled']:
                    reminders.fail('permission_denied', 403)
                if alert_revision(db, owner) != revision:
                    reminders.fail('permission_denied', 403)
                saved = dashboard_personal.read(db, owner) or {}
                if (values != feeds.inputs(saved)
                        or not feeds.current(operation, result, now, int(time.time()))
                        or time.monotonic() - started >= 10):
                    result = feeds.FAILED
                if operation == feeds.ALERT and (result['status'] == 'unavailable'
                        or result.get('warnings_status') == 'unavailable'):
                    feeds.retry_after_failure(db, owner, now)
        if operation == 'read_agenda':
            result = personal_agenda.events(source, zone, chosen, days)
            with session() as db:
                reminders.require_current_owner(db, token, device, owner, int(time.time()))
                if not personal_agenda.current(db, owner, source):
                    reminders.fail('disconnected', 409)
        return JsonResponse({'schema': SCHEMA, 'operation': operation, **result})
    except Denied as exc:
        return JsonResponse({'schema': SCHEMA, 'error': exc.code}, status=exc.status)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        return JsonResponse({'schema': SCHEMA, 'error': 'invalid_request'}, status=400)
    except SQLAlchemyError:
        return JsonResponse({'schema': SCHEMA, 'error': 'unavailable'}, status=503)
