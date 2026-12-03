"""Alpaca market-data quotes for the owner’s saved ticker symbols."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
import re

from django.core.cache import cache
import httpx

URL = 'https://data.alpaca.markets/v2/stocks/quotes/latest'
FEEDS = {'iex': 'IEX', 'sip': 'SIP', 'delayed_sip': 'SIP · 15-minute delay'}
SYMBOL = re.compile(r'[A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)?')


def configuration():
    key = os.environ.get('ALFADOR_ALPACA_DATA_KEY', '').strip()
    secret = os.environ.get('ALFADOR_ALPACA_DATA_SECRET', '').strip()
    feed = os.environ.get('ALFADOR_ALPACA_DATA_FEED', 'iex')
    if key and secret and feed in FEEDS:
        return key, secret, feed
    return None


def configured():
    return configuration() is not None


def quote_row(value):
    try:
        bid, ask = (Decimal(str(value[field])) for field in ('bp', 'ap'))
        if not all(price.is_finite() and 0 <= price <= 100000000
                   and (not price or price.adjusted() >= -8) for price in (bid, ask)):
            return None
        stamp = datetime.fromisoformat(value['t'])
        if stamp.tzinfo is None:
            return None
    except (KeyError, InvalidOperation, TypeError, ValueError, AttributeError):
        return None
    return {'bid': format(bid.normalize(), 'f') if bid else None, 'ask': format(ask.normalize(), 'f') if ask else None,
            'time': stamp.astimezone(timezone.utc).isoformat()}


def panel(tickers):
    symbols = tuple(sorted({item for item in tickers
                            if isinstance(item, str) and len(item) <= 12 and SYMBOL.fullmatch(item)}))[:20]
    config = configuration()
    if config is None:
        return {'status': 'disconnected', 'rows': {}}
    key, secret, feed = config
    result = {'status': 'ready', 'feed': FEEDS[feed], 'rows': {}}
    if not symbols:
        return result
    cache_key = f'alfador-market:v1:{feed}:' + ','.join(symbols)
    quotes = cache.get(cache_key)
    if quotes is not None:
        return quotes
    try:
        headers = {'APCA-API-KEY-ID': key, 'APCA-API-SECRET-KEY': secret}
        with httpx.Client(trust_env=False, timeout=2.5, follow_redirects=False) as client:
            with client.stream('GET', URL, headers=headers,
                               params={'symbols': ','.join(symbols), 'feed': feed}) as response:
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_bytes(4096):
                    payload += chunk
                    if len(payload) > 32768:
                        raise ValueError
        data = json.loads(payload)['quotes']
        if not isinstance(data, dict):
            raise ValueError
        result['rows'] = {symbol: row for symbol in symbols if (row := quote_row(data.get(symbol)))}
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        result['status'] = 'unavailable'
    cache.set(cache_key, result, 15)
    return result
