import asyncio
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from app.questlog_web import quest_control_rcon as rcon


class QuestControlRconCodecTests(SimpleTestCase):
    def test_extracts_json_from_amp_console_line(self):
        result = rcon._parse_ql_console_response([
            "15:20:00 Command received",
            '15:20:01 {"ok":true,"data":{"bridge":"ql"}}',
        ])

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["bridge"], "ql")

    def test_unknown_ql_command_requests_one_restart(self):
        with self.assertRaisesRegex(rcon.RconError, "Restart the server once"):
            rcon._parse_ql_console_response(["Unknown command 'ql.status'"])

    @mock.patch.dict("os.environ", {
        "AMP_URL": "https://amp.invalid/",
        "AMP_USER": "siteops",
        "AMP_PASSWORD": "secret",
    }, clear=True)
    def test_live_transport_uses_amp_configuration(self):
        self.assertTrue(rcon.vrising_rcon_configured())


class QuestControlAmpConsoleTests(SimpleTestCase):
    def test_ql_command_travels_through_amp_console(self):
        response = SimpleNamespace(console_entries=[
            SimpleNamespace(contents='{"ok":true,"data":{"bridge":"ql"}}')
        ])
        instance = mock.MagicMock()
        instance.get_updates = mock.AsyncMock(side_effect=[SimpleNamespace(console_entries=[]), response])
        instance.send_console_message = mock.AsyncMock(return_value=None)

        with mock.patch(
            "app.questlog_web.quest_control_mods._connect_amp_instance",
            new=mock.AsyncMock(return_value=instance),
        ), mock.patch(
            "app.questlog_web.quest_control_rcon.asyncio.sleep",
            new=mock.AsyncMock(return_value=None),
        ):
            result = asyncio.run(rcon._execute_ql_via_amp("VRising-VQuest01", "ql.status"))

        self.assertTrue(result["ok"])
        instance.send_console_message.assert_awaited_once_with("ql.status")

    def test_non_ql_commands_are_rejected_before_amp(self):
        with self.assertRaisesRegex(rcon.RconError, "not allowed"):
            rcon.execute_ql("VRising-VQuest01", "shutdown")

    def test_unregistered_and_injected_ql_commands_are_rejected(self):
        for command in (
            "ql.shutdown", "ql.status\nshutdown", 'ql.bb.spawn "bad\\name"',
            "ql.loc.validate bad id", "ql.loc.scan;shutdown",
        ):
            with self.subTest(command=command):
                with self.assertRaisesRegex(rcon.RconError, "not allowed"):
                    rcon.execute_ql("VRising-VQuest01", command)

    def test_location_commands_are_allowlisted(self):
        for command in (
            "ql.loc.scan", "ql.loc.status", "ql.loc.list",
            "ql.loc.validate abcdef1234567890",
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(rcon.QL_COMMAND_RE.fullmatch(command))

    def test_near_player_command_is_narrowly_allowlisted(self):
        self.assertIsNotNone(rcon.QL_COMMAND_RE.fullmatch(
            'ql.bb.spawn-near-player "Ancient Wolf" 25 50'
        ))
        for command in (
            'ql.bb.spawn-near-player "Ancient Wolf" 25 50;shutdown',
            'ql.bb.spawn-near-player "bad\\name" 25 50',
            'ql.bb.spawn-near-player "Ancient Wolf" -1 50',
            'ql.bb.spawn-near-player "Ancient Wolf" 25 nan',
        ):
            with self.subTest(command=command):
                self.assertIsNone(rcon.QL_COMMAND_RE.fullmatch(command))

    def test_near_player_schedule_commands_are_narrowly_allowlisted(self):
        for command in (
            "ql.bb.near-schedule.status",
            "ql.bb.near-schedule.disable",
            "ql.bb.near-schedule.set-random 60 25 120",
            'ql.bb.near-schedule.set-selected "Ancient Wolf" 45 25 120',
        ):
            with self.subTest(command=command):
                self.assertIsNotNone(rcon.QL_COMMAND_RE.fullmatch(command))
        for command in (
            "ql.bb.near-schedule.set-random -1 25 120",
            "ql.bb.near-schedule.set-random 60 nan 120",
            'ql.bb.near-schedule.set-selected "bad\\name" 60 25 120',
            "ql.bb.near-schedule.disable;shutdown",
        ):
            with self.subTest(command=command):
                self.assertIsNone(rcon.QL_COMMAND_RE.fullmatch(command))
