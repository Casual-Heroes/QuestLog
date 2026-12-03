"""Owner-approved, read-only Your Day projection for a paired Desktop."""
from datetime import datetime
import os
import re
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from sqlalchemy import BigInteger, Column, ForeignKey, String, Table, delete, insert, inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.alfador_tracker.database import session
from app.questlog_web.helpers import get_client_ip
from app.questlog_web.models import WebUser
from . import dashboard_day, dashboard_personal, schema, service, views
from .protocol import DEVICE_RE, SCOPES, TOKEN_RE, Denied, opaque
from .web_body import owner_only

VERSION = 'alfador.desktop-your-day.v1'
approvals = Table(
    'web_alfador_desktop_your_day', schema.metadata,
    Column('grant_id', String(64), ForeignKey(schema.grants.c.id, ondelete='CASCADE'), primary_key=True),
    Column('approval_id', String(64), nullable=False),
    Column('approved_at', BigInteger, nullable=False),
    mysql_engine='InnoDB',
)


def active_connection(grant: dict, now: int) -> bool:
    return (grant['revoked_at'] is None and grant['absolute_expires_at'] > now
            and grant['idle_expires_at'] > now and SCOPES[0] in grant['scopes'].split())


def dashboard_owner() -> int | None:
    raw = os.environ.get('ALFADOR_WEB_OWNER_ID', '')
    return int(raw) if re.fullmatch(r'[1-9][0-9]{0,18}', raw) else None


def browser_permissions(db: Session, owner: WebUser, rows: list) -> tuple[set[str], set[str]]:
    if dashboard_owner() != owner.id or not owner.is_admin:
        return set(), set()
    if not inspect(db.connection()).has_table(approvals.name):
        return set(), set()
    now = int(time.time())
    eligible = {row['id'] for row in rows if active_connection(row, now)}
    if not eligible:
        return set(), set()
    allowed = set(db.scalars(select(approvals.c.grant_id).where(approvals.c.grant_id.in_(eligible))))
    return eligible, allowed


@require_POST
@csrf_protect
@owner_only
def manage(request: HttpRequest) -> HttpResponse:
    request_id = opaque()
    try:
        if (request.GET or set(request.POST) - {'grant_id', 'decision', 'csrfmiddlewaretoken'}
                or any(len(request.POST.getlist(key)) != 1 for key in ('grant_id', 'decision'))):
            raise Denied()
        identity, decision = request.POST['grant_id'], request.POST['decision']
        if not TOKEN_RE.fullmatch(identity) or decision not in ('allow', 'revoke'):
            raise Denied()
        owner = request.web_user.id
        with session() as db:
            service.policy(db, owner)
            service.account(db, owner)
            grant = db.execute(select(schema.grants).where(
                schema.grants.c.id == identity, schema.grants.c.owner_id == owner,
            ).with_for_update()).mappings().first()
            now = int(time.time())
            if not grant or (decision == 'allow' and not active_connection(grant, now)):
                raise Http404
            if decision == 'revoke':
                db.execute(delete(approvals).where(approvals.c.grant_id == identity))
            else:
                existing = db.scalar(select(approvals.c.grant_id).where(approvals.c.grant_id == identity))
                if existing is None:
                    db.execute(insert(approvals).values(grant_id=identity, approval_id=opaque(), approved_at=now))
            service.audit(db, 'desktop_your_day_access', decision, owner=owner, grant=identity, request_id=request_id)
        response = HttpResponseRedirect(reverse('alfador_ai_connections'))
        response.status_code = 303
        return views.browser_response(response)
    except Denied as exc:
        return views.error(exc, request_id)
    except SQLAlchemyError:
        return views.error(Denied('service_unavailable', 503), request_id)


def authorized_grant(db: Session, raw: str, device: str, owner: int) -> tuple[dict, str | None]:
    grant, credential = service.grant_for(db, raw, 'access', device, int(time.time()))
    if (grant['owner_id'] != owner or SCOPES[0] not in grant['scopes'].split()
            or credential['consumed_at'] is not None):
        raise Denied('invalid_grant', 401)
    if not db.scalar(select(WebUser.is_admin).where(WebUser.id == owner).with_for_update()):
        raise Denied('invalid_grant', 401)
    approval = db.scalar(select(approvals.c.approval_id).where(approvals.c.grant_id == grant['id']))
    return grant, approval


