import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web.realm_status import (
    backup_archive_status,
    backup_status_for,
    find_latest_backup_archive,
    instance_data_root,
    next_schedule_utc,
    palworld_rest_status,
    parse_schedule_days,
    palworld_watchdog_events,
)


class FakeRestResponse:
    def __init__(self, payload, *, status_code=200, headers=None):
        self.status_code = status_code
        self.content = json.dumps(payload).encode('utf-8')
        self.headers = headers or {}


class RealmStatusTests(SimpleTestCase):
    @patch.dict('os.environ', {}, clear=False)
    def test_palworld_rest_status_requires_private_configuration(self):
        with patch.dict('os.environ', {
            'PALWORLD_REST_URL': '',
            'PALWORLD_REST_PASSWORD': '',
        }):
            self.assertIsNone(palworld_rest_status(force_refresh=True))

    @patch('app.questlog_web.realm_status.cache.set')
    @patch('app.questlog_web.realm_status.requests.get')
    def test_palworld_rest_status_returns_only_sanitized_health_data(self, mock_get, _mock_cache_set):
        mock_get.side_effect = [
            FakeRestResponse({
                'serverfps': 60,
                'currentplayernum': 2,
                'maxplayernum': 32,
                'uptime': 900,
                'basecampnum': 7,
                'days': 123,
                'players': [{'name': 'must not leak', 'ip': '192.0.2.1'}],
            }),
            FakeRestResponse({
                'version': 'v1.0.1',
                'servername': 'Heroes of Palpagos',
                'description': 'not public in this response',
                'worldguid': 'not public in this response',
            }),
        ]
        with patch.dict('os.environ', {
            'PALWORLD_REST_URL': 'https://palworld.internal.example/v1/api',
            'PALWORLD_REST_USERNAME': 'admin',
            'PALWORLD_REST_PASSWORD': 'secret',
        }):
            status = palworld_rest_status(force_refresh=True)

        self.assertEqual(status, {
            'state': 'online',
            'label': 'Online now',
            'online': 2,
            'max': 32,
            'uptime_seconds': 900,
            'server_fps': 60,
            'base_camps': 7,
            'world_days': 123,
            'version': 'v1.0.1',
            'server_name': 'Heroes of Palpagos',
            'source': 'palworld_rest',
        })
        self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(mock_get.call_args_list[0].args[0], 'https://palworld.internal.example/v1/api/metrics')
        self.assertEqual(mock_get.call_args_list[0].kwargs['auth'], ('admin', 'secret'))
        self.assertFalse(mock_get.call_args_list[0].kwargs['allow_redirects'])

    @patch('app.questlog_web.realm_status.requests.get')
    def test_palworld_rest_status_rejects_invalid_url(self, mock_get):
        with patch.dict('os.environ', {
            'PALWORLD_REST_URL': 'file:///etc/passwd',
            'PALWORLD_REST_PASSWORD': 'secret',
        }):
            self.assertIsNone(palworld_rest_status(force_refresh=True))
        mock_get.assert_not_called()

    @patch('app.questlog_web.realm_status.requests.get')
    def test_palworld_rest_status_rejects_credentialed_lan_http(self, mock_get):
        with patch.dict('os.environ', {
            'PALWORLD_REST_URL': 'http://192.168.2.10:8212/v1/api',
            'PALWORLD_REST_PASSWORD': 'secret',
        }):
            self.assertIsNone(palworld_rest_status(force_refresh=True))
        mock_get.assert_not_called()

    @patch('app.questlog_web.realm_status.cache.set')
    @patch('app.questlog_web.realm_status.requests.get')
    def test_palworld_rest_status_rejects_oversized_response(self, mock_get, _mock_cache_set):
        response = FakeRestResponse({}, headers={'Content-Length': str(200 * 1024)})
        mock_get.return_value = response
        with patch.dict('os.environ', {
            'PALWORLD_REST_URL': 'https://palworld.internal.example/v1/api',
            'PALWORLD_REST_PASSWORD': 'secret',
        }):
            self.assertIsNone(palworld_rest_status(force_refresh=True))

    def test_watchdog_does_not_present_health_polls_as_activity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'watchdog.json'
            path.write_text(json.dumps({
                'incident_open': False,
                'incident_started_at': None,
                'last_restart_at': 1_000,
                'last_healthy_at': 2_000,
            }), encoding='utf-8')
            with patch('app.questlog_web.realm_status.PALWORLD_WATCHDOG_STATUS_PATH', path):
                events = palworld_watchdog_events()

        self.assertEqual(events, [])

    def test_watchdog_presents_an_active_crash_incident(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'watchdog.json'
            path.write_text(json.dumps({
                'incident_open': True,
                'incident_started_at': 3_000,
                'last_restart_at': 3_010,
                'last_healthy_at': 2_000,
            }), encoding='utf-8')
            with patch('app.questlog_web.realm_status.PALWORLD_WATCHDOG_STATUS_PATH', path):
                events = palworld_watchdog_events()

        self.assertEqual(events, [{
            'type': 'crash',
            'label': 'Crash detected',
            'timestamp': 3_000,
        }])

    def test_amp_log_path_resolves_to_instance_root(self):
        self.assertEqual(
            instance_data_root('/mnt/games/Palworld/AMP_Logs'),
            '/mnt/games/Palworld',
        )

    def test_next_schedule_uses_server_timezone_and_enabled_days(self):
        result = next_schedule_utc(
            hour=3,
            minute=30,
            raw_days='["Monday"]',
            timezone_name='America/New_York',
            now_utc=datetime(2026, 8, 2, 12, 0, tzinfo=timezone.utc),
        )

        self.assertEqual(result, datetime(2026, 8, 3, 7, 30, tzinfo=timezone.utc))

    def test_empty_backup_days_means_every_day(self):
        self.assertEqual(parse_schedule_days(None), set(range(7)))

    def test_backup_status_preserves_verified_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'status.json'
            path.write_text(json.dumps({
                'instances': {
                    'Palworld': {
                        'ok': True,
                        'last_attempt_at': 1_000,
                        'last_success_at': 1_000,
                    },
                },
            }), encoding='utf-8')
            with patch('app.questlog_web.realm_status.BACKUP_STATUS_PATH', path):
                status = backup_status_for('Palworld', now=2_000)

        self.assertEqual(status['state'], 'healthy')
        self.assertEqual(status['last_success_at'], 1_000)

    def test_latest_amp_backup_archive_is_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backups = root / 'Backups'
            backups.mkdir()
            older = backups / 'older.zip'
            newest = backups / 'newest.zip'
            older.write_bytes(b'older')
            newest.write_bytes(b'newest')
            older.touch()
            newest.touch()
            older_mtime = newest.stat().st_mtime - 60
            import os
            os.utime(older, (older_mtime, older_mtime))

            result = find_latest_backup_archive('Test', str(root / 'AMP_Logs'))

        self.assertEqual(result.name, 'newest.zip')

    def test_recent_nonempty_amp_archive_is_healthy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'backup.zip'
            path.write_bytes(b'valid backup')
            now = int(path.stat().st_mtime) + 60

            status = backup_archive_status(path, now=now)

        self.assertEqual(status['state'], 'healthy')
        self.assertEqual(status['size_bytes'], 12)

    def test_failed_backup_is_not_presented_as_healthy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'status.json'
            path.write_text(json.dumps({
                'instances': {
                    'Palworld': {
                        'ok': False,
                        'last_attempt_at': 2_000,
                        'last_success_at': 1_000,
                    },
                },
            }), encoding='utf-8')
            with patch('app.questlog_web.realm_status.BACKUP_STATUS_PATH', path):
                status = backup_status_for('Palworld', now=2_100)

        self.assertEqual(status['state'], 'failed')
        self.assertEqual(status['last_success_at'], 1_000)
