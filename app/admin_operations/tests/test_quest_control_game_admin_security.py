import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase


class GamesTrackerVisibilityTests(SimpleTestCase):
    def test_legacy_database_flags_are_normalized_as_booleans(self):
        from app.questlog_web.views_admin import _site_activity_boolean

        self.assertFalse(_site_activity_boolean(0))
        self.assertFalse(_site_activity_boolean(False))
        self.assertFalse(_site_activity_boolean('0'))
        self.assertTrue(_site_activity_boolean(1))
        self.assertTrue(_site_activity_boolean(True))
        self.assertTrue(_site_activity_boolean(None))

    def test_editor_does_not_treat_numeric_zero_as_enabled(self):
        source = (
            Path(__file__).resolve().parents[1]
            / 'templates/questlog_web/admin_games_tracker.html'
        ).read_text(encoding='utf-8')

        self.assertIn("discoverStripValue === 1", source)
        self.assertNotIn(
            "game.show_on_discover_strip !== false",
            source,
        )

    def test_game_editor_controls_are_not_blocked_during_event_capture(self):
        source = (
            Path(__file__).resolve().parents[1]
            / 'templates/questlog_web/admin_games_tracker.html'
        ).read_text(encoding='utf-8')

        modal_panel = source.split('<!-- Add/Edit Game Modal -->', 1)[1].split(
            '<!-- Add Discord Role Mapping Modal -->', 1
        )[0]
        self.assertNotIn('data-stop-propagation', modal_panel)
        self.assertIn("if (res.game && (", source)
        self.assertIn("res.game.is_active !== data.is_active", source)
        self.assertIn(
            "res.game.show_on_discover_strip !== data.show_on_discover_strip",
            source,
        )


class QuestControlStatsDestinationTests(SimpleTestCase):
    def test_discord_and_fluxer_stats_channels_are_platform_scoped(self):
        source = (
            Path(__file__).resolve().parents[1]
            / 'templates/questlog_web/admin_quest_control.html'
        ).read_text(encoding='utf-8')

        self.assertIn("label: 'Stats Channel (Discord)'", source)
        self.assertIn("label: 'Stats Channel (Fluxer)'", source)
        self.assertIn("key: 'discord_stats_channel_id'", source)
        self.assertIn("key: 'stats_channel_id'", source)
        self.assertIn('window.BOT_DISCORD_CHANNELS', source)
        self.assertIn('window.BOT_FLUXER_CHANNELS', source)
        self.assertNotIn(
            "{key: 'discord_stats_channel_id',  label: 'Stats Channel'}",
            source,
        )


class GameAdminRequestSecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.admin = SimpleNamespace(
            id=7,
            is_admin=True,
            is_mod=True,
            is_banned=False,
        )

    def test_status_rate_key_supports_unix_socket_requests(self):
        from app.admin_operations.views_admin import _quest_control_rate_key

        request = self.factory.get(
            "/api/admin/quest-control/server/status/?bot=ShroudQuest01",
            REMOTE_ADDR="",
        )
        request.web_user = self.admin

        self.assertEqual(
            _quest_control_rate_key(None, request),
            "user:7",
        )

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    def test_requires_json_content_type(self, get_web_user):
        from app.questlog_web.views_admin import api_quest_control_god_action

        get_web_user.return_value = self.admin
        request = self.factory.post(
            "/api/admin/quest-control/god-action/",
            data="bot=VRising-VQuest01&action=broadcast",
            content_type="application/x-www-form-urlencoded",
        )

        response = api_quest_control_god_action(request)

        self.assertEqual(response.status_code, 415)

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    def test_rejects_non_object_json(self, get_web_user):
        from app.questlog_web.views_admin import api_quest_control_god_action

        get_web_user.return_value = self.admin
        request = self.factory.post(
            "/api/admin/quest-control/god-action/",
            data=json.dumps(["broadcast"]),
            content_type="application/json",
        )

        response = api_quest_control_god_action(request)

        self.assertEqual(response.status_code, 400)

    @mock.patch("app.questlog_web.views_admin.get_web_user", return_value=None)
    def test_requires_authenticated_quest_control_role(self, _get_web_user):
        from app.questlog_web.views_admin import api_quest_control_god_action

        request = self.factory.post(
            "/api/admin/quest-control/god-action/",
            data=json.dumps({
                "bot": "VRising-VQuest01",
                "action": "broadcast",
                "message": "hello",
            }),
            content_type="application/json",
        )

        response = api_quest_control_god_action(request)

        self.assertEqual(response.status_code, 401)
