"""Optional Battle.net character picker for the current QuestLog session."""

import re
import secrets
import time

from django.contrib import messages
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_safe

from app.questlog_web.helpers import add_web_user_context, get_web_user, web_login_required

from . import armory, battlenet


FLOW_KEY = "wow_forever_blizzard_flow"
CHOICES_KEY = "wow_forever_blizzard_choices"
CHARACTER_KEY = "wow_forever_character"
FLOW_SECONDS = 600
CHARACTER_ENTRY = "my-character"

EXAMPLE_CHARACTER = {"name": "Sample Paladin", "level": 10, "race": "Dwarf", "class_name": "Paladin"}
EXAMPLE_PROFILE = {
    "level": 10, "equipped_item_level": 8, "health": 250, "power": 272, "power_name": "Mana",
    "gear": [
        {"slot": "Main Hand", "slot_type": "MAIN_HAND", "name": "Billy Club", "quality": "Common",
         "quality_type": "common", "level": 9, "kind": "Mace", "details": ["6–11 Damage", "Speed 2.20"]},
        {"slot": "Off Hand", "slot_type": "OFF_HAND", "name": "Stone Buckler", "quality": "Common",
         "quality_type": "common", "level": 10, "kind": "Shield", "details": ["161 Armor"]},
    ],
    "statistics": [
        {"title": "Attributes", "values": [{"label": "Strength", "value": "33"}, {"label": "Stamina", "value": "33"}]},
        {"title": "Defense", "values": [{"label": "Armor", "value": "443"}, {"label": "Block", "value": "4.92%"}]},
    ],
    "specializations": [{"name": "Protection", "points": 1, "talents": [{"name": "Redoubt", "rank": 1}]}],
}


def _connection_redirect(entry=None, *, selected=False):
    if entry == CHARACTER_ENTRY:
        path = reverse("questlog_wow_character") + ("" if selected else "#battle-net")
    else:
        path = reverse("questlog_wow_forever") + "#battle-net"
    response = redirect(path)
    response["Referrer-Policy"] = "no-referrer"
    return response


def _choices(request):
    snapshot = request.session.get(CHOICES_KEY)
    if (not request.web_user or not snapshot or snapshot["owner"] != request.web_user.id
            or time.time() >= snapshot["expires"]):
        return {}
    return snapshot


def selected_character(request):
    selected = request.session.get(CHARACTER_KEY)
    if request.web_user and selected and selected["owner"] == request.web_user.id:
        return selected
    return None


def connection_context(request):
    return {
        "battlenet_enabled": battlenet.client_credentials() is not None,
        "regions": battlenet.REGIONS.items(),
        "choices": _choices(request),
        "selected_character": selected_character(request),
    }


@never_cache
@require_safe
@add_web_user_context
def character(request):
    connection = connection_context(request)
    selected = connection["selected_character"]
    profile = armory.character_snapshot(selected) if selected else EXAMPLE_PROFILE
    details = {
        **(selected or EXAMPLE_CHARACTER),
        **{field: profile[field] for field in ("level", "class_name", "race", "faction") if profile.get(field)},
    }
    response = render(request, "questlog_web/wow_character.html", {
        "active_page": "wow_forever",
        "web_user": request.web_user,
        "page_title": "My Character",
        **connection,
        "connection_entry": CHARACTER_ENTRY,
        "example_art": reverse("api_igdb_artwork", kwargs={
            "variant": "t_screenshot_big", "image_id": "sc15aes", "extension": "jpg",
        }) if not selected else "",
        "character_details": details,
        "armory_profile": profile,
        "armory_url": armory.armory_url(selected) if selected else "",
    })
    if profile.get("portrait"):
        response._csp_update = {"img-src": (armory.RENDER_ORIGIN,)}
    return response


@never_cache
@require_POST
@web_login_required
def connect(request):
    credentials = battlenet.client_credentials()
    entry = request.POST.get("entry")
    entry = CHARACTER_ENTRY if entry == CHARACTER_ENTRY else None
    if not credentials:
        return _connection_redirect(entry)
    region = request.POST.get("region")
    if region not in battlenet.REGIONS:
        return HttpResponseBadRequest("Choose a supported Battle.net region.")
    state = secrets.token_urlsafe(32)
    request.session.pop(CHOICES_KEY, None)
    request.session[FLOW_KEY] = {
        "state": state,
        "owner": request.web_user.id,
        "region": region,
        "expires": time.time() + FLOW_SECONDS,
        "entry": entry,
    }
    # End the form submission on QuestLog before navigating to Blizzard.
    # Some browsers enforce form-action throughout a POST redirect chain.
    response = render(request, "questlog_web/wow_character_connect.html", {
        "active_page": "wow_forever",
        "web_user": request.web_user,
        "page_title": "Connect Battle.net",
        "authorization_url": battlenet.authorization_url(credentials[0], state),
    })
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_GET
def callback(request):
    user = get_web_user(request)
    if not user:
        response = redirect("questlog_web_login")
        response["Referrer-Policy"] = "no-referrer"
        return response
    states = request.GET.getlist("state")
    flow = request.session.get(FLOW_KEY)
    if (
        not flow or flow["owner"] != user.id or time.time() >= flow["expires"]
        or len(states) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", states[0])
        or not secrets.compare_digest(states[0], flow["state"])
    ):
        messages.error(request, "This Battle.net request has expired. Connect again from My Character.",
                       extra_tags="battlenet")
        return _connection_redirect(CHARACTER_ENTRY)
    request.session.pop(FLOW_KEY, None)
    codes = request.GET.getlist("code")
    credentials = battlenet.client_credentials()
    if "error" in request.GET or len(codes) != 1 or not 1 <= len(codes[0]) <= 2048 or not credentials:
        messages.info(request, "Battle.net authorization was not completed.", extra_tags="battlenet")
        return _connection_redirect(flow.get("entry"))
    try:
        characters = battlenet.read_characters(credentials, codes[0], flow["region"])
    except battlenet.BattleNetUnavailable:
        messages.error(request, "We couldn’t read your WoW Forever characters from Battle.net.",
                       extra_tags="battlenet")
        return _connection_redirect(flow.get("entry"))
    request.session[CHOICES_KEY] = {
        "owner": user.id,
        "region": flow["region"],
        "expires": time.time() + FLOW_SECONDS,
        "characters": {secrets.token_urlsafe(16): row for row in characters},
        "entry": flow.get("entry"),
    }
    return _connection_redirect(flow.get("entry"))


# The hub gate can redirect before the callback view runs.
callback.hub_access_omit_login_query = True


@never_cache
@require_POST
@web_login_required
def select_character(request):
    snapshot = _choices(request)
    choice = snapshot.get("characters", {}).get(request.POST.get("character"))
    if not choice:
        return HttpResponseBadRequest("Choose a character from your Battle.net results.")
    request.session[CHARACTER_KEY] = {
        **choice, "owner": request.web_user.id, "region": snapshot["region"],
        "selected_at": int(time.time()),
    }
    request.session.pop(CHOICES_KEY, None)
    entry = CHARACTER_ENTRY if request.POST.get("entry") == CHARACTER_ENTRY else snapshot.get("entry")
    return _connection_redirect(entry, selected=True)


@never_cache
@require_POST
@web_login_required
def disconnect(request):
    for key in (FLOW_KEY, CHOICES_KEY, CHARACTER_KEY):
        request.session.pop(key, None)
    return _connection_redirect(request.POST.get("entry"))
