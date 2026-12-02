"""Private ER/ERR Route Studio control surface."""

from __future__ import annotations

import json
import logging

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.public_errors import PublicInputError, public_validation_message
from app.db import get_engine

from .helpers import web_admin_required
from .soulslike_route_studio import (
    GAME_LABELS,
    GAME_RELEASES,
    create_research_job,
    create_source,
)


logger = logging.getLogger(__name__)


REQUIRED_TABLES = frozenset({
    "sl_route_sources",
    "sl_route_research_jobs",
    "sl_route_job_sources",
    "sl_route_claims",
    "sl_routes",
    "sl_route_steps",
    "sl_route_reviews",
    "sl_route_audit_events",
})


def _json_body(request):
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError):
        raise PublicInputError("Invalid JSON request.")
    if not isinstance(value, dict):
        raise PublicInputError("Request body must be an object.")
    return value


def _snapshot():
    result = {
        "installed": False,
        "sources": (),
        "jobs": (),
        "counts": {"sources": 0, "jobs": 0, "claims": 0, "routes": 0},
        "storage_error": None,
    }
    try:
        with get_engine().connect() as connection:
            names = set(connection.execute(text("""
                SELECT table_name FROM information_schema.tables
                WHERE table_schema=DATABASE()
                  AND table_name LIKE 'sl_route_%'
            """)).scalars().all())
            if not REQUIRED_TABLES.issubset(names):
                return result
            result["installed"] = True
            result["sources"] = tuple(dict(row) for row in connection.execute(text("""
                SELECT public_id,domain,display_name,acquisition_mode,
                       approval_state,commercial_permission,allowed_games_json,
                       updated_at
                FROM sl_route_sources
                ORDER BY updated_at DESC,id DESC LIMIT 100
            """)).mappings().all())
            result["jobs"] = tuple(dict(row) for row in connection.execute(text("""
                SELECT public_id,game_key,game_release,title,research_question,
                       state,maximum_sources,maximum_input_tokens,
                       maximum_output_tokens,used_input_tokens,used_output_tokens,
                       external_access_enabled,model_access_enabled,updated_at
                FROM sl_route_research_jobs
                ORDER BY updated_at DESC,id DESC LIMIT 100
            """)).mappings().all())
            for key, table in {
                "sources": "sl_route_sources",
                "jobs": "sl_route_research_jobs",
                "claims": "sl_route_claims",
                "routes": "sl_routes",
            }.items():
                result["counts"][key] = int(connection.execute(
                    text(f"SELECT COUNT(*) FROM {table}")
                ).scalar() or 0)
    except Exception:
        logger.exception("Route Studio snapshot failed")
        result["storage_error"] = "Route Studio storage could not be read safely."
    return result


@web_admin_required
def route_studio(request):
    return render(request, "questlog_web/route_studio.html", {
        "web_user": request.web_user,
        "studio": _snapshot(),
        "game_releases": tuple({
            "key": key,
            "label": GAME_LABELS[key],
            "release": release,
        } for key, release in GAME_RELEASES.items()),
    })


@require_POST
@web_admin_required
def api_route_source_create(request):
    try:
        body = _json_body(request)
        with get_engine().begin() as connection:
            public_id = create_source(
                connection,
                owner_id=request.web_user.id,
                domain=body.get("domain"),
                display_name=body.get("display_name"),
                acquisition_mode=body.get("acquisition_mode"),
                allowed_games=body.get("allowed_games"),
            )
    except ValueError as error:
        return JsonResponse({"ok": False, "error": public_validation_message(error, 'Invalid Route Studio request.')}, status=400)
    except IntegrityError:
        return JsonResponse({
            "ok": False,
            "error": "That source and acquisition method are already registered.",
        }, status=409)
    except Exception:
        logger.exception("Route Studio source proposal failed")
        return JsonResponse({
            "ok": False,
            "error": "The source proposal could not be stored safely.",
        }, status=503)
    return JsonResponse({
        "ok": True,
        "public_id": public_id,
        "state": "proposed",
        "message": "Source proposed. It is not approved for collection.",
    }, status=201)


@require_POST
@web_admin_required
def api_route_research_job_create(request):
    try:
        body = _json_body(request)
        with get_engine().begin() as connection:
            public_id = create_research_job(
                connection,
                owner_id=request.web_user.id,
                game_key=body.get("game_key"),
                game_release=body.get("game_release"),
                title=body.get("title"),
                research_question=body.get("research_question"),
                maximum_sources=body.get("maximum_sources", 5),
                maximum_input_tokens=body.get("maximum_input_tokens", 30000),
                maximum_output_tokens=body.get("maximum_output_tokens", 3000),
            )
    except (TypeError, ValueError) as error:
        return JsonResponse({"ok": False, "error": public_validation_message(error, 'Invalid Route Studio request.')}, status=400)
    except Exception:
        logger.exception("Route Studio research assignment creation failed")
        return JsonResponse({
            "ok": False,
            "error": "The research assignment could not be stored safely.",
        }, status=503)
    return JsonResponse({
        "ok": True,
        "public_id": public_id,
        "state": "draft",
        "external_access_enabled": False,
        "model_access_enabled": False,
        "message": "Draft created. No source or model was called.",
    }, status=201)