def day_fields(saved: dict, now: int) -> dict:
    try:
        zone = ZoneInfo(saved.get('day', {}).get('zone') or 'UTC')
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo('UTC')
    today = datetime.fromtimestamp(now, zone).date()
    plan = saved.get('workouts', {}).get(dashboard_day.DAYS[today.weekday()])
    workout = {'status': 'no_plan'} if plan is None else {
        'status': 'ready', 'title': plan['title'], 'plan': plan['plan'],
    }
    return {'time_zone': zone.key, 'local_date': today.isoformat(), 'workout': workout}


def saved_weather(day: dict) -> dict:
    place = day.get('place')
    if not place:
        return {'status': 'no_saved_city'}
    label = place['label']
    if dashboard_day.weather_enabled():
        try:
            lat, lon = dashboard_day.coarse(place['latitude'], place['longitude'])
            units = day.get('units', 'fahrenheit')
            forecast = dashboard_day.current_weather(lat, lon, units)
            # Explicit allowlist keeps provider or stored metadata out of the response.
            return {'status': 'ready', 'city': label, 'units': units,
                    'temperature': forecast['temperature'], 'observed_at': forecast['observed_at']}
        except (dashboard_day.WeatherUnavailable, KeyError, ValueError, TypeError):
            pass
    return {'status': 'unavailable', 'city': label}


@never_cache
@require_GET
def read(request: HttpRequest, *, discovery: bool = False) -> JsonResponse:
    request_id = opaque()
    event = 'desktop_your_day_discovery' if discovery else 'desktop_your_day_read'
    try:
        if (not request.is_secure() or request.headers.get('Cookie') or request.headers.get('Origin')
                or request.META.get('QUERY_STRING') or request.read(1)):
            raise Denied()
        authorization = request.headers.get('Authorization', '')
        scheme, _, raw = authorization.partition(' ')
        device = request.headers.get('X-Alfador-Device', '')
        owner = dashboard_owner()
        if owner is None or scheme.lower() != 'bearer' or not TOKEN_RE.fullmatch(raw) or not DEVICE_RE.fullmatch(device):
            raise Denied('invalid_grant', 401)
        with session() as db:
            try:
                service.rate(db, f'desktop-your-day-ip:{get_client_ip(request)}', 60)
            except Denied as exc:
                return views.error(exc, request_id)
            db.commit()
            try:
                grant, approval = authorized_grant(db, raw, device, owner)
            except Denied as exc:
                service.audit(db, event, 'deny', request_id=request_id)
                return views.error(exc, request_id)
            try:
                service.rate(db, f'desktop-your-day:{owner}', 30)
            except Denied as exc:
                return views.error(exc, request_id)
            if approval is None:
                service.audit(db, event, 'deny', owner=owner, grant=grant['id'], request_id=request_id)
                return views.error(Denied('permission_denied', 403), request_id)
            if discovery:
                service.audit(db, event, owner=owner, grant=grant['id'], request_id=request_id)
                return views.private(JsonResponse({'schema': VERSION, 'snapshot_path': reverse('alfador_desktop_your_day')}))
            day = (dashboard_personal.read(db, owner) or {}).get('day', {})
        # No database lock is held during provider I/O. Recheck before returning.
        weather = saved_weather(day)
        with session() as db:
            grant, current_approval = authorized_grant(db, raw, device, owner)
            if current_approval != approval:
                service.audit(db, event, 'deny', owner=owner, grant=grant['id'], request_id=request_id)
                return views.error(Denied('permission_denied', 403), request_id)
            current = dashboard_personal.read(db, owner) or {}
            if current.get('day', {}) != day:
                raise Denied('settings_changed', 409)
            result = {'schema': VERSION, **day_fields(current, int(time.time())), 'weather': weather}
            service.audit(db, event, owner=owner, grant=grant['id'], request_id=request_id)
            return views.private(JsonResponse(result))
    except Denied as exc:
        return views.error(exc, request_id)
    except (SQLAlchemyError, ValueError, KeyError, TypeError):
        return views.error(Denied('service_unavailable', 503), request_id)
