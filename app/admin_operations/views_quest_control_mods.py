"""HTTP endpoints for Quest Control's game-specific mod providers."""

import json
import logging
import os
from urllib.parse import quote

from django.http import FileResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.helpers import log_admin_action
from .quest_control_mods import (
    ModManagerBusy,
    ModManagerError,
    catalog_page,
    instance_mod_lock,
    perform_install_or_update,
    perform_remove,
    perform_restart,
    validate_artifact,
)
from .views_admin import web_admin_or_instance_manager_required


logger = logging.getLogger(__name__)


def _is_vrising_instance(instance_name):
    if not instance_name:
        return False
    with get_engine().connect() as connection:
        row = connection.execute(text(
            "SELECT game_type, configured FROM gamebot_configs "
            "WHERE instance_name=:instance LIMIT 1"
        ), {"instance": instance_name}).fetchone()
    return bool(row and row[1] and str(row[0]).strip().lower() == "v rising")


def _schema_error(exc):
    logger.error("Quest Control mod schema is unavailable: %s", exc)
    return JsonResponse({
        "ok": False,
        "error": "Mod storage is not initialized. Run ensure_quest_control_mods.",
    }, status=503)


@web_admin_or_instance_manager_required
@ratelimit(key="ip", rate="300/h", method="GET", block=True)
@require_http_methods(["GET"])
def api_quest_control_mod_catalog(request):
    instance_name = str(request.GET.get("bot") or "").strip()
    if not _is_vrising_instance(instance_name):
        return JsonResponse({
            "ok": False,
            "error": "A mod provider is not configured for this game yet.",
        }, status=400)
    try:
        page = max(1, int(request.GET.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    try:
        result = catalog_page(
            instance_name,
            search=request.GET.get("q") or "",
            page=page,
            page_size=24,
        )
    except ModManagerError as exc:
        return JsonResponse({"ok": False, "error": exc.public_message}, status=502)
    except Exception as exc:
        return _schema_error(exc)
    return JsonResponse({"ok": True, **result})


def _artifact_url_builder(request):
    def build(artifact):
        route = reverse(
            "questlog_web_api_qc_mod_artifact",
            kwargs={
                "artifact_id": artifact["id"],
                "filename": artifact["filename"],
            },
        )
        base = os.getenv("QUESTLOG_PUBLIC_URL", "").strip().rstrip("/")
        url = f"{base}{route}" if base else request.build_absolute_uri(route)
        return f"{url}?signature={quote(artifact['signature'], safe='')}"
    return build


@web_admin_or_instance_manager_required
@ratelimit(key="ip", rate="30/h", method="POST", block=True)
@require_http_methods(["POST"])
def api_quest_control_mod_action(request):
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, TypeError, ValueError):
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)

    instance_name = str(body.get("bot") or "").strip()
    action = str(body.get("action") or "").strip().lower()
    namespace = str(body.get("namespace") or "").strip()
    package_name = str(body.get("package_name") or "").strip()
    if action not in {"install", "update", "remove", "restart"}:
        return JsonResponse({"ok": False, "error": "Invalid mod action."}, status=400)
    if not _is_vrising_instance(instance_name):
        return JsonResponse({
            "ok": False,
            "error": "A mod provider is not configured for this game yet.",
        }, status=400)

    user_id = getattr(request.web_user, "id", None)
    try:
        with instance_mod_lock(instance_name):
            if action == "restart":
                result = perform_restart(instance_name, user_id)
            elif action == "remove":
                result = perform_remove(
                    instance_name, namespace, package_name, user_id
                )
            else:
                result = perform_install_or_update(
                    instance_name,
                    namespace,
                    package_name,
                    user_id,
                    _artifact_url_builder(request),
                )
    except ModManagerBusy as exc:
        return JsonResponse({"ok": False, "error": exc.public_message}, status=409)
    except ModManagerError as exc:
        log_admin_action(
            request,
            f"quest_control_mod_{action}_failed",
            "game_server",
            0,
            {
                "instance_name": instance_name,
                "package": f"{namespace}-{package_name}",
                "error": exc.public_message[:500],
            },
        )
        return JsonResponse({"ok": False, "error": exc.public_message}, status=400)
    except Exception as exc:
        return _schema_error(exc)

    log_admin_action(
        request,
        f"quest_control_mod_{action}",
        "game_server",
        0,
        {
            "instance_name": instance_name,
            "package": f"{namespace}-{package_name}",
            "result": result,
        },
    )
    return JsonResponse({"ok": True, **result})


@require_http_methods(["GET"])
def api_quest_control_mod_artifact(request, artifact_id, filename):
    """Short-lived signed download used only by AMP's URL downloader."""
    try:
        path = validate_artifact(
            artifact_id,
            filename,
            request.GET.get("signature") or "",
        )
    except ModManagerError as exc:
        return JsonResponse({"error": exc.public_message}, status=404)
    response = FileResponse(
        open(path, "rb"),
        content_type="application/zip",
        as_attachment=True,
        filename=filename,
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["X-Content-Type-Options"] = "nosniff"
    return response
