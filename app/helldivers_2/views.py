"""Account-backed pages for Drecq's Helldivers 2 hub port."""

import json
import logging
import time

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import inspect

from app.db import get_db_session

from app.questlog_web.helpers import add_web_user_context
from app.questlog_web.models import WebUser

from .catalog import gear_choices, load_catalog, module_ids
from .models import (
    GEAR_FIELDS,
    WAR_STAT_FIELDS,
    WebHelldiversCharacter,
    WebHelldiversDestroyer,
    WebHelldiversLoadoutTemplate,
    WebHelldiversWarRecord,
)


logger = logging.getLogger(__name__)
_TABLES = (
    "web_hd2_characters", "web_hd2_loadout_templates",
    "web_hd2_destroyers", "web_hd2_war_records",
)
_WAR_STAT_LABELS = {
    field: field.replace("_", " ").title() for field in WAR_STAT_FIELDS
}
_WAR_STAT_LABELS["defensive_strats"] = "Defensive Strats"
_WAR_STAT_LABELS["eagle_strats"] = "Eagle Strats"
_WAR_STAT_LABELS["supply_strats"] = "Supply Strats"
_WAR_STAT_LABELS["time_played"] = "Time Played (min)"
_WAR_STAT_LABELS["total_xp"] = "Total XP"


@add_web_user_context
def helldivers_2_hub(request):
    """Show the normal hub landing; middleware protects functional pages."""
    return render(request, "helldivers_2/hub.html", {
        "web_user": request.web_user,
        "active_page": "helldivers_2",
    })


@require_GET
@add_web_user_context
def helldivers_2_command_center(request):
    """Drecq's read-only Galactic War dashboard, using a server-side feed."""
    from .service import command_center_status

    war_status, data_stale = command_center_status()
    return render(request, "helldivers_2/command_center.html", {
        "web_user": request.web_user,
        "active_page": "helldivers_2",
        "war_status": war_status,
        "data_stale": data_stale,
    })


@require_GET
@add_web_user_context
def helldivers_2_planetary_database(request):
    """Drecq's read-only Galactic Survey with bounded server-side filtering."""
    from .service import planetary_database_status

    planets, data_stale = planetary_database_status()
    major_order_count = sum(1 for planet in planets if planet["in_major_order"])
    selected_filter = str(request.GET.get("filter") or "all").strip().casefold()
    allowed_filters = {
        "all", "active", "major", "humans",
        "terminids", "automaton", "illuminate",
    }
    if selected_filter not in allowed_filters:
        selected_filter = "all"
    search_query = str(request.GET.get("q") or "").strip()[:80]
    filtered = planets
    if selected_filter == "active":
        filtered = [p for p in filtered if p["in_campaign"] or p["is_defense"]]
    elif selected_filter == "major":
        filtered = [p for p in filtered if p["in_major_order"]]
    elif selected_filter != "all":
        owner = selected_filter.capitalize()
        filtered = [p for p in filtered if p["owner"] == owner]
    if search_query:
        needle = search_query.casefold()
        filtered = [
            planet for planet in filtered
            if needle in planet["name"].casefold()
            or needle in planet["sector"].casefold()
        ]
    return render(request, "helldivers_2/planets.html", {
        "web_user": request.web_user,
        "active_page": "helldivers_2",
        "planets": filtered,
        "planet_count": len(filtered),
        "selected_filter": selected_filter,
        "search_query": search_query,
        "data_stale": data_stale,
        "has_planet_data": bool(planets),
        "major_order_count": major_order_count,
    })


def _storage_ready(db):
    try:
        available = set(inspect(db.get_bind()).get_table_names())
        return all(name in available for name in _TABLES)
    except Exception:
        logger.exception("Unable to inspect Helldivers 2 storage")
        return False


def _active_user(request):
    user = getattr(request, "web_user", None)
    if not user or user.is_banned or user.is_disabled:
        return None
    return user


