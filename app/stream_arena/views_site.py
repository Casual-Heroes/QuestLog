"""Authenticated broadcaster and viewer pages for the QuestLog stream arena."""

from __future__ import annotations

import json
import time
import uuid
from urllib.parse import urlencode

from csp.decorators import csp_update
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from sqlalchemy import text

from app.public_errors import public_validation_message
from app.db import get_db_session
from app.questlog_web.helpers import (
    add_web_user_context,
    api_login_required,
    require_verified,
    web_login_required,
)
from app.labs.policy import labs_feature_required
from app.questlog_web.questlink_service import (
    QuestLinkServiceError,
    queue_stream_hero_point_ticket,
)
from app.questlog_web.questlink_protocol import (
    MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
    MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS,
    MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS,
    MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS,
    MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS,
    MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS,
)
from app.mortal_shell_2.ms2_action_catalog import load_ms2_action_catalog, ms2_actions_by_id
from .catalog import (
    ARENA_EVENT_CATALOG,
    ENCOUNTER_CATALOG,
    HORROR_ACTION_CATALOG,
    HORROR_COMMANDS,
    HORROR_MELD_OVERLAYS,
    ITEM_CATALOG,
    SOULS_MELD_INVOCATION_OVERLAY,
    SOULS_COMMANDS,
    STREAM_REWARD_CATALOG,
    StreamArenaValidationError,
    normalize_arena_mode,
    validate_action_mode,
)
from .encounters import ENCOUNTER_GAMES
from .engine import (
    AUTOMATION_INTERVAL_MAX,
    AUTOMATION_INTERVAL_MIN,
    cancel_stream_event,
    configure_stream_automation,
    process_verified_action,
    save_stream_automation_rule,
    start_stream_event,
)
from .chaos import (
    CHAOS_ACTION_WEIGHTS,
    configure_chaos_meter,
    record_chaos_event,
    reset_chaos_meter,
)
from .scene import build_command_ingest_token, build_scene_bridge_token


STARTER_ITEMS = (
    "weathered_blade", "glintstone_pebble", "cloth_tunic", "weathered_charm",
)
LOADOUT_COLUMNS = {
    "weapon": "equipped_weapon_key",
    "spell": "equipped_spell_key",
    "armor": "equipped_armor_key",
    "talisman": "equipped_talisman_key",
}
QUESTLINK_ACTION_CATALOG = ms2_actions_by_id()
QUESTLINK_OPERATOR_RECEIPT_ERRORS = frozenset({
    "ability_system_unavailable",
    "camera_manager_unavailable",
    "capability_already_active",
    "controller_icon_refresh_unavailable",
    "death_state_unavailable",
    "death_state_transition_unverified",
    "effect_apply_api_unavailable",
    "effect_asset_unavailable",
    "effect_attribute_readback_unavailable",
    "effect_handle_unavailable",
    "performance_budget_exceeded",
    "gameplay_tag_query_unavailable",
    "gameplay_tag_unavailable",
    "gloom_binding_unavailable",
    "gloom_amount_rounds_to_zero",
    "gloom_empty",
    "gloom_readback_unavailable",
    "gloom_state_unavailable",
    "harden_already_ready",
    "harden_cooldown_binding_unavailable",
    "harden_cooldown_readback_unavailable",
    "heal_binding_unavailable",
    "frost_ability_api_unavailable",
    "frost_ability_asset_unavailable",
    "frost_gameplay_tag_unavailable",
    "frost_unlock_effect_unavailable",
    "frost_unlock_handle_unavailable",
    "instant_fate_binding_unavailable",
    "internationalization_library_unavailable",
    "latest_death_gloom_record_unavailable",
    "life_state_unavailable",
    "native_binding_unavailable",
    "native_death_event_failed",
    "native_effect_attribute_unavailable",
    "native_effect_attribute_unverified",
    "native_effect_state_unverified",
    "native_frost_ability_ambiguous",
    "native_frost_ability_grant_failed",
    "native_frost_ability_instance_unavailable",
    "native_frost_unlock_apply_failed",
    "native_gloom_remove_failed",
    "native_gloom_result_invalid",
    "native_gloom_restore_failed",
    "native_gloom_restore_result_invalid",
    "native_gloom_save_failed",
    "native_harden_cooldown_clear_failed",
    "native_harden_cooldown_result_invalid",
    "native_heal_failed",
    "native_heal_blocked",
    "native_heal_result_invalid",
    "native_instant_effect_apply_failed",
    "native_last_stand_apply_failed",
    "native_last_stand_binding_unavailable",
    "native_last_stand_precondition_unavailable",
    "native_last_stand_result_invalid",
    "native_player_asc_unavailable",
    "native_resolve_drought_apply_failed",
    "native_resolve_fill_failed",
    "native_resolve_result_invalid",
    "native_resource_effect_apply_failed",
    "native_resource_mode_invalid",
    "native_resource_readback_unavailable",
    "native_resource_result_invalid",
    "shell_state_unavailable",
    "native_shell_eject_rejected",
    "native_shell_eject_result_invalid",
    "native_shell_eject_event_failed",
    "native_warden_frost_result_unverified",
    "native_warden_frost_api_unavailable",
    "native_warden_frost_apply_failed",
    "native_weapon_buff_already_active",
    "native_shell_ability_cooldown_clear_failed",
    "native_shell_ability_cooldown_result_invalid",
    "player_object_unavailable",
    "player_unavailable",
    "invalid_game_state",
    "emergency_stop",
    "resolve_effect_unavailable",
    "resolve_readback_unavailable",
    "resource_effect_api_unavailable",
    "resource_already_full_or_empty",
    "resource_readback_unavailable",
    "runtime_binding_unverified",
    "set_by_caller_tag_unavailable",
    "setting_group_already_active",
    "setting_already_at_target",
    "setting_readback_unavailable",
    "setting_recovery_write_failed",
    "setting_refresh_event_unavailable",
    "setting_runtime_update_failed",
    "setting_target_unavailable",
    "setting_value_unavailable",
    "settings_object_unavailable",
    "shell_ability_cooldown_binding_unavailable",
    "shell_ability_already_ready",
    "shell_ability_cooldown_readback_unavailable",
    "shell_eject_binding_unavailable",
    "shell_eject_state_transition_unverified",
    "shell_last_stand_binding_unavailable",
    "spec_unavailable",
    "tag_library_unavailable",
    "tag_query_failed",
    "native_effect_apply_failed",
})


