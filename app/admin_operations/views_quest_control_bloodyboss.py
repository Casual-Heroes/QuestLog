"""HTTP endpoints for Quest Control's BloodyBoss encounter workspace."""

import json
import logging
import math
import re

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from app.questlog_web.helpers import log_admin_action
from .quest_control_bloodyboss import (
    BloodyBossConflict,
    BloodyBossError,
    load_bepinex_log,
    load_location_catalog,
    load_workspace,
    save_config,
    save_encounters,
)
from .quest_control_mods import ModManagerBusy, instance_mod_lock
from .quest_control_mods import _restart_is_required, _set_restart_required
from .quest_control_rcon import RconError, execute_ql, vrising_rcon_configured
from .views_admin import web_admin_or_instance_manager_required
from .views_quest_control_mods import _is_vrising_instance


logger = logging.getLogger(__name__)


def _validate_instance(instance_name):
    try:
        valid = _is_vrising_instance(instance_name)
    except Exception:
        logger.exception("Quest Control could not validate V Rising instance access")
        return JsonResponse({
            "ok": False,
            "error": "Quest Control could not validate this game server.",
        }, status=503)
    if not valid:
        return JsonResponse({
            "ok": False,
            "error": "BloodyBoss controls are only available for configured V Rising instances.",
        }, status=400)
    return None


@web_admin_or_instance_manager_required
@ratelimit(key="ip", rate="180/h", method="GET", block=True)
@never_cache
@require_http_methods(["GET"])
def api_quest_control_bloodyboss(request):
    instance_name = str(request.GET.get("bot") or "").strip()
    invalid = _validate_instance(instance_name)
    if invalid:
        return invalid
    try:
        workspace = load_workspace(instance_name)
    except BloodyBossError as exc:
        return JsonResponse({"ok": False, "error": exc.public_message}, status=502)
    return JsonResponse({"ok": True, **workspace})


@web_admin_or_instance_manager_required
@ratelimit(key="ip", rate="120/h", method="GET", block=True)
@never_cache
@require_http_methods(["GET"])
def api_quest_control_bepinex_log(request):
    instance_name = str(request.GET.get("bot") or "").strip()
    invalid = _validate_instance(instance_name)
    if invalid:
        return invalid
    try:
        result = load_bepinex_log(instance_name)
    except BloodyBossError as exc:
        return JsonResponse({"ok": False, "error": exc.public_message}, status=502)
    return JsonResponse({"ok": True, **result})


@web_admin_or_instance_manager_required
@ratelimit(key="ip", rate="60/h", method="POST", block=True)
@require_http_methods(["POST"])
def api_quest_control_bloodyboss_action(request):
    if request.content_type != "application/json":
        return JsonResponse({"ok": False, "error": "JSON content type required."}, status=415)
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"ok": False, "error": "A JSON object is required."}, status=400)

    instance_name = str(body.get("bot") or "").strip()
    action = str(body.get("action") or "").strip().lower()
    invalid = _validate_instance(instance_name)
    if invalid:
        return invalid
    if action not in {"save_encounters", "save_config", "live", "locations"}:
        return JsonResponse({"ok": False, "error": "Unsupported BloodyBoss action."}, status=400)

    try:
        with instance_mod_lock(instance_name):
            if action == "live":
                operation = str(body.get("operation") or "").strip().lower()
                command = _live_command(
                    operation,
                    body.get("name"),
                    body.get("minimum_distance"),
                    body.get("maximum_distance"),
                    body.get("interval_minutes"),
                )
                result = {"operation": operation, "result": execute_ql(instance_name, command)}
            elif action == "locations":
                operation = str(body.get("operation") or "").strip().lower()
                command = _location_command(operation, body.get("location_id"))
                if operation == "scan" and not cache.add(
                    f"quest-control:location-scan:{instance_name}", True, timeout=30
                ):
                    raise ModManagerBusy(
                        "A live map scan was requested recently. Wait 30 seconds and retry."
                    )
                result = {
                    "operation": operation,
                    "result": execute_ql(instance_name, command),
                }
                if operation == "scan":
                    result["location_catalog"] = load_location_catalog(instance_name)
            elif action == "save_encounters":
                restart_was_pending = _restart_is_required(instance_name)
                result = save_encounters(
                    instance_name,
                    body.get("encounters"),
                    str(body.get("revision") or ""),
                )
                if vrising_rcon_configured():
                    try:
                        result["live_reload"] = execute_ql(instance_name, "ql.bb.reload")
                        loaded_count = int(
                            ((result["live_reload"].get("data") or {}).get("count", -1))
                        )
                        expected_count = len(result.get("encounters") or [])
                        if loaded_count != expected_count:
                            raise RconError(
                                "BloodyBoss did not load every deployed encounter "
                                f"({loaded_count} of {expected_count} loaded)."
                            )
                        result["message"] = "Encounters deployed and reloaded live. No automatic restart was performed."
                        if not restart_was_pending:
                            _set_restart_required(instance_name, False)
                            result["restart_required"] = False
                    except RconError as exc:
                        result["live_reload_error"] = exc.public_message
            else:
                result = save_config(
                    instance_name,
                    body.get("config"),
                    str(body.get("config_revision") or ""),
                )
    except ModManagerBusy as exc:
        return JsonResponse({"ok": False, "error": exc.public_message}, status=409)
    except BloodyBossConflict as exc:
        return JsonResponse({"ok": False, "error": exc.public_message}, status=409)
    except (BloodyBossError, RconError) as exc:
        log_admin_action(
            request,
            f"quest_control_bloodyboss_{action}_failed",
            "game_server",
            0,
            {"instance_name": instance_name, "error": exc.public_message[:500]},
        )
        return JsonResponse({"ok": False, "error": exc.public_message}, status=400)
    except Exception:
        logger.exception("Quest Control BloodyBoss action failed")
        return JsonResponse({
            "ok": False,
            "error": "Quest Control could not complete the BloodyBoss operation.",
        }, status=500)

    log_admin_action(
        request,
        f"quest_control_bloodyboss_{action}",
        "game_server",
        0,
        {
            "instance_name": instance_name,
            "encounter_count": len(result.get("encounters") or []),
            "restart_required": bool(result.get("restart_required")),
        },
    )
    return JsonResponse({"ok": True, **result})


