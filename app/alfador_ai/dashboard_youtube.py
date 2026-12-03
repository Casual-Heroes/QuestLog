"""Owner-scoped YouTube reads for the Alfador homepage."""

import re
from datetime import datetime, timedelta
from hashlib import sha256
from time import monotonic
from zoneinfo import ZoneInfo

from cryptography.fernet import InvalidToken
from django.core.cache.backends.locmem import LocMemCache
import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from . import gmail_views as oauth
from .gmail_oauth import GOOGLE_TOKEN_ENDPOINT, Unavailable, bounded_token, google_json, verify_scope
from .protocol import Denied

DATA = 'https://www.googleapis.com/youtube/v3'
REPORTS = 'https://youtubeanalytics.googleapis.com/v2/reports'
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
cache = LocMemCache('alfador-owner-youtube', {'OPTIONS': {'MAX_ENTRIES': 8}})


def thumbnail(identity: str) -> str:
    return f'https://i.ytimg.com/vi/{identity}/hqdefault.jpg'


def credentials(owner: int) -> str | None:
    with session() as db:
        return db.execute(select(oauth.grants.c.credential).where(
            oauth.key(oauth.grants, owner, 'youtube'),
        )).scalar_one_or_none()


def connection(owner: int) -> dict:
    if oauth.config('youtube') is None:
        return {'available': False}
    try:
        return {'available': True, 'connected': bool(credentials(owner))}
    except (SQLAlchemyError, Denied):
        return {'available': False}


def uploads(get) -> dict | None:
    channels = get(DATA + '/channels', {'part': 'contentDetails', 'mine': 'true',
        'fields': 'items(contentDetails(relatedPlaylists(uploads)))'}).get('items', [])
    if not channels:
        return None
    playlist = channels[0]['contentDetails']['relatedPlaylists']['uploads']
    candidates = get(DATA + '/playlistItems', {'part': 'contentDetails', 'playlistId': playlist,
        'maxResults': 12, 'fields': 'items(contentDetails(videoId))'}).get('items', [])
    ordered = [entry['contentDetails']['videoId'] for entry in candidates[:12]]
    ordered = [identity for identity in ordered if isinstance(identity, str) and VIDEO_ID.fullmatch(identity)]
    if not ordered:
        return None
    items = get(DATA + '/videos', {'part': 'snippet,statistics,status', 'id': ','.join(ordered),
        'fields': 'items(id,snippet(title,publishedAt,liveBroadcastContent),statistics(viewCount),status(privacyStatus))'}).get('items', [])
    published = {item['id']: item for item in items if item['id'] in ordered
                 and item['status']['privacyStatus'] == 'public'
                 and item['snippet'].get('liveBroadcastContent') == 'none'}
    for identity in ordered:
        if identity in published:
            item = published[identity]
            count = item.get('statistics', {}).get('viewCount')
            date = datetime.fromisoformat(item['snippet']['publishedAt'])
            return {'id': identity, 'title': item['snippet']['title'],
                    'date': date.strftime('%b %d, %Y'), 'published': date.date(),
                    'view_count': f'{int(count):,}' if count is not None else None,
                    'thumbnail': thumbnail(identity), 'url': f'https://www.youtube.com/watch?v={identity}'}
    return None


def analytics(get, video: dict | None) -> dict:
    end = datetime.now(ZoneInfo('America/Los_Angeles')).date() - timedelta(days=1)
    first = end - timedelta(days=27)
    base = {'ids': 'channel==MINE', 'endDate': end.isoformat(), 'currency': 'USD'}
    channel = {**base, 'startDate': first.isoformat(), 'dimensions': 'day', 'sort': 'day'}
    totals = 'views,estimatedMinutesWatched'
    revenue_available = True
    try:
        rows = get(REPORTS, {**channel, 'metrics': totals + ',estimatedRevenue'}).get('rows', [])
    except Unavailable:
        rows = get(REPORTS, {**channel, 'metrics': totals}).get('rows', [])
        revenue_available = False
    if video and video['published'] <= end:
        recent = {**base, 'startDate': video['published'].isoformat(), 'filters': f"video=={video['id']}"}
        metrics = 'estimatedMinutesWatched,averageViewDuration'
        try:
            measured = get(REPORTS, {**recent, 'metrics': metrics + (
                ',estimatedRevenue' if revenue_available else ''
            )}).get('rows', [])
        except Unavailable:
            measured = []
            if revenue_available:
                try:
                    measured = get(REPORTS, {**recent, 'metrics': metrics}).get('rows', [])
                except Unavailable:
                    pass
        if measured:
            minutes, seconds, *earnings = measured[0]
            whole = max(0, round(seconds))
            video['hours'] = f'{minutes / 60:,.1f} hrs'
            video['average_view'] = f'{whole // 60}:{whole % 60:02}'
            if earnings:
                video['earnings'] = f'${earnings[0]:,.2f}'
    if not rows:
        return {}
    return {
        'period': f'{rows[0][0]} to {rows[-1][0]}',
        'views': f'{sum(row[1] for row in rows):,}',
        'hours': f'{sum(row[2] for row in rows)/60:,.1f} hrs',
        'earnings': f'${sum(row[3] for row in rows):,.2f}' if revenue_available else None,
        'days': [{'date': date, 'views': f'{views:,}', 'hours': f'{minutes/60:,.1f} hrs',
                  'earnings': f'${earnings[0]:,.2f}' if earnings else '—'}
                 for date, views, minutes, *earnings in rows],
    }


def dashboard(owner: int) -> tuple[dict | None, dict]:
    config = oauth.config('youtube')
    if config is None:
        return None, {}
    try:
        encrypted = credentials(owner)
        if not encrypted:
            return None, {}
        key = f'{owner}:{sha256(encrypted.encode()).hexdigest()}'
        cached = cache.get(key)
        if cached is not None:
            return cached

        deadline = monotonic() + 6

        def request(method, url, **kwargs):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise Unavailable('YouTube request budget expired')
            return google_json(client, method, url, request_timeout=min(remaining, 2), **kwargs)

        with httpx.Client() as client:
            token = request('POST', GOOGLE_TOKEN_ENDPOINT, data={
                'grant_type': 'refresh_token', 'refresh_token': oauth.cipher().decrypt(encrypted.encode()).decode(),
                'client_id': config.client_id, 'client_secret': config.client_secret,
            })
            if 'scope' in token:
                verify_scope(token['scope'], 'youtube')
            headers = {'Authorization': 'Bearer ' + bounded_token(token.get('access_token'))}

            def get(url, params):
                return request('GET', url, headers=headers, params=params)

            video = uploads(get)
            try:
                report = analytics(get, video)
            except (Unavailable, KeyError, IndexError, TypeError, ValueError):
                report = {}
        if credentials(owner) != encrypted:
            return None, {}
        value = (video, report)
        cache.set(key, value, timeout=300 if report else 60)
        return value
    except (Unavailable, SQLAlchemyError, Denied, InvalidToken, KeyError, IndexError, TypeError, ValueError):
        return None, {}
