"""Server-owned access policy for QuestLog game hubs and their pages.

The navigation and hub directory are presentation only.  This module is the
authorization boundary: :class:`HubAccessMiddleware` applies the effective
hub/page policy before the selected Django view runs.
"""

from __future__ import annotations

import json
import hashlib
import logging
import time
from copy import deepcopy
from urllib.parse import quote

from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from app.db import get_db_session

from .models import WebSiteConfig


logger = logging.getLogger(__name__)

ACCESS_PUBLIC = "public"
ACCESS_VIP_STAFF = "vip_staff"
PAGE_INHERIT = "inherit"
VALID_HUB_MODES = frozenset({ACCESS_PUBLIC, ACCESS_VIP_STAFF})
VALID_PAGE_MODES = frozenset({PAGE_INHERIT, *VALID_HUB_MODES})
CONFIG_KEY = "game_hub_access_v1"
CACHE_KEY = "questlog:game-hub-access:v1"
CACHE_SECONDS = 30


class HubAccessPolicyConflict(RuntimeError):
    """The stored policy changed after the administrator loaded it."""


class HubAccessPolicyUnavailable(RuntimeError):
    """The stored policy cannot be safely read or updated."""


# Page prefixes are relative to the site root.  The longest matching prefix
# wins, allowing a narrow page override to take precedence over its hub.
# API prefixes that belong to a page are included beside the rendered route so
# changing a page policy does not leave its JSON boundary open.
HUB_ACCESS_CATALOG = {
    "soulslike": {
        "name": "Soulslike",
        "default_mode": ACCESS_PUBLIC,
        "prefixes": ("/soulslike/", "/api/soulslike/"),
        "pages": {
            "home": {"name": "Hub home", "prefixes": ("/soulslike/",), "exact": True, "landing": True},
            "elden_ring": {"name": "Elden Ring", "prefixes": ("/soulslike/elden-ring/", "/soulslike/database/elden-ring/", "/api/soulslike/reference/elden-ring/", "/api/soulslike/site-map/elden-ring/", "/api/soulslike/site-media/elden-ring/")},
            "elden_ring_reforged": {"name": "Elden Ring Reforged", "prefixes": ("/soulslike/err/", "/soulslike/database/elden-ring-reforged/", "/api/soulslike/reference/elden-ring-reforged/", "/api/soulslike/site-map/elden-ring-reforged/", "/api/soulslike/site-media/elden-ring-reforged/")},
            "elden_ring_convergence": {
                "name": "Elden Ring The Convergence",
                "prefixes": (
                    "/soulslike/elden-ring-convergence/",
                    "/soulslike/database/elden-ring-convergence/",
                ),
            },
            "elden_ring_vins": {
                "name": "Elden Ring Vins",
                "default_mode": ACCESS_VIP_STAFF,
                "prefixes": (
                    "/soulslike/elden-ring-vins/",
                    "/soulslike/database/elden-ring-vins/",
                    "/api/soulslike/vins/",
                ),
            },
            "dragons_dogma_2": {"name": "Dragon's Dogma 2", "prefixes": ("/soulslike/dragons-dogma-2/", "/soulslike/database/dragons-dogma-2/", "/api/soulslike/dragons-dogma-2/", "/api/soulslike/wiki/dragons_dogma_2/")},
            "mortal_shell_2": {"name": "Mortal Shell II", "prefixes": ("/soulslike/mortal-shell-2/", "/soulslike/database/mortal-shell-2/", "/api/soulslike/mortal-shell-2/")},
            "no_rest_for_the_wicked": {"name": "No Rest for the Wicked", "prefixes": ("/soulslike/nrftw/", "/soulslike/database/no-rest-for-the-wicked/", "/api/soulslike/nrftw/", "/api/soulslike/data/nrftw-media/", "/api/soulslike/data/nrftw-entity-media/", "/api/soulslike/data/nrftw-world-media/")},
            "remnant_2": {"name": "Remnant II", "prefixes": ("/soulslike/r2/", "/soulslike/database/remnant-2/", "/api/r2/")},
            "crimson_desert": {"name": "Crimson Desert", "prefixes": ("/soulslike/crimson-desert/", "/soulslike/database/crimson-desert/")},
            "journeys": {"name": "Journeys", "prefixes": ("/soulslike/runs/", "/soulslike/community-runs/", "/api/soulslike/session/", "/api/soulslike/runs/")},
            "my_builds": {"name": "My Builds", "prefixes": ("/soulslike/my-builds/",), "exact": True, "always_public": True},
            "builds": {"name": "Builds", "prefixes": ("/soulslike/builder/", "/soulslike/builds/", "/api/soulslike/builds/", "/api/soulslike/build-comments/", "/api/soulslike/desktop/builds/", "/api/soulslike/classes/", "/api/soulslike/stat-caps/", "/api/soulslike/derived-curves/", "/api/soulslike/weapons/", "/api/soulslike/affinities/", "/api/soulslike/boss-matchup/", "/api/soulslike/spells/", "/api/soulslike/talismans/", "/api/soulslike/aow/", "/api/soulslike/armor/", "/api/soulslike/spirit-ashes/", "/api/soulslike/crystal-tears/", "/api/soulslike/bosses/", "/api/soulslike/ar-data/")},
            "tracker": {"name": "Tracker", "prefixes": ("/soulslike/tracker/",)},
            "intelligence": {"name": "Intelligence", "prefixes": ("/soulslike/intelligence/", "/api/v1/intelligence/soulslike/")},
            "guides": {"name": "Guides", "prefixes": ("/soulslike/guides/", "/api/soulslike/guides/")},
            "database": {"name": "Shared database", "prefixes": ("/soulslike/database/", "/api/soulslike/data/", "/api/soulslike/wiki/")},
            "checklist": {"name": "Checklist", "prefixes": ("/soulslike/checklist/",)},
            "leaderboards": {"name": "Leaderboards", "prefixes": ("/soulslike/leaderboards/", "/api/soulslike/leaderboards/")},
            "tournaments": {"name": "Tournaments", "prefixes": ("/api/soulslike/tournaments/", "/api/soulslike/admin/tournaments/")},
            "overlays": {"name": "Stream overlays", "prefixes": ("/soulslike/overlay/",)},
        },
    },
    "mmo": {
        "name": "MMO Hub",
        "default_mode": ACCESS_PUBLIC,
        "prefixes": ("/mmo/",),
        "pages": {
            "home": {"name": "Hub home", "prefixes": ("/mmo/",), "exact": True, "landing": True},
            "wow_forever": {
                "name": "WoW Forever",
                "default_mode": ACCESS_VIP_STAFF,
                "prefixes": ("/mmo/wow-forever/",),
            },
            "wow_forever_character": {
                "name": "WoW Forever My Character",
                "default_mode": ACCESS_PUBLIC,
                "exact": True,
                "prefixes": (
                    "/mmo/wow-forever/my-character/",
                    "/mmo/wow-forever/my-character/connect/",
                    "/mmo/wow-forever/my-character/callback/",
                    "/mmo/wow-forever/my-character/select/",
                    "/mmo/wow-forever/my-character/disconnect/",
                ),
            },
        },
    },
    "ffxiv": {
        "name": "Final Fantasy XIV",
        "default_mode": ACCESS_PUBLIC,
        "prefixes": ("/ffxiv/", "/api/ffxiv/"),
        "pages": {
            "landing": {"name": "FFXIV landing", "prefixes": ("/ffxiv/",), "exact": True, "landing": True},
            "home": {"name": "Tools home", "prefixes": ("/ffxiv/tools/",), "exact": True},
            "journeys": {
                "name": "Journeys",
                "default_mode": ACCESS_VIP_STAFF,
                "prefixes": (
                    "/ffxiv/tools/journeys/", "/ffxiv/journeys/",
                    "/api/ffxiv/journeys/", "/api/v1/alfador-tracker/ffxiv/",
                    "/alfador-tracker/ffxiv/",
                ),
            },
            "application": {"name": "Free Company application", "prefixes": ("/ffxiv/apply/", "/api/ffxiv/apply/")},
            "ocean_fishing": {"name": "Ocean Fishing", "prefixes": ("/ffxiv/tools/ocean-fishing/", "/api/ffxiv/ocean-fishing/")},
            "characters": {"name": "Characters", "prefixes": ("/ffxiv/characters/",)},
            "collection": {"name": "Collection", "prefixes": ("/ffxiv/tools/collection/", "/api/ffxiv/characters/", "/api/ffxiv/clears/")},
            "gathering": {"name": "Gathering", "prefixes": ("/ffxiv/tools/gathering/",)},
            "resets": {"name": "Resets", "prefixes": ("/ffxiv/tools/resets/",)},
            "free_company": {"name": "Free Company", "prefixes": ("/ffxiv/tools/fc/",)},
            "hunt_board": {"name": "Hunt Board", "prefixes": ("/ffxiv/tools/hunt-board/", "/api/ffxiv/hunt/")},
            "triple_triad": {"name": "Triple Triad", "prefixes": ("/ffxiv/tools/triple-triad/", "/api/ffxiv/triad/")},
            "deep_dungeon": {"name": "Deep Dungeon", "prefixes": ("/ffxiv/tools/deep-dungeon/", "/api/ffxiv/dd/")},
            "field_ops": {"name": "Field Operations", "prefixes": ("/ffxiv/tools/field-ops/", "/api/ffxiv/field-ops/")},
            "market_board": {"name": "Market Board", "prefixes": ("/ffxiv/tools/market-board/", "/api/ffxiv/mb/")},
            "job_guides": {"name": "Job Guides", "prefixes": ("/ffxiv/tools/job-guides/", "/api/ffxiv/guides/", "/api/ffxiv/guide-comments/")},
            "housing": {"name": "Housing", "prefixes": ("/ffxiv/tools/housing/", "/api/ffxiv/housing/")},
        },
    },
    "survival": {
        "name": "Survival & Hosted",
        "default_mode": ACCESS_PUBLIC,
        "prefixes": ("/survival/", "/hosted-games/", "/gameservers/", "/api/gameservers/", "/api/survival/"),
        "pages": {
            "home": {"name": "Hub home", "prefixes": ("/survival/",), "exact": True, "landing": True},
            "hosted_games": {"name": "Hosted Games", "prefixes": ("/hosted-games/", "/gameservers/", "/api/gameservers/")},
            "palworld": {"name": "Palworld", "prefixes": ("/survival/palworld/",)},
            "enshrouded": {"name": "Enshrouded", "prefixes": ("/survival/enshrouded/", "/survival/enshourded/", "/api/survival/enshrouded/")},
        },
    },
    "helldivers_2": {
        "name": "Helldivers 2",
        "default_mode": ACCESS_VIP_STAFF,
        "prefixes": ("/helldivers-2/", "/api/helldivers-2/"),
        "pages": {
            "home": {
                "name": "Hub home",
                "prefixes": ("/helldivers-2/",),
                "exact": True,
                "landing": True,
                "default_mode": ACCESS_PUBLIC,
            },
            "command": {"name": "Command Center", "prefixes": ("/helldivers-2/command/", "/api/helldivers-2/command/")},
            "builder": {"name": "Character Builder", "prefixes": ("/helldivers-2/builder/", "/api/helldivers-2/builder/")},
            "armory": {"name": "Armory", "prefixes": ("/helldivers-2/armory/", "/api/helldivers-2/armory/")},
            "destroyer": {"name": "Super Destroyer", "prefixes": ("/helldivers-2/destroyer/", "/api/helldivers-2/destroyer/")},
            "war_records": {"name": "War Records", "prefixes": ("/helldivers-2/war-records/", "/api/helldivers-2/war-records/")},
            "planets": {"name": "Planetary Database", "prefixes": ("/helldivers-2/planets/", "/api/helldivers-2/planets/")},
            "embed": {"name": "Embed", "prefixes": ("/helldivers-2/embed/",)},
        },
    },
}