def _text(form, key, maximum, *, required=False):
    value = str(form.get(key) or "").strip()
    if required and not value:
        raise ValueError(f"{key.replace('_', ' ').title()} is required.")
    return value[:maximum]


def _bounded_int(form, key, low, high, default=0):
    try:
        value = int(form.get(key, default))
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def _record_id(form):
    return _bounded_int(form, "record_id", 1, 2_147_483_647, 0)


def _gear_payload(form):
    choices = gear_choices()
    payload = {}
    for field in GEAR_FIELDS:
        value = _text(form, field, 160)
        if value and value not in choices[field]:
            raise ValueError(f"Invalid {field} selection.")
        payload[field] = value or None
    return payload


def _serialize_gear(record):
    return {field: getattr(record, field) or "" for field in GEAR_FIELDS}


def _base_context(request, section):
    return {
        "web_user": request.web_user,
        "active_page": "helldivers_2",
        "hd2_section": section,
    }


def _reject_write(request, route_name):
    if _active_user(request):
        return None
    messages.error(request, "A current QuestLog account is required to save records.")
    return redirect(route_name)


@ratelimit(key="user_or_ip", rate="30/m", method="POST", block=True)
@require_http_methods(["GET", "POST"])
@add_web_user_context
def helldivers_2_builder(request):
    route_name = "questlog_web_helldivers_2_builder"
    if request.method == "POST":
        rejected = _reject_write(request, route_name)
        if rejected:
            return rejected
    user = _active_user(request)
    with get_db_session() as db:
        ready = _storage_ready(db)
        if request.method == "POST" and not ready:
            messages.error(request, "Player storage is not installed yet.")
            return redirect(route_name)
        if request.method == "POST":
            try:
                action = _text(request.POST, "action", 32, required=True)
                now = int(time.time())
                if action in {"create_character", "update_character"}:
                    values = {
                        "name": _text(request.POST, "name", 100, required=True),
                        "level": _bounded_int(request.POST, "level", 1, 150, 1),
                        "title": _text(request.POST, "title", 100) or None,
                        "notes": _text(request.POST, "notes", 2000) or None,
                        **_gear_payload(request.POST),
                    }
                    if action == "create_character":
                        db.add(WebHelldiversCharacter(
                            owner_id=user.id, created_at=now, updated_at=now, **values,
                        ))
                    else:
                        record = db.query(WebHelldiversCharacter).filter_by(
                            id=_record_id(request.POST), owner_id=user.id,
                        ).first()
                        if not record:
                            raise ValueError("Helldiver record not found.")
                        for key, value in values.items():
                            setattr(record, key, value)
                        record.updated_at = now
                elif action == "delete_character":
                    record = db.query(WebHelldiversCharacter).filter_by(
                        id=_record_id(request.POST), owner_id=user.id,
                    ).first()
                    if not record:
                        raise ValueError("Helldiver record not found.")
                    db.delete(record)
                elif action == "save_template":
                    db.add(WebHelldiversLoadoutTemplate(
                        owner_id=user.id,
                        name=_text(request.POST, "name", 100, required=True),
                        created_at=now, updated_at=now, **_gear_payload(request.POST),
                    ))
                elif action == "delete_template":
                    record = db.query(WebHelldiversLoadoutTemplate).filter_by(
                        id=_record_id(request.POST), owner_id=user.id,
                    ).first()
                    if not record:
                        raise ValueError("Loadout template not found.")
                    db.delete(record)
                else:
                    raise ValueError("Unsupported builder action.")
                messages.success(request, "Personnel records updated.")
            except ValueError as exc:
                messages.error(request, str(exc))
            return redirect(route_name)

        characters = []
        templates = []
        if ready and user:
            characters = db.query(WebHelldiversCharacter).filter_by(
                owner_id=user.id,
            ).order_by(WebHelldiversCharacter.created_at.desc()).all()
            templates = db.query(WebHelldiversLoadoutTemplate).filter_by(
                owner_id=user.id,
            ).order_by(WebHelldiversLoadoutTemplate.created_at.desc()).all()
            db.expunge_all()
    context = _base_context(request, "builder")
    context.update({
        "storage_ready": ready,
        "characters": characters,
        "templates": templates,
        "gear_choices": gear_choices(),
        "gear_fields": GEAR_FIELDS,
    })
    return render(request, "helldivers_2/builder.html", context)


