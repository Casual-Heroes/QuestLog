"""Owner dashboard clock settings, workouts, and private weather requests."""
from datetime import datetime, timezone
from http.client import HTTPSConnection, HTTPException
import json
import math
import os
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.core import signing
from django.core.cache import cache
from django.http import JsonResponse, HttpRequest
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from .web_body import owner_only

WEATHER_HOST = 'customer-api.open-meteo.com'
GEOCODE_HOST = 'customer-geocoding-api.open-meteo.com'
WEATHERAPI_HOST = 'api.weatherapi.com'
WEATHER_CREDITS = {'open_meteo': ('Open-Meteo', 'https://open-meteo.com/'),
                   'weatherapi': ('WeatherAPI.com', 'https://www.weatherapi.com/')}
PLACE_SALT = 'alfador.weather.place.v1'
DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
UNITS = (('fahrenheit', '°F'), ('celsius', '°C'))


def weather_provider() -> str:
    return os.environ.get('ALFADOR_WEATHER_PROVIDER', 'open_meteo')


def weather_enabled() -> bool:
    settings = {'open_meteo': 'ALFADOR_OPEN_METEO_API_KEY', 'weatherapi': 'ALFADOR_WEATHERAPI_KEY'}
    return bool(os.environ.get(settings.get(weather_provider(), ''), '').strip())


def weather_credit() -> tuple[str, str]:
    return WEATHER_CREDITS.get(weather_provider(), WEATHER_CREDITS['open_meteo'])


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
        if weather_provider() == 'weatherapi':
            postal_code = re.fullmatch(r'\d{2,10}(?:-\d{4})?', city)
            place_name = any(letter.isalpha() for letter in city) and all(
                letter.isalnum() or letter in " .,'’-"
                for letter in city
            )
            if not postal_code and not place_name:
                raise forms.ValidationError('Enter a city or postal code.')
        return city


class WeatherUnavailable(Exception):
    pass


def provider(host: str, path: str, params: dict) -> dict:
    # Keep provider credentials out of HTTP client URL logs and disable redirects.
    key = os.environ.get('ALFADOR_OPEN_METEO_API_KEY', '').strip()
    if not key or (host, path) not in ((WEATHER_HOST, '/v1/forecast'), (GEOCODE_HOST, '/v1/search')):
        raise WeatherUnavailable
    data = weather_json(host, path, {**params, 'apikey': key})
    if not isinstance(data, dict):
        raise WeatherUnavailable
    return data


def weatherapi(path: str, query: str) -> dict | list:
    key = os.environ.get('ALFADOR_WEATHERAPI_KEY', '').strip()
    if not key or path not in ('/v1/search.json', '/v1/current.json'):
        raise WeatherUnavailable
    return weather_json(WEATHERAPI_HOST, path, {'q': query, 'key': key})


def weather_json(host: str, path: str, params: dict) -> dict | list:
    connection = HTTPSConnection(host, timeout=3)
    try:
        connection.request('GET', path + '?' + urlencode(params), headers={'Accept': 'application/json'})
        response = connection.getresponse()
        if response.status != 200:
            raise WeatherUnavailable
        body = response.read(32769)
        if len(body) > 32768:
            raise WeatherUnavailable
        return json.loads(body)
    except (OSError, HTTPException, ValueError):
        raise WeatherUnavailable from None
    finally:
        connection.close()


def cities(city: str, owner: int) -> list[dict]:
    if weather_provider() == 'weatherapi':
        locations = weatherapi('/v1/search.json', city)
        keys = ('lat', 'lon', 'region')
    else:
        locations = provider(GEOCODE_HOST, '/v1/search', {'name': city, 'count': 6, 'language': 'en'}).get('results', [])
        keys = ('latitude', 'longitude', 'admin1')
    if not isinstance(locations, list):
        raise WeatherUnavailable
    results = []
    for item in locations[:6]:
        if not isinstance(item, dict):
            continue
        try:
            lat, lon = coarse(item[keys[0]], item[keys[1]])
            parts = [item.get(key) for key in ('name', keys[2], 'country')]
            label = ', '.join(dict.fromkeys(part.strip()[:70] for part in parts
                                           if isinstance(part, str) and part.strip()))
            if not label:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        results.append({'label': label, 'place': signing.dumps({
            'label': label, 'latitude': lat, 'longitude': lon, 'owner': owner,
        }, salt=PLACE_SALT, compress=True)})
    return results


def current_weather(lat: float, lon: float, units: str) -> dict:
    chosen = weather_provider()
    cache_key = f'alfador-weather:v2:{chosen}:{lat}:{lon}:{units}'
    value = cache.get(cache_key)
    if value is not None:
        return value
    try:
        if chosen == 'weatherapi':
            data = weatherapi('/v1/current.json', f'{lat:.1f},{lon:.1f}')
            current = data['current']
            suffix = 'f' if units == 'fahrenheit' else 'c'
            temperature, feels_like = current[f'temp_{suffix}'], current[f'feelslike_{suffix}']
            updated = current['last_updated_epoch']
            text = current['condition']['text']
            if not isinstance(text, str) or not text.strip():
                raise ValueError
            conditions = {'condition': ' '.join(text.split())[:100]}
        else:
            current = provider(WEATHER_HOST, '/v1/forecast', {
                'latitude': lat, 'longitude': lon, 'temperature_unit': units, 'timeformat': 'unixtime',
                'forecast_days': 1, 'current': 'temperature_2m,apparent_temperature,weather_code',
            })['current']
            code = current['weather_code']
            if type(code) is not int or not 0 <= code <= 99:
                raise ValueError
            temperature, feels_like, updated = current['temperature_2m'], current['apparent_temperature'], current['time']
            conditions = {'weather_code': code}
        if any(type(number) not in (float, int) or not math.isfinite(number)
               for number in (temperature, feels_like, updated)):
            raise ValueError
        observed = datetime.fromtimestamp(updated, timezone.utc)
        if abs((datetime.now(timezone.utc) - observed).total_seconds()) > 10800:
            raise ValueError
        value = {**conditions, 'temperature': round(temperature), 'feels_like': round(feels_like),
                 'observed_at': observed.isoformat(), 'units': dict(UNITS)[units]}
        cache.set(cache_key, value, 600)
        return value
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        raise WeatherUnavailable from None


@require_POST
@csrf_protect
@owner_only
def weather(request: HttpRequest, action: str) -> JsonResponse:
    from .dashboard_personal import panel

    if request.content_type != 'application/x-www-form-urlencoded' or len(request.body) > 2048:
        return JsonResponse({'error': 'invalid_request'}, status=400)
    if not weather_enabled():
        return JsonResponse({'error': 'weather_unavailable'}, status=503)
    owner = request.web_user.id
    if not cache.add(f'alfador-weather-throttle:{owner}:{action}', True, 2):
        return JsonResponse({'error': 'try_again_shortly'}, status=429)
    try:
        if action == 'cities':
            form = CityForm(request.POST)
            if form.is_valid():
                return JsonResponse({'results': cities(form.cleaned_data['city'], owner)})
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
    except (WeatherUnavailable, ValueError, TypeError):
        return JsonResponse({'error': 'weather_unavailable'}, status=503)
    return JsonResponse({'error': 'invalid_request'}, status=400)
