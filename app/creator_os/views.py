"""Private, admin-gated CreatorOS pages and browser APIs."""

from functools import wraps
import os
from datetime import datetime, timedelta, timezone

from csp.decorators import csp_update
from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django_ratelimit.decorators import ratelimit

from app.public_errors import PublicInputError, public_validation_message
from app.db import get_db_session
from .core import (
    MARKER_TYPE_LABELS, PROJECT_FORMAT_LABELS, PROJECT_STATUS_LABELS,
    attach_project_source, create_marker, create_project, create_publication, create_stream,
    creator_os_user_allowed, delete_marker, delete_project, delete_publication,
    delete_stream, export_creator_data, load_dashboard, parse_payload,
    review_inbox_item, review_session, schema_available, update_project,
    update_stream, save_stream_segment_note, repeat_stream,
    calendar_feed_owner, render_calendar_feed, rotate_calendar_feed,
)
from app.questlog_web.helpers import web_login_required
from app.questlog_web.models import WebCreatorProfile, WebUser
from .operating import (
    AUDIENCE_LADDER,
    complete_task, convert_capture, create_capture, create_experiment, create_routine, create_task,
    delete_media_asset, delete_workspace, import_media_asset, ingest_twitch_clips, ingest_youtube_videos,
    save_weekly_review, save_workspace,
    delete_routine, save_project_audience_route, toggle_routine, update_capture, update_experiment,
)
from .clip_reel import (
    clip_reel_owner, clip_reel_schema_available, rotate_clip_reel_token,
    save_clip_reel_settings, select_clip_reel_item, set_clip_reel_collection,
    set_clip_reel_item,
)
from app.questlog_web.focus_cycles import (
    create_focus_cycle, save_focus_review, toggle_focus_checkin, update_focus_cycle,
)
from app.lfg.lfg_api_auth import (
    APIAuthError, api_error, remember_idempotent_response,
    replay_idempotent_response, resolve_api_principal,
)


def creator_os_required(view):
    @web_login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not creator_os_user_allowed(request.web_user):
            raise Http404
        return view(request, *args, **kwargs)
    return wrapped


def _error(exc):
    status = 403 if isinstance(exc, PermissionError) else 400
    return JsonResponse({"ok": False, "error": public_validation_message(exc, "Invalid CreatorOS request.")}, status=status)


def _creator_youtube_videos(service, access_token, channel_id, *, max_results=50):
    """Use the rich API normally and the public feed during daily quota exhaustion."""
    from app.services.youtube_service import YouTubeAPIError
    try:
        return service.get_recent_videos(
            access_token,
            max_results=max_results,
            include_live=True,
            channel_id=channel_id,
        ), "api"
    except YouTubeAPIError as exc:
        if exc.reason != "daily_quota_exhausted":
            raise
        return service.get_recent_videos_rss(
            channel_id, max_results=min(max_results, 15),
        ), "rss"


def _dashboard(user_id, *, journey_token=None, session_public_id=None,
               media_public_id=None, capture_public_id=None,
               stream_public_id=None, project_public_id=None, search=None,
               calendar_mode="month", calendar_date=None):
    with get_db_session() as db:
        if not schema_available(db):
            return None
        return load_dashboard(
            db, user_id,
            journey_token=journey_token,
            session_public_id=session_public_id,
            media_public_id=media_public_id,
            capture_public_id=capture_public_id,
            stream_public_id=stream_public_id,
            project_public_id=project_public_id,
            search=search,
            calendar_mode=calendar_mode,
            calendar_date=calendar_date,
        )


