"""Authenticated browser endpoints for human-requested Warden agents."""

from __future__ import annotations

import json
import os
import time

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from sqlalchemy import text

from app.db import get_engine
from app.warden import (
    WardenContractError,
    GameKey,
    build_boss_matchup_job,
    build_creator_idea_job,
    enqueue_job,
    job_idempotency_key,
    job_status,
    load_job_result,
    load_master_key,
    persist_invocation,
    require_agent_enabled,
    load_game_data_snapshots,
    select_latest_approved_snapshot,
    authorize_agent_access,
    issue_agent_token_pair,
    rotate_refresh_token,
    reserve_agent_usage,
    attach_reservation_to_job,
)
from app.creator_os.views import creator_os_required
from .helpers import web_verified_required
from .soulslike_database_release import _boss_detail_payload


def _json_body(request):
    try:
        value = json.loads(request.body or b"{}")
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise WardenContractError("Request body must be valid JSON") from error
    if not isinstance(value, dict):
        raise WardenContractError("Request body must be a JSON object")
    return value


def _user_agents_available() -> bool:
    return os.environ.get("WARDEN_USER_AGENTS_AVAILABLE", "false").lower() == "true"


def _require_user_agents_available():
    if not _user_agents_available():
        raise WardenContractError("Paid agents are not available yet")


def _session_identifier(request) -> str:
    value = getattr(request.session, "session_key", None)
    if not value:
        request.session.create()
        value = request.session.session_key
    return str(value)


def _bearer_token(request) -> str:
    authorization = str(request.headers.get("Authorization") or "")
    if not authorization.startswith("Bearer wra_"):
        raise WardenContractError("A paid agent access token is required")
    return authorization[7:]


def _authorize_paid_agent(connection, request, agent_id: str):
    return authorize_agent_access(
        connection, access_token=_bearer_token(request),
        human_actor_id=f"human:{int(request.web_user.id)}",
        session_identifier=_session_identifier(request),
        required_agent_id=agent_id, now=int(time.time()),
    )


def _rate_limit(user_id: int) -> bool:
    window = int(time.time()) // 60
    key = f"warden:creator-agent:{int(user_id)}:{window}"
    if cache.add(key, 1, timeout=70):
        return False
    try:
        return cache.incr(key) > 10
    except ValueError:
        cache.set(key, 1, timeout=70)
        return False


def _game_rate_limit(user_id: int) -> bool:
    window = int(time.time()) // 60
    key = f"warden:game-agent:{int(user_id)}:{window}"
    if cache.add(key, 1, timeout=70):
        return False
    try:
        return cache.incr(key) > 10
    except ValueError:
        cache.set(key, 1, timeout=70)
        return False


def _error(error: WardenContractError, *, status: int = 400):
    return JsonResponse({"ok": False, "error": error.public_message}, status=status)


@creator_os_required
@require_POST
def api_creator_agent_ask(request):
    try:
        _require_user_agents_available()
    except WardenContractError as error:
        return _error(error, status=503)
    if _rate_limit(request.web_user.id):
        return _error(WardenContractError("Please wait before asking again"), status=429)
    try:
        body = _json_body(request)
        client_request_id = str(body.get("client_request_id") or "").strip()[:100]
        human_actor_id = f"human:{int(request.web_user.id)}"
        idempotency = job_idempotency_key(
            human_actor_id=human_actor_id,
            invocation_id="creator-idea",
            client_request_id=client_request_id,
        )
        engine = get_engine()
        with engine.begin() as connection:
            _authorize_paid_agent(connection, request, "creator-copilot")
            require_agent_enabled(connection, "creator-copilot")
            existing = connection.execute(text("""
                SELECT job_id FROM warden_agent_jobs
                WHERE human_actor_id=:human AND idempotency_key=:key LIMIT 1
            """), {"human": human_actor_id, "key": idempotency}).scalar()
            if existing:
                return JsonResponse({"ok": True, "job_id": str(existing), "status": "queued"})
            job = build_creator_idea_job(
                connection,
                user_id=request.web_user.id,
                message=body.get("message"),
                client_request_id=client_request_id,
                selected_public_ids=tuple(body.get("idea_ids") or ()),
            )
            model = os.environ.get("WARDEN_OPENAI_MODEL", "").strip()
            if not model:
                raise WardenContractError("WARDEN_OPENAI_MODEL is not configured")
            reservation = reserve_agent_usage(
                connection, human_actor_id=human_actor_id,
                agent_id="creator-copilot", model=model,
                idempotency_key=job["idempotency_key"],
                payload_bytes=len(json.dumps(job["payload"]).encode("utf-8")) + 16_384,
                maximum_output_tokens=8_000, now=int(time.time()),
            )
            persist_invocation(connection, job["invocation"])
            enqueue_job(
                connection,
                job_id=job["job_id"], request_id=job["request_id"],
                invocation_id=job["invocation"].invocation_id,
                human_actor_id=human_actor_id,
                isolation_partition=job["boundary"].isolation_partition,
                idempotency_key=job["idempotency_key"], payload=job["payload"],
                master_key=load_master_key(), queued_at=int(time.time()),
                expires_at=job["invocation"].expires_at,
            )
            attach_reservation_to_job(
                connection, reservation_id=reservation.reservation_id,
                job_id=job["job_id"],
            )
        return JsonResponse({"ok": True, "job_id": job["job_id"], "status": "queued"}, status=202)
    except WardenContractError as error:
        status = 503 if "configured" in str(error).lower() else 400
        return _error(error, status=status)
    except Exception:
        return _error(WardenContractError("The CreatorOS agent is unavailable"), status=503)


