from inspect import unwrap
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase
from requests import ConnectionError, Response

from app.questlog_web import views_indie_heroes as indie


class IndieCoverSecurityTests(SimpleTestCase):
    cover_url = 'https://images.igdb.com/original.png'

    def setUp(self):
        self.cover_dir = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(indie, '_INDIE_COVER_DIR', str(self.cover_dir)))
        self.fetch = self.enterContext(patch.object(indie.requests, 'get'))

    def response(self, status, *, location=None, image=b'cover'):
        response = Response()
        response.status_code = status
        response.headers['Content-Type'] = 'image/png'
        if location:
            response.headers['Location'] = location
        response.iter_content = Mock(return_value=iter([image]))
        response.close = Mock()
        return response

    def test_direct_cover_and_cache_hit(self):
        self.fetch.return_value = self.response(200)
        mirrored = indie._mirror_cover_url(self.cover_url)
        self.assertTrue(mirrored.startswith('/media/uploads/indie/'))
        self.assertEqual((self.cover_dir / Path(mirrored).name).read_bytes(), b'cover')
        self.assertEqual(indie._mirror_cover_url(self.cover_url), mirrored)
        self.fetch.assert_called_once_with(
            self.cover_url, timeout=8, stream=True, allow_redirects=False,
        )

    def test_relative_and_approved_cdn_redirects(self):
        approved_cdn = 'https://shared.cloudflare.steamstatic.com/cover.png?variant=large'
        responses = [
            self.response(302, location='/image.png'),
            self.response(307, location=approved_cdn + '#preview'),
            self.response(200),
        ]
        self.fetch.side_effect = responses
        self.assertTrue(indie._mirror_cover_url(self.cover_url).startswith('/media/'))
        self.assertEqual(
            [call.args[0] for call in self.fetch.call_args_list],
            [self.cover_url, 'https://images.igdb.com/image.png', approved_cdn],
        )
        self.assertTrue(all(not call.kwargs['allow_redirects'] for call in self.fetch.call_args_list))
        for response in responses:
            response.close.assert_called_once()

    def test_rejected_redirect_leaves_original_cover(self):
        for target in (
            'http://images.igdb.com/image.png',
            'https://other.example/image.png',
            'https://images.igdb.com.other.example/image.png',
            'https://images.igdb.com:444/image.png',
            'https://name@images.igdb.com/image.png',
        ):
            with self.subTest(target=target):
                self.fetch.reset_mock()
                self.fetch.return_value = self.response(302, location=target)
                self.assertEqual(indie._mirror_cover_url(self.cover_url), self.cover_url)
                self.fetch.assert_called_once()
        self.assertEqual(list(self.cover_dir.iterdir()), [])

    def test_redirect_loop_is_bounded(self):
        self.fetch.side_effect = lambda *args, **kwargs: self.response(302, location=self.cover_url)
        self.assertEqual(indie._mirror_cover_url(self.cover_url), self.cover_url)
        self.assertEqual(self.fetch.call_count, indie._MAX_COVER_REDIRECTS + 1)

    def test_admin_can_save_when_mirroring_rejects_a_redirect(self):
        self.fetch.return_value = self.response(302, location='https://other.example/cover.png')
        request = RequestFactory().post(
            '/api/indie-heroes/',
            {'name': 'Fixture Game', 'cover_url': self.cover_url},
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(id=1)
        with (
            patch.object(indie, 'get_db_session') as session,
            patch.object(indie, '_unique_slug', return_value='fixture-game'),
            patch.object(indie, 'validate_admin_image_url', return_value=self.cover_url),
        ):
            result = unwrap(indie.api_indie_game_admin)(request)
        self.assertEqual(result.status_code, 200)
        db = session.return_value.__enter__.return_value
        self.assertEqual(db.add.call_args.args[0].cover_url, self.cover_url)
        db.commit.assert_called_once()
        self.fetch.assert_called_once()

    def test_failed_or_oversized_download_leaves_no_cache_entry(self):
        self.fetch.side_effect = ConnectionError()
        self.assertEqual(indie._mirror_cover_url(self.cover_url), self.cover_url)
        self.fetch.side_effect = None
        self.fetch.return_value = self.response(200, image=b'x' * (indie._MAX_COVER_BYTES + 1))
        self.assertEqual(indie._mirror_cover_url(self.cover_url), self.cover_url)
        self.assertEqual(list(self.cover_dir.iterdir()), [])
