import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase
from django.template import Context, Template

from app.questlog_web import quest_control_bloodyboss as bb


def _boss(**overrides):
    value = {
        "name": "Ancient Wolf",
        "nameHash": "wolf-1",
        "AssetName": "CHAR_Wolf_VBlood",
        "Hour": "20:00",
        "HourDespawn": "",
        "PrefabGUID": -1905691330,
        "level": 80,
        "multiplier": 2,
        "items": [],
        "bossSpawn": False,
        "Lifetime": 1800,
        "x": 100.5,
        "y": 5,
        "z": -200.5,
        "unitStats": {key: 0 for key in bb.UNIT_STAT_KEYS},
        "Mechanics": [],
        "AbilitySwaps": {},
    }
    value.update(overrides)
    return value


class BloodyBossValidationTests(SimpleTestCase):
    def test_normalize_bosses_generates_runtime_defaults(self):
        bosses, encoded = bb.normalize_bosses([_boss()])

        self.assertEqual(bosses[0]["name"], "Ancient Wolf")
        self.assertFalse(bosses[0]["bossSpawn"])
        self.assertEqual(bosses[0]["CurrentDifficultyMultiplier"], 1.0)
        self.assertEqual(bosses[0]["LastSpawn"], "0001-01-01T00:00:00")
        self.assertEqual(json.loads(encoded)[0]["PrefabGUID"], -1905691330)
        self.assertIsNone(bosses[0]["unitStats"])

    def test_all_zero_existing_stats_are_regenerated(self):
        bosses, _encoded = bb.normalize_bosses([_boss()], [_boss()])

        self.assertIsNone(bosses[0]["unitStats"])

    def test_runtime_state_and_generated_stats_are_preserved(self):
        current = _boss(
            bossSpawn=True,
            ConsecutiveSpawns=4,
            unitStats={**{key: 0 for key in bb.UNIT_STAT_KEYS}, "PhysicalPower": 75},
        )

        bosses, _encoded = bb.normalize_bosses([_boss()], [current])

        self.assertTrue(bosses[0]["bossSpawn"])
        self.assertEqual(bosses[0]["ConsecutiveSpawns"], 4)
        self.assertEqual(bosses[0]["unitStats"]["PhysicalPower"], 75)

    def test_cannot_remove_an_active_encounter(self):
        with self.assertRaisesRegex(bb.BloodyBossError, "Despawn active"):
            bb.normalize_bosses([], [_boss(bossSpawn=True)])

    def test_duplicate_names_are_rejected_case_insensitively(self):
        with self.assertRaisesRegex(bb.BloodyBossError, "duplicated"):
            bb.normalize_bosses([
                _boss(name="Ancient Wolf", nameHash="one"),
                _boss(name="ancient wolf", nameHash="two"),
            ])

    def test_invalid_schedule_and_reward_chance_are_rejected(self):
        with self.assertRaisesRegex(bb.BloodyBossError, "HH:MM"):
            bb.normalize_bosses([_boss(Hour="25:00")])
        with self.assertRaisesRegex(bb.BloodyBossError, "cannot exceed 100"):
            bb.normalize_bosses([_boss(items=[{
                "name": "Shard", "ItemID": 1, "Stack": 1,
                "Chance": 101, "Color": "#daa520",
            }])])

    def test_integer_fields_do_not_silently_truncate_decimals(self):
        for boss, field in (
            (_boss(multiplier=1.5), "health multiplier"),
            (_boss(unitStats={"FireResistance": 1.5}), "FireResistance"),
            (_boss(unitStats={"CCReduction": 1.5}), "CCReduction"),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(
                bb.BloodyBossError, "whole number"
            ):
                bb.normalize_bosses([boss])

    def test_location_catalog_is_validated(self):
        payload = json.dumps({
            "schemaVersion": 1,
            "generatedUtc": "2026-08-28T20:00:00Z",
            "scannedSpawnRegions": 12,
            "scannedSpawnPoints": 345,
            "scanDiagnostics": {
                "spawnPointBuffers": 14,
                "rawSpawnPoints": 400,
                "uniqueSpawnPoints": 345,
                "rejectedProtectedArea": 8,
                "selectedLocations": 1,
            },
            "locations": [{
                "id": "abcdef1234567890",
                "region": "Dunley Farmlands",
                "x": -100.5,
                "y": 2.5,
                "z": 300.5,
                "score": 91,
                "grade": "A",
                "arenaRadius": 42,
                "nearbySpawnPoints": 14,
                "elevationSpread": 1.2,
                "nearestProtectedDistance": 250,
                "source": "game-authored spawn region",
                "adminApproved": False,
            }],
        }).encode()

        catalog = bb.parse_location_catalog(payload)

        self.assertEqual(catalog["locations"][0]["grade"], "A")
        self.assertEqual(catalog["scanned_spawn_points"], 345)
        self.assertEqual(catalog["scan_diagnostics"]["spawn_point_buffers"], 14)
        self.assertEqual(catalog["scan_diagnostics"]["rejected_protected_area"], 8)

    def test_location_catalog_rejects_duplicate_or_injected_ids(self):
        base = {
            "region": "Farbane Woods", "x": 1, "y": 2, "z": 3,
            "score": 80, "grade": "B", "arenaRadius": 30,
            "nearbySpawnPoints": 5, "elevationSpread": 1,
            "nearestProtectedDistance": 200,
        }
        for identifiers in (["bad id"], ["abcdef1234567890", "abcdef1234567890"]):
            payload = json.dumps({
                "schemaVersion": 1,
                "locations": [{**base, "id": value} for value in identifiers],
            }).encode()
            with self.subTest(identifiers=identifiers), self.assertRaisesRegex(
                bb.BloodyBossError, "invalid identifier"
            ):
                bb.parse_location_catalog(payload)

    def test_bepinex_log_tail_is_sanitized_and_bounded(self):
        payload = (
            "\x1b[31m[Error : BloodyBoss] bad wolf\x1b[0m\n" +
            "\n".join(f"[Info : ql] line {index}" for index in range(220)) +
            "\nunsafe\x00control"
        ).encode()

        result = bb.parse_bepinex_log(payload)

        self.assertEqual(len(result["lines"]), bb.MAX_LOG_LINES)
        self.assertTrue(result["truncated"])
        self.assertNotIn("\x1b", "\n".join(result["lines"]))
        self.assertNotIn("\x00", "\n".join(result["lines"]))


class BloodyBossConfigTests(SimpleTestCase):
    def test_config_update_preserves_comments_and_unknown_settings(self):
        source = """## Keep this comment
[Main]
Enabled = true
UnknownSetting = keep-me

[Dynamic Scaling]
Enable = false
"""
        values = dict(bb.DEFAULT_CONFIG)
        values["Main.Enabled"] = False
        values["Dynamic Scaling.Enable"] = True

        updated, parsed = bb.update_config_text(source, values)

        self.assertIn("## Keep this comment", updated)
        self.assertIn("UnknownSetting = keep-me", updated)
        self.assertIn("Enabled = false", updated)
        self.assertTrue(parsed["Dynamic Scaling.Enable"])

    def test_out_of_range_scaling_is_rejected(self):
        values = dict(bb.DEFAULT_CONFIG)
        values["Dynamic Scaling.HealthPerPlayer"] = 9
        with self.assertRaisesRegex(bb.BloodyBossError, "cannot exceed"):
            bb.update_config_text("", values)

    def test_spawn_announcement_requires_name_time_and_one_line(self):
        values = dict(bb.DEFAULT_CONFIG)
        for message in (
            "A boss has appeared for #time# minutes.",
            "#worldbossname# appeared without a timer.",
            "#worldbossname# has #time# minutes.\nshutdown",
        ):
            values["Main.SpawnMessageBossTemplate"] = message
            with self.subTest(message=message), self.assertRaises(
                bb.BloodyBossError
            ):
                bb.update_config_text("", values)

    def test_spawn_announcement_preserves_explicit_minutes(self):
        source = "[Main]\nSpawnMessageBossTemplate = old #worldbossname# #time#\n"
        values = dict(bb.DEFAULT_CONFIG)

        updated, parsed = bb.update_config_text(source, values)

        self.assertIn("#time# minutes", updated)
        self.assertIn("#time# minutes", parsed["Main.SpawnMessageBossTemplate"])


class BloodyBossTemplateTests(SimpleTestCase):
    def test_embedded_workshop_renders_for_real_instance_style_slug(self):
        template = Template(
            "{% include 'questlog_web/partials/quest_control_bloodyboss.html' "
            "with bloodyboss_embedded=True %}"
        )

        html = template.render(Context({
            "bot": {
                "slug": "VRising-VQuest01",
                "name": "Heroes of Vardoran",
                "game": "V Rising",
            },
        }))

        self.assertIn("BloodyBoss Encounter Workshop", html)
        self.assertIn("Browse Safe Locations", html)
        self.assertIn("Scan Live Map", html)
        self.assertIn("Fight Timer (minutes)", html)
        self.assertIn("Player death does not end the encounter", html)
        self.assertIn("How encounter phases work", html)
        self.assertIn("Spawn Near a Random Online Player", html)
        self.assertIn("Recurring Near-Player Schedule", html)
        self.assertLess(
            html.index("Browse Safe Locations"),
            html.index('id="VRising-VQuest01-bb-form"'),
        )
        self.assertIn('id="VRising-VQuest01-bb-loading"', html)
        self.assertNotIn('id="tab-content-VRising-VQuest01-encounters"', html)

    def test_game_admin_describes_vamp_as_a_runtime_framework(self):
        template_path = Path(__file__).resolve().parents[1] / "templates/questlog_web/admin_quest_control.html"
        html = template_path.read_text(encoding="utf-8")

        self.assertIn("VAMP Framework", html)
        self.assertIn("It is a framework", html)
        self.assertNotIn("available after VAMP mod is installed", html)


class BloodyBossViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(id=7, is_admin=True, is_mod=True, is_banned=False)

    def test_live_command_rejects_console_injection(self):
        from app.questlog_web.views_quest_control_bloodyboss import _live_command

        for name in ('bad"name', "bad\\name", "bad\nshutdown"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(bb.BloodyBossError, "valid encounter name"):
                    _live_command("spawn", name)

    def test_near_player_command_validates_and_serializes_distances(self):
        from app.questlog_web.views_quest_control_bloodyboss import _live_command

        self.assertEqual(
            _live_command("near-player", "Ancient Wolf", 25, 50),
            'ql.bb.spawn-near-player "Ancient Wolf" 25 50',
        )
        for minimum, maximum in ((0, 50), (25, 29), (25, 121), ("nan", 50)):
            with self.subTest(minimum=minimum, maximum=maximum), self.assertRaises(
                bb.BloodyBossError
            ):
                _live_command("near-player", "Ancient Wolf", minimum, maximum)

    def test_near_player_schedule_commands_validate_and_serialize(self):
        from app.questlog_web.views_quest_control_bloodyboss import _live_command

        self.assertEqual(
            _live_command("schedule-status", None),
            "ql.bb.near-schedule.status",
        )
        self.assertEqual(
            _live_command("schedule-disable", None),
            "ql.bb.near-schedule.disable",
        )
        self.assertEqual(
            _live_command("schedule-random", None, 25, 120, 60),
            "ql.bb.near-schedule.set-random 60 25 120",
        )
        self.assertEqual(
            _live_command("schedule-selected", "Ancient Wolf", 25, 120, 45),
            'ql.bb.near-schedule.set-selected "Ancient Wolf" 45 25 120',
        )
        for interval in (0, 1441, 1.5, "nan"):
            with self.subTest(interval=interval), self.assertRaises(
                bb.BloodyBossError
            ):
                _live_command("schedule-random", None, 25, 120, interval)

    def test_location_command_is_strictly_allowlisted(self):
        from app.questlog_web.views_quest_control_bloodyboss import _location_command

        self.assertEqual(_location_command("scan", None), "ql.loc.scan")
        self.assertEqual(
            _location_command("validate", "abcdef1234567890"),
            "ql.loc.validate abcdef1234567890",
        )
        for identifier in ("bad id", "abc;shutdown", "abc\nshutdown", "short"):
            with self.subTest(identifier=identifier), self.assertRaisesRegex(
                bb.BloodyBossError, "valid encounter-location"
            ):
                _location_command("validate", identifier)

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    def test_action_requires_json_object(self, get_web_user):
        from app.questlog_web.views_quest_control_bloodyboss import api_quest_control_bloodyboss_action

        get_web_user.return_value = self.user
        request = self.factory.post(
            "/api/admin/quest-control/bloodyboss/action/",
            data=json.dumps(["save_encounters"]),
            content_type="application/json",
        )

        response = api_quest_control_bloodyboss_action(request)

        self.assertEqual(response.status_code, 400)

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss._is_vrising_instance", return_value=True)
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss.load_workspace")
    def test_workspace_endpoint(self, load_workspace, _is_vrising, get_web_user):
        from app.questlog_web.views_quest_control_bloodyboss import api_quest_control_bloodyboss

        get_web_user.return_value = self.user
        load_workspace.return_value = {
            "encounters": [], "revision": "abc", "config": {},
            "config_revision": "def", "vbloods": [], "paths": {},
        }
        request = self.factory.get("/api/admin/quest-control/bloodyboss/", {"bot": "VRising-VQuest01"})

        response = api_quest_control_bloodyboss(request)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["ok"])

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss._is_vrising_instance", return_value=True)
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss.load_bepinex_log")
    def test_bepinex_log_endpoint(self, load_log, _is_vrising, get_web_user):
        from app.questlog_web.views_quest_control_bloodyboss import api_quest_control_bepinex_log

        get_web_user.return_value = self.user
        load_log.return_value = {
            "path": "BepInEx/LogOutput.log",
            "lines": ["[Warning: BloodyBoss] test"],
            "truncated": False,
            "message": "Loaded 1 recent BepInEx log lines.",
        }
        request = self.factory.get(
            "/api/admin/quest-control/bloodyboss/log/",
            {"bot": "VRising-VQuest01"},
        )

        response = api_quest_control_bepinex_log(request)
        data = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["lines"], ["[Warning: BloodyBoss] test"])

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss._is_vrising_instance", return_value=True)
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss.log_admin_action")
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss.vrising_rcon_configured", return_value=False)
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss._restart_is_required", return_value=False)
    @mock.patch("app.questlog_web.views_quest_control_bloodyboss.save_encounters")
    def test_save_endpoint(self, save_encounters, _restart_pending, _rcon_configured, _log, _is_vrising, get_web_user):
        from app.questlog_web.views_quest_control_bloodyboss import api_quest_control_bloodyboss_action

        get_web_user.return_value = self.user
        save_encounters.return_value = {
            "encounters": [_boss()], "revision": "new", "restart_required": True,
        }
        request = self.factory.post(
            "/api/admin/quest-control/bloodyboss/action/",
            data=json.dumps({
                "bot": "VRising-VQuest01", "action": "save_encounters",
                "encounters": [_boss()], "revision": "old",
            }),
            content_type="application/json",
        )

        response = api_quest_control_bloodyboss_action(request)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["restart_required"])

class QuestControlProviderErrorTests(SimpleTestCase):
    def test_amp_read_uses_operation_message(self):
        from app.admin_operations.quest_control_mods import ModManagerError
        with mock.patch.object(bb, '_load_bepinex_log', side_effect=ModManagerError('Private upstream details')):
            with self.assertRaises(bb.BloodyBossError) as failure:
                bb.load_bepinex_log('fixture')
        self.assertEqual(failure.exception.public_message, 'AMP could not load the BepInEx log.')

    def test_rcon_failure_keeps_upstream_diagnostics_private(self):
        from app.admin_operations import quest_control_rcon as rcon
        with mock.patch.object(rcon, '_execute_ql_via_amp', return_value={
            'ok': False, 'error': 'Private upstream details',
        }):
            with self.assertRaises(rcon.RconError) as failure:
                rcon.execute_ql('fixture', 'ql.bb.reload')
        self.assertEqual(failure.exception.public_message, 'The ql command failed.')
