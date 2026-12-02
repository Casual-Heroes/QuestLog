"""Private LearningOS page and browser APIs."""

import json
from functools import wraps

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from app.public_errors import public_validation_message
from app.db import get_db_session
from app.questlog_web.helpers import web_login_required
from app.questlog_web.models import WebUser
from app.learning_os.core import (
    create_flashcard, create_goal, create_note, create_question, create_reflection,
    create_study_session, create_subject, create_starter_subjects,
    export_learning_data, learning_os_user_allowed,
    load_dashboard, parse_payload, record_test_attempt, review_flashcard, save_workspace,
    schema_available, update_goal, create_study_plan, update_study_plan,
    repeat_study_plan,
    complete_study_plan, delete_study_plan, rotate_calendar_feed,
    calendar_feed_owner, render_calendar_feed,
)
from app.questlog_web.focus_cycles import (
    create_focus_cycle, save_focus_review, toggle_focus_checkin, update_focus_cycle,
)


def learning_os_required(view):
    @web_login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not learning_os_user_allowed(request.web_user):
            raise Http404
        return view(request, *args, **kwargs)
    return wrapped


def _error(exc):
    status = 403 if isinstance(exc, PermissionError) else 400
    return JsonResponse({"ok": False, "error": public_validation_message(exc, "Invalid LearningOS request.")}, status=status)


def _dashboard(user_id, *, calendar_mode="month", calendar_date=None):
    with get_db_session() as db:
        if not schema_available(db):
            return None
        return load_dashboard(
            db, user_id, calendar_mode=calendar_mode, calendar_date=calendar_date,
        )


@learning_os_required
@require_GET
def learning_os_dashboard(request):
    requested = (request.GET.get("view") or "today").lower()
    views = {
        "today", "cycle", "calendar", "subjects", "notes", "flashcards", "tests", "reflections",
    }
    active_view = requested if requested in views else "today"
    data = _dashboard(
        request.web_user.id,
        calendar_mode=(request.GET.get("mode") or "month")[:12],
        calendar_date=(request.GET.get("date") or "")[:10] or None,
    )
    if data is None:
        return render(request, "questlog_web/learning_os_unavailable.html", {
            "web_user": request.web_user, "active_page": "learning_os",
        }, status=503)
    return render(request, "questlog_web/learning_os_app.html", {
        "web_user": request.web_user, "active_page": "learning_os",
        "learning_os": data, "learning_os_view": active_view,
    })


@learning_os_required
@require_GET
def api_learning_os_dashboard(request):
    data = _dashboard(request.web_user.id)
    if data is None:
        return JsonResponse({"ok": False, "error": "LearningOS schema is not installed."}, status=503)
    return JsonResponse({"ok": True, **data})


def _create(request, operation):
    try:
        payload = parse_payload(request)
        with get_db_session() as db:
            if not schema_available(db):
                return JsonResponse({"ok": False, "error": "LearningOS schema is not installed."}, status=503)
            public_id = operation(db, request.web_user.id, payload)
        return JsonResponse({"ok": True, "id": public_id}, status=201)
    except (ValueError, TypeError, PermissionError) as exc:
        return _error(exc)


@learning_os_required
@require_POST
def api_learning_os_workspace_save(request):
    return _create(request, save_workspace)


@learning_os_required
@require_POST
def api_learning_os_cycle_create(request):
    return _create(
        request, lambda db, uid, payload: create_focus_cycle(
            db, uid, payload, domain="learning",
        ),
    )


@learning_os_required
@require_POST
def api_learning_os_cycle_checkin(request, cycle_id):
    return _create(
        request, lambda db, uid, payload: toggle_focus_checkin(
            db, uid, cycle_id, payload, domain="learning",
        ),
    )


@learning_os_required
@require_POST
def api_learning_os_cycle_review(request, cycle_id):
    return _create(
        request, lambda db, uid, payload: save_focus_review(
            db, uid, cycle_id, payload, domain="learning",
        ),
    )


@learning_os_required
@require_POST
def api_learning_os_cycle_update(request, cycle_id):
    return _create(
        request, lambda db, uid, payload: update_focus_cycle(
            db, uid, cycle_id, payload, domain="learning",
        ),
    )


@learning_os_required
@require_POST
def api_learning_os_subject_create(request):
    return _create(request, create_subject)


@learning_os_required
@require_POST
def api_learning_os_starter_subjects(request):
    return _create(request, create_starter_subjects)


@learning_os_required
@require_POST
def api_learning_os_goal_create(request):
    return _create(request, create_goal)


@learning_os_required
@require_POST
def api_learning_os_goal_update(request, goal_id):
    return _create(request, lambda db, uid, payload: update_goal(db, uid, goal_id, payload))


@learning_os_required
@require_POST
def api_learning_os_note_create(request):
    return _create(request, create_note)


@learning_os_required
@require_POST
def api_learning_os_session_create(request):
    return _create(request, create_study_session)


@learning_os_required
@require_POST
def api_learning_os_flashcard_create(request):
    return _create(request, create_flashcard)


@learning_os_required
@require_POST
def api_learning_os_flashcard_review(request, flashcard_id):
    return _create(request, lambda db, uid, payload: review_flashcard(db, uid, flashcard_id, payload))


@learning_os_required
@require_POST
def api_learning_os_question_create(request):
    return _create(request, create_question)


@learning_os_required
@require_POST
def api_learning_os_test_attempt(request, question_id):
    return _create(request, lambda db, uid, payload: record_test_attempt(db, uid, question_id, payload))


@learning_os_required
@require_POST
def api_learning_os_reflection_create(request):
    return _create(request, create_reflection)


@learning_os_required
@require_POST
def api_learning_os_plan_create(request):
    return _create(request, create_study_plan)


@learning_os_required
@require_POST
def api_learning_os_plan_update(request, plan_id):
    return _create(request, lambda db, uid, payload: update_study_plan(db, uid, plan_id, payload))


@learning_os_required
@require_POST
def api_learning_os_plan_repeat(request, plan_id):
    return _create(
        request,
        lambda db, uid, payload: repeat_study_plan(
            db, uid, plan_id, payload,
        ),
    )


@learning_os_required
@require_POST
def api_learning_os_plan_complete(request, plan_id):
    return _create(request, lambda db, uid, payload: complete_study_plan(db, uid, plan_id, payload))


@learning_os_required
@require_POST
def api_learning_os_plan_delete(request, plan_id):
    return _create(request, lambda db, uid, payload: delete_study_plan(db, uid, plan_id))


@learning_os_required
@require_POST
def api_learning_os_calendar_feed_rotate(request):
    return _create(request, lambda db, uid, payload: rotate_calendar_feed(db, uid))


@require_GET
def learning_os_calendar_feed(request, token):
    with get_db_session() as db:
        if not schema_available(db):
            raise Http404
        owner_id = calendar_feed_owner(db, token)
        if not owner_id:
            raise Http404
        owner = db.query(WebUser).filter_by(id=owner_id).first()
        if not owner or not learning_os_user_allowed(owner):
            raise Http404
        body = render_calendar_feed(db, owner_id)
    response = HttpResponse(body, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'inline; filename="learningos-calendar.ics"'
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@learning_os_required
@require_GET
def learning_os_export(request):
    with get_db_session() as db:
        if not schema_available(db):
            raise Http404
        payload = export_learning_data(db, request.web_user.id)
    response = HttpResponse(
        json.dumps(payload, indent=2, ensure_ascii=False), content_type="application/json"
    )
    response["Content-Disposition"] = 'attachment; filename="learningos-export.json"'
    return response