def _live_command(
    operation, raw_name, raw_minimum_distance=None, raw_maximum_distance=None,
    raw_interval_minutes=None,
):
    commands_without_name = {
        "probe": "ql.status",
        "list": "ql.bb.list",
        "reload": "ql.bb.reload",
        "random": "ql.bb.random",
        "schedule-status": "ql.bb.near-schedule.status",
        "schedule-disable": "ql.bb.near-schedule.disable",
    }
    if operation in commands_without_name:
        return commands_without_name[operation]
    commands_with_name = {
        "status": "ql.bb.status",
        "spawn": "ql.bb.spawn",
        "near-player": "ql.bb.spawn-near-player",
        "despawn": "ql.bb.despawn",
        "pause": "ql.bb.pause",
        "resume": "ql.bb.resume",
    }
    if operation in {"schedule-selected", "schedule-random"}:
        try:
            interval_value = float(raw_interval_minutes)
        except (TypeError, ValueError, OverflowError) as exc:
            raise BloodyBossError("Schedule interval must be a whole number of minutes.") from exc
        if not math.isfinite(interval_value) or not interval_value.is_integer():
            raise BloodyBossError("Schedule interval must be a whole number of minutes.")
        interval_minutes = int(interval_value)
        if interval_minutes < 1 or interval_minutes > 1440:
            raise BloodyBossError("Schedule interval must be between 1 and 1440 minutes.")
        minimum_distance, maximum_distance = _near_player_distances(
            raw_minimum_distance, raw_maximum_distance
        )
        if operation == "schedule-random":
            return (
                "ql.bb.near-schedule.set-random "
                f"{interval_minutes} {minimum_distance:g} {maximum_distance:g}"
            )
        name = _encounter_name(raw_name)
        return (
            f'ql.bb.near-schedule.set-selected "{name}" '
            f"{interval_minutes} {minimum_distance:g} {maximum_distance:g}"
        )
    if operation not in commands_with_name:
        raise BloodyBossError("Unsupported live encounter action.")
    name = _encounter_name(raw_name)
    if operation == "near-player":
        minimum_distance, maximum_distance = _near_player_distances(
            raw_minimum_distance, raw_maximum_distance
        )
        return (
            f'{commands_with_name[operation]} "{name}" '
            f"{minimum_distance:g} {maximum_distance:g}"
        )
    return f'{commands_with_name[operation]} "{name}"'


def _encounter_name(raw_name):
    name = str(raw_name or "").strip()
    if not name or len(name) > 64 or any(
        character in name for character in ('"', "\\", "\r", "\n")
    ):
        raise BloodyBossError("A valid encounter name is required.")
    return name


def _near_player_distances(raw_minimum_distance, raw_maximum_distance):
    try:
        minimum_distance = float(raw_minimum_distance)
        maximum_distance = float(raw_maximum_distance)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BloodyBossError("Near-player distances must be numbers.") from exc
    if not math.isfinite(minimum_distance) or not math.isfinite(maximum_distance):
        raise BloodyBossError("Near-player distances must be finite.")
    if minimum_distance < 15 or minimum_distance > 80:
        raise BloodyBossError(
            "The minimum player distance must be between 15 and 80 metres."
        )
    if maximum_distance < minimum_distance + 5 or maximum_distance > 120:
        raise BloodyBossError(
            "The maximum player distance must be at least 5 metres above the "
            "minimum and cannot exceed 120 metres."
        )
    return minimum_distance, maximum_distance


def _location_command(operation, raw_location_id):
    commands_without_identifier = {
        "scan": "ql.loc.scan",
        "status": "ql.loc.status",
        "list": "ql.loc.list",
    }
    if operation in commands_without_identifier:
        return commands_without_identifier[operation]
    if operation != "validate":
        raise BloodyBossError("Unsupported encounter-location action.")
    location_id = str(raw_location_id or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9-]{8,32}", location_id):
        raise BloodyBossError("A valid encounter-location identifier is required.")
    return f"ql.loc.validate {location_id}"