@creator_os_required
@require_GET
def api_creator_agent_job(request, job_id):
    human_actor_id = f"human:{int(request.web_user.id)}"
    try:
        with get_engine().connect() as connection:
            _require_user_agents_available()
            _authorize_paid_agent(connection, request, "creator-copilot")
            partition = connection.execute(text("""
                SELECT isolation_partition FROM warden_agent_jobs
                WHERE job_id=:job AND human_actor_id=:human LIMIT 1
            """), {"job": str(job_id), "human": human_actor_id}).scalar()
            if not partition:
                return _error(WardenContractError("Agent request was not found"), status=404)
            state = job_status(
                connection, job_id=str(job_id), human_actor_id=human_actor_id,
                isolation_partition=str(partition),
            )
            response = {"ok": True, "job_id": str(job_id), "status": state}
            if state == "completed":
                response["result"] = load_job_result(
                    connection, job_id=str(job_id), human_actor_id=human_actor_id,
                    isolation_partition=str(partition), master_key=load_master_key(),
                )
            elif state == "failed":
                response["error"] = "The agent could not complete this request"
            return JsonResponse(response)
    except WardenContractError as error:
        return _error(error, status=503)
    except Exception:
        return _error(WardenContractError("The CreatorOS agent is unavailable"), status=503)


@web_verified_required
@require_POST
def api_game_agent_boss_ask(request):
    try:
        _require_user_agents_available()
    except WardenContractError as error:
        return _error(error, status=503)
    if _game_rate_limit(request.web_user.id):
        return _error(WardenContractError("Please wait before asking again"), status=429)
    try:
        body = _json_body(request)
        game = str(body.get("game") or "")
        game_keys = {
            "elden_ring": GameKey.ELDEN_RING,
            "err": GameKey.ELDEN_RING_REFORGED,
        }
        if game not in game_keys:
            raise WardenContractError("This game is not supported by this matchup agent")
        boss_key = str(body.get("boss_key") or "").strip()[:160]
        raw_stats = body.get("stats") or {}
        if not isinstance(raw_stats, dict):
            raise WardenContractError("stats must be an object")
        stat_keys = (
            "vigor", "mind", "endurance", "strength", "dexterity",
            "intelligence", "faith", "arcane",
        )
        stats = {}
        for key in stat_keys:
            try:
                stats[key] = max(1, min(99, int(raw_stats.get(key, 10))))
            except (TypeError, ValueError):
                raise WardenContractError("Build stats must be whole numbers")
        try:
            journey_cycle = max(0, min(7, int(body.get("journey_cycle") or 0)))
        except (TypeError, ValueError):
            raise WardenContractError("journey_cycle must be between 0 and 7")
        with get_engine().connect() as connection:
            _authorize_paid_agent(connection, request, "game-intelligence")
            require_agent_enabled(connection, "game-intelligence")
        matchup = _boss_detail_payload(
            game, boss_key, stats, weapon_scope="all", affinity_scope="best",
            include_affinity_details=True, upgrade_scope="maximum",
            journey_cycle=journey_cycle,
        )
        human_actor_id = f"human:{int(request.web_user.id)}"
        client_request_id = str(body.get("client_request_id") or "").strip()[:100]
        idempotency = job_idempotency_key(
            human_actor_id=human_actor_id, invocation_id="boss-matchup",
            client_request_id=client_request_id,
        )
        engine = get_engine()
        with engine.begin() as connection:
            _authorize_paid_agent(connection, request, "game-intelligence")
            require_agent_enabled(connection, "game-intelligence")
            existing = connection.execute(text("""
                SELECT job_id FROM warden_agent_jobs
                WHERE human_actor_id=:human AND idempotency_key=:key LIMIT 1
            """), {"human": human_actor_id, "key": idempotency}).scalar()
            if existing:
                return JsonResponse({"ok": True, "job_id": str(existing), "status": "queued"})
            snapshots = load_game_data_snapshots(connection, game_keys[game])
            selected_snapshot = select_latest_approved_snapshot(game_keys[game], snapshots)
            job = build_boss_matchup_job(
                user_id=request.web_user.id, message=body.get("message"),
                client_request_id=client_request_id, game_key=game_keys[game],
                boss_key=boss_key, matchup=matchup,
                selected_snapshot=selected_snapshot,
                available_snapshots=snapshots,
            )
            model = os.environ.get("WARDEN_OPENAI_MODEL", "").strip()
            if not model:
                raise WardenContractError("WARDEN_OPENAI_MODEL is not configured")
            reservation = reserve_agent_usage(
                connection, human_actor_id=human_actor_id,
                agent_id="game-intelligence", model=model,
                idempotency_key=job["idempotency_key"],
                payload_bytes=len(json.dumps(job["payload"]).encode("utf-8")) + 16_384,
                maximum_output_tokens=8_000, now=int(time.time()),
            )
            persist_invocation(connection, job["invocation"])
            enqueue_job(
                connection, job_id=job["job_id"], request_id=job["request_id"],
                invocation_id=job["invocation"].invocation_id,
                human_actor_id=human_actor_id,
                isolation_partition=job["boundary"].isolation_partition,
                idempotency_key=job["idempotency_key"], payload=job["payload"],
                master_key=load_master_key(), queued_at=int(time.time()),
                expires_at=job["invocation"].expires_at,
            )
            attach_reservation_to_job(
                connection, reservation_id=reservation.reservation_id,
                job_id=job["job_id"],
            )
        return JsonResponse({"ok": True, "job_id": job["job_id"], "status": "queued"}, status=202)
    except WardenContractError as error:
        status = 503 if "configured" in str(error).lower() or "enabled" in str(error).lower() else 400
        return _error(error, status=status)
    except Exception:
        return _error(WardenContractError("The game agent is unavailable"), status=503)