def _safe_questlink_receipt_error(receipt_json):
    """Return only an operator-safe, explicitly allowlisted adapter code."""
    try:
        payload = (
            json.loads(receipt_json)
            if isinstance(receipt_json, str)
            else receipt_json
        )
    except (TypeError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""
    result = payload.get("result")
    if not isinstance(result, dict):
        return ""
    error = result.get("error")
    return error if error in QUESTLINK_OPERATOR_RECEIPT_ERRORS else ""


def _json_body(request):
    try:
        body = json.loads(request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _ensure_player_state(db, user_id, now):
    db.execute(text(
        "INSERT IGNORE INTO web_stream_player_state "
        "(web_user_id, created_at, updated_at) VALUES (:user_id, :now, :now)"
    ), {"user_id": user_id, "now": now})
    for item_key in STARTER_ITEMS:
        db.execute(text(
            "INSERT IGNORE INTO web_stream_player_items "
            "(web_user_id, item_key, acquired_at, acquisition_type, acquisition_ref) "
            "VALUES (:user_id, :item_key, :now, 'starter', 'starter-v1')"
        ), {"user_id": user_id, "item_key": item_key, "now": now})


def _loadout_data(db, user_id):
    state = db.execute(text(
        "SELECT equipped_weapon_key, equipped_spell_key, equipped_armor_key, "
        "equipped_talisman_key, "
        "total_damage, boss_kills FROM web_stream_player_state "
        "WHERE web_user_id=:user_id LIMIT 1"
    ), {"user_id": user_id}).mappings().first()
    owned_rows = db.execute(text(
        "SELECT item_key, acquired_at, acquisition_type FROM web_stream_player_items "
        "WHERE web_user_id=:user_id ORDER BY acquired_at, id"
    ), {"user_id": user_id}).mappings().all()
    owned = {row["item_key"]: dict(row) for row in owned_rows}
    equipped = {
        "weapon": state["equipped_weapon_key"],
        "spell": state["equipped_spell_key"],
        "armor": state["equipped_armor_key"],
        "talisman": state["equipped_talisman_key"],
    }
    items = []
    for key, definition in ITEM_CATALOG.items():
        item = {
            "key": key,
            **definition,
            "owned": key in owned,
            "equipped": equipped.get(definition["type"]) == key,
        }
        if key in owned:
            item.update(owned[key])
        items.append(item)
    return {
        "equipped": equipped,
        "equipped_names": {
            slot: ITEM_CATALOG.get(item_key, {}).get("name", item_key)
            for slot, item_key in equipped.items()
        },
        "items": items,
        "total_damage": int(state["total_damage"] or 0),
        "boss_kills": int(state["boss_kills"] or 0),
    }


def _owner_session(db, user_id):
    return db.execute(text(
        "SELECT id, public_id, title, status, rewards_enabled, "
        "active_encounter_id, twitch_channel_login, youtube_channel_id, "
        "allow_twitch_actions, allow_youtube_actions, allow_stream_rewards, active_mode, "
        "questlink_economy_mode, questlink_execution_mode, "
        "questlink_hard_troll_enabled, invocation_presentation_mode, "
        "scene_key_version "
        "FROM web_stream_sessions WHERE owner_user_id=:user_id "
        "ORDER BY CASE WHEN status IN ('testing','active') THEN 0 ELSE 1 END, "
        "updated_at DESC LIMIT 1"
    ), {"user_id": user_id}).mappings().first()


def _play_session(db, public_id):
    return db.execute(text(
        "SELECT id, public_id, owner_user_id, title, status, rewards_enabled, "
        "active_encounter_id, twitch_channel_login, youtube_channel_id, "
        "allow_twitch_actions, allow_youtube_actions, allow_stream_rewards, active_mode, "
        "questlink_economy_mode, questlink_execution_mode, "
        "questlink_hard_troll_enabled "
        "FROM web_stream_sessions WHERE public_id=:public_id "
        "AND status IN ('testing','active') LIMIT 1"
    ), {"public_id": public_id}).mappings().first()


def _allowed_action_platforms(session):
    platforms = []
    if bool(session["allow_twitch_actions"]):
        platforms.append("twitch")
    if bool(session["allow_youtube_actions"]):
        platforms.append("youtube")
    return platforms


def _linked_button_identities(web_user):
    identities = {}
    if web_user.twitch_id:
        identities["twitch"] = {
            "platform": "twitch",
            "platform_user_id": str(web_user.twitch_id),
            "platform_username": web_user.twitch_username or "",
            "label": "Twitch",
            "linked": True,
        }
    if web_user.youtube_channel_id:
        identities["youtube"] = {
            "platform": "youtube",
            "platform_user_id": str(web_user.youtube_channel_id),
            "platform_username": web_user.youtube_channel_name or "",
            "label": "YouTube",
            "linked": True,
        }
    return identities


def _button_identity(web_user, allowed_platforms, requested_platform=""):
    """Resolve only a linked identity explicitly allowed by the broadcaster."""
    linked = _linked_button_identities(web_user)
    eligible = [linked[key] for key in allowed_platforms if key in linked]
    requested = str(requested_platform or "").strip().lower()
    if requested:
        return linked.get(requested) if requested in allowed_platforms else None
    return eligible[0] if len(eligible) == 1 else None


def _claim_button_identity(db, web_user, identity, display_name, now):
    existing = db.execute(text(
        "SELECT id, web_user_id FROM web_stream_viewer_identities "
        "WHERE platform=:platform AND platform_user_id=:platform_user_id "
        "LIMIT 1 FOR UPDATE"
    ), identity).mappings().first()
    if (
        existing
        and existing["web_user_id"] is not None
        and int(existing["web_user_id"]) != int(web_user.id)
    ):
        return None
    db.execute(text(
        "INSERT INTO web_stream_viewer_identities "
        "(platform, platform_user_id, web_user_id, platform_username, display_name, "
        "verified_at, last_seen_at, created_at, updated_at) VALUES "
        "(:platform, :platform_user_id, :web_user_id, :platform_username, "
        ":display_name, :now, :now, :now, :now) ON DUPLICATE KEY UPDATE "
        "web_user_id=VALUES(web_user_id), platform_username=VALUES(platform_username), "
        "display_name=VALUES(display_name), verified_at=VALUES(verified_at), "
        "last_seen_at=VALUES(last_seen_at), updated_at=VALUES(updated_at)"
    ), {
        **identity, "web_user_id": web_user.id,
        "display_name": display_name, "now": now,
    })
    return db.execute(text(
        "SELECT id, web_user_id FROM web_stream_viewer_identities "
        "WHERE platform=:platform AND platform_user_id=:platform_user_id LIMIT 1"
    ), identity).mappings().first()


def _platform_avatar_url(db, web_user, platform):
    """Return the avatar belonging to the platform used for this redemption."""
    column = {
        "twitch": "twitch_avatar_url",
        "youtube": "youtube_avatar_url",
    }.get(str(platform or "").lower())
    avatar_url = None
    if column:
        avatar_url = db.execute(text(
            f"SELECT {column} FROM web_creator_profiles "
            "WHERE user_id=:user_id LIMIT 1"
        ), {"user_id": web_user.id}).scalar()
    return str(avatar_url or web_user.avatar_url or "")[:1000]


def _questlink_action_settings(db, session_id):
    rows = db.execute(text(
        "SELECT capability_id, enabled, hero_points_cost "
        "FROM web_stream_questlink_actions WHERE session_id=:session_id"
    ), {"session_id": int(session_id)}).mappings().all()
    configured = {row["capability_id"]: row for row in rows}
    return {
        capability_id: {
            **definition,
            "capability_id": capability_id,
            "category_label": str(
                MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[capability_id]["category"]
            ).replace("_", " ").title(),
            "test_status": MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[
                capability_id
            ]["test_status"],
            "expected_rejection_code": MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[
                capability_id
            ]["expected_rejection_code"],
            "enabled": bool(configured.get(capability_id, {}).get(
                # This is a private production Arena. New catalog actions are
                # opt-out, not silently hidden or disabled. Runtime authority
                # still comes from QuestLink's authenticated capability list.
                "enabled", True,
            )),
            "hero_points_cost": int(
                configured.get(capability_id, {}).get(
                    "hero_points_cost", definition["activation_hp_cost"],
                )
            ),
        }
        for capability_id, definition in QUESTLINK_ACTION_CATALOG.items()
    }


def _ensure_power_entitlements(db, web_user, now):
    """Permanently materialize starter and earned level unlocks."""
    catalog = load_ms2_action_catalog()
    level = max(1, int(web_user.web_level or 1))
    for action in catalog["actions"]:
        unlock = action["unlock"]
        acquisition_type = None
        acquisition_ref = None
        if unlock["type"] == "starter":
            acquisition_type = "starter"
            acquisition_ref = catalog["catalog_version"]
        elif (
            unlock["type"] == "level_or_hp"
            and level >= int(unlock["level_required"])
        ):
            acquisition_type = "level"
            acquisition_ref = f"level:{int(unlock['level_required'])}"
        if acquisition_type:
            db.execute(text(
                "INSERT IGNORE INTO web_stream_power_entitlements "
                "(web_user_id, game_key, capability_id, acquisition_type, "
                "acquisition_ref, hero_points_paid, catalog_version, acquired_at) "
                "VALUES (:user_id, :game_key, :capability_id, :acquisition_type, "
                ":acquisition_ref, 0, :catalog_version, :now)"
            ), {
                "user_id": web_user.id,
                "game_key": catalog["game_key"],
                "capability_id": action["capability_id"],
                "acquisition_type": acquisition_type,
                "acquisition_ref": acquisition_ref,
                "catalog_version": catalog["catalog_version"],
                "now": now,
            })


def _viewer_power_catalog(db, web_user, session_id, now):
    catalog = load_ms2_action_catalog()
    _ensure_power_entitlements(db, web_user, now)
    owned_rows = db.execute(text(
        "SELECT capability_id, acquisition_type, acquired_at "
        "FROM web_stream_power_entitlements "
        "WHERE web_user_id=:user_id AND game_key=:game_key"
    ), {"user_id": web_user.id, "game_key": catalog["game_key"]}).mappings().all()
    owned = {row["capability_id"]: dict(row) for row in owned_rows}
    configured = _questlink_action_settings(db, session_id)
    runtime_device = db.execute(text(
        "SELECT d.last_verified_capabilities_json, "
        "d.last_testable_capabilities_json, s.questlink_economy_mode "
        "FROM web_stream_sessions s "
        "JOIN web_questlink_devices d ON d.user_id=s.owner_user_id "
        "WHERE s.id=:session_id AND d.revoked_at IS NULL "
        "AND d.last_runtime_mode='live' "
        "AND d.last_adapter_version=:adapter_version "
        "AND d.last_runtime_at>=:connected_since "
        "ORDER BY d.last_runtime_at DESC LIMIT 1"
    ), {
        "session_id": int(session_id),
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
        "connected_since": int(now) - 20,
    }).mappings().first()
    try:
        roster_column = (
            "last_verified_capabilities_json"
            if runtime_device and runtime_device["questlink_economy_mode"] == "production"
            else "last_testable_capabilities_json"
        )
        available_capabilities = set(json.loads(
            runtime_device[roster_column] or "[]"
        )) if runtime_device else set()
    except (TypeError, ValueError):
        available_capabilities = set()
    recent_rows = db.execute(text(
        "SELECT t.capability_id, MAX(t.queued_at) AS last_queued_at "
        "FROM web_questlink_tickets t JOIN web_stream_sessions s "
        "ON t.session_id=CONCAT('stream-', s.public_id) "
        "WHERE s.id=:session_id AND t.user_id=:user_id "
        "GROUP BY t.capability_id"
    ), {
        "session_id": int(session_id), "user_id": int(web_user.id),
    }).mappings().all()
    last_queued = {
        row["capability_id"]: int(row["last_queued_at"] or 0)
        for row in recent_rows
    }
    powers = []
    for action in catalog["actions"]:
        # Mythic is intentionally absent from the interface until a real Mythic exists.
        if action["rarity"] == "mythic":
            continue
        entitlement = owned.get(action["capability_id"])
        unlock = action["unlock"]
        cooldown_until = (
            last_queued.get(action["capability_id"], 0)
            + int(action["cooldown_seconds"])
        )
        powers.append({
            **action,
            "owned": bool(entitlement),
            "acquisition_type": entitlement["acquisition_type"] if entitlement else "",
            "enabled": bool(configured[action["capability_id"]]["enabled"]),
            "activation_hp_cost": int(
                configured[action["capability_id"]]["hero_points_cost"]
            ),
            "live_verified": (
                action["capability_id"] in MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS
            ),
            "runtime_available": (
                action["capability_id"] in available_capabilities
                and action["capability_id"] in MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS
            ),
            "cooldown_until": cooldown_until,
            "cooldown_remaining": max(0, cooldown_until - int(now)),
            "cooldown_scope": "viewer",
            "can_unlock_with_hp": (
                not entitlement
                and unlock["type"] in {"level_or_hp", "hp_only"}
            ),
        })
    return powers


def _arena_analytics(db, session_id, now):
    cutoff = now - (30 * 86400)
    values = db.execute(text(
        "SELECT "
        "(SELECT COUNT(*) FROM web_stream_encounters WHERE session_id=:session_id "
        " AND created_at>=:cutoff) AS encounters, "
        "(SELECT COUNT(*) FROM web_stream_encounters WHERE session_id=:session_id "
        " AND status='victory' AND created_at>=:cutoff) AS victories, "
        "(SELECT COUNT(*) FROM web_stream_events WHERE session_id=:session_id "
        " AND created_at>=:cutoff) AS multi_round_events, "
        "(SELECT COUNT(DISTINCT DATE(FROM_UNIXTIME(occurred_at))) "
        " FROM web_stream_actions WHERE session_id=:session_id "
        " AND occurred_at>=:cutoff) AS active_days, "
        "(SELECT COUNT(*) FROM (SELECT COALESCE(CONCAT('user:', vi.web_user_id), "
        " CONCAT(a.platform, ':', a.platform_user_id)) participant "
        " FROM web_stream_actions a LEFT JOIN web_stream_viewer_identities vi "
        " ON vi.platform=a.platform AND vi.platform_user_id=a.platform_user_id "
        " WHERE a.session_id=:session_id AND a.occurred_at>=:cutoff "
        " AND a.command IN ('join','attack','cast','dodge') "
        " GROUP BY participant) unique_people) AS unique_viewers, "
        "(SELECT COUNT(*) FROM (SELECT COALESCE(CONCAT('user:', vi.web_user_id), "
        " CONCAT(a.platform, ':', a.platform_user_id)) participant "
        " FROM web_stream_actions a LEFT JOIN web_stream_viewer_identities vi "
        " ON vi.platform=a.platform AND vi.platform_user_id=a.platform_user_id "
        " WHERE a.session_id=:session_id AND a.occurred_at>=:cutoff "
        " AND a.command IN ('join','attack','cast','dodge') "
        " GROUP BY participant HAVING COUNT(DISTINCT DATE(FROM_UNIXTIME(a.occurred_at)))>=2"
        ") returning_people) AS returning_viewers, "
        "(SELECT COUNT(*) FROM web_stream_actions WHERE session_id=:session_id "
        " AND occurred_at>=:cutoff AND verification_status='applied') AS actions_applied, "
        "(SELECT COUNT(*) FROM web_stream_actions WHERE session_id=:session_id "
        " AND occurred_at>=:cutoff AND verification_ref='questlog-authenticated-button') "
        " AS button_actions, "
        "(SELECT COALESCE(SUM(hero_points), 0) FROM web_stream_rewards "
        " WHERE session_id=:session_id AND created_at>=:cutoff AND status='credited') "
        " AS hero_points_awarded, "
        "(SELECT COUNT(*) FROM web_hero_point_events hp WHERE "
        " hp.action_type='arena_item_purchase' AND hp.created_at>=:cutoff "
        " AND EXISTS (SELECT 1 FROM web_stream_viewer_identities vi "
        " JOIN web_stream_actions a ON a.platform=vi.platform "
        " AND a.platform_user_id=vi.platform_user_id "
        " WHERE a.session_id=:session_id AND vi.web_user_id=hp.user_id)) "
        " AS arena_purchases, "
        "(SELECT COUNT(*) FROM web_stream_reward_redemptions "
        " WHERE session_id=:session_id AND created_at>=:cutoff AND status='applied') "
        " AS stream_redemptions, "
        "(SELECT COUNT(*) FROM web_stream_feedback WHERE session_id=:session_id "
        " AND audience='viewer' AND feedback_signal IN ('loved_it','use_again')) AS positive_feedback, "
        "(SELECT COUNT(*) FROM web_stream_feedback WHERE session_id=:session_id "
        " AND audience='viewer') AS feedback_total"
    ), {"session_id": session_id, "cutoff": cutoff}).mappings().first()
    return {key: int(value or 0) for key, value in values.items()}


def _questlink_connection_status(db, user_id, now):
    """Return server-observed QuestLink polling state for the signed-in owner."""
    device = db.execute(text(
        "SELECT id, device_id, last_seen_at, last_runtime_at, last_runtime_mode, "
        "last_game_build, last_adapter_version, "
        "last_verified_capabilities_json, last_testable_capabilities_json, "
        "last_life_state_json "
        "FROM web_questlink_devices "
        "WHERE user_id=:user_id AND revoked_at IS NULL "
        "ORDER BY COALESCE(last_runtime_at, last_seen_at, created_at) DESC LIMIT 1"
    ), {"user_id": user_id}).mappings().first()
    if not device:
        return {
            "registered": False, "connected": False, "seconds_since_poll": None,
            "runtime_mode": "", "game_build": "", "adapter_version": "",
            "verified_capabilities": [], "available_capabilities": [],
            "testable_capabilities": [],
            "life_state": None,
            "latest_action": None,
        }
    last_runtime_at = int(device["last_runtime_at"] or 0)
    seconds_since_poll = max(0, now - last_runtime_at) if last_runtime_at else None
    try:
        verified_capabilities = sorted(
            set(json.loads(device["last_verified_capabilities_json"] or "[]"))
            - MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS
        )
    except (TypeError, ValueError):
        verified_capabilities = []
    try:
        testable_capabilities = sorted(
            set(json.loads(device.get("last_testable_capabilities_json") or "[]"))
            - MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS
        )
    except (TypeError, ValueError):
        testable_capabilities = []
    try:
        life_state = json.loads(device.get("last_life_state_json") or "null")
        if not isinstance(life_state, dict):
            life_state = None
    except (TypeError, ValueError):
        life_state = None
    latest = db.execute(text(
        "SELECT t.capability_id, t.status, t.last_receipt_error, "
        "t.completed_at, r.result_code, r.receipt_json "
        "FROM web_questlink_tickets t LEFT JOIN web_questlink_receipts r "
        "ON r.ticket_record_id=t.id WHERE t.device_record_id=:device_id "
        "AND t.capability_id<>:retired_capability "
        "ORDER BY t.id DESC LIMIT 1"
    ), {
        "device_id": device["id"],
        "retired_capability": next(iter(MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS)),
    }).mappings().first()
    latest_action = None
    if latest:
        receipt_error = ""
        try:
            receipt_payload = json.loads(latest["receipt_json"] or "{}")
            receipt_result = receipt_payload.get("result") or {}
            if isinstance(receipt_result, dict):
                receipt_error = str(receipt_result.get("error") or "")[:80]
        except (TypeError, ValueError):
            receipt_error = ""
        completed_at = int(latest["completed_at"] or 0)
        latest_action = {
            "capability_id": str(latest["capability_id"] or ""),
            "status": str(latest["status"] or ""),
            "result_code": str(latest["result_code"] or ""),
            "error": receipt_error or str(latest["last_receipt_error"] or ""),
            "seconds_since": max(0, now - completed_at) if completed_at else None,
        }
    return {
        "registered": True,
        "connected": seconds_since_poll is not None and seconds_since_poll <= 20,
        "seconds_since_poll": seconds_since_poll,
        "runtime_mode": str(device["last_runtime_mode"] or ""),
        "game_build": str(device["last_game_build"] or ""),
        "adapter_version": str(device["last_adapter_version"] or ""),
        "verified_capabilities": verified_capabilities,
        "testable_capabilities": testable_capabilities,
        "available_capabilities": sorted(
            set(testable_capabilities) & MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS
        ),
        "life_state": life_state,
        "latest_action": latest_action,
        "device_suffix": str(device["device_id"] or "")[-8:],
    }


@web_login_required
@add_web_user_context
@labs_feature_required("stream_arena")
def stream_arena_control(request):
    """Broadcaster control room; reward activation remains deliberately absent."""
    now = int(time.time())
    with get_db_session() as db:
        session = _owner_session(db, request.web_user.id)
        automation_rules = []
        analytics = {}
        broadcaster_feedback = None
        if session:
            questlink_actions = _questlink_action_settings(db, int(session["id"]))
            automation_rules = db.execute(text(
                "SELECT id, rule_name, enabled, target_type, event_key, "
                "interval_seconds, encounter_type, game_filter, next_run_at, "
                "last_run_at, last_encounter_key FROM web_stream_automation_rules "
                "WHERE session_id=:session_id ORDER BY id"
            ), {"session_id": session["id"]}).mappings().all()
            arena_viewers = db.execute(text(
                "SELECT vi.id, vi.platform, vi.platform_user_id, vi.display_name, "
                "vi.web_user_id, vi.last_seen_at, wu.username, "
                "COALESCE(wu.hero_points, 0) AS hero_points "
                "FROM web_stream_viewer_identities vi "
                "LEFT JOIN web_users wu ON wu.id=vi.web_user_id "
                "WHERE EXISTS (SELECT 1 FROM web_stream_actions a "
                "WHERE a.session_id=:session_id AND a.platform=vi.platform "
                "AND a.platform_user_id=vi.platform_user_id) "
                "ORDER BY vi.last_seen_at DESC LIMIT 250"
            ), {"session_id": session["id"]}).mappings().all()
            analytics = _arena_analytics(db, int(session["id"]), now)
            broadcaster_feedback = db.execute(text(
                "SELECT feedback_signal FROM web_stream_feedback WHERE session_id=:session_id "
                "AND web_user_id=:user_id AND audience='broadcaster' LIMIT 1"
            ), {
                "session_id": session["id"], "user_id": request.web_user.id,
            }).scalar()
        else:
            arena_viewers = []
            questlink_actions = {}
    encounters = sorted([
        {"key": key, **definition}
        for key, definition in ENCOUNTER_CATALOG.items()
    ], key=lambda item: (item["game"], item["is_boss"], item["name"]))
    arena_events = [
        {"key": key, **definition}
        for key, definition in ARENA_EVENT_CATALOG.items()
    ]
    scene_bridge_urls = {}
    command_ingest_token = ""
    if session:
        command_ingest_token = build_command_ingest_token(
            session["public_id"], session["scene_key_version"],
        )
        for mode, scene_name in (("souls", "Souls Live"), ("horror", "Horror Live")):
            token = build_scene_bridge_token(
                session["public_id"], mode, session["scene_key_version"],
            )
            path = reverse(
                "questlog_web_stream_arena_scene_bridge",
                args=(session["public_id"], mode),
            )
            scene_bridge_urls[mode] = (
                request.build_absolute_uri(path)
                + "#" + urlencode({"token": token, "scene": scene_name})
            )
    return render(request, "questlog_web/stream_arena_control.html", {
        "web_user": request.web_user,
        "active_page": "stream_arena_control",
        "arena_session": dict(session) if session else None,
        "encounters": encounters,
        "encounter_games": ENCOUNTER_GAMES,
        "arena_events": arena_events,
        "arena_automation_rules": [dict(rule) for rule in automation_rules],
        "arena_viewers": [dict(viewer) for viewer in arena_viewers],
        "arena_analytics": analytics,
        "broadcaster_feedback": broadcaster_feedback,
        "scene_bridge_urls": scene_bridge_urls,
        "command_ingest_token": command_ingest_token,
        "questlink_actions": questlink_actions,
        "questlink_action_list": list(questlink_actions.values()),
        "horror_action_list": [
            {"command": command, **definition}
            for command, definition in HORROR_ACTION_CATALOG.items()
        ],
        "horror_meld_overlays": HORROR_MELD_OVERLAYS,
        "souls_meld_invocation_overlay": SOULS_MELD_INVOCATION_OVERLAY,
        "horror_event_feed_url": (
            request.build_absolute_uri(reverse(
                "questlog_web_api_stream_arena_events",
                args=(session["public_id"],),
            )) if session else ""
        ),
    })


@require_GET
@csp_update(
    SCRIPT_SRC=("https://packages.streamwithmeld.com",),
    CONNECT_SRC=("ws://127.0.0.1:13376", "ws://localhost:13376"),
)
def stream_arena_scene_bridge(request, public_id, mode):
    """Render a transparent local-only Meld scene observer."""
    try:
        bridge_mode = normalize_arena_mode(mode)
    except StreamArenaValidationError:
        return render(request, "questlog_web/stream_arena_scene_bridge.html", {
            "bridge_available": False,
        }, status=404)
    with get_db_session() as db:
        session = _play_session(db, public_id)
    if not session:
        return render(request, "questlog_web/stream_arena_scene_bridge.html", {
            "bridge_available": False,
        }, status=404)
    return render(request, "questlog_web/stream_arena_scene_bridge.html", {
        "bridge_available": True,
        "bridge_public_id": public_id,
        "bridge_mode": bridge_mode,
        "bridge_endpoint": reverse(
            "questlog_web_api_stream_arena_scene_mode", args=(public_id,),
        ),
    })


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_control(request):
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    action = str(payload.get("action") or "").strip().lower()
    if action not in {
        "spawn", "start_event", "cancel_event", "configure_automation",
        "save_automation_rule", "delete_automation_rule", "grant_hero_points",
        "configure_action_platforms", "set_active_mode", "rotate_scene_bridge_key",
        "configure_chaos", "test_chaos", "reset_chaos", "test_questlink",
        "questlink_test_status", "questlink_connection_status",
        "configure_questlink_economy", "configure_invocation_presentation",
    }:
        return JsonResponse({"ok": False, "error": "Unsupported arena action."}, status=400)
    encounter_key = str(payload.get("encounter_key") or "").strip().lower()
    if encounter_key and encounter_key not in ENCOUNTER_CATALOG:
        return JsonResponse({"ok": False, "error": "Unknown encounter."}, status=400)
    event_key = str(payload.get("event_key") or "").strip().lower()
    if action == "start_event" and event_key not in ARENA_EVENT_CATALOG:
        return JsonResponse({"ok": False, "error": "Unknown event format."}, status=400)
    if action == "start_event" and event_key == "community_raid" and encounter_key:
        if not ENCOUNTER_CATALOG[encounter_key]["is_boss"]:
            return JsonResponse({"ok": False, "error": "A raid target must be a boss."}, status=400)

    now = int(time.time())
    message_id = uuid.uuid4().hex
    with get_db_session() as db:
        session = _owner_session(db, request.web_user.id)
        if not session or session["status"] not in {"testing", "active"}:
            return JsonResponse({
                "ok": False,
                "error": "No active or testing arena session is available.",
            }, status=409)
        secret = getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY
        if action == "questlink_connection_status":
            return JsonResponse({
                "ok": True,
                "result": _questlink_connection_status(
                    db, request.web_user.id, now,
                ),
            })
        if action == "configure_invocation_presentation":
            presentation_mode = str(payload.get("presentation_mode") or "").strip().lower()
            if presentation_mode not in {"premade", "dynamic"}:
                return JsonResponse({
                    "ok": False,
                    "error": "Choose Premade or On-the-fly presentation mode.",
                }, status=400)
            db.execute(text(
                "UPDATE web_stream_sessions SET invocation_presentation_mode=:mode, "
                "updated_at=:now WHERE id=:session_id"
            ), {
                "mode": presentation_mode,
                "now": now,
                "session_id": session["id"],
            })
            db.commit()
            return JsonResponse({"ok": True, "result": {
                "presentation_mode": presentation_mode,
            }})
        if action == "configure_questlink_economy":
            economy_mode = str(payload.get("economy_mode") or "").strip().lower()
            if economy_mode not in {"test", "production"}:
                return JsonResponse({
                    "ok": False,
                    "error": "Choose Test or Production economy mode.",
                }, status=400)
            execution_mode = str(payload.get("execution_mode") or "").strip().lower()
            if execution_mode not in {"simulator", "live"}:
                return JsonResponse({
                    "ok": False,
                    "error": "Choose Simulator or Live Game execution mode.",
                }, status=400)
            hard_troll_enabled = payload.get("hard_troll_enabled", False)
            if not isinstance(hard_troll_enabled, bool):
                return JsonResponse({
                    "ok": False, "error": "Hard Troll mode must be explicitly chosen.",
                }, status=400)
            action_settings = payload.get("actions")
            if not isinstance(action_settings, dict):
                return JsonResponse({
                    "ok": False, "error": "QuestLink action prices are required.",
                }, status=400)
            normalized_actions = {}
            for capability_id, definition in QUESTLINK_ACTION_CATALOG.items():
                submitted = action_settings.get(capability_id)
                if not isinstance(submitted, dict):
                    return JsonResponse({
                        "ok": False,
                        "error": f"Configure {definition['label']} before saving.",
                    }, status=400)
                enabled = submitted.get("enabled")
                cost = submitted.get("hero_points_cost")
                if not isinstance(enabled, bool) or isinstance(cost, bool):
                    return JsonResponse({
                        "ok": False,
                        "error": f"{definition['label']} has invalid settings.",
                    }, status=400)
                try:
                    cost = int(cost)
                except (TypeError, ValueError):
                    return JsonResponse({
                        "ok": False,
                        "error": f"{definition['label']} needs a whole-number price.",
                    }, status=400)
                if cost < 0 or cost > 10_000:
                    return JsonResponse({
                        "ok": False,
                        "error": f"{definition['label']} must cost between 0 and 10,000 HP.",
                    }, status=400)
                normalized_actions[capability_id] = {
                    "enabled": enabled, "hero_points_cost": cost,
                }
            db.execute(text(
                "UPDATE web_stream_sessions SET questlink_economy_mode=:mode, "
                "questlink_execution_mode=:execution_mode, "
                "questlink_hard_troll_enabled=:hard_troll_enabled, "
                "updated_at=:now WHERE id=:session_id"
            ), {
                "mode": economy_mode, "execution_mode": execution_mode,
                "now": now, "session_id": session["id"],
                "hard_troll_enabled": 1 if hard_troll_enabled else 0,
            })
            for capability_id, configured in normalized_actions.items():
                db.execute(text(
                    "INSERT INTO web_stream_questlink_actions "
                    "(session_id, capability_id, enabled, hero_points_cost, created_at, updated_at) "
                    "VALUES (:session_id, :capability_id, :enabled, :cost, :now, :now) "
                    "ON DUPLICATE KEY UPDATE enabled=VALUES(enabled), "
                    "hero_points_cost=VALUES(hero_points_cost), updated_at=VALUES(updated_at)"
                ), {
                    "session_id": session["id"], "capability_id": capability_id,
                    "enabled": 1 if configured["enabled"] else 0,
                    "cost": configured["hero_points_cost"], "now": now,
                })
            db.commit()
            return JsonResponse({"ok": True, "result": {
                "economy_mode": economy_mode,
                "execution_mode": execution_mode,
                "hard_troll_enabled": hard_troll_enabled,
                "actions": normalized_actions,
            }})
        if action == "test_questlink":
            if session["active_mode"] != "souls":
                return JsonResponse({
                    "ok": False,
                    "error": "Switch to Souls Live before testing QuestLink.",
                }, status=409)
            capability = str(payload.get("capability_id") or "").strip().lower()
            if capability not in QUESTLINK_ACTION_CATALOG:
                return JsonResponse({
                    "ok": False, "error": "Choose a supported QuestLink test.",
                }, status=400)
            # Economy and execution are independent: Test + Live creates the
            # same live ticket with a zero Hero Point reservation.
            execution_mode = str(session["questlink_execution_mode"] or "simulator")
            if (
                execution_mode == "live"
                and capability not in MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS
            ):
                return JsonResponse({
                    "ok": False,
                    "error": "That power is not enabled for live-game execution.",
                    "code": "capability_not_allowed",
                }, status=409)
            configured_action = _questlink_action_settings(
                db, int(session["id"]),
            )[capability]
            if configured_action.get("hard_troll") and not bool(session["questlink_hard_troll_enabled"]):
                return JsonResponse({
                    "ok": False, "error": "Enable Hard Troll mode before testing this action.",
                }, status=409)
            if not configured_action["enabled"]:
                return JsonResponse({
                    "ok": False,
                    "error": f"{configured_action['label']} is disabled.",
                }, status=409)
            device_id = db.execute(text(
                "SELECT device_id FROM web_questlink_devices "
                "WHERE user_id=:user_id AND revoked_at IS NULL "
                "ORDER BY COALESCE(last_seen_at, created_at) DESC LIMIT 1"
            ), {"user_id": request.web_user.id}).scalar()
            if not device_id:
                return JsonResponse({
                    "ok": False,
                    "error": "Connect QuestLink for Windows before running this test.",
                }, status=409)
            economy_mode = str(session["questlink_economy_mode"] or "test")
            capability_tier = (
                "verified" if economy_mode == "production" else "testable"
            )
            hero_points_cost = (
                configured_action["hero_points_cost"]
                if economy_mode == "production" else 0
            )
            try:
                ticket = queue_stream_hero_point_ticket(
                    db,
                    device_id=device_id,
                    web_user_id=request.web_user.id,
                    stream_session_id=int(session["id"]),
                    request_id=f"broadcaster-test:{uuid.uuid4().hex}",
                    capability_id=capability,
                    parameters=configured_action["parameters"],
                    hero_points_cost=hero_points_cost,
                    viewer_display_name=request.web_user.username,
                    viewer_identity_id=f"questlog:user-{request.web_user.id}",
                    charge_during_testing=economy_mode == "production",
                    required_runtime_mode=execution_mode,
                    required_adapter_version=(
                        MORTAL_SHELL_2_LIVE_ADAPTER_VERSION
                        if execution_mode == "live" else None
                    ),
                    required_capability_tier=(
                        capability_tier if execution_mode == "live" else "verified"
                    ),
                    now=now,
                )
            except QuestLinkServiceError as exc:
                return JsonResponse({
                    "ok": False, "error": exc.message, "code": exc.code,
                }, status=exc.status)
            db.commit()
            hero_points_balance = db.execute(text(
                "SELECT COALESCE(hero_points, 0) FROM web_users "
                "WHERE id=:user_id LIMIT 1"
            ), {"user_id": request.web_user.id}).scalar()
            return JsonResponse({"ok": True, "result": {
                "ticket_id": ticket["ticket_id"],
                "capability_id": ticket["capability_id"],
                "hero_points_reserved": ticket["hero_points_reserved"],
                "hero_points_balance": int(hero_points_balance or 0),
                "economy_mode": economy_mode,
                "execution_mode": execution_mode,
                "status": "queued",
            }})
        if action == "questlink_test_status":
            ticket_id = str(payload.get("ticket_id") or "").strip()
            if not ticket_id.startswith("ticket-") or len(ticket_id) > 100:
                return JsonResponse({
                    "ok": False, "error": "The QuestLink test ticket is invalid.",
                }, status=400)
            result = db.execute(text(
                "SELECT t.status, t.settlement_status, t.hero_points_reserved, "
                "r.outcome, r.result_code, r.receipt_json, s.overlay_event_id "
                "FROM web_questlink_tickets t "
                "JOIN web_questlink_devices d ON d.id=t.device_record_id "
                "LEFT JOIN web_questlink_receipts r ON r.ticket_record_id=t.id "
                "LEFT JOIN web_questlink_ticket_settlements s "
                "ON s.ticket_record_id=t.id "
                "WHERE t.ticket_id=:ticket_id AND d.user_id=:user_id "
                "AND t.session_id=:session_id LIMIT 1"
            ), {
                "ticket_id": ticket_id,
                "user_id": request.web_user.id,
                "session_id": f"stream-{session['public_id']}",
            }).mappings().first()
            if not result:
                return JsonResponse({
                    "ok": False, "error": "QuestLink test ticket not found.",
                }, status=404)
            hero_points_balance = db.execute(text(
                "SELECT COALESCE(hero_points, 0) FROM web_users "
                "WHERE id=:user_id LIMIT 1"
            ), {"user_id": request.web_user.id}).scalar()
            receipt_error = _safe_questlink_receipt_error(result["receipt_json"])
            public_result = dict(result)
            public_result.pop("receipt_json", None)
            return JsonResponse({"ok": True, "result": {
                **public_result,
                "receipt_error": receipt_error,
                "hero_points_balance": int(hero_points_balance or 0),
            }})
        if action == "rotate_scene_bridge_key":
            db.execute(text(
                "UPDATE web_stream_sessions SET scene_key_version=scene_key_version+1, "
                "updated_at=:now WHERE id=:session_id"
            ), {"now": now, "session_id": session["id"]})
            db.commit()
            return JsonResponse({"ok": True, "result": {"rotated": True}})
        if action in {"configure_chaos", "test_chaos", "reset_chaos"}:
            try:
                chaos_mode = normalize_arena_mode(payload.get("mode"))
            except StreamArenaValidationError as exc:
                return JsonResponse({"ok": False, "error": exc.message}, status=exc.status)
            if chaos_mode != session["active_mode"]:
                return JsonResponse({
                    "ok": False,
                    "error": "Switch to that live mode before changing its Chaos meter.",
                    "code": "action_unavailable_in_current_mode",
                }, status=409)
            try:
                if action == "configure_chaos":
                    result = configure_chaos_meter(
                        db, int(session["id"]), chaos_mode,
                        payload.get("threshold_points"), now=now,
                    )
                elif action == "test_chaos":
                    amount = int(payload.get("points") or 0)
                    if not 1 <= amount <= 500:
                        raise ValueError("Test fill must be between 1 and 500 points")
                    result = record_chaos_event(
                        db, int(session["id"]), mode=chaos_mode,
                        source_type="broadcaster_test",
                        source_ref=uuid.uuid4().hex,
                        action_key="manual_test_fill",
                        base_points=amount,
                        metadata={"broadcaster_user_id": request.web_user.id},
                        now=now,
                    )
                else:
                    result = reset_chaos_meter(
                        db, int(session["id"]), chaos_mode, now=now,
                    )
            except StreamArenaValidationError as exc:
                return JsonResponse({
                    "ok": False,
                    "error": exc.message,
                    "code": exc.code,
                    "details": exc.details,
                }, status=exc.status)
            except (TypeError, ValueError) as exc:
                return JsonResponse({"ok": False, "error": public_validation_message(exc, 'Invalid Stream Arena settings.')}, status=400)
            db.commit()
            return JsonResponse({"ok": True, "result": result})
        if action == "set_active_mode":
            try:
                active_mode = normalize_arena_mode(payload.get("mode"))
            except StreamArenaValidationError as exc:
                return JsonResponse({"ok": False, "error": exc.message}, status=exc.status)
            previous_mode = session["active_mode"]
            if active_mode != previous_mode:
                db.execute(text(
                    "UPDATE web_stream_sessions SET active_mode=:active_mode, "
                    "updated_at=:now WHERE id=:session_id"
                ), {
                    "active_mode": active_mode,
                    "now": now,
                    "session_id": session["id"],
                })
                db.execute(text(
                    "INSERT INTO web_stream_overlay_events "
                    "(session_id, encounter_id, event_type, payload_json, created_at) "
                    "VALUES (:session_id, NULL, 'scene_mode_changed', :payload_json, :now)"
                ), {
                    "session_id": session["id"],
                    "payload_json": json.dumps({
                        "active_mode": active_mode,
                        "previous_mode": previous_mode,
                        "source": "questlog-broadcaster-control",
                    }, separators=(",", ":")),
                    "now": now,
                })
            db.commit()
            return JsonResponse({"ok": True, "result": {
                "active_mode": active_mode,
                "previous_mode": previous_mode,
            }})
        if session["active_mode"] != "souls" and action in {
            "spawn", "start_event", "configure_automation", "save_automation_rule",
        }:
            return JsonResponse({
                "ok": False,
                "error": "That Souls Live control is unavailable while Horror Live is active.",
                "code": "action_unavailable_in_current_mode",
                "details": {"active_mode": session["active_mode"], "action_mode": "souls"},
            }, status=409)
        if action == "configure_action_platforms":
            allow_twitch = payload.get("allow_twitch")
            allow_youtube = payload.get("allow_youtube")
            allow_stream_rewards = payload.get("allow_stream_rewards")
            if (
                not isinstance(allow_twitch, bool)
                or not isinstance(allow_youtube, bool)
                or not isinstance(allow_stream_rewards, bool)
            ):
                return JsonResponse({
                    "ok": False, "error": "Platform settings must be true or false.",
                }, status=400)
            if not allow_twitch and not allow_youtube:
                return JsonResponse({
                    "ok": False, "error": "Enable Twitch, YouTube, or both.",
                }, status=400)
            db.execute(text(
                "UPDATE web_stream_sessions SET allow_twitch_actions=:allow_twitch, "
                "allow_youtube_actions=:allow_youtube, "
                "allow_stream_rewards=:allow_stream_rewards, updated_at=:now "
                "WHERE id=:session_id"
            ), {
                "allow_twitch": 1 if allow_twitch else 0,
                "allow_youtube": 1 if allow_youtube else 0,
                "allow_stream_rewards": 1 if allow_stream_rewards else 0,
                "now": now, "session_id": session["id"],
            })
            db.commit()
            return JsonResponse({"ok": True, "result": {
                "allowed_platforms": [
                    platform for platform, enabled in (
                        ("twitch", allow_twitch), ("youtube", allow_youtube),
                    ) if enabled
                ],
                "stream_rewards_enabled": allow_stream_rewards,
            }})
        if action == "grant_hero_points":
            try:
                viewer_identity_id = int(payload.get("viewer_identity_id"))
                amount = int(payload.get("amount"))
            except (TypeError, ValueError):
                return JsonResponse({"ok": False, "error": "Choose a viewer and a valid point amount."}, status=400)
            if not 1 <= amount <= 100:
                return JsonResponse({"ok": False, "error": "A grant must be between 1 and 100 Hero Points."}, status=400)
            reason = " ".join(str(payload.get("reason") or "Broadcaster reward").split())[:120]
            identity = db.execute(text(
                "SELECT vi.id, vi.web_user_id, vi.display_name, vi.platform "
                "FROM web_stream_viewer_identities vi WHERE vi.id=:identity_id "
                "AND EXISTS (SELECT 1 FROM web_stream_actions a "
                "WHERE a.session_id=:session_id AND a.platform=vi.platform "
                "AND a.platform_user_id=vi.platform_user_id) FOR UPDATE"
            ), {
                "identity_id": viewer_identity_id,
                "session_id": session["id"],
            }).mappings().first()
            if not identity:
                return JsonResponse({"ok": False, "error": "Viewer was not found in this stream session."}, status=404)
            if identity["web_user_id"] is None:
                return JsonResponse({
                    "ok": False,
                    "error": "That viewer must link their Twitch or YouTube account to QuestLog first.",
                }, status=409)
            day_start = now - (now % 86400)
            granted_today = int(db.execute(text(
                "SELECT COALESCE(SUM(amount), 0) FROM web_stream_point_adjustments "
                "WHERE session_id=:session_id AND web_user_id=:user_id "
                "AND created_at>=:day_start"
            ), {
                "session_id": session["id"],
                "user_id": identity["web_user_id"],
                "day_start": day_start,
            }).scalar() or 0)
            if granted_today + amount > 500:
                return JsonResponse({
                    "ok": False,
                    "error": "This viewer has reached the 500-point daily broadcaster grant limit.",
                }, status=409)
            user = db.execute(text(
                "SELECT id, hero_points FROM web_users WHERE id=:user_id FOR UPDATE"
            ), {"user_id": identity["web_user_id"]}).first()
            if not user:
                return JsonResponse({"ok": False, "error": "Linked QuestLog account was not found."}, status=404)
            grant_ref = uuid.uuid4().hex
            db.execute(text(
                "UPDATE web_users SET hero_points=COALESCE(hero_points, 0)+:amount "
                "WHERE id=:user_id"
            ), {"amount": amount, "user_id": identity["web_user_id"]})
            db.execute(text(
                "INSERT INTO web_stream_point_adjustments "
                "(public_id, session_id, viewer_identity_id, web_user_id, "
                "granted_by_user_id, amount, reason, created_at) VALUES "
                "(:public_id, :session_id, :identity_id, :user_id, "
                ":granted_by, :amount, :reason, :now)"
            ), {
                "public_id": grant_ref, "session_id": session["id"],
                "identity_id": viewer_identity_id,
                "user_id": identity["web_user_id"],
                "granted_by": request.web_user.id,
                "amount": amount, "reason": reason, "now": now,
            })
            db.execute(text(
                "INSERT INTO web_hero_point_events "
                "(user_id, action_type, points, source, ref_id, created_at) "
                "VALUES (:user_id, 'stream_broadcaster_grant', :amount, "
                "'stream', :ref_id, :now)"
            ), {
                "user_id": identity["web_user_id"], "amount": amount,
                "ref_id": grant_ref, "now": now,
            })
            balance = int(user[1] or 0) + amount
            db.commit()
            return JsonResponse({"ok": True, "result": {
                "viewer_identity_id": viewer_identity_id,
                "display_name": identity["display_name"],
                "platform": identity["platform"],
                "amount": amount, "hero_points": balance,
            }})
        if action == "delete_automation_rule":
            try:
                rule_id = int(payload.get("rule_id"))
            except (TypeError, ValueError):
                return JsonResponse({"ok": False, "error": "Choose a valid timer."}, status=400)
            deleted = db.execute(text(
                "DELETE FROM web_stream_automation_rules WHERE id=:rule_id "
                "AND session_id=:session_id"
            ), {"rule_id": rule_id, "session_id": session["id"]})
            db.commit()
            if not deleted.rowcount:
                return JsonResponse({"ok": False, "error": "Timer was not found."}, status=404)
            return JsonResponse({"ok": True, "result": {"deleted_rule_id": rule_id}})
        if action == "save_automation_rule":
            if not isinstance(payload.get("enabled"), bool):
                return JsonResponse({"ok": False, "error": "Enabled must be true or false."}, status=400)
            try:
                interval_seconds = int(payload.get("interval_seconds") or 900)
                rule_id = int(payload["rule_id"]) if payload.get("rule_id") else None
            except (TypeError, ValueError):
                return JsonResponse({"ok": False, "error": "Choose a valid timer interval."}, status=400)
            try:
                result = save_stream_automation_rule(
                    db, int(session["id"]), rule_id=rule_id,
                    rule_name=payload.get("rule_name") or "",
                    enabled=payload["enabled"],
                    target_type=payload.get("target_type") or "encounter",
                    event_key=payload.get("event_key") or "",
                    interval_seconds=interval_seconds,
                    encounter_type=payload.get("encounter_type") or "mixed",
                    game_filter=payload.get("game_filter") or "", now=now,
                )
            except ValueError as exc:
                return JsonResponse({"ok": False, "error": public_validation_message(exc, 'Invalid Stream Arena settings.')}, status=400)
            db.commit()
            return JsonResponse({"ok": True, "result": result})
        if action == "configure_automation":
            if not isinstance(payload.get("enabled"), bool):
                return JsonResponse({"ok": False, "error": "Enabled must be true or false."}, status=400)
            try:
                interval_seconds = int(payload.get("interval_seconds") or 900)
            except (TypeError, ValueError):
                return JsonResponse({"ok": False, "error": "Choose a valid encounter interval."}, status=400)
            if not AUTOMATION_INTERVAL_MIN <= interval_seconds <= AUTOMATION_INTERVAL_MAX:
                return JsonResponse({
                    "ok": False,
                    "error": "Timed encounters must be between 5 and 120 minutes apart.",
                }, status=400)
            try:
                result = configure_stream_automation(
                    db,
                    int(session["id"]),
                    payload["enabled"],
                    interval_seconds,
                    payload.get("encounter_type") or "mixed",
                    payload.get("game_filter") or "",
                    now=now,
                )
            except ValueError as exc:
                return JsonResponse({"ok": False, "error": public_validation_message(exc, 'Invalid Stream Arena settings.')}, status=400)
            db.commit()
            return JsonResponse({"ok": True, "result": result})
        if action == "cancel_event":
            result = cancel_stream_event(db, int(session["id"]), now=now)
            db.commit()
            status = 200 if result.get("status") == "cancelled" else 409
            return JsonResponse({"ok": status == 200, "result": result}, status=status)
        if action == "start_event":
            result = start_stream_event(
                db,
                int(session["id"]),
                event_key,
                secret,
                now=now,
                requested_encounter=encounter_key,
            )
            db.commit()
            status = 200 if result.get("status") == "applied" else 409
            return JsonResponse({"ok": status == 200, "result": result}, status=status)
        event = {
            "event_id": f"web:{message_id}",
            "provider_message_id": message_id,
            "platform": "web",
            "platform_user_id": str(request.web_user.id),
            "sender_upid": f"{request.web_user.id};WEB",
            "streamer_upid": f"{request.web_user.id};WEB",
            "display_name": request.web_user.display_name or request.web_user.username,
            "command": "spawn",
            "command_arg": encounter_key,
            "occurred_at": now,
            "is_broadcaster": True,
        }
        inserted = db.execute(text(
            "INSERT INTO web_stream_actions "
            "(session_id, encounter_id, event_id, provider_message_id, platform, "
            "platform_user_id, sender_upid, display_name, command, occurred_at, "
            "verification_status, verification_ref, result_json, created_at, verified_at) "
            "VALUES (:session_id, :encounter_id, :event_id, :provider_message_id, "
            ":platform, :platform_user_id, :sender_upid, :display_name, :command, "
            ":occurred_at, 'verified', 'questlog-broadcaster-control', '{}', :now, :now)"
        ), {
            **event,
            "session_id": session["id"],
            "encounter_id": session["active_encounter_id"],
            "now": now,
        })
        result = process_verified_action(
            db,
            int(session["id"]),
            int(inserted.lastrowid),
            event,
            secret,
            now=now,
        )
        db.commit()
    status = 200 if result.get("status") == "applied" else 409
    return JsonResponse({"ok": status == 200, "result": result}, status=status)


@web_login_required
@add_web_user_context
@labs_feature_required("stream_arena")
def stream_arena_play(request, public_id):
    """Canonical viewer hub for play, powers, rewards, identity, and loadout."""
    with get_db_session() as db:
        session = _play_session(db, public_id)
        if not session:
            return render(request, "questlog_web/stream_arena_play.html", {
                "web_user": request.web_user,
                "active_page": "stream_arena_play",
                "arena_session": None,
            }, status=404)
        encounter = None
        party_size = 0
        if session["active_mode"] == "souls" and session["active_encounter_id"]:
            encounter = db.execute(text(
                "SELECT id, encounter_name, game_name, tier, is_boss, status, "
                "max_hp, current_hp, expires_at FROM web_stream_encounters "
                "WHERE id=:encounter_id AND session_id=:session_id LIMIT 1"
            ), {
                "encounter_id": session["active_encounter_id"],
                "session_id": session["id"],
            }).mappings().first()
            party_size = int(db.execute(text(
                "SELECT COUNT(*) FROM web_stream_party_members "
                "WHERE encounter_id=:encounter_id AND joined=1"
            ), {"encounter_id": session["active_encounter_id"]}).scalar() or 0)
        feedback = db.execute(text(
            "SELECT feedback_signal, message FROM web_stream_feedback "
            "WHERE session_id=:session_id AND web_user_id=:user_id "
            "AND audience='viewer' LIMIT 1"
        ), {
            "session_id": session["id"], "user_id": request.web_user.id,
        }).mappings().first()
        questlink_powers = _viewer_power_catalog(
            db, request.web_user, int(session["id"]), int(time.time()),
        )
        _ensure_player_state(db, request.web_user.id, int(time.time()))
        db.commit()
        loadout = _loadout_data(db, request.web_user.id)
        loadout_groups = [
            {
                "slot": slot,
                "label": label,
                "items": [item for item in loadout["items"] if item["type"] == slot],
            }
            for slot, label in (
                ("weapon", "Weapons"), ("spell", "Spells"),
                ("armor", "Armor"), ("talisman", "Talismans"),
            )
        ]
    allowed_platforms = _allowed_action_platforms(session)
    linked_identities = _linked_button_identities(request.web_user)
    identity_choices = [
        {
            "platform": platform,
            "label": "Twitch" if platform == "twitch" else "YouTube",
            "linked": platform in linked_identities,
            "username": linked_identities.get(platform, {}).get("platform_username", ""),
        }
        for platform in allowed_platforms
    ]
    selected_identity = _button_identity(request.web_user, allowed_platforms)
    return render(request, "questlog_web/stream_arena_play.html", {
        "web_user": request.web_user,
        "active_page": "stream_arena_play",
        "arena_session": dict(session),
        "encounter": dict(encounter) if encounter else None,
        "party_size": party_size,
        "button_identity": selected_identity,
        "identity_choices": identity_choices,
        "linked_identity_count": sum(1 for choice in identity_choices if choice["linked"]),
        "selected_platform": selected_identity["platform"] if selected_identity else "",
        "allowed_platforms": allowed_platforms,
        "stream_rewards_enabled": bool(
            session["allow_stream_rewards"] and session["active_mode"] == "souls"
        ),
        "stream_rewards": [
            {"key": key, **definition}
            for key, definition in STREAM_REWARD_CATALOG.items()
        ],
        "hero_points": int(request.web_user.hero_points or 0),
        "viewer_feedback": dict(feedback) if feedback else None,
        "questlink_powers": questlink_powers,
        "horror_actions": [
            {"command": command, **definition}
            for command, definition in HORROR_ACTION_CATALOG.items()
        ],
        "viewer_level": int(request.web_user.web_level or 1),
        "loadout": loadout,
        "loadout_groups": loadout_groups,
    })


@web_login_required
@labs_feature_required("stream_arena")
def stream_arena_play_legacy(request, public_id):
    """Preserve previously shared /play/ links while using one canonical URL."""
    target = reverse("questlog_web_stream_arena_play", args=[public_id], query=request.GET)
    return redirect(target, permanent=True)


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_play_action(request, public_id):
    """Send an authenticated button through the same engine as verified chat."""
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    requested_command = str(payload.get("command") or "").strip().lower()
    command = {"roll": "dodge"}.get(requested_command, requested_command)
    if command not in ({"join", "points"} | SOULS_COMMANDS | HORROR_COMMANDS):
        return JsonResponse({"ok": False, "error": "That viewer action is not available."}, status=400)
    try:
        request_id = uuid.UUID(str(payload.get("request_id") or "")).hex
    except (TypeError, ValueError, AttributeError):
        return JsonResponse({"ok": False, "error": "A valid request ID is required."}, status=400)

    now = int(time.time())
    display_name = request.web_user.display_name or request.web_user.username
    with get_db_session() as db:
        session = _play_session(db, public_id)
        if not session:
            return JsonResponse({"ok": False, "error": "This Stream Arena is not active."}, status=404)
        requested_mode = payload.get("mode")
        try:
            action_mode = validate_action_mode(
                command, session["active_mode"], requested_mode=requested_mode,
            )
        except StreamArenaValidationError as exc:
            return JsonResponse({
                "ok": False,
                "error": exc.message,
                "code": exc.code,
                "details": exc.details,
            }, status=exc.status)
        allowed_platforms = _allowed_action_platforms(session)
        requested_platform = str(payload.get("platform") or "").strip().lower()
        if requested_platform not in allowed_platforms:
            return JsonResponse({
                "ok": False,
                "error": "That platform is not enabled by this broadcaster.",
            }, status=403)
        identity = _button_identity(
            request.web_user, allowed_platforms, requested_platform=requested_platform,
        )
        if not identity:
            label = "Twitch" if requested_platform == "twitch" else "YouTube"
            return JsonResponse({
                "ok": False,
                "error": f"Connect your {label} account to use {label} Arena controls.",
            }, status=409)
        event_id = f"web-button:{request.web_user.id}:{request_id}"
        recent_count = int(db.execute(text(
            "SELECT COUNT(*) FROM web_stream_actions WHERE session_id=:session_id "
            "AND platform=:platform AND platform_user_id=:platform_user_id "
            "AND verification_ref='questlog-authenticated-button' AND created_at>=:since"
        ), {
            "session_id": session["id"], "platform": identity["platform"],
            "platform_user_id": identity["platform_user_id"], "since": now - 60,
        }).scalar() or 0)
        if recent_count >= 30:
            return JsonResponse({
                "ok": False, "error": "Too many button presses. Wait a moment and try again.",
            }, status=429)
        claimed_identity = _claim_button_identity(
            db, request.web_user, identity, display_name, now,
        )
        if not claimed_identity:
            return JsonResponse({
                "ok": False,
                "error": "That streaming identity is already linked to another QuestLog account.",
            }, status=409)
        event = {
            "event_id": event_id,
            "provider_message_id": request_id,
            "platform": identity["platform"],
            "platform_user_id": identity["platform_user_id"],
            "sender_upid": f"{identity['platform_user_id']};{identity['platform'].upper()}",
            "streamer_upid": f"{session['owner_user_id']};WEB",
            "display_name": display_name,
            "command": command,
            "command_arg": "",
            "occurred_at": now,
            "is_broadcaster": request.web_user.id == session["owner_user_id"],
            "action_mode": action_mode,
        }
        inserted = db.execute(text(
            "INSERT IGNORE INTO web_stream_actions "
            "(session_id, encounter_id, event_id, provider_message_id, platform, "
            "platform_user_id, sender_upid, display_name, command, occurred_at, "
            "verification_status, verification_ref, result_json, created_at, verified_at) "
            "VALUES (:session_id, :encounter_id, :event_id, :provider_message_id, "
            ":platform, :platform_user_id, :sender_upid, :display_name, :command, "
            ":occurred_at, 'verified', 'questlog-authenticated-button', '{}', :now, :now)"
        ), {
            **event, "session_id": session["id"],
            "encounter_id": session["active_encounter_id"], "now": now,
        })
        action_row = db.execute(text(
            "SELECT id, verification_status, result_json FROM web_stream_actions "
            "WHERE session_id=:session_id AND event_id=:event_id LIMIT 1"
        ), {"session_id": session["id"], "event_id": event_id}).mappings().first()
        if inserted.rowcount:
            secret = getattr(settings, "STREAM_ARENA_COMBAT_SECRET", "") or settings.SECRET_KEY
            result = process_verified_action(
                db, int(session["id"]), int(action_row["id"]), event, secret, now=now,
            )
        else:
            result = json.loads(action_row["result_json"] or "{}")
        db.commit()
    status = 200 if result.get("status") == "applied" else 409
    return JsonResponse({
        "ok": status == 200, "result": result,
        "identity": {"platform": identity["platform"], "label": identity["label"]},
    }, status=status)


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_questlink(request, public_id):
    """Queue or inspect a viewer-funded live QuestLink game action."""
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    operation = str(payload.get("operation") or "queue").strip().lower()
    if operation not in {"queue", "status", "unlock"}:
        return JsonResponse({"ok": False, "error": "Unsupported QuestLink operation."}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        session = _play_session(db, public_id)
        if not session:
            return JsonResponse({"ok": False, "error": "This Stream Arena is not active."}, status=404)
        session_ticket_id = f"stream-{session['public_id']}"
        if operation == "unlock":
            capability_id = str(payload.get("capability_id") or "").strip().lower()
            action = QUESTLINK_ACTION_CATALOG.get(capability_id)
            if not action:
                return JsonResponse({"ok": False, "error": "That power does not exist."}, status=404)
            _ensure_power_entitlements(db, request.web_user, now)
            existing = db.execute(text(
                "SELECT acquisition_type FROM web_stream_power_entitlements "
                "WHERE web_user_id=:user_id AND game_key='mortal_shell_2' "
                "AND capability_id=:capability_id LIMIT 1"
            ), {"user_id": request.web_user.id, "capability_id": capability_id}).scalar()
            if existing:
                db.commit()
                balance = int(db.execute(text(
                    "SELECT COALESCE(hero_points,0) FROM web_users WHERE id=:user_id"
                ), {"user_id": request.web_user.id}).scalar() or 0)
                return JsonResponse({"ok": True, "result": {
                    "capability_id": capability_id, "owned": True,
                    "acquisition_type": str(existing), "hero_points": balance,
                    "duplicate": True,
                }})
            unlock = action["unlock"]
            if unlock["type"] == "starter":
                return JsonResponse({"ok": False, "error": "This is a free starter power."}, status=409)
            try:
                request_id = uuid.UUID(str(payload.get("request_id") or "")).hex
            except (TypeError, ValueError, AttributeError):
                return JsonResponse({"ok": False, "error": "A valid request ID is required."}, status=400)
            previous = db.execute(text(
                "SELECT capability_id, hero_points_cost, status FROM "
                "web_stream_power_unlocks WHERE web_user_id=:user_id "
                "AND request_id=:request_id LIMIT 1"
            ), {"user_id": request.web_user.id, "request_id": request_id}).mappings().first()
            if previous:
                if previous["capability_id"] != capability_id:
                    return JsonResponse({"ok": False, "error": "That request ID was already used."}, status=409)
                balance = int(db.execute(text(
                    "SELECT COALESCE(hero_points,0) FROM web_users WHERE id=:user_id"
                ), {"user_id": request.web_user.id}).scalar() or 0)
                return JsonResponse({"ok": True, "result": {
                    "capability_id": capability_id,
                    "owned": previous["status"] == "owned",
                    "hero_points_spent": int(previous["hero_points_cost"]),
                    "hero_points": balance, "duplicate": True,
                }})
            user_row = db.execute(text(
                "SELECT hero_points FROM web_users WHERE id=:user_id FOR UPDATE"
            ), {"user_id": request.web_user.id}).mappings().first()
            cost = int(unlock["hp_cost"])
            balance = int(user_row["hero_points"] or 0)
            if balance < cost:
                return JsonResponse({
                    "ok": False,
                    "error": f"You need {cost} Hero Points to own this power forever, but have {balance}.",
                    "code": "insufficient_hero_points",
                }, status=409)
            catalog = load_ms2_action_catalog()
            db.execute(text(
                "INSERT INTO web_stream_power_unlocks "
                "(request_id, web_user_id, game_key, capability_id, "
                "hero_points_cost, status, created_at) VALUES "
                "(:request_id, :user_id, :game_key, :capability_id, :cost, 'owned', :now)"
            ), {
                "request_id": request_id, "user_id": request.web_user.id,
                "game_key": catalog["game_key"], "capability_id": capability_id,
                "cost": cost, "now": now,
            })
            db.execute(text(
                "UPDATE web_users SET hero_points=hero_points-:cost WHERE id=:user_id"
            ), {"cost": cost, "user_id": request.web_user.id})
            db.execute(text(
                "INSERT INTO web_hero_point_events "
                "(user_id, action_type, points, source, ref_id, created_at) "
                "VALUES (:user_id, 'game_power_unlock', :points, 'stream', :ref_id, :now)"
            ), {
                "user_id": request.web_user.id, "points": -cost,
                "ref_id": request_id, "now": now,
            })
            db.execute(text(
                "INSERT INTO web_stream_power_entitlements "
                "(web_user_id, game_key, capability_id, acquisition_type, "
                "acquisition_ref, hero_points_paid, catalog_version, acquired_at) "
                "VALUES (:user_id, :game_key, :capability_id, 'hero_points', "
                ":acquisition_ref, :cost, :catalog_version, :now)"
            ), {
                "user_id": request.web_user.id, "game_key": catalog["game_key"],
                "capability_id": capability_id,
                "acquisition_ref": f"unlock:{request_id}", "cost": cost,
                "catalog_version": catalog["catalog_version"], "now": now,
            })
            db.commit()
            return JsonResponse({"ok": True, "result": {
                "capability_id": capability_id, "owned": True,
                "acquisition_type": "hero_points", "hero_points_spent": cost,
                "hero_points": balance - cost,
            }})
        if operation == "status":
            ticket_id = str(payload.get("ticket_id") or "").strip()
            if not ticket_id.startswith("ticket-") or len(ticket_id) > 100:
                return JsonResponse({"ok": False, "error": "The QuestLink ticket is invalid."}, status=400)
            result = db.execute(text(
                "SELECT t.status, t.settlement_status, t.hero_points_reserved, "
                "t.receipt_failure_count, t.last_receipt_error, r.outcome, "
                "r.result_code, s.overlay_event_id FROM web_questlink_tickets t "
                "LEFT JOIN web_questlink_receipts r ON r.ticket_record_id=t.id "
                "LEFT JOIN web_questlink_ticket_settlements s ON s.ticket_record_id=t.id "
                "WHERE t.ticket_id=:ticket_id AND t.user_id=:user_id "
                "AND t.session_id=:session_id LIMIT 1"
            ), {
                "ticket_id": ticket_id,
                "user_id": request.web_user.id,
                "session_id": session_ticket_id,
            }).mappings().first()
            if not result:
                return JsonResponse({"ok": False, "error": "QuestLink ticket not found."}, status=404)
            balance = int(db.execute(text(
                "SELECT COALESCE(hero_points,0) FROM web_users WHERE id=:user_id"
            ), {"user_id": request.web_user.id}).scalar() or 0)
            return JsonResponse({"ok": True, "result": {
                **dict(result), "hero_points": balance,
            }})

        if session["active_mode"] != "souls":
            return JsonResponse({
                "ok": False, "error": "Live game powers are only available during Souls Live.",
            }, status=409)
        if session["questlink_execution_mode"] != "live":
            return JsonResponse({"ok": False, "error": "The broadcaster has paused live game powers."}, status=409)
        capability_id = str(payload.get("capability_id") or "").strip().lower()
        action = QUESTLINK_ACTION_CATALOG.get(capability_id)
        if not action:
            return JsonResponse({"ok": False, "error": "That live game power is unavailable."}, status=400)
        _ensure_power_entitlements(db, request.web_user, now)
        owned = db.execute(text(
            "SELECT 1 FROM web_stream_power_entitlements "
            "WHERE web_user_id=:user_id AND game_key='mortal_shell_2' "
            "AND capability_id=:capability_id LIMIT 1"
        ), {"user_id": request.web_user.id, "capability_id": capability_id}).scalar()
        if not owned:
            return JsonResponse({
                "ok": False, "error": "Unlock this power before using it.",
                "code": "power_not_owned",
            }, status=403)
        configured = _questlink_action_settings(db, int(session["id"]))[capability_id]
        if configured.get("hard_troll") and not bool(session["questlink_hard_troll_enabled"]):
            return JsonResponse({
                "ok": False, "error": "The broadcaster has not enabled Hard Troll mode.",
            }, status=409)
        if not configured["enabled"]:
            return JsonResponse({"ok": False, "error": f"{action['label']} is paused by the broadcaster."}, status=409)
        try:
            request_id = uuid.UUID(str(payload.get("request_id") or "")).hex
        except (TypeError, ValueError, AttributeError):
            return JsonResponse({"ok": False, "error": "A valid request ID is required."}, status=400)

        allowed_platforms = _allowed_action_platforms(session)
        requested_platform = str(payload.get("platform") or "").strip().lower()
        if requested_platform not in allowed_platforms:
            return JsonResponse({"ok": False, "error": "That platform is not enabled."}, status=403)
        identity = _button_identity(
            request.web_user, allowed_platforms,
            requested_platform=requested_platform,
        )
        if not identity:
            return JsonResponse({"ok": False, "error": "Connect an enabled stream identity first."}, status=409)
        display_name = request.web_user.display_name or request.web_user.username
        claimed_identity = _claim_button_identity(
            db, request.web_user, identity, display_name, now,
        )
        if not claimed_identity:
            return JsonResponse({"ok": False, "error": "That stream identity belongs to another account."}, status=409)

        recent = db.execute(text(
            "SELECT queued_at FROM web_questlink_tickets WHERE user_id=:user_id "
            "AND session_id=:session_id AND capability_id=:capability_id "
            "ORDER BY id DESC LIMIT 1"
        ), {
            "user_id": request.web_user.id, "session_id": session_ticket_id,
            "capability_id": capability_id,
        }).scalar()
        cooldown = int(action["cooldown_seconds"])
        if recent and now - int(recent) < cooldown:
            return JsonResponse({
                "ok": False, "error": f"{action['label']} is cooling down.",
                "retry_after": cooldown - (now - int(recent)),
            }, status=429)

        device = db.execute(text(
            "SELECT device_id, last_verified_capabilities_json, "
            "last_testable_capabilities_json "
            "FROM web_questlink_devices "
            "WHERE user_id=:owner_id AND revoked_at IS NULL "
            "AND last_runtime_mode='live' AND last_adapter_version=:adapter_version "
            "AND last_runtime_at>=:connected_since "
            "ORDER BY last_runtime_at DESC LIMIT 1"
        ), {
            "owner_id": session["owner_user_id"],
            "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
            "connected_since": now - 20,
        }).mappings().first()
        if not device:
            return JsonResponse({
                "ok": False,
                "error": "QuestLink is not currently connected to the broadcaster's live game.",
            }, status=409)
        try:
            economy_mode = str(session["questlink_economy_mode"] or "test")
            roster_column = (
                "last_verified_capabilities_json"
                if economy_mode == "production"
                else "last_testable_capabilities_json"
            )
            advertised_capabilities = set(json.loads(
                device[roster_column] or "[]"
            ))
        except (TypeError, ValueError):
            advertised_capabilities = set()
        if capability_id not in advertised_capabilities:
            return JsonResponse({
                "ok": False,
                "error": f"The live adapter is not advertising {capability_id} for the current economy mode.",
                "code": "capability_not_verified",
            }, status=409)
        cost = (
            int(configured["hero_points_cost"])
            if session["questlink_economy_mode"] == "production" else 0
        )
        try:
            ticket = queue_stream_hero_point_ticket(
                db,
                device_id=device["device_id"],
                web_user_id=request.web_user.id,
                stream_session_id=int(session["id"]),
                request_id=f"viewer:{session['id']}:{request.web_user.id}:{request_id}",
                capability_id=capability_id,
                parameters=configured["parameters"],
                hero_points_cost=cost,
                viewer_display_name=display_name,
                viewer_identity_id=(
                    f"{identity['platform']}:{identity['platform_user_id']}"
                ),
                charge_during_testing=(
                    session["questlink_economy_mode"] == "production"
                ),
                required_runtime_mode="live",
                required_adapter_version=MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
                required_capability_tier=(
                    "verified"
                    if session["questlink_economy_mode"] == "production"
                    else "testable"
                ),
                now=now,
            )
        except QuestLinkServiceError as exc:
            return JsonResponse({
                "ok": False, "error": exc.message, "code": exc.code,
            }, status=exc.status)
        db.commit()
        balance = int(db.execute(text(
            "SELECT COALESCE(hero_points,0) FROM web_users WHERE id=:user_id"
        ), {"user_id": request.web_user.id}).scalar() or 0)
        return JsonResponse({"ok": True, "result": {
            "ticket_id": ticket["ticket_id"],
            "capability_id": capability_id,
            "hero_points_reserved": int(ticket["hero_points_reserved"]),
            "hero_points": balance,
            "status": "queued",
            "cooldown_seconds": cooldown,
            "cooldown_until": now + cooldown,
        }})


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_redeem(request, public_id):
    """Redeem Hero Points for a named, rate-limited Hero Invocation."""
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    reward_key = str(payload.get("reward_key") or "").strip().lower()
    reward = STREAM_REWARD_CATALOG.get(reward_key)
    if not reward:
        return JsonResponse({"ok": False, "error": "That Hero Invocation is not available."}, status=400)
    try:
        request_id = uuid.UUID(str(payload.get("request_id") or "")).hex
    except (TypeError, ValueError, AttributeError):
        return JsonResponse({"ok": False, "error": "A valid request ID is required."}, status=400)

    now = int(time.time())
    display_name = request.web_user.display_name or request.web_user.username
    with get_db_session() as db:
        session = _play_session(db, public_id)
        if not session:
            return JsonResponse({"ok": False, "error": "This Stream Arena is not active."}, status=404)
        if session["active_mode"] != "souls":
            return JsonResponse({
                "ok": False,
                "error": "Hero Invocations are only available during Souls Live.",
                "code": "action_unavailable_in_current_mode",
            }, status=409)
        if not bool(session["allow_stream_rewards"]):
            return JsonResponse({
                "ok": False, "error": "The broadcaster has paused Hero Invocations.",
            }, status=403)
        db.execute(text(
            "SELECT id FROM web_stream_sessions WHERE id=:session_id FOR UPDATE"
        ), {"session_id": session["id"]}).first()
        allowed_platforms = _allowed_action_platforms(session)
        requested_platform = str(payload.get("platform") or "").strip().lower()
        if requested_platform not in allowed_platforms:
            return JsonResponse({
                "ok": False, "error": "That platform is not enabled by this broadcaster.",
            }, status=403)
        identity = _button_identity(
            request.web_user, allowed_platforms, requested_platform=requested_platform,
        )
        if not identity:
            label = "Twitch" if requested_platform == "twitch" else "YouTube"
            return JsonResponse({
                "ok": False,
                "error": f"Connect your {label} account to redeem rewards here.",
            }, status=409)
        claimed_identity = _claim_button_identity(
            db, request.web_user, identity, display_name, now,
        )
        if not claimed_identity:
            return JsonResponse({
                "ok": False,
                "error": "That streaming identity is already linked to another QuestLog account.",
            }, status=409)

        existing = db.execute(text(
            "SELECT public_id, reward_key, hero_points_cost, status FROM "
            "web_stream_reward_redemptions WHERE session_id=:session_id "
            "AND web_user_id=:user_id AND request_id=:request_id LIMIT 1"
        ), {
            "session_id": session["id"], "user_id": request.web_user.id,
            "request_id": request_id,
        }).mappings().first()
        if existing:
            balance = int(db.execute(text(
                "SELECT COALESCE(hero_points, 0) FROM web_users WHERE id=:user_id"
            ), {"user_id": request.web_user.id}).scalar() or 0)
            return JsonResponse({"ok": True, "result": {
                **dict(existing), "duplicate": True, "hero_points": balance,
                "reward_name": STREAM_REWARD_CATALOG[existing["reward_key"]]["name"],
            }})

        most_recent = db.execute(text(
            "SELECT reward_key, created_at FROM web_stream_reward_redemptions "
            "WHERE session_id=:session_id ORDER BY created_at DESC LIMIT 1"
        ), {"session_id": session["id"]}).mappings().first()
        recent_effect_seconds = 8
        if most_recent:
            recent_reward = STREAM_REWARD_CATALOG.get(most_recent["reward_key"], {})
            recent_effect_seconds = max(
                8, (int(recent_reward.get("duration_ms", 7000)) + 999) // 1000,
            )
        if most_recent and now - int(most_recent["created_at"]) < recent_effect_seconds:
            return JsonResponse({
                "ok": False, "error": "Another Hero Invocation is still playing.",
                "retry_after": recent_effect_seconds - (now - int(most_recent["created_at"])),
            }, status=429)
        viewer_recent = db.execute(text(
            "SELECT created_at FROM web_stream_reward_redemptions "
            "WHERE session_id=:session_id AND web_user_id=:user_id "
            "AND reward_key=:reward_key ORDER BY created_at DESC LIMIT 1"
        ), {
            "session_id": session["id"], "user_id": request.web_user.id,
            "reward_key": reward_key,
        }).scalar()
        cooldown = int(reward["cooldown_seconds"])
        if viewer_recent and now - int(viewer_recent) < cooldown:
            return JsonResponse({
                "ok": False,
                "error": f"{reward['name']} is still cooling down.",
                "retry_after": cooldown - (now - int(viewer_recent)),
            }, status=429)

        user = db.execute(text(
            "SELECT id, hero_points FROM web_users WHERE id=:user_id FOR UPDATE"
        ), {"user_id": request.web_user.id}).first()
        if not user:
            return JsonResponse({"ok": False, "error": "QuestLog account was not found."}, status=404)
        balance = int(user[1] or 0)
        preview = session["status"] == "testing"
        cost = int(reward["cost"])
        charged = 0 if preview else cost
        if balance < charged:
            return JsonResponse({
                "ok": False,
                "error": f"You need {cost} Hero Points but only have {balance}.",
            }, status=409)

        receipt = uuid.uuid4().hex
        redemption_status = "test_only" if preview else "applied"
        db.execute(text(
            "INSERT INTO web_stream_reward_redemptions "
            "(public_id, request_id, session_id, web_user_id, viewer_identity_id, "
            "reward_key, hero_points_cost, status, created_at) VALUES "
            "(:public_id, :request_id, :session_id, :user_id, :identity_id, "
            ":reward_key, :cost, :status, :now)"
        ), {
            "public_id": receipt, "request_id": request_id,
            "session_id": session["id"], "user_id": request.web_user.id,
            "identity_id": claimed_identity["id"], "reward_key": reward_key,
            "cost": charged, "status": redemption_status, "now": now,
        })
        if charged:
            db.execute(text(
                "UPDATE web_users SET hero_points=hero_points-:cost WHERE id=:user_id"
            ), {"cost": charged, "user_id": request.web_user.id})
            db.execute(text(
                "INSERT INTO web_hero_point_events "
                "(user_id, action_type, points, source, ref_id, created_at) "
                "VALUES (:user_id, 'stream_reward_redeem', :points, 'stream', :ref_id, :now)"
            ), {
                "user_id": request.web_user.id, "points": -charged,
                "ref_id": receipt, "now": now,
            })
        event_payload = {
            "redemption_id": receipt,
            "reward_key": reward_key,
            "reward_name": reward["name"],
            "effect": reward["effect"],
            "duration_ms": int(reward["duration_ms"]),
            "rarity": reward["rarity"],
            "tagline": reward["tagline"],
            "sound_cue": reward["sound_cue"],
            "invocation_verb": reward["invocation_verb"],
            "viewer_title": reward.get("viewer_title", "QuestLog Hero"),
            "display_name": display_name,
            "platform": identity["platform"],
            "avatar_url": _platform_avatar_url(
                db, request.web_user, identity["platform"],
            ),
            "hero_points_cost": charged,
            "test_only": preview,
        }
        db.execute(text(
            "INSERT INTO web_stream_overlay_events "
            "(session_id, encounter_id, event_type, payload_json, created_at) "
            "VALUES (:session_id, :encounter_id, 'stream_reward_redeemed', "
            ":payload_json, :now)"
        ), {
            "session_id": session["id"],
            "encounter_id": session["active_encounter_id"],
            "payload_json": json.dumps(event_payload, separators=(",", ":")),
            "now": now,
        })
        chaos_result = None
        if charged:
            chaos_result = record_chaos_event(
                db,
                int(session["id"]),
                mode="souls",
                source_type="hero_point_redemption",
                source_ref=receipt,
                action_key="cosmetic",
                base_points=CHAOS_ACTION_WEIGHTS["souls"]["cosmetic"],
                metadata={
                    "web_user_id": request.web_user.id,
                    "reward_key": reward_key,
                    "hero_points_cost": charged,
                },
                now=now,
            )
        db.commit()
    return JsonResponse({"ok": True, "result": {
        **event_payload,
        "status": redemption_status,
        "hero_points": balance - charged,
        "cooldown_seconds": cooldown,
        "chaos": chaos_result,
    }})


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_feedback(request, public_id):
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    signal = str(payload.get("signal") or "").strip().lower()
    audience_request = str(payload.get("audience") or "viewer").strip().lower()
    allowed = {"loved_it", "use_again", "needs_work", "creator_tools"}
    if signal not in allowed:
        return JsonResponse({"ok": False, "error": "Choose a feedback option."}, status=400)
    message = " ".join(str(payload.get("message") or "").split())[:500]
    now = int(time.time())
    with get_db_session() as db:
        session = _play_session(db, public_id)
        if not session:
            return JsonResponse({"ok": False, "error": "This Stream Arena is not active."}, status=404)
        audience = (
            "broadcaster"
            if audience_request == "broadcaster" and request.web_user.id == session["owner_user_id"]
            else "viewer"
        )
        if signal == "creator_tools" and audience != "broadcaster":
            return JsonResponse({"ok": False, "error": "Broadcaster feedback only."}, status=403)
        db.execute(text(
            "INSERT INTO web_stream_feedback "
            "(public_id, session_id, web_user_id, audience, feedback_signal, message, created_at, updated_at) "
            "VALUES (:public_id, :session_id, :user_id, :audience, :signal, :message, :now, :now) "
            "ON DUPLICATE KEY UPDATE feedback_signal=VALUES(feedback_signal), message=VALUES(message), "
            "updated_at=VALUES(updated_at)"
        ), {
            "public_id": uuid.uuid4().hex, "session_id": session["id"],
            "user_id": request.web_user.id, "audience": audience,
            "signal": signal, "message": message or None, "now": now,
        })
        db.commit()
    return JsonResponse({"ok": True, "feedback": {"audience": audience, "signal": signal}})


@web_login_required
@add_web_user_context
@labs_feature_required("stream_arena")
def stream_arena_loadout(request):
    try:
        loadout_mode = normalize_arena_mode(request.GET.get("mode") or "souls")
    except StreamArenaValidationError:
        loadout_mode = "souls"
    now = int(time.time())
    with get_db_session() as db:
        _ensure_player_state(db, request.web_user.id, now)
        db.commit()
        loadout = _loadout_data(db, request.web_user.id)
    loadout_groups = [
        {
            "slot": slot,
            "label": label,
            "items": [item for item in loadout["items"] if item["type"] == slot],
        }
        for slot, label in (
            ("weapon", "Weapons"), ("spell", "Spells"),
            ("armor", "Armor"), ("talisman", "Talismans"),
        )
    ]
    return render(request, "questlog_web/stream_arena_loadout.html", {
        "web_user": request.web_user,
        "active_page": "stream_arena_loadout",
        "loadout": loadout,
        "loadout_groups": loadout_groups,
        "loadout_mode": loadout_mode,
    })


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_loadout(request):
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    try:
        loadout_mode = normalize_arena_mode(payload.get("mode") or "souls")
    except StreamArenaValidationError as exc:
        return JsonResponse({"ok": False, "error": exc.message}, status=exc.status)
    if loadout_mode != "souls":
        return JsonResponse({
            "ok": False,
            "error": "Souls equipment cannot be equipped in a Horror Live loadout.",
            "code": "action_unavailable_in_current_mode",
        }, status=409)
    slot = str(payload.get("slot") or "").strip().lower()
    item_key = str(payload.get("item_key") or "").strip().lower()
    column = LOADOUT_COLUMNS.get(slot)
    item = ITEM_CATALOG.get(item_key)
    if not column or not item or item.get("type") != slot:
        return JsonResponse({"ok": False, "error": "That item does not fit this slot."}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        _ensure_player_state(db, request.web_user.id, now)
        owned = db.execute(text(
            "SELECT 1 FROM web_stream_player_items "
            "WHERE web_user_id=:user_id AND item_key=:item_key LIMIT 1"
        ), {"user_id": request.web_user.id, "item_key": item_key}).first()
        if not owned:
            return JsonResponse({"ok": False, "error": "You have not collected that item."}, status=403)
        db.execute(text(
            f"UPDATE web_stream_player_state SET {column}=:item_key, updated_at=:now "
            "WHERE web_user_id=:user_id"
        ), {"item_key": item_key, "now": now, "user_id": request.web_user.id})
        db.commit()
        loadout = _loadout_data(db, request.web_user.id)
    return JsonResponse({"ok": True, "loadout": loadout})


@require_POST
@api_login_required
@labs_feature_required("stream_arena", api=True)
def api_stream_arena_purchase(request):
    """Buy one arena item from the shared QuestLog Hero Point balance."""
    gate = require_verified(request)
    if gate:
        return gate
    payload = _json_body(request)
    if payload is None:
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    item_key = str(payload.get("item_key") or "").strip().lower()
    item = ITEM_CATALOG.get(item_key)
    if not item or int(item.get("cost") or 0) <= 0:
        return JsonResponse({"ok": False, "error": "That arena item is not for sale."}, status=400)
    now = int(time.time())
    with get_db_session() as db:
        _ensure_player_state(db, request.web_user.id, now)
        user = db.execute(text(
            "SELECT id, hero_points FROM web_users WHERE id=:user_id FOR UPDATE"
        ), {"user_id": request.web_user.id}).first()
        if not user:
            return JsonResponse({"ok": False, "error": "QuestLog account was not found."}, status=404)
        owned = db.execute(text(
            "SELECT 1 FROM web_stream_player_items WHERE web_user_id=:user_id "
            "AND item_key=:item_key LIMIT 1"
        ), {"user_id": request.web_user.id, "item_key": item_key}).first()
        if owned:
            return JsonResponse({
                "ok": True, "already_owned": True,
                "hero_points": int(user[1] or 0), "item_key": item_key,
            })
        cost = int(item["cost"])
        balance = int(user[1] or 0)
        if balance < cost:
            return JsonResponse({
                "ok": False,
                "error": f"You need {cost} Hero Points but only have {balance}.",
            }, status=409)
        receipt = uuid.uuid4().hex
        db.execute(text(
            "UPDATE web_users SET hero_points=hero_points-:cost WHERE id=:user_id"
        ), {"cost": cost, "user_id": request.web_user.id})
        db.execute(text(
            "INSERT INTO web_stream_player_items "
            "(web_user_id, item_key, acquired_at, acquisition_type, acquisition_ref) "
            "VALUES (:user_id, :item_key, :now, 'hero_shop', :receipt)"
        ), {
            "user_id": request.web_user.id, "item_key": item_key,
            "now": now, "receipt": receipt,
        })
        db.execute(text(
            "INSERT INTO web_hero_point_events "
            "(user_id, action_type, points, source, ref_id, created_at) "
            "VALUES (:user_id, 'arena_item_purchase', :points, 'web', :receipt, :now)"
        ), {
            "user_id": request.web_user.id, "points": -cost,
            "receipt": receipt, "now": now,
        })
        db.commit()
    return JsonResponse({
        "ok": True, "item_key": item_key, "item_name": item["name"],
        "hero_points": balance - cost,
    })
