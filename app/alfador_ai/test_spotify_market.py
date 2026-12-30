from contextlib import contextmanager
import json
from unittest.mock import Mock, patch

from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.urls import NoReverseMatch, reverse

from . import market_quotes as quotes


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class MarketTests(SimpleTestCase):
    def test_batch_quote_uses_only_valid_tickers_and_fixed_market_data_host(self):
        response = Mock()
        response.iter_bytes.return_value = iter([json.dumps({'quotes': {'MSFT': {
            'bp': 420.25, 'ap': 420.30, 't': '2026-12-03T19:03:00Z'}}}).encode()])

        @contextmanager
        def stream(method, url, **options):
            self.assertEqual((method, url), ('GET', 'https://data.alpaca.markets/v2/stocks/quotes/latest'))
            self.assertEqual(options['params'], {'symbols': 'MSFT', 'feed': 'iex'})
            yield response

        with (patch.object(quotes, 'configuration', return_value=('fixture', 'fixture', 'iex')),
              patch.object(quotes.httpx, 'Client') as client):
            client.return_value.__enter__.return_value.stream.side_effect = stream
            result = quotes.panel(['MSFT', 'https://invalid.example'])
            self.assertEqual(result['feed'], 'IEX')
            self.assertEqual(result['rows']['MSFT']['bid'], '420.25')
            self.assertEqual(result['rows']['MSFT']['time'], '2026-12-03T19:03:00+00:00')

    def test_invalid_values_do_not_manufacture_quotes(self):
        for price in ('NaN', '1e-9999999', -1):
            self.assertIsNone(quotes.quote_row({'bp': price, 'ap': 5, 't': '2026-12-03T19:03:00Z'}))

    def test_watchlist_shows_readable_time_and_missing_quotes(self):
        stamp = '2026-12-02T21:00:00.123456+00:00'
        page = render_to_string('alfador_ai/market_quotes.html', {
            'market_quotes': {'status': 'ready', 'feed': 'IEX'},
            'watchlist_quotes': [('SCHD', {'bid': '34.43', 'ask': '36.6', 'time': stamp}), ('VTI', None)],
        })
        self.assertIn(f'<time data-quote-time datetime="{stamp}">2026-12-02 21:00 UTC</time>', page)
        self.assertIn('<th scope="row">VTI</th>', page)
        self.assertIn('<td>—</td>', page)


class RetiredSpotifyTests(SimpleTestCase):
    def test_spotify_account_routes_are_unregistered(self):
        for name in ('alfador_spotify', 'alfador_spotify_manage', 'alfador_spotify_callback'):
            with self.subTest(name=name), self.assertRaises(NoReverseMatch):
                reverse(name)