@require_http_methods(["GET"])
@add_web_user_context
def helldivers_2_armory(request):
    context = _base_context(request, "armory")
    context["catalog_counts"] = {
        key: len(value) for key, value in load_catalog().items()
        if isinstance(value, list)
    }
    return render(request, "helldivers_2/armory.html", context)


@ratelimit(key="user_or_ip", rate="60/m", method="POST", block=True)
@require_http_methods(["GET", "POST"])
@add_web_user_context
def helldivers_2_destroyer(request):
    route_name = "questlog_web_helldivers_2_destroyer"
    if request.method == "POST":
        rejected = _reject_write(request, route_name)
        if rejected:
            return rejected
    user = _active_user(request)
    with get_db_session() as db:
        ready = _storage_ready(db)
        if request.method == "POST" and not ready:
            messages.error(request, "Player storage is not installed yet.")
            return redirect(route_name)
        if request.method == "POST":
            try:
                action = _text(request.POST, "action", 32, required=True)
                now = int(time.time())
                if action == "create":
                    db.add(WebHelldiversDestroyer(
                        owner_id=user.id,
                        name=_text(request.POST, "name", 120, required=True),
                        captain=_text(request.POST, "captain", 100) or None,
                        unlocked_upgrades="[]", created_at=now, updated_at=now,
                    ))
                else:
                    ship = db.query(WebHelldiversDestroyer).filter_by(
                        id=_record_id(request.POST), owner_id=user.id,
                    ).first()
                    if not ship:
                        raise ValueError("Super Destroyer not found.")
                    if action == "rename":
                        ship.name = _text(request.POST, "name", 120, required=True)
                        ship.captain = _text(request.POST, "captain", 100) or None
                    elif action == "toggle":
                        upgrade_id = _text(request.POST, "upgrade_id", 32, required=True)
                        if upgrade_id not in module_ids():
                            raise ValueError("Unknown ship module upgrade.")
                        try:
                            unlocked = set(json.loads(ship.unlocked_upgrades or "[]"))
                        except (TypeError, ValueError, json.JSONDecodeError):
                            unlocked = set()
                        unlocked.intersection_update(module_ids())
                        if upgrade_id in unlocked:
                            unlocked.remove(upgrade_id)
                        else:
                            unlocked.add(upgrade_id)
                        ship.unlocked_upgrades = json.dumps(sorted(unlocked))
                    elif action == "delete":
                        db.delete(ship)
                    else:
                        raise ValueError("Unsupported destroyer action.")
                    ship.updated_at = now
                messages.success(request, "Super Destroyer records updated.")
            except ValueError as exc:
                messages.error(request, str(exc))
            return redirect(route_name)

        ships = []
        if ready and user:
            ships = db.query(WebHelldiversDestroyer).filter_by(
                owner_id=user.id,
            ).order_by(WebHelldiversDestroyer.created_at.asc()).all()
            for ship in ships:
                try:
                    ship.unlocked_set = frozenset(json.loads(ship.unlocked_upgrades or "[]"))
                except (TypeError, ValueError, json.JSONDecodeError):
                    ship.unlocked_set = frozenset()
            db.expunge_all()
    context = _base_context(request, "destroyer")
    context.update({
        "storage_ready": ready,
        "ships": ships,
        "modules": load_catalog()["modules"],
        "total_upgrades": len(module_ids()),
    })
    return render(request, "helldivers_2/destroyer.html", context)