def _default_policy():
    """Build policy for every registered hub, restricting new hubs by default."""
    return {
        "hubs": {
            key: {
                # A newly registered hub must be deliberately opened. Existing
                # public hubs keep an explicit ACCESS_PUBLIC declaration.
                "mode": definition.get("default_mode", ACCESS_VIP_STAFF),
                "pages": {
                    page_key: page.get("default_mode", PAGE_INHERIT)
                    for page_key, page in definition["pages"].items()
                },
            }
            for key, definition in HUB_ACCESS_CATALOG.items()
        }
    }


def _failure_policy():
    """Deny functional hub surfaces when authoritative policy is unavailable."""
    policy = _default_policy()
    for hub in policy["hubs"].values():
        hub["mode"] = ACCESS_VIP_STAFF
        for page_key in hub["pages"]:
            hub["pages"][page_key] = PAGE_INHERIT
    # This route is a public WIP notice; the view separately withholds the
    # authorized Helldivers shell from ordinary visitors.
    policy["hubs"]["helldivers_2"]["pages"]["home"] = ACCESS_PUBLIC
    return policy


def _normalized_policy(raw):
    policy = _default_policy()
    if not isinstance(raw, dict) or not isinstance(raw.get("hubs"), dict):
        return policy
    for hub_key, saved_hub in raw["hubs"].items():
        if hub_key not in HUB_ACCESS_CATALOG or not isinstance(saved_hub, dict):
            continue
        mode = saved_hub.get("mode")
        if mode in VALID_HUB_MODES:
            policy["hubs"][hub_key]["mode"] = mode
        saved_pages = saved_hub.get("pages")
        if not isinstance(saved_pages, dict):
            continue
        known_pages = HUB_ACCESS_CATALOG[hub_key]["pages"]
        for page_key, page_mode in saved_pages.items():
            if page_key in known_pages and page_mode in VALID_PAGE_MODES:
                policy["hubs"][hub_key]["pages"][page_key] = page_mode
    return policy