@web_verified_required
@require_GET
def api_game_agent_job(request, job_id):
    human_actor_id = f"human:{int(request.web_user.id)}"
    try:
        with get_engine().connect() as connection:
            _require_user_agents_available()
            _authorize_paid_agent(connection, request, "game-intelligence")
            partition = connection.execute(text("""
                SELECT isolation_partition FROM warden_agent_jobs
                WHERE job_id=:job AND human_actor_id=:human LIMIT 1
            """), {"job": str(job_id), "human": human_actor_id}).scalar()
            if not partition:
                return _error(WardenContractError("Agent request was not found"), status=404)
            state = job_status(
                connection, job_id=str(job_id), human_actor_id=human_actor_id,
                isolation_partition=str(partition),
            )
            response = {"ok": True, "job_id": str(job_id), "status": state}
            if state == "completed":
                response["result"] = load_job_result(
                    connection, job_id=str(job_id), human_actor_id=human_actor_id,
                    isolation_partition=str(partition), master_key=load_master_key(),
                )
            elif state == "failed":
                response["error"] = "The agent could not complete this request"
            return JsonResponse(response)
    except WardenContractError as error:
        return _error(error, status=503)
    except Exception:
        return _error(WardenContractError("The game agent is unavailable"), status=503)


@web_verified_required
@require_POST
def api_agent_token_issue(request):
    try:
        _require_user_agents_available()
        with get_engine().begin() as connection:
            pair = issue_agent_token_pair(
                connection,
                human_actor_id=f"human:{int(request.web_user.id)}",
                session_identifier=_session_identifier(request), now=int(time.time()),
            )
        response = JsonResponse({
            "ok": True, "access_token": pair.access_token,
            "access_expires_at": pair.access_expires_at,
        })
        response.set_cookie(
            "ql_agent_refresh", pair.refresh_token,
            expires=pair.refresh_expires_at, secure=True, httponly=True,
            samesite="Strict", path="/api/agents/token/refresh/",
        )
        response["Cache-Control"] = "no-store"
        return response
    except WardenContractError as error:
        status = 402 if "paid agent plan" in str(error).lower() else 503
        return _error(error, status=status)


@web_verified_required
@require_POST
def api_agent_token_refresh(request):
    try:
        _require_user_agents_available()
        refresh = str(request.COOKIES.get("ql_agent_refresh") or "")
        if not refresh.startswith("wrr_"):
            raise WardenContractError("Agent refresh token is required")
        with get_engine().begin() as connection:
            pair = rotate_refresh_token(
                connection, refresh_token=refresh,
                human_actor_id=f"human:{int(request.web_user.id)}",
                session_identifier=_session_identifier(request), now=int(time.time()),
            )
        if pair is None:
            raise WardenContractError("refresh token reuse revoked this token family")
        response = JsonResponse({
            "ok": True, "access_token": pair.access_token,
            "access_expires_at": pair.access_expires_at,
        })
        response.set_cookie(
            "ql_agent_refresh", pair.refresh_token,
            expires=pair.refresh_expires_at, secure=True, httponly=True,
            samesite="Strict", path="/api/agents/token/refresh/",
        )
        response["Cache-Control"] = "no-store"
        return response
    except WardenContractError as error:
        response = _error(error, status=401)
        response.delete_cookie("ql_agent_refresh", path="/api/agents/token/refresh/")
        return response
