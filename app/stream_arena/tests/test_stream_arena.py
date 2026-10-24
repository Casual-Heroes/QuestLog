import json
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.stream_arena import (
    ENCOUNTER_CATALOG,
    HORROR_ACTION_CATALOG,
    ITEM_CATALOG,
    STREAM_REWARD_CATALOG,
    StreamArenaValidationError,
    command_arena_mode,
    deterministic_combat_result,
    encounter_reward_plan,
    normalize_meld_command,
    parse_stream_command,
    validate_action_mode,
)
from app.questlog_web.stream_arena_engine import (
    apply_chat_damage_scaling,
    build_event_plan,
    choose_automated_encounter_key,
    choose_encounter_key,
    cooldown_command_filter,
    cooldown_remaining,
    defense_outcome,
    scaled_encounter_hp,
    telegraph_delay,
)
from app.questlog_web.stream_arena_chaos import (
    CHAOS_WHEEL_CATALOG,
    DIRECT_SUPPORT_MULTIPLIER,
    _require_active_chaos_mode,
    calculate_chaos_points,
    chaos_snapshot,
    choose_chaos_wheel_outcome,
    normalize_chaos_threshold,
)
from app.questlog_web.stream_arena_eventsub import (
    StreamArenaSubscriptionError,
    create_chat_message_subscription,
)
from app.questlog_web.stream_arena_schema import DDL
from app.questlog_web.stream_arena_scene import (
    build_command_ingest_token,
    build_scene_bridge_token,
    verify_command_ingest_token,
    verify_scene_bridge_token,
)
from app.questlog_web.stream_arena_rewards import bounded_stream_reward
from app.questlog_web.stream_arena_twitch import (
    TwitchEventSubError,
    normalize_twitch_chat_notification,
    resolve_twitch_web_user_id,
    verify_eventsub_request,
)
from app.questlog_web.stream_arena_youtube import (
    YouTubeArenaWorker,
    normalize_youtube_chat_message,
    normalize_youtube_support_event,
    youtube_quota_reset_wait,
    youtube_transient_backoff,
)
from app.services.youtube_service import (
    YouTubeAPIError,
    classify_youtube_api_failure,
)
from app.questlog_web.views_stream_arena import (
    _advance_overlay_clock_if_due,
    _event_success,
    _verified_action_row,
    _with_overlay_headers,
    api_stream_arena_command,
    api_stream_arena_events,
    api_stream_arena_twitch_eventsub,
)
from app.questlog_web.views_stream_arena_site import (
    _button_identity,
    _questlink_connection_status,
    _safe_questlink_receipt_error,
)