def _decode_stored_policy(value):
    """Strictly validate durable policy before it can authorize a request."""
    raw = json.loads(value)
    if not isinstance(raw, dict) or not isinstance(raw.get("hubs"), dict):
        raise ValueError("Game Hub policy must contain a hubs object")
    for hub_key, saved_hub in raw["hubs"].items():
        if hub_key not in HUB_ACCESS_CATALOG:
            continue
        if not isinstance(saved_hub, dict):
            raise ValueError("Game Hub policy entry must be an object")
        if saved_hub.get("mode") not in VALID_HUB_MODES:
            raise ValueError("Game Hub policy contains an invalid hub mode")
        saved_pages = saved_hub.get("pages", {})
        if not isinstance(saved_pages, dict):
            raise ValueError("Game Hub pages policy must be an object")
        known_pages = HUB_ACCESS_CATALOG[hub_key]["pages"]
        for page_key, page_mode in saved_pages.items():
            if page_key in known_pages and page_mode not in VALID_PAGE_MODES:
                raise ValueError("Game Hub policy contains an invalid page mode")
    return _normalized_policy(raw)


def policy_revision(policy):
    encoded = json.dumps(
        _normalized_policy(policy), separators=(",", ":"), sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_hub_access_policy(*, use_cache=True):
    if use_cache:
        try:
            cached = cache.get(CACHE_KEY)
        except Exception:
            logger.warning("Game Hub access cache read failed", exc_info=True)
            cached = None
        if isinstance(cached, dict):
            # A recently registered page must receive its own secure default,
            # even while a policy cached by older workers is still present.
            return _normalized_policy(cached)
    policy = None
    try:
        with get_db_session() as db:
            row = db.query(WebSiteConfig).filter_by(key=CONFIG_KEY).first()
            if row and row.value:
                policy = _decode_stored_policy(row.value)
            else:
                policy = _default_policy()
    except (TypeError, ValueError, json.JSONDecodeError):
        logger.error("Rejecting malformed %s configuration", CONFIG_KEY)
        policy = _failure_policy()
    except Exception:
        logger.exception("Unable to load game hub access configuration")
        policy = _failure_policy()
    try:
        cache.set(CACHE_KEY, policy, CACHE_SECONDS)
    except Exception:
        logger.warning("Game Hub access cache write failed", exc_info=True)
    return deepcopy(policy)


def save_hub_access_policy(
    policy, *, expected_revision=None, audit_request=None,
    audit_details=None,
):
    normalized = _normalized_policy(policy)
    now = int(time.time())
    encoded = json.dumps(normalized, separators=(",", ":"), sort_keys=True)
    with get_db_session() as db:
        row = (
            db.query(WebSiteConfig)
            .filter_by(key=CONFIG_KEY)
            .with_for_update()
            .first()
        )
        try:
            current = (
                _decode_stored_policy(row.value)
                if row and row.value else _default_policy()
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise HubAccessPolicyUnavailable(
                "The stored Game Hub policy is malformed."
            ) from exc
        if (
            expected_revision is not None
            and expected_revision != policy_revision(current)
        ):
            raise HubAccessPolicyConflict(
                "The Game Hub policy changed before this update was saved."
            )
        if row:
            row.value = encoded
            row.updated_at = now
        else:
            db.add(WebSiteConfig(
                key=CONFIG_KEY,
                value=encoded,
                updated_at=now,
            ))
        if audit_request is not None:
            from .helpers import build_admin_audit_log

            audit_row = build_admin_audit_log(
                audit_request,
                "update_game_hub_access",
                target_type="game_hub_access",
                target_id=None,
                details=audit_details,
            )
            if audit_row is None:
                raise HubAccessPolicyUnavailable(
                    "The administrator audit identity is unavailable."
                )
            db.add(audit_row)
        db.commit()
    try:
        cache.set(CACHE_KEY, normalized, CACHE_SECONDS)
    except Exception:
        logger.error("Game Hub access cache refresh failed", exc_info=True)
        try:
            cache.delete(CACHE_KEY)
        except Exception:
            logger.critical(
                "Game Hub access cache could not be invalidated",
                exc_info=True,
            )
    return normalized


def effective_access_mode(hub_key, page_key=None, *, policy=None):
    if hub_key not in HUB_ACCESS_CATALOG:
        raise KeyError(hub_key)
    policy = policy or load_hub_access_policy()
    hub_policy = policy["hubs"][hub_key]
    if page_key:
        page_mode = hub_policy.get("pages", {}).get(page_key, PAGE_INHERIT)
        if page_mode != PAGE_INHERIT:
            return page_mode
    return hub_policy["mode"]


def hub_user_allowed(user, mode):
    if mode == ACCESS_PUBLIC:
        return True
    if not user:
        return False
    if bool(getattr(user, "is_banned", False)) or bool(getattr(user, "is_disabled", False)):
        return False
    return any(bool(getattr(user, flag, False)) for flag in (
        "is_vip", "is_mod", "is_admin",
    ))


def access_catalog_for_admin(*, policy=None):
    policy = policy or load_hub_access_policy()
    result = []
    for hub_key, definition in HUB_ACCESS_CATALOG.items():
        hub_policy = policy["hubs"][hub_key]
        pages = []
        for page_key, page in definition["pages"].items():
            configured = hub_policy.get("pages", {}).get(page_key, PAGE_INHERIT)
            pages.append({
                "key": page_key,
                "name": page["name"],
                "mode": configured,
                "is_landing": bool(page.get("landing")),
                "effective_mode": (
                    ACCESS_PUBLIC
                    if page.get("landing") or page.get("always_public")
                    else effective_access_mode(hub_key, page_key, policy=policy)
                ),
            })
        result.append({
            "key": hub_key,
            "name": definition["name"],
            "mode": hub_policy["mode"],
            "pages": pages,
        })
    return result


def resolve_hub_access_target(path):
    path = path or "/"
    def matches(prefix):
        return path == prefix.rstrip("/") or path.startswith(prefix)

    for hub_key, hub in HUB_ACCESS_CATALOG.items():
        candidates = []
        for page_key, page in hub["pages"].items():
            for prefix in page["prefixes"]:
                page_matches = (
                    path == prefix.rstrip("/") or path == prefix
                    if page.get("exact") else matches(prefix)
                )
                if page_matches:
                    candidates.append((len(prefix), hub_key, page_key))
        if candidates:
            _, matched_hub, page_key = max(
                candidates, key=lambda item: item[0],
            )
            return matched_hub, page_key
        if any(matches(prefix) for prefix in hub["prefixes"]):
            return hub_key, None
    return None


_SOULSLIKE_GAME_PAGE_ALIASES = {
    "elden_ring": "elden_ring",
    "er": "elden_ring",
    "elden_ring_reforged": "elden_ring_reforged",
    "reforged": "elden_ring_reforged",
    "err": "elden_ring_reforged",
    "erv": "elden_ring_vins",
    "elden_ring_vins": "elden_ring_vins",
    "vins": "elden_ring_vins",
    "convergence": "elden_ring_convergence",
    "elden_ring_convergence": "elden_ring_convergence",
    "dragons_dogma_2": "dragons_dogma_2",
    "dragonsdogma2": "dragons_dogma_2",
    "dd2": "dragons_dogma_2",
    "mortal_shell_2": "mortal_shell_2",
    "mortal_shell_ii": "mortal_shell_2",
    "ms2": "mortal_shell_2",
    "no_rest_for_the_wicked": "no_rest_for_the_wicked",
    "nrftw": "no_rest_for_the_wicked",
    "remnant_2": "remnant_2",
    "remnant_ii": "remnant_2",
    "r2": "remnant_2",
    "crimson_desert": "crimson_desert",
    "crimsondesert": "crimson_desert",
}


def _normalized_game_page(value):
    key = str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")
    return _SOULSLIKE_GAME_PAGE_ALIASES.get(key)


def resolve_request_hub_access_targets(request):
    """Resolve path and validated game selectors to every applicable policy."""
    target = resolve_hub_access_target(request.path_info)
    if not target:
        return ()
    targets = [target]
    if target[0] != "soulslike":
        return tuple(targets)

    data_prefix = "/api/soulslike/data/"
    if request.path_info.startswith(data_prefix):
        dataset = request.path_info[len(data_prefix):].split("/", 1)[0]
        if dataset.casefold().startswith("nrftw_"):
            nrftw_target = ("soulslike", "no_rest_for_the_wicked")
            if nrftw_target not in targets:
                targets.append(nrftw_target)

    selectors = []
    game_modes = []
    selectors.extend(request.GET.getlist("game"))
    game_modes.extend(request.GET.getlist("game_mode"))
    if request.method in {"POST", "PUT", "PATCH"}:
        content_type = (request.content_type or "").split(";", 1)[0].strip()
        if content_type == "application/json":
            try:
                payload = json.loads(request.body or b"{}")
            except (TypeError, ValueError, json.JSONDecodeError, RequestDataTooBig):
                payload = None
            if isinstance(payload, dict):
                selectors.append(payload.get("game"))
                game_modes.append(payload.get("game_mode"))
        else:
            selectors.extend(request.POST.getlist("game"))
            game_modes.extend(request.POST.getlist("game_mode"))

    selected_pages = {
        page for page in (_normalized_game_page(value) for value in selectors)
        if page
    }
    if any(str(value or '').strip().casefold() in {'ffxiv', 'final_fantasy_xiv'} for value in selectors):
        targets.append(('ffxiv', 'journeys'))
    if any(str(value or "").strip().casefold() == "err" for value in game_modes):
        selected_pages.discard("elden_ring")
        selected_pages.add("elden_ring_reforged")
    if request.path_info.rstrip("/") == "/soulslike/builder" and not selected_pages:
        selected_pages.add("elden_ring")
    for page_key in sorted(selected_pages):
        selected_target = ("soulslike", page_key)
        if selected_target not in targets:
            targets.append(selected_target)
    return tuple(targets)


class HubAccessMiddleware:
    """Enforce hub/page policy before a protected view or API executes."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        targets = list(resolve_request_hub_access_targets(request))
        # The canonical FFXIV detail view enforces owner access for editing
        # and independently resolves explicitly published read-only Journeys.
        match = request.resolver_match
        if (request.method == 'GET' and match and match.url_name == 'ffxiv_journey'
                and targets == [('ffxiv', 'journeys')]):
            return None
        # Shared Journey URLs have no game selector. Classify the stored record,
        # never a caller-supplied name, so they cannot bypass a game-page lock.
        token = view_kwargs.get('token')
        if isinstance(token,str) and 16 <= len(token) <= 100 and request.path_info.startswith(('/soulslike/runs/', '/api/soulslike/session/')):
            from sqlalchemy import text

            cache_key = 'questlog:journey-game:v1:' + hashlib.sha256(str(token).encode()).hexdigest()
            try:
                game = cache.get(cache_key)
                if game is None:
                    with get_db_session() as db:
                        game = db.execute(text('SELECT game FROM sl_collection_sessions WHERE session_token=:token LIMIT 1'),
                                          {'token': token}).scalar() or ''
                    cache.set(cache_key, game, 30)
                if game == 'ffxiv':
                    if request.method in ('GET', 'HEAD'):
                        from .helpers import get_web_user
                        viewer = get_web_user(request)
                        with get_db_session() as db:
                            is_owner = viewer is not None and db.execute(text(
                                'SELECT 1 FROM sl_collection_sessions WHERE session_token=:token AND user_id=:uid'
                            ), {'token': token, 'uid': viewer.id}).scalar()
                        if not is_owner:
                            return JsonResponse({'error':'not_found'}, status=404,
                                                headers={'Cache-Control':'private, no-store'})
                    targets.append(('ffxiv', 'journeys'))
            except Exception:
                # No access decision from an unavailable record classification.
                return JsonResponse({'error':'journey_access_unavailable'},status=503,
                                    headers={'Cache-Control':'private, no-store'})
        if not targets:
            return None
        hub_key, page_key = targets[0]
        page_definition = (
            HUB_ACCESS_CATALOG[hub_key]["pages"].get(page_key, {})
            if page_key else {}
        )
        if page_definition.get("always_public"):
            return None
        if page_definition.get("landing"):
            # Hub landing pages are always discoverable. The saved policy still
            # protects every functional child route; this context lets the
            # shared shell clearly label those links without duplicating access
            # logic across every hub template.
            from .helpers import get_web_user

            user = get_web_user(request)
            request.web_user = user
            policy = load_hub_access_policy()
            locked_prefixes = []
            for child_key, child in HUB_ACCESS_CATALOG[hub_key]["pages"].items():
                if child.get("landing"):
                    continue
                mode = effective_access_mode(hub_key, child_key, policy=policy)
                if hub_user_allowed(user, mode):
                    continue
                locked_prefixes.extend(
                    prefix for prefix in child["prefixes"]
                    if not prefix.startswith("/api/")
                )
            request.hub_landing_access = {
                "hub_name": HUB_ACCESS_CATALOG[hub_key]["name"],
                "locked_prefixes": sorted(set(locked_prefixes)),
                "has_locked_tools": bool(locked_prefixes),
            }
            return None
        restricted_targets = [
            (hub_key, page_key)
            for hub_key, page_key in targets
            if effective_access_mode(hub_key, page_key) != ACCESS_PUBLIC
        ]
        if not restricted_targets:
            return None
        hub_key, page_key = restricted_targets[0]
        mode = ACCESS_VIP_STAFF

        # Import lazily to avoid a helpers -> models -> middleware cycle during
        # Django startup.
        from .helpers import get_web_user

        user = get_web_user(request)
        if hub_user_allowed(user, mode):
            request.web_user = user
            return None

        expects_json = (
            request.path_info.startswith("/api/")
            or "application/json" in request.headers.get("Accept", "")
            or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        )
        if expects_json:
            return JsonResponse({
                "ok": False,
                "error": "VIP or staff access is required for this game hub.",
                "code": "hub_access_required",
            }, status=403 if user else 401)
        if not user:
            login_url = reverse("questlog_web_login")
            if getattr(view_func, "hub_access_omit_login_query", False):
                response = redirect(login_url)
                response["Referrer-Policy"] = "no-referrer"
                return response
            return redirect(f"{login_url}?next={quote(request.get_full_path(), safe='')}")
        request.web_user = user
        messages.info(
            request,
            "This Game Hub is currently available to VIP members and staff.",
        )
        return render(request, "questlog_web/hub_access_required.html", {
            "web_user": user,
            "active_page": "game_hubs",
            "hub_name": HUB_ACCESS_CATALOG[hub_key]["name"],
        }, status=403)