@ratelimit(key="user_or_ip", rate="30/m", method="POST", block=True)
@require_http_methods(["GET", "POST"])
@add_web_user_context
def helldivers_2_war_records(request):
    route_name = "questlog_web_helldivers_2_war_records"
    if request.method == "POST":
        rejected = _reject_write(request, route_name)
        if rejected:
            return rejected
    user = _active_user(request)
    with get_db_session() as db:
        ready = _storage_ready(db)
        if request.method == "POST" and not ready:
            messages.error(request, "Player storage is not installed yet.")
            return redirect(route_name)
        if request.method == "POST":
            try:
                action = _text(request.POST, "action", 32, required=True)
                now = int(time.time())
                if action == "delete":
                    record = db.query(WebHelldiversWarRecord).filter_by(
                        id=_record_id(request.POST), owner_id=user.id,
                    ).first()
                    if not record:
                        raise ValueError("War record not found.")
                    db.delete(record)
                elif action in {"create", "update"}:
                    character = None
                    character_id = _bounded_int(
                        request.POST, "character_id", 1, 2_147_483_647, 0,
                    )
                    if character_id:
                        character = db.query(WebHelldiversCharacter).filter_by(
                            id=character_id, owner_id=user.id,
                        ).first()
                        if not character:
                            raise ValueError("Linked Helldiver not found.")
                    values = {
                        "callsign": _text(request.POST, "callsign", 100, required=True),
                        "level": _bounded_int(request.POST, "level", 0, 150, 1),
                        "character_id": character.id if character else None,
                        "character_source_id": character.source_id if character else None,
                        "character_name": character.name if character else None,
                        **_gear_payload(request.POST),
                    }
                    for field in WAR_STAT_FIELDS:
                        values[field] = _bounded_int(
                            request.POST, field, 0, 9_223_372_036_854_775_807, 0,
                        )
                    if action == "create":
                        db.add(WebHelldiversWarRecord(
                            owner_id=user.id, created_at=now, updated_at=now, **values,
                        ))
                    else:
                        record = db.query(WebHelldiversWarRecord).filter_by(
                            id=_record_id(request.POST), owner_id=user.id,
                        ).first()
                        if not record:
                            raise ValueError("War record not found.")
                        for key, value in values.items():
                            setattr(record, key, value)
                        record.updated_at = now
                else:
                    raise ValueError("Unsupported war record action.")
                messages.success(request, "War record updated.")
            except ValueError as exc:
                messages.error(request, str(exc))
            return redirect(route_name)

        records = []
        characters = []
        if ready:
            records = db.query(WebHelldiversWarRecord, WebUser).join(
                WebUser, WebUser.id == WebHelldiversWarRecord.owner_id,
            ).order_by(WebHelldiversWarRecord.updated_at.desc()).limit(200).all()
            if user:
                characters = db.query(WebHelldiversCharacter).filter_by(
                    owner_id=user.id,
                ).order_by(WebHelldiversCharacter.name.asc()).all()
            for record, owner in records:
                record.owner_name = owner.display_name or owner.username
                record.stat_rows = tuple(
                    (field, _WAR_STAT_LABELS[field], getattr(record, field))
                    for field in WAR_STAT_FIELDS
                )
            db.expunge_all()
    context = _base_context(request, "war_records")
    context.update({
        "storage_ready": ready,
        "records": records,
        "characters": characters,
        "gear_choices": gear_choices(),
        "gear_fields": GEAR_FIELDS,
        "war_stat_fields": WAR_STAT_FIELDS,
        "new_stat_rows": tuple(
            (field, _WAR_STAT_LABELS[field], 0) for field in WAR_STAT_FIELDS
        ),
    })
    return render(request, "helldivers_2/war_records.html", context)


@require_http_methods(["GET"])
@add_web_user_context
def helldivers_2_embed(request):
    context = _base_context(request, "embed")
    return render(request, "helldivers_2/embed.html", context)
