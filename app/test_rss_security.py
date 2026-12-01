import socket
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app import rss_utils, views
from app.questlog_web.helpers import fetch_link_preview


class RSSSecurityTests(SimpleTestCase):
    def test_link_preview_connects_to_the_validated_address(self):
        url = 'https://preview.example/story'
        answer = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))
        pool = MagicMock()
        pool.urlopen.return_value = SimpleNamespace(
            status=200, headers={'Content-Type': 'text/html'},
            read=MagicMock(return_value=b'<title>QuestLog story</title>'),
            release_conn=MagicMock(),
        )
        with patch.object(rss_utils.socket, 'getaddrinfo', return_value=[answer]) as dns:
            with patch.object(rss_utils.urllib3, 'HTTPSConnectionPool', return_value=pool) as connection:
                preview = fetch_link_preview(url)
        self.assertEqual(preview, {'title': 'QuestLog story', 'source_url': url})
        dns.assert_called_once()
        self.assertEqual(connection.call_args.args[0], '8.8.8.8')
        self.assertEqual(connection.call_args.kwargs['assert_hostname'], 'preview.example')
        self.assertEqual(pool.urlopen.call_args.args, ('GET', '/story'))
        self.assertFalse(pool.urlopen.call_args.kwargs['redirect'])
        pool.urlopen.return_value.read.assert_called_once_with(524288)

    def test_link_preview_ignores_redirects_and_non_public_addresses(self):
        url = 'https://preview.example/story'
        for address, expected_connections in (('8.8.8.8', 1), ('127.0.0.1', 0), ('224.0.0.1', 0)):
            with self.subTest(address=address):
                answer = (socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 443))
                with patch.object(rss_utils.socket, 'getaddrinfo', return_value=[answer]):
                    with patch.object(rss_utils.urllib3, 'HTTPSConnectionPool') as connection:
                        response = connection.return_value.urlopen.return_value
                        response.status = 302
                        self.assertIsNone(fetch_link_preview(url))
                        self.assertEqual(connection.call_count, expected_connections)
                        response.read.assert_not_called()

    def test_dns_failure_and_mixed_private_answer_fail_closed(self):
        with patch.object(
            rss_utils.socket, 'getaddrinfo', side_effect=socket.gaierror(),
        ):
            target, error = rss_utils._resolve_rss_target(
                'https://missing.example/feed',
            )
        self.assertIsNone(target)
        self.assertIn('could not be resolved', error)

        answers = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443)),
        ]
        with patch.object(rss_utils.socket, 'getaddrinfo', return_value=answers):
            target, error = rss_utils._resolve_rss_target(
                'https://mixed.example/feed',
            )
        self.assertIsNone(target)
        self.assertIn('Non-public', error)

    def test_https_fetch_uses_validated_ip_and_original_tls_hostname(self):
        target = {
            'scheme': 'https', 'hostname': 'rss.example', 'port': 443,
            'addresses': ['8.8.8.8'], 'host_header': 'rss.example',
            'request_target': '/feed.xml',
        }
        response = SimpleNamespace(
            status=200, headers={'Content-Length': '4'},
            read=MagicMock(side_effect=[b'feed', b'']),
            release_conn=MagicMock(),
        )
        pool = MagicMock()
        pool.urlopen.return_value = response
        with patch.object(
            rss_utils.urllib3, 'HTTPSConnectionPool', return_value=pool,
        ) as constructor:
            status, _headers, body, error = rss_utils._fetch_target_once(
                target, 30, 1024,
            )
        self.assertIsNone(error)
        self.assertEqual((status, body), (200, b'feed'))
        self.assertEqual(constructor.call_args.args[0], '8.8.8.8')
        self.assertEqual(
            constructor.call_args.kwargs['server_hostname'], 'rss.example',
        )
        self.assertEqual(
            constructor.call_args.kwargs['assert_hostname'], 'rss.example',
        )

    def test_dns_answers_are_all_validated_then_connection_attempts_are_bounded(self):
        answers = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 443))
            for address in ('8.8.8.8', '8.8.4.4', '1.1.1.1', '1.0.0.1', '9.9.9.9')
        ]
        with patch.object(rss_utils.socket, 'getaddrinfo', return_value=answers):
            target, error = rss_utils._resolve_rss_target(
                'https://many.example/feed',
            )
        self.assertIsNone(error)
        self.assertEqual(len(target['addresses']), rss_utils.RSS_MAX_ADDRESSES)

    def test_unicode_hostname_is_normalized_for_dns_host_and_tls(self):
        answers = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443)),
        ]
        with patch.object(rss_utils.socket, 'getaddrinfo', return_value=answers) as resolver:
            target, error = rss_utils._resolve_rss_target(
                'https://bücher.de/feed',
            )
        self.assertIsNone(error)
        self.assertEqual(target['hostname'], 'xn--bcher-kva.de')
        self.assertEqual(target['host_header'], 'xn--bcher-kva.de')
        self.assertEqual(target['url'], 'https://xn--bcher-kva.de/feed')
        self.assertEqual(resolver.call_args.args[0], 'xn--bcher-kva.de')

    def test_redirect_target_is_resolved_again_and_legitimate_feed_parses(self):
        first = {
            'url': 'https://rss.example/start',
            'scheme': 'https', 'hostname': 'rss.example', 'port': 443,
            'addresses': ['8.8.8.8'], 'host_header': 'rss.example',
            'request_target': '/start',
        }
        second = dict(first, url='https://rss.example/feed.xml')
        parsed = SimpleNamespace(bozo=False, entries=[{'title': 'ok'}])
        with (
            patch.object(
                rss_utils, '_resolve_rss_target',
                side_effect=[(first, None), (second, None)],
            ) as resolver,
            patch.object(rss_utils, '_fetch_target_once', side_effect=[
                (302, {'Location': '/feed.xml'}, b'', None),
                (200, {}, b'<rss/>', None),
            ]) as fetcher,
            patch.object(rss_utils.feedparser, 'parse', return_value=parsed),
        ):
            result, error = rss_utils.secure_fetch_rss(
                'https://rss.example/start',
            )
        self.assertIsNone(error)
        self.assertIs(result, parsed)
        self.assertEqual(
            resolver.call_args_list[1].args[0],
            'https://rss.example/feed.xml',
        )
        self.assertEqual(
            fetcher.call_args_list[0].args[3],
            fetcher.call_args_list[1].args[3],
        )

    def test_legacy_dashboard_delegates_to_shared_boundary(self):
        with patch.object(
            rss_utils, 'validate_rss_url', return_value=(False, 'blocked'),
        ) as validator:
            result = views.validate_rss_url('https://rss.example/feed')
        self.assertEqual(result, (False, 'blocked'))
        validator.assert_called_once_with('https://rss.example/feed')