def _paginate_clip_reel(reel, params, page_size=24):
    provider_filter = (params.get("reel_provider") or "all").lower()
    if provider_filter not in {"all", "twitch", "youtube"}:
        provider_filter = "all"
    selection_filter = (params.get("reel_selection") or "all").lower()
    if selection_filter not in {"all", "included", "excluded"}:
        selection_filter = "all"
    filtered = [
        item for item in reel["items"]
        if (provider_filter == "all" or item["provider"] == provider_filter)
        and (selection_filter == "all"
             or bool(item["included"]) == (selection_filter == "included"))
    ]
    pages = max(1, (len(filtered) + page_size - 1) // page_size)
    try:
        page = max(1, min(pages, int(params.get("reel_page") or 1)))
    except (TypeError, ValueError):
        page = 1
    start = (page - 1) * page_size
    reel.update({
        "page_items": filtered[start:start + page_size],
        "filtered_count": len(filtered), "page": page, "pages": pages,
        "has_previous": page > 1, "has_next": page < pages,
        "previous_page": page - 1, "next_page": page + 1,
        "provider_filter": provider_filter,
        "selection_filter": selection_filter,
    })
    return reel


@never_cache
@creator_os_required
@require_GET
def creator_os_dashboard(request):
    requested_view = (request.GET.get("view") or "today").lower()
    allowed_views = {
        "today", "cycle", "calendar", "ideas", "workbench", "projects", "library", "reel", "review",
    }
    active_view = requested_view if requested_view in allowed_views else "today"
    if any(request.GET.get(key) for key in ("session", "journey", "media", "idea", "plan", "project")):
        active_view = "workbench"
    elif request.GET.get("q"):
        active_view = "library"
    data = _dashboard(
        request.web_user.id,
        journey_token=(request.GET.get("journey") or "")[:64] or None,
        session_public_id=(request.GET.get("session") or "")[:32] or None,
        media_public_id=(request.GET.get("media") or "")[:32] or None,
        capture_public_id=(request.GET.get("idea") or "")[:32] or None,
        stream_public_id=(
            request.GET.get("plan") or request.GET.get("focus_plan") or ""
        )[:32] or None,
        project_public_id=(request.GET.get("project") or "")[:32] or None,
        search=(request.GET.get("q") or "")[:120] or None,
        calendar_mode=(request.GET.get("mode") or "month")[:12],
        calendar_date=(request.GET.get("date") or "")[:10] or None,
    )
    if data is None:
        return render(request, "questlog_web/creator_os_unavailable.html", {
            "web_user": request.web_user, "active_page": "creator_os"
        }, status=503)
    if active_view == "reel":
        _paginate_clip_reel(data["clip_reel"], request.GET)
    return render(request, "questlog_web/creator_os_app.html", {
        "web_user": request.web_user, "active_page": "creator_os", "creator_os": data,
        "creator_os_view": active_view,
        "creator_recording_enabled": getattr(settings, 'CREATOR_RECORDING_ENABLED', False),
        "marker_types": [{"value": key, "label": value} for key, value in MARKER_TYPE_LABELS.items()],
        "project_formats": [{"value": key, "label": value} for key, value in PROJECT_FORMAT_LABELS.items()],
        "project_statuses": [{"value": key, "label": value} for key, value in PROJECT_STATUS_LABELS.items()],
        "audience_ladder_choices": [{"value": stage["key"], "label": stage["name"]} for stage in AUDIENCE_LADDER],
        "warden_user_agents_available": os.environ.get(
            "WARDEN_USER_AGENTS_AVAILABLE", "false"
        ).lower() == "true",
    })


@never_cache
@creator_os_required
@require_GET
def api_creator_os_dashboard(request):
    data = _dashboard(request.web_user.id)
    if data is None:
        return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
    return JsonResponse({"ok": True, **data})


def _create(request, operation):
    try:
        payload = parse_payload(request)
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
            public_id = operation(db, request.web_user.id, payload)
        return JsonResponse({"ok": True, "id": public_id}, status=201)
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@creator_os_required
@require_POST
def api_creator_os_stream_create(request):
    return _create(request, create_stream)


@creator_os_required
@require_POST
def api_creator_os_marker_create(request):
    return _create(request, create_marker)


@creator_os_required
@require_POST
def api_creator_os_project_create(request):
    return _create(request, create_project)


@creator_os_required
@require_POST
def api_creator_os_inbox_convert(request, marker_id):
    return _create(request, lambda db, uid, payload: create_project(db, uid, payload, marker_id=marker_id))


@creator_os_required
@require_POST
def api_creator_os_inbox_review(request, marker_id):
    return _create(
        request,
        lambda db, uid, payload: review_inbox_item(
            db, uid, marker_id, payload.get("state") or "discarded",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_session_review(request, session_id):
    return _create(
        request,
        lambda db, uid, payload: review_session(
            db, uid, session_id, payload.get("state") or "reviewed",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_project_update(request, project_id):
    return _create(request, lambda db, uid, payload: update_project(db, uid, project_id, payload))


@creator_os_required
@require_POST
def api_creator_os_project_delete(request, project_id):
    return _create(request, lambda db, uid, payload: delete_project(db, uid, project_id))


@creator_os_required
@require_POST
def api_creator_os_stream_update(request, stream_id):
    return _create(request, lambda db, uid, payload: update_stream(db, uid, stream_id, payload))


@creator_os_required
@require_POST
def api_creator_os_stream_segment_note(request, stream_id):
    return _create(
        request,
        lambda db, uid, payload: save_stream_segment_note(db, uid, stream_id, payload),
    )


@creator_os_required
@require_POST
def api_creator_os_stream_repeat(request, stream_id):
    return _create(
        request,
        lambda db, uid, payload: repeat_stream(db, uid, stream_id, payload),
    )


@creator_os_required
@require_POST
def api_creator_os_stream_delete(request, stream_id):
    return _create(
        request,
        lambda db, uid, payload: delete_stream(
            db, uid, stream_id, payload.get("scope") or "one",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_marker_delete(request, marker_id):
    return _create(request, lambda db, uid, payload: delete_marker(db, uid, marker_id))


@creator_os_required
@require_POST
def api_creator_os_publication_create(request, project_id):
    return _create(request, lambda db, uid, payload: create_publication(db, uid, project_id, payload))


@creator_os_required
@require_POST
def api_creator_os_publication_delete(request, publication_id):
    return _create(request, lambda db, uid, payload: delete_publication(db, uid, publication_id))


@creator_os_required
@require_POST
def api_creator_os_project_source(request, project_id):
    return _create(request, lambda db, uid, payload: attach_project_source(
        db, uid, project_id, payload.get("source_type"), payload.get("source_id"),
    ))


@creator_os_required
@require_POST
def api_creator_os_workspace_save(request):
    return _create(request, save_workspace)


@creator_os_required
@require_POST
def api_creator_os_cycle_create(request):
    return _create(
        request, lambda db, uid, payload: create_focus_cycle(
            db, uid, payload, domain="creator",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_cycle_checkin(request, cycle_id):
    return _create(
        request, lambda db, uid, payload: toggle_focus_checkin(
            db, uid, cycle_id, payload, domain="creator",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_cycle_review(request, cycle_id):
    return _create(
        request, lambda db, uid, payload: save_focus_review(
            db, uid, cycle_id, payload, domain="creator",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_cycle_update(request, cycle_id):
    return _create(
        request, lambda db, uid, payload: update_focus_cycle(
            db, uid, cycle_id, payload, domain="creator",
        ),
    )


@creator_os_required
@require_POST
def api_creator_os_workspace_delete(request):
    return _create(request, lambda db, uid, payload: delete_workspace(db, uid))


@creator_os_required
@require_POST
def api_creator_os_routine_toggle(request, routine_id):
    return _create(request, lambda db, uid, payload: toggle_routine(db, uid, routine_id, payload))


@creator_os_required
@require_POST
def api_creator_os_routine_create(request):
    return _create(request, create_routine)


@creator_os_required
@require_POST
def api_creator_os_routine_delete(request, routine_id):
    return _create(request, lambda db, uid, payload: delete_routine(db, uid, routine_id))


@creator_os_required
@require_POST
def api_creator_os_capture_create(request):
    return _create(request, create_capture)


@creator_os_required
@require_POST
def api_creator_os_capture_update(request, capture_id):
    return _create(request, lambda db, uid, payload: update_capture(db, uid, capture_id, payload))


@creator_os_required
@require_POST
def api_creator_os_capture_convert(request, capture_id):
    return _create(request, lambda db, uid, payload: convert_capture(db, uid, capture_id, payload))


@creator_os_required
@require_POST
def api_creator_os_task_create(request, project_id):
    return _create(request, lambda db, uid, payload: create_task(db, uid, project_id, payload))


@creator_os_required
@require_POST
def api_creator_os_task_complete(request, task_id):
    return _create(request, lambda db, uid, payload: complete_task(db, uid, task_id))


@creator_os_required
@require_POST
def api_creator_os_project_audience_route(request, project_id):
    return _create(
        request,
        lambda db, uid, payload: save_project_audience_route(db, uid, project_id, payload),
    )


@creator_os_required
@require_POST
def api_creator_os_weekly_review(request):
    return _create(request, save_weekly_review)


@creator_os_required
@require_POST
def api_creator_os_experiment_create(request):
    return _create(request, create_experiment)


@creator_os_required
@require_POST
def api_creator_os_experiment_update(request, experiment_id):
    return _create(request, lambda db, uid, payload: update_experiment(db, uid, experiment_id, payload))


@creator_os_required
@require_POST
def api_creator_os_media_import(request):
    return _create(request, import_media_asset)


@creator_os_required
@require_POST
def api_creator_os_media_delete(request, media_id):
    return _create(request, lambda db, uid, payload: delete_media_asset(db, uid, media_id))


@creator_os_required
@require_POST
def api_creator_os_clip_reel_settings(request):
    try:
        payload = parse_payload(request)
        with get_db_session() as db:
            if not schema_available(db) or not clip_reel_schema_available(db):
                return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
            save_clip_reel_settings(db, request.web_user.id, payload)
        return JsonResponse({"ok": True, "message": "Clip Reel settings saved."})
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@creator_os_required
@require_POST
def api_creator_os_clip_reel_rotate(request):
    with get_db_session() as db:
        if not schema_available(db) or not clip_reel_schema_available(db):
            return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
        rotate_clip_reel_token(db, request.web_user.id)
    return JsonResponse({
        "ok": True,
        "message": "A new browser-source link is ready. The previous link no longer works.",
    })


@creator_os_required
@require_POST
def api_creator_os_clip_reel_item(request, media_id):
    try:
        payload = parse_payload(request)
        with get_db_session() as db:
            if not schema_available(db) or not clip_reel_schema_available(db):
                return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
            set_clip_reel_item(db, request.web_user.id, media_id, payload.get("included"))
        return JsonResponse({"ok": True, "message": "Clip Reel selection updated."})
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@creator_os_required
@require_POST
def api_creator_os_clip_reel_bulk(request):
    try:
        payload = parse_payload(request)
        with get_db_session() as db:
            if not schema_available(db) or not clip_reel_schema_available(db):
                return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
            changed = set_clip_reel_collection(
                db, request.web_user.id, payload.get("provider"), payload.get("included"),
            )
        return JsonResponse({
            "ok": True, "changed": changed,
            "message": "Clip Reel collection updated.",
        })
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


def _clip_reel_user(db, token):
    user_id = clip_reel_owner(db, token)
    user = db.query(WebUser).filter_by(id=user_id).first() if user_id else None
    return user if user and creator_os_user_allowed(user) else None


class _TwitchClipReconnectRequired(Exception):
    """The creator must relink Twitch before requesting clip playback."""


def _twitch_clip_media_url(db, user_id, clip_id):
    """Resolve a short-lived Twitch media URL using the creator's OAuth grant."""
    import time
    from app.services.twitch_service import TwitchService
    from app.utils.encryption import decrypt_token, encrypt_token

    profile = db.query(WebCreatorProfile).filter_by(user_id=user_id).first()
    if not profile or not profile.twitch_user_id or not profile.twitch_access_token:
        raise _TwitchClipReconnectRequired
    service = TwitchService()
    now = int(time.time())
    access_token = decrypt_token(profile.twitch_access_token)
    if int(profile.twitch_token_expires or 0) <= now + 60:
        if not profile.twitch_refresh_token:
            raise _TwitchClipReconnectRequired
        refreshed = service.refresh_access_token(decrypt_token(profile.twitch_refresh_token))
        access_token = refreshed.get("access_token")
        if not access_token:
            raise _TwitchClipReconnectRequired
        profile.twitch_access_token = encrypt_token(access_token)
        if refreshed.get("refresh_token"):
            profile.twitch_refresh_token = encrypt_token(refreshed["refresh_token"])
        profile.twitch_token_expires = now + int(refreshed.get("expires_in") or 3600)
        profile.updated_at = now
    return service.get_clip_download_url(access_token, profile.twitch_user_id, clip_id)


@require_GET
@ratelimit(key=settings.RATELIMIT_KEY, rate="60/m", method="GET", block=True)
@csp_update(
    FRAME_SRC=("https://clips.twitch.tv",),
    CHILD_SRC=("https://clips.twitch.tv",),
)
def creator_os_clip_reel(request, token):
    """Private bearer URL loaded as an OBS or Meld browser source."""
    with get_db_session() as db:
        if (not schema_available(db) or not clip_reel_schema_available(db)
                or not _clip_reel_user(db, token)):
            raise Http404
    response = render(request, "questlog_web/creator_os_clip_reel.html", {"reel_token": token})
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response["Referrer-Policy"] = "no-referrer"
    return response


@require_GET
@ratelimit(key=settings.RATELIMIT_KEY, rate="60/m", method="GET", block=True)
def api_creator_os_clip_reel_next(request, token):
    from app.services.twitch_service import TwitchAPIError
    from app.utils.encryption import EncryptionError

    excluded = [value for value in (request.GET.get("exclude") or "").split(",") if value][:20]
    with get_db_session() as db:
        if not schema_available(db) or not clip_reel_schema_available(db):
            raise Http404
        user = _clip_reel_user(db, token)
        if not user:
            raise Http404
        item = select_clip_reel_item(db, user.id, exclude=excluded)
        media_url = None
        playback_error = None
        if item and item["provider"] == "twitch":
            try:
                media_url = _twitch_clip_media_url(
                    db, user.id, item["external_id"],
                )
            except _TwitchClipReconnectRequired:
                playback_error = "Reconnect Twitch in CreatorOS for clean clip playback."
            except (TwitchAPIError, EncryptionError, ValueError):
                playback_error = "Twitch clip playback is temporarily unavailable."
    payload = None
    if item:
        payload = {
            "id": item["public_id"], "provider": item["provider"],
            "external_id": item["external_id"], "title": item["title"],
            "creator_name": item.get("creator_name") or user.username,
            "duration_seconds": item["duration_seconds"], "muted": item["muted"],
            "show_attribution": item["show_attribution"], "fit_mode": item["fit_mode"],
            "intermission_seconds": item["intermission_seconds"],
        }
        if item["provider"] == "twitch":
            payload["media_url"] = media_url
            payload["playback_error"] = playback_error
    response = JsonResponse({"ok": True, "item": payload})
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response["Referrer-Policy"] = "no-referrer"
    return response


@creator_os_required
@require_POST
def api_creator_os_twitch_sync(request):
    try:
        from app.services.twitch_service import TwitchService, TwitchAPIError
        payload = parse_payload(request)
        window = str(payload.get("window") or "all").strip().lower()
        started_at = ended_at = None
        if window in {"30", "90", "365"}:
            ended = datetime.now(timezone.utc)
            started = ended - timedelta(days=int(window))
            started_at = started.isoformat().replace("+00:00", "Z")
            ended_at = ended.isoformat().replace("+00:00", "Z")
        elif window == "custom":
            try:
                started = datetime.strptime(str(payload.get("started_at") or ""), "%Y-%m-%d").replace(tzinfo=timezone.utc)
                ended = datetime.strptime(str(payload.get("ended_at") or ""), "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
            except ValueError as exc:
                raise PublicInputError("Choose valid start and end dates for the Twitch window.") from exc
            if ended <= started:
                raise PublicInputError("The Twitch window end date must be on or after the start date.")
            started_at = started.isoformat().replace("+00:00", "Z")
            ended_at = ended.isoformat().replace("+00:00", "Z")
        elif window != "all":
            raise PublicInputError("Choose all time, 30 days, 90 days, one year, or custom dates.")
        with get_db_session() as db:
            profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
            if not profile or not profile.twitch_user_id:
                raise PublicInputError("Connect Twitch on your creator profile before synchronizing clips.")
            service = TwitchService()
            token = service.get_app_access_token()
            clips = service.get_clips(
                token, profile.twitch_user_id,
                started_at=started_at, ended_at=ended_at, max_results=1000,
            )
            inserted = ingest_twitch_clips(db, request.web_user.id, clips)
        return JsonResponse({"ok": True, "found": len(clips), "imported": inserted,
                             "message": f"Twitch sync complete: {len(clips)} found, {inserted} new. Choose clips below."})
    except (ValueError, PermissionError, TwitchAPIError) as exc:
        from app.questlog_web.observability import capture_request_event
        capture_request_event(
            request,
            event_type="integration.sync.failed",
            outcome="failure",
            actor_type="human",
            actor_id=f"human:{request.web_user.id}",
            subject_type="integration",
            subject_id="provider:twitch",
            reason_code="creator-media-sync-failed",
            attributes={
                "provider": "twitch",
                "sync_type": "creator-media",
                "error_code": type(exc).__name__.lower(),
            },
        )
        if isinstance(exc, TwitchAPIError):
            return JsonResponse({
                "ok": False, "error": "Twitch sync is temporarily unavailable. Try again.",
            }, status=400)
        return _error(exc)


@creator_os_required
@require_POST
def api_creator_os_youtube_sync(request):
    try:
        import time
        from app.services.youtube_service import YouTubeService, YouTubeAPIError
        from app.utils.encryption import decrypt_token, encrypt_token
        with get_db_session() as db:
            profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
            if not profile or not profile.youtube_channel_id or not profile.youtube_access_token:
                raise PublicInputError("Connect YouTube on your creator profile before synchronizing videos.")
            service = YouTubeService()
            access_token = decrypt_token(profile.youtube_access_token)
            now = int(time.time())
            if profile.youtube_token_expires and profile.youtube_token_expires <= now + 60:
                if not profile.youtube_refresh_token:
                    raise PublicInputError("Reconnect YouTube so CreatorOS can refresh access.")
                refreshed = service.refresh_access_token(decrypt_token(profile.youtube_refresh_token))
                access_token = refreshed["access_token"]
                profile.youtube_access_token = encrypt_token(access_token)
                profile.youtube_token_expires = now + int(refreshed.get("expires_in", 3600))
            videos, sync_source = _creator_youtube_videos(
                service, access_token, profile.youtube_channel_id,
            )
            inserted = ingest_youtube_videos(db, request.web_user.id, videos)
            profile.youtube_last_synced = now
        fallback_note = " Public feed used because YouTube API quota is exhausted." if sync_source == "rss" else ""
        return JsonResponse({"ok": True, "found": len(videos), "imported": inserted,
                             "source": sync_source,
                             "message": f"YouTube sync complete: {inserted} new items.{fallback_note}"})
    except (ValueError, PermissionError) as exc:
        from app.questlog_web.observability import capture_request_event
        capture_request_event(
            request,
            event_type="integration.sync.failed",
            outcome="failure",
            actor_type="human",
            actor_id=f"human:{request.web_user.id}",
            subject_type="integration",
            subject_id="provider:youtube",
            reason_code="creator-media-sync-failed",
            attributes={
                "provider": "youtube",
                "sync_type": "creator-media",
                "error_code": type(exc).__name__.lower(),
            },
        )
        return _error(exc)
    except YouTubeAPIError as exc:
        from app.questlog_web.observability import capture_request_event
        capture_request_event(
            request,
            event_type="integration.sync.failed",
            outcome="failure",
            actor_type="human",
            actor_id=f"human:{request.web_user.id}",
            subject_type="integration",
            subject_id="provider:youtube",
            reason_code="creator-media-sync-failed",
            attributes={
                "provider": "youtube",
                "sync_type": "creator-media",
                "error_code": exc.reason or "youtube_api_error",
            },
        )
        return JsonResponse({
            "ok": False, "error": "YouTube sync is temporarily unavailable. Try again.",
        }, status=400)


@csrf_exempt
@require_POST
def api_v1_creator_os_media_create(request):
    """Authenticated media-event contract for Companion, OBS, Meld, and hotkeys."""
    try:
        principal = resolve_api_principal(request)
        if not principal.is_token:
            return api_error("token_required", "External media capture requires a client token", 401)
        if not principal.has_scope("creator:media:write"):
            return api_error("insufficient_scope", "This operation requires the creator:media:write scope", 403)
        if not creator_os_user_allowed(principal.actor):
            return api_error("creator_os_unavailable", "CreatorOS is not available for this account", 404)
        key, fingerprint, replay = replay_idempotent_response(request, principal)
        if replay:
            return replay
        payload = parse_payload(request)
        payload["external_id"] = payload.get("external_id") or key
        with get_db_session() as db:
            public_id = import_media_asset(db, principal.actor.id, payload)
        response = JsonResponse({"ok": True, "id": public_id}, status=201)
        remember_idempotent_response(request, principal, key, fingerprint, response)
        return response
    except APIAuthError as exc:
        return api_error(exc.code, exc.message, exc.status)
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@creator_os_required
@require_GET
def creator_os_export(request):
    with get_db_session() as db:
        if not schema_available(db):
            raise Http404
        payload = export_creator_data(db, request.web_user.id)
    response = HttpResponse(
        __import__("json").dumps(payload, indent=2, default=str),
        content_type="application/json",
    )
    response["Content-Disposition"] = 'attachment; filename="creatoros-export.json"'
    return response


@creator_os_required
@require_POST
def api_creator_os_calendar_feed_rotate(request):
    try:
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "CreatorOS schema is not installed."}, status=503)
            rotate_calendar_feed(db, request.web_user.id)
        return JsonResponse({
            "ok": True,
            "message": "A new private calendar link is ready. The previous link no longer works.",
        })
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@require_GET
def creator_os_calendar_feed(request, token):
    """Bearer-token calendar subscription endpoint for external calendar apps."""
    with get_db_session() as db:
        if not schema_available(db):
            raise Http404
        user_id = calendar_feed_owner(db, token)
        user = db.query(WebUser).filter_by(id=user_id).first() if user_id else None
        if not user or not creator_os_user_allowed(user):
            raise Http404
        body = render_calendar_feed(
            db, user_id, site_url=request.build_absolute_uri("/").rstrip("/"),
        )
    response = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'inline; filename="creatoros-calendar.ics"'
    response["Cache-Control"] = "private, max-age=300"
    return response


@csrf_exempt
@require_POST
def api_v1_creator_os_marker_create(request):
    """Token-only marker capture for the Companion/Stream Deck bridge.

    Browser writes use the CSRF-protected endpoint above. External capture must
    use a scoped client token and an idempotency key so a retry cannot create a
    duplicate moment.
    """
    try:
        principal = resolve_api_principal(request)
        if not principal.is_token:
            return api_error("token_required", "External marker capture requires a client token", 401)
        if not principal.has_scope("creator:marker:write"):
            return api_error("insufficient_scope", "This operation requires the creator:marker:write scope", 403)
        if not creator_os_user_allowed(principal.actor):
            return api_error("creator_os_unavailable", "CreatorOS is not available for this account", 404)
        key, fingerprint, replay = replay_idempotent_response(request, principal)
        if replay:
            return replay
        payload = parse_payload(request)
        external_id = payload.get("external_event_id") or key
        with get_db_session() as db:
            if not schema_available(db):
                return api_error("schema_unavailable", "CreatorOS schema is not installed", 503)
            public_id = create_marker(
                db, principal.actor.id, payload,
                source=principal.client_key or "external", external_event_id=external_id,
            )
        response = JsonResponse({"ok": True, "id": public_id}, status=201)
        remember_idempotent_response(request, principal, key, fingerprint, response)
        return response
    except APIAuthError as exc:
        return api_error(exc.code, exc.message, exc.status)
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)
