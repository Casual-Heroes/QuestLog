"""Private dashboard preferences for the configured QuestLog owner."""
import logging
import re
from urllib.parse import urlsplit

from django import forms
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from sqlalchemy import BigInteger, Column, JSON, MetaData, Table, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from app.questlog_web.models import WebUser
from .web_body import owner_only
from .dashboard_day import DAYS, DayForm, RemoveWorkoutForm, WorkoutForm

logger = logging.getLogger(__name__)
preferences = Table(
    'web_alfador_dashboard_preferences', MetaData(),
    Column('owner_id', BigInteger, primary_key=True),
    Column('personal', JSON, nullable=False),
    mysql_engine='InnoDB', mysql_charset='utf8mb4',
)
PLAYLIST_ID = re.compile(r'[A-Za-z0-9]{22}')
MESSAGES = {
    'saved': 'Changes saved.',
    'invalid': 'Check the values and try again.',
    'full': 'This list is full. Remove an entry first.',
    'unavailable': 'Personal settings could not be saved. Try again shortly.',
}


class TickerForm(forms.Form):
    ticker = forms.RegexField(r'\A[A-Za-z][A-Za-z0-9]*(?:[.-][A-Za-z0-9]+)?\Z', max_length=12)


class TripForm(forms.Form):
    name = forms.CharField(max_length=60)
    target = forms.IntegerField(min_value=1, max_value=10000000)
    saved = forms.IntegerField(min_value=0, max_value=10000000)


class PlaylistForm(forms.Form):
    name = forms.CharField(max_length=60)
    link = forms.CharField(max_length=512)

    def clean_link(self) -> str:
        try:
            url = urlsplit(self.cleaned_data['link'])
        except ValueError:
            raise forms.ValidationError('Enter a Spotify playlist link.') from None
        match = re.fullmatch(r'/playlist/([A-Za-z0-9]{22})/?', url.path)
        if url.scheme != 'https' or url.netloc != 'open.spotify.com' or not match:
            raise forms.ValidationError('Enter a Spotify playlist link.')
        return match[1]


def read(db, owner: int) -> dict | None:
    return db.execute(select(preferences.c.personal).where(
        preferences.c.owner_id == owner,
    )).scalar_one_or_none()


def panel(owner: int) -> dict | None:
    try:
        with session() as db:
            saved = read(db, owner) or {}
    except SQLAlchemyError:
        return None
    return {
        'tickers': saved.get('tickers', ()),
        'trip': saved.get('trip'),
        'day': saved.get('day', {}),
        'workouts': [
            {'day': day, **saved['workouts'][day]} for day in DAYS if day in saved.get('workouts', {})
        ],
        'playlists': [
            {'id': identity, 'name': name, 'url': f'https://open.spotify.com/playlist/{identity}'}
            for identity, name in saved.get('playlists', {}).items()
            if PLAYLIST_ID.fullmatch(identity)
        ],
    }


def change(owner: int, action: str, data: dict) -> str:
    with session() as db:
        # Lock the owner even before their first preferences row exists.
        existing = db.execute(select(WebUser.id).where(WebUser.id == owner).with_for_update()).scalar_one_or_none()
        if existing is None:
            return 'unavailable'
        stored = read(db, owner)
        current = {} if stored is None else stored
        if action in ('add_ticker', 'remove_ticker'):
            symbol = data['ticker'].upper()
            tickers = current.setdefault('tickers', [])
            if action == 'remove_ticker':
                if symbol in tickers:
                    tickers.remove(symbol)
            elif symbol not in tickers:
                if len(tickers) >= 20:
                    return 'full'
                tickers.append(symbol)
        elif action == 'save_trip':
            current['trip'] = data
        elif action == 'save_day':
            day_controls = current.setdefault('day', {})
            place = data['place']
            if place and place['owner'] != owner:
                return 'invalid'
            day_controls.update(zone=data['zone'], units=data['units'])
            if place:
                day_controls['place'] = {name: place[name] for name in ('label', 'latitude', 'longitude')}
            elif data['clear_city']:
                day_controls.pop('place', None)
        elif action in ('save_workout', 'remove_workout'):
            week = current.setdefault('workouts', {})
            if action == 'save_workout':
                week[data['day']] = {name: data[name] for name in ('title', 'plan')}
            else:
                week.pop(data['day'], None)
        else:
            playlists = current.setdefault('playlists', {})
            if action == 'remove_playlist':
                playlists.pop(data['playlist_id'], None)
            else:
                identity = data['link']
                if identity not in playlists and len(playlists) >= 12:
                    return 'full'
                playlists[identity] = data['name']
        statement = insert(preferences) if stored is None else update(preferences).where(
            preferences.c.owner_id == owner,
        )
        db.execute(statement.values(owner_id=owner, personal=current))
    return 'saved'


class RemovePlaylistForm(forms.Form):
    playlist_id = forms.RegexField(r'\A[A-Za-z0-9]{22}\Z')


FORMS = {
    'add_ticker': TickerForm,
    'remove_ticker': TickerForm,
    'save_trip': TripForm,
    'save_day': DayForm,
    'save_workout': WorkoutForm,
    'remove_workout': RemoveWorkoutForm,
    'save_playlist': PlaylistForm,
    'remove_playlist': RemovePlaylistForm,
}


@require_POST
@csrf_protect
@owner_only
def save(request: HttpRequest) -> HttpResponse:
    owner = request.web_user.id
    if request.content_type != 'application/x-www-form-urlencoded':
        return HttpResponse(status=415)
    if len(request.body) > 4096:
        return HttpResponse(status=413)
    action = request.POST.get('action', '')
    form_type = FORMS.get(action)
    result = 'invalid'
    if form_type is not None:
        form = form_type(request.POST)
        if form.is_valid():
            try:
                result = change(owner, action, form.cleaned_data)
            except SQLAlchemyError:
                result = 'unavailable'
        logger.info('Alfador personal settings owner=%s action=%s outcome=%s', owner, action, result)
    destination = ('#workouts' if action in ('save_workout', 'remove_workout') else
                   '#day-settings' if action == 'save_day' else '#personal-tools')
    return redirect(f"{reverse('alfador_web')}?view=personal&personal={result}{destination}")
