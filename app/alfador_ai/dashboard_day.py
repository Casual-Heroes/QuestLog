"""Owner dashboard clock settings, workouts, and private weather requests."""
from functools import lru_cache
from pathlib import Path
import time
import unicodedata
import math
import os
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.core import signing
from django.core.cache import cache
from django.http import JsonResponse, HttpRequest
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from .web_body import owner_only

PLACE_SALT = 'alfador.weather.place.v1'
DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
UNITS = (('fahrenheit', '°F'), ('celsius', '°C'))


def weather_enabled() -> bool:
    return os.environ.get('ELRIC_NWS_DASHBOARD_ENABLED') == 'true'


def weather_credit() -> tuple[str, str]:
    return 'National Weather Service', 'https://www.weather.gov/'


class DayForm(forms.Form):
    zone = forms.CharField(max_length=64, required=False)
    units = forms.ChoiceField(choices=UNITS)
    place = forms.CharField(max_length=512, required=False)
    clear_city = forms.BooleanField(required=False)

    def clean_zone(self) -> str:
        zone = self.cleaned_data['zone']
        if not zone:
            return ''
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise forms.ValidationError('Enter a time zone such as America/New_York.') from None
        return zone

    def clean_place(self) -> dict | None:
        value = self.cleaned_data['place']
        if not value:
            return None
        try:
            place = signing.loads(value, salt=PLACE_SALT, max_age=900)
            if not isinstance(place, dict) or set(place) != {'label', 'latitude', 'longitude', 'owner'}:
                raise ValueError
            place['latitude'], place['longitude'] = coarse(place['latitude'], place['longitude'])
            return place
        except (signing.BadSignature, ValueError, TypeError):
            raise forms.ValidationError('Choose a fresh city search result.') from None


class WorkoutForm(forms.Form):
    day = forms.ChoiceField(choices=[(day, day) for day in DAYS])
    title = forms.CharField(max_length=80)
    plan = forms.CharField(max_length=700, required=False)


class RemoveWorkoutForm(forms.Form):
    day = forms.ChoiceField(choices=[(day, day) for day in DAYS])


def coarse(latitude: float, longitude: float) -> tuple[float, float]:
    if (not math.isfinite(latitude) or not math.isfinite(longitude)
            or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
        raise ValueError('Invalid coordinate')
    return round(latitude, 1), round(longitude, 1)


class ForecastForm(forms.Form):
    latitude = forms.FloatField(min_value=-90, max_value=90, required=False)
    longitude = forms.FloatField(min_value=-180, max_value=180, required=False)

    def clean(self) -> dict:
        data = super().clean()
        if (data.get('latitude') is None) != (data.get('longitude') is None):
            raise forms.ValidationError('Provide both coordinates.')
        return data


class CityForm(forms.Form):
    city = forms.CharField(min_length=2, max_length=100)

    def clean_city(self) -> str:
        city = self.cleaned_data['city']
        if not (re.fullmatch(r'[0-9]{5}(?:-[0-9]{4})?', city)
                or any(c.isalpha() for c in city) and all(c.isalnum() or c in " .,'’-()" for c in city)):
            raise forms.ValidationError('Enter a US city or ZIP code.')
        return city


class WeatherUnavailable(Exception):
    pass


def normalize(text: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if c.isalnum())


@lru_cache(maxsize=1)
def places() -> tuple:
    catalog = []
    with Path(__file__).with_name('us_places.tsv').open(encoding='utf-8') as stream:
        for line in stream:
            label, lat, lon = line.rstrip().split('\t')
            key = label[4:] if label.startswith('ZIP ') else normalize(label)
            catalog.append((key, label, *coarse(float(lat), float(lon))))
    return tuple(catalog)


@lru_cache(maxsize=1)
def city_labels() -> frozenset[str]:
    return frozenset(label for _, label, _, _ in places())


def cities(city: str, owner: int) -> list[dict]:
    term = normalize(city.split('-')[0] if city[0].isdigit() else city)
    if len(term) < 2:
        return []
    matches = [row for row in places() if row[0].startswith(term)]
    matches.sort(key=lambda row: (row[0] != term, len(row[0]), row[1]))
    return [{'label': label, 'place': signing.dumps({
        'label': label, 'latitude': lat, 'longitude': lon, 'owner': owner,
    }, salt=PLACE_SALT, compress=True)} for _, label, lat, lon in matches[:6]]


def current_weather(lat: float, lon: float, units: str) -> dict:
    from . import weather_alerts as nws

    now = int(time.time())
    key = f'elric:nws:station:{lat}:{lon}:{units}'
    cached = cache.get(key)
    if cached is not None and 0 <= now - nws.instant(cached['observed_at']).timestamp() <= 10800:
        return cached
    values = dict(place=dict(label='Station', latitude=lat, longitude=lon), units=units)
    result = nws.load('observation', values, now, time.monotonic())
    if 'observed_at' not in result:
        raise WeatherUnavailable
    cache.set(key, result, 600)
    return result


@never_cache
@require_POST
@csrf_protect
@owner_only
def weather(request: HttpRequest, action: str) -> JsonResponse:
    from .dashboard_personal import panel

    if request.content_type != 'application/x-www-form-urlencoded' or len(request.body) > 2048:
        return JsonResponse({'error': 'invalid_request'}, status=400)
    if not weather_enabled():
        return JsonResponse({'error': 'weather_unavailable'}, status=503)
    if action == 'forecast' and 'view' in request.POST:
        if request.POST.getlist('view') != ['week']:
            return JsonResponse({'error': 'invalid_request'}, status=400)
        action = 'week'
    owner = request.web_user.id
    if not cache.add(f'alfador-weather-throttle:{owner}:{action}', True, 2):
        return JsonResponse({'error': 'try_again_shortly'}, status=429)
    try:
        if action == 'cities':
            form = CityForm(request.POST)
            if form.is_valid():
                return JsonResponse({'results': cities(form.cleaned_data['city'], owner)})
        elif action == 'week':
            from . import weather_alerts as nws, weather_week

            if set(request.POST) - {'csrfmiddlewaretoken', 'view'}:
                return JsonResponse({'error': 'invalid_request'}, status=400)
            settings = (panel(owner) or {}).get('day', {})
            if not settings.get('place'):
                return JsonResponse({'error': 'set_weather_city'}, status=400)
            now = int(time.time())
            result = nws.load(weather_week.WEEK, dict(settings, requested_days=7), now, time.monotonic())
            if (result.get('status') != 'ready' or settings != (panel(owner) or {}).get('day', {})
                    or not nws.current(weather_week.WEEK, result, now, int(time.time()))):
                raise WeatherUnavailable
            return JsonResponse(result)
        elif action == 'forecast':
            form = ForecastForm(request.POST)
            if form.is_valid():
                settings = (panel(owner) or {}).get('day', {})
                place = settings.get('place')
                lat, lon = form.cleaned_data['latitude'], form.cleaned_data['longitude']
                label = 'Near your device'
                if lat is None:
                    if not place:
                        return JsonResponse({'error': 'set_weather_city'}, status=400)
                    lat, lon, label = place['latitude'], place['longitude'], place['label']
                return JsonResponse({'label': label, **current_weather(*coarse(lat, lon),
                                                                      settings.get('units', 'fahrenheit'))})
    except (WeatherUnavailable, ValueError, TypeError, OSError, KeyError):
        return JsonResponse({'error': 'weather_unavailable'}, status=503)
    return JsonResponse({'error': 'invalid_request'}, status=400)