class StreamArenaDomainTests(SimpleTestCase):
    def test_command_ingest_token_is_scoped_and_revocable(self):
        token = build_command_ingest_token("session-a", 3)
        self.assertEqual(
            verify_command_ingest_token(token, "session-a", 3)["scope"],
            "command-ingest",
        )
        with self.assertRaises(StreamArenaValidationError):
            verify_command_ingest_token(token, "session-b", 3)
        with self.assertRaises(StreamArenaValidationError):
            verify_command_ingest_token(token, "session-a", 4)

    def test_connection_status_exposes_the_latest_fps_breaker_failure(self):
        device_result = MagicMock()
        device_result.mappings.return_value.first.return_value = {
            "id": 9,
            "device_id": "windows-00112233445566778899aabbccddeeff",
            "last_seen_at": 1000,
            "last_runtime_at": 1000,
            "last_runtime_mode": "live",
            "last_game_build": "25478144",
            "last_adapter_version": "native-last-stand-1",
            "last_verified_capabilities_json": "[]",
        }
        latest_result = MagicMock()
        latest_result.mappings.return_value.first.return_value = {
            "capability_id": "ms2.heavy_feet",
            "status": "rejected",
            "last_receipt_error": None,
            "completed_at": 999,
            "result_code": "execution_failed",
            "receipt_json": json.dumps({
                "result": {"error": "performance_budget_exceeded"},
            }),
        }
        db = MagicMock()
        db.execute.side_effect = [device_result, latest_result]
        status = _questlink_connection_status(db, 42, 1005)
        self.assertTrue(status["connected"])
        self.assertEqual(status["available_capabilities"], [])
        self.assertEqual(status["latest_action"], {
            "capability_id": "ms2.heavy_feet",
            "status": "rejected",
            "result_code": "execution_failed",
            "error": "performance_budget_exceeded",
            "seconds_since": 6,
        })

    def test_event_feed_keeps_canonical_and_meld_compatibility_envelopes(self):
        request = RequestFactory().get(
            "/api/stream/v1/sessions/test/events/",
            HTTP_ORIGIN="https://elements.meldstudio.co",
        )
        response = _event_success(request, {
            "events": [{"cursor": 551}],
            "next_cursor": 551,
        })
        payload = json.loads(response.content)
        self.assertEqual(payload["data"]["next_cursor"], 551)
        self.assertEqual(payload["next_cursor"], 551)
        self.assertEqual(payload["events"], payload["data"]["events"])
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "https://elements.meldstudio.co",
        )

    def test_questlink_receipt_error_display_is_strictly_allowlisted(self):
        self.assertEqual(
            _safe_questlink_receipt_error(json.dumps({
                "result": {"error": "performance_budget_exceeded"},
            })),
            "performance_budget_exceeded",
        )
        for unsafe in (
            "C:\\Users\\Ryven\\secret.txt",
            "Traceback: arbitrary exception text",
            "native_shell_eject_rejected; rm -rf /",
        ):
            with self.subTest(unsafe=unsafe):
                self.assertEqual(
                    _safe_questlink_receipt_error({"result": {"error": unsafe}}),
                    "",
                )

    def _payload(self, **updates):
        payload = {
            "platform": "TWITCH",
            "platform_user_id": "18492048",
            "sender_upid": "18492048;TWITCH",
            "streamer_upid": "9001;TWITCH",
            "display_name": "Knight_Ryven",
            "message_id": "meta_18392183912",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "command": "!attack",
        }
        payload.update(updates)
        return payload

    def test_normalizes_meld_identity_and_command(self):
        event = normalize_meld_command(self._payload(command="!SLASH"))
        self.assertEqual(event["event_id"], "twitch:meta_18392183912")
        self.assertEqual(event["platform"], "twitch")
        self.assertEqual(event["platform_user_id"], "18492048")
        self.assertEqual(event["command"], "attack")

    def test_rejects_client_authored_combat_or_rewards(self):
        for field in ("damage", "hero_points_awarded", "participants", "victory"):
            with self.subTest(field=field):
                with self.assertRaises(StreamArenaValidationError) as raised:
                    normalize_meld_command(self._payload(**{field: 999}))
                self.assertEqual(raised.exception.code, "authoritative_values_not_accepted")

    def test_rejects_upid_that_does_not_match_native_identity(self):
        with self.assertRaises(StreamArenaValidationError) as raised:
            normalize_meld_command(self._payload(sender_upid="777;TWITCH"))
        self.assertEqual(raised.exception.code, "identity_mismatch")

    def test_only_twitch_is_enabled_initially(self):
        event = normalize_meld_command(self._payload(
            platform="YOUTUBE",
            platform_user_id="UC1234567890123456789012",
            sender_upid="UC1234567890123456789012;YOUTUBE",
        ))
        self.assertEqual(event["platform"], "youtube")

    def test_preview_identifiers_are_rejected_by_default(self):
        with self.assertRaises(StreamArenaValidationError) as raised:
            normalize_meld_command(self._payload(
                platform_user_id="TEST_USER",
                sender_upid="TEST_USER;TWITCH",
                message_id=None,
            ))
        self.assertEqual(raised.exception.code, "invalid_platform_user_id")

    def test_non_rewarding_preview_gets_stable_synthetic_event_id(self):
        payload = self._payload(
            platform_user_id="TEST_USER",
            sender_upid="TEST_USER;TWITCH",
            streamer_upid="SYSTEM_USER;TWITCH",
            message_id=None,
            display_name="RyvenBrodragon",
            command="!qlping",
        )
        first = normalize_meld_command(payload, allow_test_identifiers=True)
        second = normalize_meld_command(payload, allow_test_identifiers=True)
        self.assertTrue(first["is_test_event"])
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertTrue(first["event_id"].startswith("twitch:preview-"))

    def test_combat_roll_is_stable_and_server_calculated(self):
        first = deterministic_combat_result(
            "secret", 42, "twitch:message-1", "attack", weapon_power=8
        )
        second = deterministic_combat_result(
            "secret", 42, "twitch:message-1", "attack", weapon_power=8
        )
        self.assertEqual(first, second)
        self.assertGreaterEqual(first["damage"], 11)
        self.assertLessEqual(first["damage"], 19)

    def test_broadcaster_spawn_command_keeps_only_safe_argument(self):
        command, argument = parse_stream_command("!spawn er_radahn")
        self.assertEqual(command, "spawn")
        self.assertEqual(argument, "er_radahn")
        command, argument = parse_stream_command("!spawn radahn\x00\n")
        self.assertEqual((command, argument), ("spawn", "radahn"))

    def test_scene_specific_commands_resolve_to_one_mode(self):
        self.assertEqual(command_arena_mode("attack", "souls"), "souls")
        self.assertEqual(command_arena_mode("scare", "horror"), "horror")
        self.assertEqual(command_arena_mode("points", "horror"), "horror")

    def test_scene_lock_rejects_souls_action_during_horror(self):
        with self.assertRaises(StreamArenaValidationError) as raised:
            validate_action_mode("attack", "horror", requested_mode="souls")
        self.assertEqual(
            raised.exception.code, "action_unavailable_in_current_mode"
        )
        self.assertEqual(raised.exception.details["active_mode"], "horror")
        self.assertEqual(raised.exception.details["action_mode"], "souls")

    def test_scene_lock_rejects_horror_action_during_souls(self):
        with self.assertRaises(StreamArenaValidationError) as raised:
            validate_action_mode("ritual", "souls", requested_mode="horror")
        self.assertEqual(
            raised.exception.code, "action_unavailable_in_current_mode"
        )

    def test_horror_chat_commands_are_recognized_for_mode_gating(self):
        for raw, expected in (
            ("!scare", "scare"), ("!hunt", "hunt"),
            ("!ritual", "ritual"), ("!sanity", "sanity"),
            ("!flashlight", "flashlight"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(parse_stream_command(raw), (expected, ""))

    def test_chaos_support_multiplier_is_double(self):
        self.assertEqual(calculate_chaos_points(50, DIRECT_SUPPORT_MULTIPLIER), 100)

    def test_chaos_goal_has_no_product_ceiling(self):
        self.assertEqual(normalize_chaos_threshold("5000000000"), 5_000_000_000)
        with self.assertRaisesRegex(ValueError, "at least 1"):
            normalize_chaos_threshold("0")

    def test_chaos_snapshot_keeps_modes_separate(self):
        snapshot = chaos_snapshot([{
            "mode": "souls", "current_points": 125, "threshold_points": 500,
            "cycle": 2, "status": "building", "version": 4,
            "triggered_at": None,
        }])
        self.assertEqual(snapshot["souls"]["progress_percent"], 25.0)
        self.assertEqual(snapshot["souls"]["threshold_points_text"], "500")
        self.assertEqual(snapshot["souls"]["cycle"], 2)
        self.assertEqual(snapshot["horror"]["current_points"], 0)
        self.assertEqual(snapshot["horror"]["progress_percent"], 0.0)

    def test_chaos_snapshot_includes_only_the_matching_ready_wheel(self):
        snapshot = chaos_snapshot([], [{
            "public_id": "spin-one", "mode": "horror", "cycle": 2,
            "outcome_key": "lights_out", "outcome_label": "Lights Out",
            "effect_json": '{"duration_seconds":60}', "status": "ready",
            "created_at": 10,
        }])
        self.assertEqual(snapshot["horror"]["wheel"]["outcome_key"], "lights_out")
        self.assertEqual(
            snapshot["horror"]["wheel"]["effect"]["duration_seconds"], 60
        )
        self.assertIsNone(snapshot["souls"]["wheel"])

    def test_wheel_outcomes_are_deterministic_and_mode_specific(self):
        souls = choose_chaos_wheel_outcome("souls", 7, 2, "event-one")
        self.assertEqual(
            souls, choose_chaos_wheel_outcome("souls", 7, 2, "event-one")
        )
        souls_keys = {row["key"] for row in CHAOS_WHEEL_CATALOG["souls"]}
        horror_keys = {row["key"] for row in CHAOS_WHEEL_CATALOG["horror"]}
        self.assertIn(souls["key"], souls_keys)
        self.assertFalse(souls_keys & horror_keys)

    def test_horror_actions_have_cost_cooldown_and_chaos_weight(self):
        self.assertEqual(set(HORROR_ACTION_CATALOG), {
            "sanity", "scare", "ritual", "hunt", "flashlight", "scream",
            "footstep", "heartbeat", "whisper", "crow", "roar", "laugh",
        })
        capability_ids = set()
        for action in HORROR_ACTION_CATALOG.values():
            self.assertTrue(action["capability_id"].startswith("horror."))
            capability_ids.add(action["capability_id"])
            self.assertIn(action["category"], {"scare", "sound", "visual", "sequence"})
            self.assertTrue(action["description"])
            self.assertTrue(action["icon"].startswith("fa-"))
            self.assertTrue(action["renderer_targets"])
            self.assertTrue(set(action["renderer_targets"]) <= {
                "invocations", "curses", "jumpscares", "banner", "relics",
            })
            self.assertGreater(action["cost"], 0)
            self.assertGreater(action["cooldown_seconds"], 0)
            self.assertGreater(action["chaos_points"], 0)
        self.assertEqual(len(capability_ids), len(HORROR_ACTION_CATALOG))

    def test_chaos_mutation_rechecks_the_locked_active_scene(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = {
            "active_mode": "horror",
        }
        self.assertEqual(_require_active_chaos_mode(db, 7, "horror"), "horror")
        self.assertIn("FOR UPDATE", str(db.execute.call_args.args[0]))

    def test_chaos_mutation_rejects_a_scene_switch_race(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = {
            "active_mode": "horror",
        }
        with self.assertRaises(StreamArenaValidationError) as raised:
            _require_active_chaos_mode(db, 7, "souls")
        self.assertEqual(
            raised.exception.code, "action_unavailable_in_current_mode"
        )

    def test_scene_bridge_token_is_scoped_to_session_mode_and_version(self):
        token = build_scene_bridge_token("session-one", "souls", 3)
        self.assertEqual(
            verify_scene_bridge_token(token, "session-one", "souls", 3)["mode"],
            "souls",
        )
        for session_id, mode, version in (
            ("session-two", "souls", 3),
            ("session-one", "horror", 3),
            ("session-one", "souls", 4),
        ):
            with self.subTest(session_id=session_id, mode=mode, version=version):
                with self.assertRaises(StreamArenaValidationError):
                    verify_scene_bridge_token(token, session_id, mode, version)

    def test_scene_bridge_token_rejects_tampering(self):
        token = build_scene_bridge_token("session-one", "horror", 1)
        with self.assertRaises(StreamArenaValidationError) as raised:
            verify_scene_bridge_token(token + "x", "session-one", "horror", 1)
        self.assertEqual(raised.exception.code, "invalid_scene_bridge_token")

    def test_encounter_choice_is_stable_and_honors_catalog_key(self):
        self.assertEqual(
            choose_encounter_key("secret", 1, "event", "er_radahn"),
            "er_radahn",
        )

    def test_automated_encounter_choice_honors_pool_filters(self):
        game = ENCOUNTER_CATALOG["er_soldier"]["game"]
        chosen = choose_automated_encounter_key(
            "secret", 7, 12345, encounter_type="boss", game_filter=game
        )
        self.assertIsNotNone(chosen)
        self.assertTrue(ENCOUNTER_CATALOG[chosen]["is_boss"])
        self.assertEqual(ENCOUNTER_CATALOG[chosen]["game"], game)

    def test_automated_encounter_choice_avoids_immediate_repeat(self):
        first = choose_automated_encounter_key("secret", 7, 12345)
        second = choose_automated_encounter_key(
            "secret", 7, 12345, last_encounter_key=first
        )
        self.assertNotEqual(first, second)

    def test_canonical_roster_has_exact_target_shape(self):
        enemies = [item for item in ENCOUNTER_CATALOG.values() if not item["is_boss"]]
        bosses = [item for item in ENCOUNTER_CATALOG.values() if item["is_boss"]]
        games = {item["game"] for item in ENCOUNTER_CATALOG.values()}
        self.assertEqual(len(ENCOUNTER_CATALOG), 70)
        self.assertEqual(len(enemies), 50)
        self.assertEqual(len(bosses), 20)
        self.assertEqual(len(games), 11)
        self.assertTrue(all(item["max_hp"] > 0 for item in ENCOUNTER_CATALOG.values()))
        self.assertTrue(all(item["duration_seconds"] >= 30 for item in ENCOUNTER_CATALOG.values()))

    def test_revised_authoritative_balance_is_loaded_exactly(self):
        self.assertEqual(ENCOUNTER_CATALOG["er_soldier"]["max_hp"], 25)
        self.assertEqual(ENCOUNTER_CATALOG["er_soldier"]["duration_seconds"], 90)
        self.assertEqual(ENCOUNTER_CATALOG["er_radahn"]["max_hp"], 180)
        self.assertEqual(ENCOUNTER_CATALOG["er_radahn"]["duration_seconds"], 180)
        self.assertEqual(ENCOUNTER_CATALOG["er_malenia"]["hero_point_pool"], 450)
        self.assertEqual(ENCOUNTER_CATALOG["er_malenia"]["chat_damage_multiplier"], 1.8)

    def test_chat_damage_uses_catalog_multiplier_with_half_up_rounding(self):
        self.assertEqual(apply_chat_damage_scaling(10, 1.0), 10)
        self.assertEqual(apply_chat_damage_scaling(10, 1.75), 18)
        self.assertEqual(apply_chat_damage_scaling(5, 1.1), 6)
        self.assertEqual(apply_chat_damage_scaling(0, 1.8), 0)
        self.assertEqual(
            choose_encounter_key("secret", 1, "event"),
            choose_encounter_key("secret", 1, "event"),
        )

    def test_shared_combat_cooldown_uses_previous_action(self):
        self.assertEqual(cooldown_remaining("cast", 103, 100), 2)
        self.assertEqual(cooldown_remaining("attack", 103, 100), 0)

    def test_dodge_has_a_separate_cooldown_lane(self):
        self.assertEqual(cooldown_command_filter("dodge"), ("dodge",))
        self.assertEqual(cooldown_command_filter("attack"), ("attack", "cast"))
        self.assertEqual(cooldown_command_filter("cast"), ("attack", "cast"))

    def test_telegraph_schedule_is_stable_and_bounded(self):
        first = telegraph_delay("secret", 42, 1)
        self.assertEqual(first, telegraph_delay("secret", 42, 1))
        self.assertGreaterEqual(first, 12)
        self.assertLessEqual(first, 20)

    def test_join_aliases_are_supported(self):
        for command in ("!join", "!j", "!revive"):
            self.assertEqual(parse_stream_command(command), ("join", ""))

    def test_hero_point_commands_use_the_balance_action(self):
        for command in ("!points", "!heropoints", "!runes"):
            self.assertEqual(parse_stream_command(command), ("points", ""))

    def test_talismans_are_real_purchasable_loadout_items(self):
        talismans = [item for item in ITEM_CATALOG.values() if item["type"] == "talisman"]
        self.assertGreaterEqual(len(talismans), 4)
        self.assertTrue(any(item["cost"] > 0 and item["power"] > 0 for item in talismans))

    def test_stream_rewards_are_affordable_cosmetic_effects(self):
        self.assertEqual(len(STREAM_REWARD_CATALOG), 12)
        self.assertEqual(len({reward["effect"] for reward in STREAM_REWARD_CATALOG.values()}), 12)
        self.assertEqual(len({reward["invocation_verb"] for reward in STREAM_REWARD_CATALOG.values()}), 12)
        for reward in STREAM_REWARD_CATALOG.values():
            self.assertGreaterEqual(reward["cost"], 20)
            self.assertLessEqual(reward["cost"], 125)
            self.assertGreaterEqual(reward["cooldown_seconds"], 45)
            self.assertIn(reward["rarity"], {"Rare", "Epic", "Legendary", "Mythic", "Relic"})
            self.assertTrue(reward["tagline"])
            self.assertTrue(reward["sound_cue"])
            self.assertTrue(reward["invocation_verb"])
            self.assertNotIn("power", reward)
            self.assertNotIn("damage", reward)

    def test_regular_encounter_health_scales_with_unique_party_size(self):
        self.assertEqual(scaled_encounter_hp(30, 1, is_boss=False), 30)
        self.assertEqual(scaled_encounter_hp(30, 2, is_boss=False), 50)
        self.assertEqual(scaled_encounter_hp(30, 3, is_boss=False), 69)

    def test_boss_health_scales_more_aggressively(self):
        self.assertEqual(scaled_encounter_hp(240, 1, is_boss=True), 240)
        self.assertEqual(scaled_encounter_hp(240, 2, is_boss=True), 432)
        self.assertEqual(scaled_encounter_hp(240, 3, is_boss=True), 624)

    def test_party_scaling_is_capped_against_join_floods(self):
        self.assertEqual(
            scaled_encounter_hp(240, 25, is_boss=True),
            scaled_encounter_hp(240, 10_000, is_boss=True),
        )

    def test_event_plans_are_deterministic_and_have_expected_rounds(self):
        for event_key, expected_rounds in (
            ("gauntlet", 4),
            ("boss_rush", 4),
            ("community_raid", 1),
            ("elite_hunt", 3),
            ("chaos_marathon", 6),
        ):
            with self.subTest(event_key=event_key):
                first = build_event_plan("secret", 7, event_key, "nonce")
                second = build_event_plan("secret", 7, event_key, "nonce")
                self.assertEqual(first, second)
                self.assertEqual(len(first), expected_rounds)
                self.assertEqual(
                    [row["round_number"] for row in first],
                    list(range(1, expected_rounds + 1)),
                )

    def test_raid_honors_a_requested_boss_and_applies_raid_health(self):
        plan = build_event_plan(
            "secret", 7, "community_raid", "nonce", "er_radahn"
        )
        self.assertEqual(plan[0]["encounter_key"], "er_radahn")
        self.assertEqual(plan[0]["hp_multiplier"], 3.0)
        self.assertGreater(plan[0]["duration_multiplier"], 1.0)

    def test_boss_rush_contains_only_unique_bosses(self):
        plan = build_event_plan("secret", 7, "boss_rush", "nonce")
        keys = [row["encounter_key"] for row in plan]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(all(ENCOUNTER_CATALOG[key]["is_boss"] for key in keys))

    def test_defense_progresses_from_reserve_to_felled(self):
        outcome, state = defense_outcome(True, False, True, 1, None, 1)
        self.assertEqual(outcome, "ARMOR_BROKE_RESERVE_EQUIPPED")
        self.assertTrue(state["armor_equipped"])
        self.assertEqual(state["reserve_armor_count"], 0)
        outcome, state = defense_outcome(True, False, state["armor_equipped"], 0, None, 2)
        self.assertEqual(outcome, "ARMOR_SHATTERED")
        self.assertFalse(state["armor_equipped"])
        outcome, state = defense_outcome(True, False, False, 0, None, 3)
        self.assertEqual(outcome, "FELLED")
        self.assertTrue(state["felled"])

    def test_matching_dodge_cycle_prevents_defense_damage(self):
        outcome, state = defense_outcome(True, False, False, 0, 4, 4)
        self.assertEqual(outcome, "DODGED")
        self.assertFalse(state["felled"])

    def test_old_dodge_does_not_protect_a_later_wave(self):
        outcome, state = defense_outcome(True, False, False, 0, 3, 4)
        self.assertEqual(outcome, "FELLED")
        self.assertTrue(state["felled"])

    def test_reward_policy_is_capped_and_has_one_mvp(self):
        rewards = encounter_reward_plan([
            {"viewer_identity_id": 100, "web_user_id": 10, "damage": 30, "dodges": 0},
            {"viewer_identity_id": 101, "web_user_id": 11, "damage": 40, "dodges": 1},
            {"viewer_identity_id": 102, "web_user_id": None, "damage": 50, "dodges": 0},
            {"viewer_identity_id": 103, "web_user_id": 12, "damage": 0, "dodges": 0},
        ], victory=True)
        self.assertEqual(rewards, [
            {"viewer_identity_id": 100, "web_user_id": 10, "hero_points": 3, "is_mvp": False, "status": "ready"},
            {"viewer_identity_id": 101, "web_user_id": 11, "hero_points": 3, "is_mvp": False, "status": "ready"},
            {"viewer_identity_id": 102, "web_user_id": None, "hero_points": 4, "is_mvp": True, "status": "pending_identity"},
        ])

        linked_only = encounter_reward_plan([
            {"viewer_identity_id": 100, "web_user_id": 10, "damage": 30, "dodges": 0},
            {"viewer_identity_id": 101, "web_user_id": 11, "damage": 40, "dodges": 1},
        ], victory=True)
        self.assertEqual(sum(1 for row in linked_only if row["is_mvp"]), 1)
        self.assertEqual(max(row["hero_points"] for row in linked_only), 4)

    def test_failed_encounter_has_no_rewards(self):
        self.assertEqual(encounter_reward_plan([
            {"viewer_identity_id": 100, "web_user_id": 10, "damage": 300, "dodges": 4},
        ], victory=False), [])

    def test_stream_reward_is_bounded_by_encounter_and_daily_caps(self):
        self.assertEqual(bounded_stream_reward(999, 0), 4)
        self.assertEqual(bounded_stream_reward(4, 18), 2)
        self.assertEqual(bounded_stream_reward(4, 20), 0)

    def test_schema_has_action_and_reward_idempotency_constraints(self):
        ddl = "\n".join(DDL)
        self.assertIn("uq_web_stream_action_event", ddl)
        self.assertIn("uq_web_stream_reward_user", ddl)
        self.assertIn("uq_web_stream_twitch_message", ddl)
        self.assertIn("uq_web_stream_youtube_message", ddl)
        self.assertIn("web_stream_youtube_chats", ddl)
        self.assertIn("PRIMARY KEY (web_user_id, award_day)", ddl)
        self.assertIn("rewards_enabled TINYINT(1) NOT NULL DEFAULT 0", ddl)
        self.assertIn("web_stream_telegraphs", ddl)
        self.assertIn("uq_web_stream_telegraph_encounter", ddl)
        self.assertIn("web_stream_party_members", ddl)
        self.assertIn("uq_web_stream_party_member", ddl)
        self.assertIn("web_stream_events", ddl)
        self.assertIn("web_stream_event_rounds", ddl)
        self.assertIn("uq_web_stream_event_round", ddl)
        self.assertIn("web_stream_automation", ddl)
        self.assertIn("idx_web_stream_automation_clock", ddl)
        self.assertIn("web_stream_automation_rules", ddl)
        self.assertIn("idx_web_stream_automation_rule_clock", ddl)
        self.assertIn("equipped_talisman_key", ddl)
        self.assertIn("web_stream_point_adjustments", ddl)
        self.assertIn("uq_web_stream_point_adjustment_public", ddl)
        self.assertIn("web_stream_feedback", ddl)
        self.assertIn("uq_web_stream_feedback_response", ddl)
        self.assertIn("allow_twitch_actions", ddl)
        self.assertIn("allow_youtube_actions", ddl)
        self.assertIn("allow_stream_rewards", ddl)
        self.assertIn("web_stream_reward_redemptions", ddl)
        self.assertIn("uq_web_stream_reward_redemption_request", ddl)
        self.assertEqual(ddl.count("WHERE capability_id='ms2.gloom_guard'"), 3)
        self.assertIn("active_mode VARCHAR(20) NOT NULL DEFAULT 'souls'", ddl)
        self.assertIn("scene_key_version INT NOT NULL DEFAULT 1", ddl)
        self.assertIn("action_mode VARCHAR(20) NOT NULL DEFAULT 'souls'", ddl)
        self.assertIn("web_stream_chaos_meters", ddl)
        self.assertIn("threshold_points BIGINT UNSIGNED", ddl)
        self.assertIn("PRIMARY KEY (session_id, mode)", ddl)
        self.assertIn("web_stream_chaos_events", ddl)
        self.assertIn("uq_web_stream_chaos_source", ddl)
        self.assertIn("web_stream_chaos_spins", ddl)
        self.assertIn("uq_web_stream_chaos_spin_cycle", ddl)
        self.assertIn("web_stream_support_events", ddl)
        self.assertIn("uq_web_stream_support_provider", ddl)

    def test_viewer_buttons_honor_an_allowed_explicit_provider_identity(self):
        user = SimpleNamespace(
            id=42, username="knight", twitch_id="20002",
            twitch_username="KnightLive", youtube_channel_id="UC123",
            youtube_channel_name="KnightTube",
        )
        identity = _button_identity(
            user, ["twitch", "youtube"], requested_platform="youtube"
        )
        self.assertEqual(identity["platform"], "youtube")
        self.assertEqual(identity["platform_user_id"], "UC123")
        self.assertTrue(identity["linked"])

    def test_viewer_buttons_auto_select_the_only_eligible_platform(self):
        user = SimpleNamespace(
            id=42, username="knight", twitch_id="20002",
            twitch_username="KnightLive", youtube_channel_id="UC123",
            youtube_channel_name="KnightTube",
        )
        identity = _button_identity(user, ["twitch"])
        self.assertEqual(identity["platform"], "twitch")

    def test_viewer_buttons_require_an_allowed_linked_stream_account(self):
        user = SimpleNamespace(
            id=42, username="knight", twitch_id=None,
            twitch_username=None, youtube_channel_id=None,
            youtube_channel_name=None,
        )
        self.assertIsNone(_button_identity(user, ["twitch", "youtube"]))

    def test_viewer_buttons_require_a_choice_when_both_are_linked(self):
        user = SimpleNamespace(
            id=42, username="knight", twitch_id="20002",
            twitch_username="KnightLive", youtube_channel_id="UC123",
            youtube_channel_name="KnightTube",
        )
        self.assertIsNone(_button_identity(user, ["twitch", "youtube"]))


class StreamArenaTwitchTests(SimpleTestCase):
    secret = "test-eventsub-secret"
    message_id = "eventsub-delivery-1"
    timestamp = "2026-09-20T20:34:31.382Z"
    now = int(datetime.fromisoformat(
        timestamp.replace("Z", "+00:00")
    ).timestamp())

    def _payload(self, text_value="!attack"):
        return {
            "subscription": {"type": "channel.chat.message"},
            "event": {
                "broadcaster_user_id": "10001",
                "chatter_user_id": "20002",
                "chatter_user_login": "ryvenplaysgames",
                "chatter_user_name": "RyvenPlaysGames",
                "message_id": "chat-message-123",
                "message": {"text": text_value},
            },
        }

    def _signed_headers(self, body, message_type="notification"):
        digest = hmac.new(
            self.secret.encode(),
            self.message_id.encode() + self.timestamp.encode() + body,
            hashlib.sha256,
        ).hexdigest()
        return {
            "Twitch-Eventsub-Message-Id": self.message_id,
            "Twitch-Eventsub-Message-Timestamp": self.timestamp,
            "Twitch-Eventsub-Message-Signature": f"sha256={digest}",
            "Twitch-Eventsub-Message-Type": message_type,
        }

    def test_eventsub_signature_is_verified_before_json(self):
        body = json.dumps(self._payload()).encode()
        result = verify_eventsub_request(
            self._signed_headers(body), body, self.secret, now=self.now
        )
        self.assertEqual(result["message_id"], self.message_id)
        self.assertEqual(result["message_type"], "notification")

    def test_eventsub_rejects_bad_signature(self):
        body = json.dumps(self._payload()).encode()
        headers = self._signed_headers(body)
        headers["Twitch-Eventsub-Message-Signature"] = "sha256=bad"
        with self.assertRaises(TwitchEventSubError) as raised:
            verify_eventsub_request(headers, body, self.secret, now=self.now)
        self.assertEqual(raised.exception.code, "eventsub_signature_invalid")

    def test_chat_notification_keeps_command_evidence_not_chat_body(self):
        event = normalize_twitch_chat_notification(self._payload("!CAST"))
        self.assertEqual(event["command"], "cast")
        self.assertEqual(event["event_id"], "twitch:chat-message-123")
        self.assertEqual(event["platform_user_id"], "20002")
        self.assertNotIn("raw", event)
        self.assertNotIn("message", event)

    def test_ordinary_chat_is_ignored(self):
        event = normalize_twitch_chat_notification(self._payload("hello stream"))
        self.assertFalse(event["supported"])
        self.assertNotIn("display_name", event)

    @patch("app.questlog_web.stream_arena_eventsub.requests.post")
    def test_chat_webhook_subscription_uses_broadcaster_condition(self, post):
        response = MagicMock(status_code=202)
        response.json.return_value = {"data": [{
            "id": "sub-1", "type": "channel.chat.message",
            "status": "webhook_callback_verification_pending",
        }]}
        post.return_value = response
        result = create_chat_message_subscription(
            client_id="client", access_token="token", broadcaster_id="10001",
            callback_url="https://questlog.casual-heroes.com/api/stream/v1/twitch/eventsub/",
            secret="long-enough-secret",
        )
        self.assertEqual(result["subscription"]["id"], "sub-1")
        request = post.call_args.kwargs
        self.assertEqual(request["json"]["condition"], {
            "broadcaster_user_id": "10001", "user_id": "10001",
        })
        self.assertNotIn("token", json.dumps(request["json"]))

    def test_chat_subscription_requires_https(self):
        with self.assertRaises(StreamArenaSubscriptionError):
            create_chat_message_subscription(
                client_id="client", access_token="token", broadcaster_id="10001",
                callback_url="http://localhost/eventsub", secret="long-enough-secret",
            )

    def test_creator_oauth_identity_is_a_supported_resolution_source(self):
        result = MagicMock()
        result.fetchall.return_value = [(42,)]
        db = MagicMock()
        db.execute.return_value = result
        self.assertEqual(resolve_twitch_web_user_id(db, "20002"), 42)
        query = str(db.execute.call_args.args[0])
        self.assertIn("web_creator_profiles", query)

    def test_meld_first_action_lookup_returns_named_mapping(self):
        row = {"id": 7, "verification_status": "pending", "result_json": None}
        first = MagicMock(return_value=row)
        mappings = MagicMock()
        mappings.first = first
        executed = MagicMock()
        executed.mappings.return_value = mappings
        db = MagicMock()
        db.execute.return_value = executed
        self.assertEqual(_verified_action_row(db, 1, "twitch:message"), row)
        executed.mappings.assert_called_once_with()

    @override_settings(TWITCH_EVENTSUB_SECRET=secret)
    def test_signed_callback_challenge_returns_plain_text(self):
        payload = {
            "challenge": "challenge-value",
            "subscription": {"type": "channel.chat.message"},
        }
        body = json.dumps(payload).encode()
        headers = self._signed_headers(body, "webhook_callback_verification")
        request = RequestFactory().post(
            "/api/stream/v1/twitch/eventsub/",
            data=body,
            content_type="application/json",
            REMOTE_ADDR="127.0.0.1",
            HTTP_TWITCH_EVENTSUB_MESSAGE_ID=headers["Twitch-Eventsub-Message-Id"],
            HTTP_TWITCH_EVENTSUB_MESSAGE_TIMESTAMP=headers["Twitch-Eventsub-Message-Timestamp"],
            HTTP_TWITCH_EVENTSUB_MESSAGE_SIGNATURE=headers["Twitch-Eventsub-Message-Signature"],
            HTTP_TWITCH_EVENTSUB_MESSAGE_TYPE=headers["Twitch-Eventsub-Message-Type"],
        )
        with patch("app.questlog_web.stream_arena_twitch.time.time", return_value=self.now), patch(
            "app.questlog_web.views_stream_arena.time.time", return_value=self.now
        ):
            response = api_stream_arena_twitch_eventsub(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"challenge-value")
        self.assertTrue(response["Content-Type"].startswith("text/plain"))


class StreamArenaYouTubeTests(SimpleTestCase):
    def _message(self, text_value="!join"):
        return {
            "id": "LCC.EhwKGkNQeHl1dGUtdGVzdC1tZXNzYWdl",
            "snippet": {
                "type": "textMessageEvent",
                "publishedAt": "2026-09-24T12:00:00Z",
                "displayMessage": text_value,
                "authorChannelId": "UC1234567890123456789012",
                "textMessageDetails": {"messageText": text_value},
            },
            "authorDetails": {
                "channelId": "UC1234567890123456789012",
                "displayName": "YouTubeKnight",
                "isChatOwner": False,
            },
        }

    def test_normalizes_verified_youtube_chat_command(self):
        event = normalize_youtube_chat_message(
            self._message("!REVIVE"), "UC9999999999999999999999"
        )
        self.assertTrue(event["supported"])
        self.assertEqual(event["platform"], "youtube")
        self.assertEqual(event["command"], "join")
        self.assertEqual(event["event_id"], "youtube:LCC.EhwKGkNQeHl1dGUtdGVzdC1tZXNzYWdl")
        self.assertFalse(event["is_broadcaster"])

    def test_ignores_non_command_youtube_chat(self):
        event = normalize_youtube_chat_message(
            self._message("hello chat"), "UC9999999999999999999999"
        )
        self.assertFalse(event["supported"])

    def test_normalizes_usd_super_chat_to_double_weight_base(self):
        message = self._message()
        message["snippet"].update({
            "type": "superChatEvent",
            "superChatDetails": {
                "amountMicros": "5500000", "currency": "USD", "tier": 2,
            },
        })
        event = normalize_youtube_support_event(message)
        self.assertTrue(event["supported"])
        self.assertEqual(event["support_type"], "super_chat")
        self.assertEqual(event["base_points"], 55)
        self.assertEqual(calculate_chaos_points(
            event["base_points"], DIRECT_SUPPORT_MULTIPLIER,
        ), 110)

    def test_membership_gift_counts_purchase_once(self):
        message = self._message()
        message["snippet"].update({
            "type": "membershipGiftingEvent",
            "membershipGiftingDetails": {
                "giftMembershipsCount": 5,
                "giftMembershipsLevelName": "Knight",
            },
        })
        event = normalize_youtube_support_event(message)
        self.assertEqual(event["support_type"], "gift_memberships")
        self.assertEqual(event["quantity"], 5)
        self.assertEqual(event["base_points"], 250)
        message["snippet"]["type"] = "giftMembershipReceivedEvent"
        self.assertFalse(normalize_youtube_support_event(message)["supported"])

    def test_identifies_youtube_broadcaster(self):
        message = self._message("!spawn er_radahn")
        message["authorDetails"]["isChatOwner"] = True
        event = normalize_youtube_chat_message(
            message, "UC1234567890123456789012"
        )
        self.assertTrue(event["is_broadcaster"])
        self.assertEqual(event["command_arg"], "er_radahn")

    def test_streamed_protobuf_preserves_original_command_and_identity(self):
        from app.questlog_web.youtube_live_chat_stream import (
            LiveChatMessageListResponse,
            message_to_item,
        )

        response = LiveChatMessageListResponse(next_page_token="next-page")
        message = response.items.add(id="LCC.streamed-message")
        message.snippet.type = 1
        message.snippet.published_at = "2026-09-24T14:30:00Z"
        message.snippet.display_message = "!spawn er_soldier"
        message.snippet.author_channel_id = "UC1234567890123456789012"
        message.snippet.text_message_details.message_text = "!spawn er_soldier"
        message.author_details.channel_id = "UC1234567890123456789012"
        message.author_details.display_name = "YouTubeKnight"
        message.author_details.is_chat_owner = True

        event = normalize_youtube_chat_message(
            message_to_item(message), "UC1234567890123456789012"
        )

        self.assertTrue(event["supported"])
        self.assertTrue(event["is_broadcaster"])
        self.assertEqual(event["command"], "spawn")
        self.assertEqual(event["command_arg"], "er_soldier")

    def test_streamed_protobuf_preserves_super_chat_amount(self):
        from app.questlog_web.youtube_live_chat_stream import (
            LiveChatMessageListResponse,
            message_to_item,
        )

        response = LiveChatMessageListResponse(next_page_token="next-page")
        message = response.items.add(id="LCC.super-chat")
        message.snippet.type = 15
        message.snippet.published_at = "2026-09-26T14:30:00Z"
        message.snippet.author_channel_id = "UC1234567890123456789012"
        message.snippet.super_chat_details.amount_micros = 2500000
        message.snippet.super_chat_details.currency = "USD"
        message.snippet.super_chat_details.amount_display_string = "$2.50"
        message.snippet.super_chat_details.tier = 1
        message.author_details.channel_id = "UC1234567890123456789012"
        message.author_details.display_name = "Supporter"
        item = message_to_item(message)
        self.assertEqual(item["snippet"]["type"], "superChatEvent")
        self.assertEqual(
            item["snippet"]["superChatDetails"]["amountMicros"], "2500000"
        )

    def test_quota_exhaustion_backs_off_until_pacific_reset(self):
        noon_pacific = datetime(
            2026, 9, 24, 12, 0, tzinfo=timezone(timedelta(hours=-7))
        ).timestamp()
        self.assertEqual(youtube_quota_reset_wait(noon_pacific), (12 * 60 * 60) + 60)

    def test_youtube_failure_classification_separates_daily_and_rate_limits(self):
        self.assertEqual(
            classify_youtube_api_failure(
                "RESOURCE_EXHAUSTED", "Read requests per day exceeded"
            ),
            "daily_quota_exhausted",
        )
        self.assertEqual(
            classify_youtube_api_failure(
                "RESOURCE_EXHAUSTED", "Rate limit exceeded per minute"
            ),
            "rate_limited",
        )
        self.assertEqual(
            classify_youtube_api_failure("RESOURCE_EXHAUSTED", "Try again later"),
            "resource_exhausted",
        )

    def test_temporary_youtube_backoff_is_bounded(self):
        self.assertEqual(youtube_transient_backoff(1), 15)
        self.assertEqual(youtube_transient_backoff(2), 30)
        self.assertEqual(youtube_transient_backoff(99), 300)
        self.assertEqual(youtube_transient_backoff(1, retry_after=45), 45)

    @patch("app.questlog_web.stream_arena_youtube._mark_quota_exhausted")
    @patch("app.questlog_web.stream_arena_youtube.get_db_session")
    def test_daily_quota_error_uses_pacific_reset_wait(self, get_db, mark_quota):
        db = MagicMock()
        get_db.return_value.__enter__.return_value = db
        worker = YouTubeArenaWorker("secret")
        wait_seconds = worker._handle_api_error(
            7,
            YouTubeAPIError(
                "quota", reason="daily_quota_exhausted", details="per day"
            ),
        )
        self.assertGreaterEqual(wait_seconds, 300)
        mark_quota.assert_called_once()

    @patch("app.questlog_web.stream_arena_youtube._mark_temporarily_limited")
    @patch("app.questlog_web.stream_arena_youtube.get_db_session")
    def test_resource_exhaustion_gets_short_backoff(self, get_db, mark_limited):
        db = MagicMock()
        get_db.return_value.__enter__.return_value = db
        worker = YouTubeArenaWorker("secret")
        error = YouTubeAPIError("busy", reason="resource_exhausted")
        self.assertEqual(worker._handle_api_error(7, error), 15)
        self.assertEqual(worker._handle_api_error(7, error), 30)
        self.assertEqual(mark_limited.call_count, 2)

    def test_discovery_quota_error_is_caught_without_process_restart_loop(self):
        db = MagicMock()
        db_context = MagicMock()
        db_context.__enter__.return_value = db
        with patch(
            "app.questlog_web.stream_arena_youtube.get_db_session",
            return_value=db_context,
        ), patch(
            "app.questlog_web.stream_arena_youtube._session_rows",
            return_value=[{"session_id": 7}],
        ), patch(
            "app.questlog_web.stream_arena_youtube._access_token",
            side_effect=YouTubeAPIError(
                "quota", reason="daily_quota_exhausted", details="per day"
            ),
        ), patch(
            "app.questlog_web.stream_arena_youtube.youtube_quota_reset_wait",
            return_value=12345,
        ), patch(
            "app.questlog_web.stream_arena_youtube._mark_quota_exhausted"
        ) as mark_quota:
            wait_seconds = YouTubeArenaWorker("secret").stream_once()

        self.assertEqual(wait_seconds, 12345)
        mark_quota.assert_called_once()


class StreamArenaTransportTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        from app.questlog_web import views_stream_arena
        views_stream_arena._overlay_clock_last_run.clear()

    @patch("app.questlog_web.views_stream_arena.advance_session_clock")
    @patch("app.questlog_web.views_stream_arena.time.monotonic")
    def test_many_overlay_pollers_share_a_bounded_session_clock(
        self, monotonic, advance_clock,
    ):
        monotonic.side_effect = [10.0, 10.4, 11.1]
        db = MagicMock()
        _advance_overlay_clock_if_due(db, 7, "secret")
        _advance_overlay_clock_if_due(db, 7, "secret")
        _advance_overlay_clock_if_due(db, 7, "secret")
        self.assertEqual(advance_clock.call_count, 2)

    def test_only_known_meld_origin_receives_cors(self):
        response = _with_overlay_headers(
            self.factory.get("/", HTTP_ORIGIN="https://elements.meldstudio.co"),
            JsonResponse({}),
        )
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "https://elements.meldstudio.co",
        )
        foreign = _with_overlay_headers(
            self.factory.get("/", HTTP_ORIGIN="https://attacker.invalid"),
            JsonResponse({}),
        )
        self.assertNotIn("Access-Control-Allow-Origin", foreign)

    def test_event_feed_rate_limit_error_keeps_meld_cors_headers(self):
        request = self.factory.get(
            "/api/stream/v1/sessions/test/events/?after=1",
            HTTP_ORIGIN="https://elements.meldstudio.co",
        )
        request.limited = True
        response = api_stream_arena_events.__wrapped__.__wrapped__(request, "test")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "https://elements.meldstudio.co",
        )
        self.assertEqual(
            json.loads(response.content)["error"]["code"],
            "overlay_poll_rate_limited",
        )

    @patch.dict("os.environ", {"QUESTLOG_STREAM_ARENA_INGEST": ""})
    def test_command_ingest_is_disabled_by_default(self):
        request = self.factory.post(
            "/api/stream/v1/sessions/test/commands/",
            data=json.dumps({"damage": 999}),
            content_type="application/json",
        )
        response = api_stream_arena_command(request, "test")
        self.assertEqual(response.status_code, 503)
        body = json.loads(response.content)
        self.assertEqual(body["error"]["code"], "meld_ingest_disabled")

    @patch("app.questlog_web.views_stream_arena._session_row")
    @patch("app.questlog_web.views_stream_arena.get_db_session")
    @patch.dict("os.environ", {"QUESTLOG_STREAM_ARENA_INGEST": "1"})
    def test_enabled_command_ingest_rejects_missing_session_token(
        self, get_session, session_row,
    ):
        db = MagicMock()
        get_session.return_value.__enter__.return_value = db
        session_row.return_value = {"scene_key_version": 4}
        request = self.factory.post(
            "/api/stream/v1/sessions/test/commands/",
            data=json.dumps({"message_id": "msg-1", "message": "!attack"}),
            content_type="application/json",
        )
        response = api_stream_arena_command(request, "test")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            json.loads(response.content)["error"]["code"],
            "invalid_command_ingest_token",
        )

    def test_preflight_is_available_without_enabling_ingest(self):
        request = self.factory.options(
            "/api/stream/v1/sessions/test/commands/",
            HTTP_ORIGIN="https://elements.meldstudio.co",
        )
        response = api_stream_arena_command(request, "test")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "https://elements.meldstudio.co",
        )
