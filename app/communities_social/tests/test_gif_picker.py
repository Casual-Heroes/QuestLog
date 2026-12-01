import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_uploads import _giphy_page


class GifPickerTests(SimpleTestCase):
    def request(self, endpoint, params):
        request = RequestFactory().get(f'/api/gifs/{endpoint}/', params)
        filters = {'q': 'victory', 'lang': 'en'} if endpoint == 'search' else {}
        return _giphy_page(request, endpoint, **filters)

    @patch.dict('os.environ', {'GIPHY_API_KEY': 'fixture'})
    @patch('urllib.request.urlopen')
    def test_page_advances_by_provider_rows_and_stops_at_end(self, urlopen):
        url = 'https://media.giphy.com/media/victory/giphy.gif'
        entries = [{'id': 'victory', 'images': {'original': {'url': url}}}, {}]
        upstream = urlopen.return_value.__enter__.return_value
        for endpoint in ('trending', 'search'):
            with self.subTest(endpoint=endpoint):
                upstream.read.return_value = json.dumps({
                    'data': entries, 'pagination': {'total_count': 24},
                }).encode()
                first_page = json.loads(self.request(endpoint, {'offset': '20'}).content)
                self.assertEqual(first_page['next_offset'], 22)
                self.assertEqual(first_page['results'][0]['preview'], url)
                params = parse_qs(urlsplit(urlopen.call_args.args[0].full_url).query)
                self.assertEqual(params['offset'], ['20'])
                self.assertEqual(params['rating'], ['pg-13'])
                self.assertEqual(params.get('q'), ['victory'] if endpoint == 'search' else None)
                self.assertIsNone(json.loads(self.request(endpoint, {'offset': '22'}).content)['next_offset'])
                self.assertNotIn('next_offset', json.loads(self.request(endpoint, {}).content))

    @patch.dict('os.environ', {'GIPHY_API_KEY': 'fixture'})
    @patch('urllib.request.urlopen')
    def test_bad_offset_and_provider_failure_are_distinct_from_empty(self, urlopen):
        self.assertEqual(self.request('trending', {'offset': '500'}).status_code, 400)
        urlopen.assert_not_called()
        urlopen.side_effect = HTTPError('', 429, '', {}, None)
        for endpoint in ('trending', 'search'):
            response = self.request(endpoint, {'offset': '0'})
            self.assertEqual(response.status_code, 502)
            self.assertEqual(json.loads(response.content)['error'], 'GIFs unavailable')
