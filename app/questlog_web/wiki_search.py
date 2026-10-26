"""Unified, public search across QuestLog's player-facing game references."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
from urllib.parse import urlencode

from django.http import JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from .helpers import add_web_user_context


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WikiSource:
    game_id: str
    label: str
    search: object


def _display_text(value, limit):
    normalized = " ".join(str(value or "").replace("_", " ").split())
    return normalized[:limit]


def _summary(value, limit=180):
    return _display_text(value, limit)


def _matches(query, *values):
    terms = query.casefold().split()
    haystack = " ".join(str(value or "") for value in values).casefold()
    return all(term in haystack for term in terms)


def _haystack(*values):
    """Build the casefolded text that ``_matches`` would search, once."""
    return " ".join(str(value or "") for value in values).casefold()


# Per-process search indexes. Wiki data only changes when a release is
# activated or the process restarts, so each source builds its index once and
# reuses it until its fingerprint changes. Indexed rows are shared between
# requests and MUST be treated as immutable; ``search_wikis`` hands callers
# copies.
_INDEX_CACHE = {}
_INDEX_LOCKS = {}
_INDEX_GUARD = threading.Lock()


def _cached_index(name, fingerprint, builder):
    """Return ``builder()``, reusing it while ``fingerprint`` is unchanged.

    A ``None`` fingerprint means "no trustworthy version marker" (for example
    no active release): the index is built without caching so a later release
    is picked up immediately.
    """
    if fingerprint is None:
        return builder()
    entry = _INDEX_CACHE.get(name)
    if entry is not None and entry[0] == fingerprint:
        return entry[1]
    with _INDEX_GUARD:
        lock = _INDEX_LOCKS.setdefault(name, threading.Lock())
    with lock:  # one builder per source; other requests wait, then reuse it
        entry = _INDEX_CACHE.get(name)
        if entry is not None and entry[0] == fingerprint:
            return entry[1]
        value = builder()
        _INDEX_CACHE[name] = (fingerprint, value)
        return value


def clear_search_caches():
    """Drop every prebuilt index (used by tests and ``manage.py shell``)."""
    with _INDEX_GUARD:
        _INDEX_CACHE.clear()


def _search_index(index, query, limit):
    """Filter and rank prebuilt ``(haystack, result)`` pairs."""
    terms = query.casefold().split()
    hits = [
        row for haystack, row in index
        if all(term in haystack for term in terms)
    ]
    return _rank_results(hits, query, limit)


def _result(source, *, label, kind, url, summary="", icon_url=None):
    return {
        "game_id": source.game_id,
        "game_label": source.label,
        "label": _display_text(label or "Unknown record", 200),
        "type": _display_text(kind or "Reference", 80),
        "summary": _summary(summary),
        "url": str(url or "")[:500],
        "icon_url": str(icon_url)[:500] if icon_url else None,
    }


def _rank_results(results, query, limit):
    query_key = query.casefold()
    results.sort(key=lambda row: (
        0 if row["label"].casefold() == query_key else 1,
        0 if row["label"].casefold().startswith(query_key) else 1,
        row["label"].casefold(),
    ))
    return results[:limit]


def _search_er_catalog(game_id, query, limit):
    from .er_err_site_release import item_icon_url
    from .views_er_err_catalog import catalog_detail_url, catalog_rows
    from .soulslike_database_release import (
        _err_builder_regulation,
        _vanilla_builder_regulation,
    )

    source = WIKI_SOURCES[game_id]
    results = []
    regulation = (
        _err_builder_regulation()
        if game_id == "err" else _vanilla_builder_regulation()
    )
    database_slug = (
        "elden-ring-reforged" if game_id == "err" else "elden-ring"
    )
    regulation_groups = (
        ("weapons", "Weapon", "weapon"),
        ("armor", "Armor", "armor"),
        ("talismans", "Talisman", "talisman"),
        ("magic", "Spell", "spell"),
        ("spirit_ashes", "Spirit Ash", ""),
        ("crystal_tears", "Crystal Tear", ""),
    )
    for category, kind, icon_category in regulation_groups:
        rows = regulation.get(category) or {}
        if not isinstance(rows, dict):
            continue
        for name, row in rows.items():
            if not _matches(query, name, kind, row.get("type")):
                continue
            results.append(_result(
                source,
                label=name,
                kind=kind,
                summary=row.get("type"),
                url=f"/soulslike/database/{database_slug}/?" + urlencode({
                    "category": category, "q": name,
                }),
                icon_url=(
                    item_icon_url(game_id, icon_category, name)
                    if icon_category else None
                ),
            ))
    for row in regulation.get("classes") or ():
        if _matches(query, row.get("name"), "Class"):
            results.append(_result(
                source,
                label=row.get("name"),
                kind="Class",
                url=f"/soulslike/database/{database_slug}/?" + urlencode({
                    "category": "classes", "q": row.get("name") or query,
                }),
            ))
    for entity_type in ("goods", "npcs", "quests", "locations"):
        for row in catalog_rows(game_id, entity_type):
            if not _matches(
                query, row.get("name"), row.get("kind"),
                row.get("description"), row.get("summary"),
            ):
                continue
            results.append(_result(
                source,
                label=row.get("name"),
                kind=row.get("kind") or entity_type.rstrip("s").title(),
                summary=row.get("description") or row.get("summary"),
                url=catalog_detail_url(
                    game_id, entity_type, row.get("route_key"),
                ),
                icon_url=(
                    item_icon_url(
                        game_id, row.get("icon_category") or "item",
                        row.get("name"),
                    )
                    if entity_type == "goods" else None
                ),
            ))
    return _rank_results(results, query, limit)


def _search_dd2(game_id, query, limit):
    from app.dragons_dogma_2.game_wiki import search_entities, wiki_adapter
    from app.dragons_dogma_2.views import _usable_icon_keys

    source = WIKI_SOURCES[game_id]
    _release, rows = search_entities(game_id, query, limit=limit, reveal=True)
    adapter = wiki_adapter(game_id)
    usable_icons = _usable_icon_keys(
        game_id, (row.get("icon_stable_id") for row in rows),
    )
    return [_result(
        source,
        label=row.get("label"),
        kind=str(row.get("entity_type") or "reference").replace("_", " ").title(),
        summary=row.get("content_scope"),
        url=reverse("questlog_web_wiki_entity_detail", kwargs={
            "game_slug": adapter.route_slug,
            "entity_type": row["entity_type"],
            "route_key": row["route_key"],
        }),
        icon_url=(
            reverse("api_game_wiki_asset", kwargs={
                "game_id": game_id,
                "asset_key": row["icon_stable_id"],
            })
            if row.get("icon_stable_id") in usable_icons else None
        ),
    ) for row in rows if not row.get("is_concealed")]


def _search_enshrouded(game_id, query, limit):
    from app.enshrouded.catalog import search

    source = WIKI_SOURCES[game_id]
    return [_result(
        source,
        label=row.get("label"),
        kind=row.get("display_type") or row.get("kind") or "Reference",
        summary=row.get("summary") or row.get("description"),
        url=reverse("enshrouded_catalog_detail", kwargs={
            "category": row["category_key"],
            "route_key": row["route_key"],
        }),
    ) for row in search(query, limit=limit)]


def _nrftw_fingerprint():
    """Identify the active NRFTW snapshot without reading any dataset."""
    from app.no_rest_for_the_wicked.releases import active_release

    release = active_release()
    release_id = (release or {}).get("release_id")
    if not release_id:
        return None
    datasets = release.get("datasets") or {}
    return (
        release_id,
        tuple(
            (datasets.get(name) or {}).get("sha256")
            for name in ("nrftw_items", "nrftw_media")
        ),
        (datasets.get("nrftw_media") or {}).get("revision"),
    )


def _build_nrftw_index(source):
    """Present every catalogue item once; media is resolved once, not per item."""
    from app.no_rest_for_the_wicked.views import (
        _catalog_items,
        _media_item_ids,
        _media_revision,
        _present_item,
    )

    revision = _media_revision()
    media_ids = _media_item_ids() if revision else set()
    index = []
    for item in _catalog_items():
        try:
            row = _present_item(item, revision, media_ids)
        except (KeyError, TypeError, ValueError):
            logger.warning("Wiki search skipped a malformed NRFTW item")
            continue
        index.append((
            _haystack(
                row.get("name"), row.get("category_label"),
                row.get("description"),
            ),
            _result(
                source,
                label=row.get("name"),
                kind=row.get("category_label") or "Item",
                summary=row.get("description"),
                url=row.get("url"),
                icon_url=row.get("image_url"),
            ),
        ))
    return tuple(index)


def _search_nrftw(game_id, query, limit):
    source = WIKI_SOURCES[game_id]
    index = _cached_index(
        game_id, _nrftw_fingerprint(), lambda: _build_nrftw_index(source),
    )
    return _search_index(index, query, limit)


def _search_r2(game_id, query, limit):
    from app.remnant_2.catalog import CATEGORIES, catalogs

    source = WIKI_SOURCES[game_id]
    results = []
    detail_categories = {"archetypes", "bosses", "aberrations"}
    for category, rows in catalogs().items():
        category_label = CATEGORIES[category][0]
        for row in rows:
            if not _matches(
                query, row.get("name"), row.get("description"), category_label,
            ):
                continue
            if category in detail_categories:
                url = reverse("questlog_web_database_r2_detail", kwargs={
                    "category": category, "item_id": row["id"],
                })
            else:
                url = "/soulslike/database/remnant-2/?" + urlencode({
                    "category": category, "q": row.get("name") or query,
                })
            results.append(_result(
                source,
                label=row.get("name"),
                kind=category_label,
                summary=row.get("description"),
                url=url,
                icon_url=row.get("image_path"),
            ))
    return _rank_results(results, query, limit)


def _search_ms2(game_id, query, limit):
    from app.mortal_shell_2.mortal_shell_2_reference import (
        item_reference_rows,
        shell_reference_rows,
        tarstone_reference_rows,
        weapon_reference_rows,
    )
    from app.mortal_shell_2.mortal_shell_2_releases import (
        mortal_shell_2_boss_registry,
    )

    source = WIKI_SOURCES[game_id]
    groups = (
        ("weapons", "Weapon", weapon_reference_rows()),
        ("shells", "Shell", shell_reference_rows()),
        ("tarstones", "Tarstone", tarstone_reference_rows()),
        ("items", "Item", item_reference_rows()),
        ("bosses", "Boss", mortal_shell_2_boss_registry()),
    )
    results = []
    for category, label, rows in groups:
        for row in rows:
            name = row.get("name") or row.get("display_name")
            if not name:
                continue
            if not _matches(
                query, name, row.get("description"), row.get("effect"), label,
            ):
                continue
            results.append(_result(
                source,
                label=name,
                kind=label,
                summary=row.get("description") or row.get("effect"),
                url="/soulslike/database/mortal-shell-2/?" + urlencode({
                    "category": category, "q": name or query,
                }),
            ))
    return _rank_results(results, query, limit)


WIKI_SOURCES = {
    "elden_ring": WikiSource(
        "elden_ring", "Elden Ring", _search_er_catalog,
    ),
    "err": WikiSource(
        "err", "Elden Ring Reforged", _search_er_catalog,
    ),
    "nrftw": WikiSource(
        "nrftw", "No Rest for the Wicked", _search_nrftw,
    ),
    "mortal_shell_2": WikiSource(
        "mortal_shell_2", "Mortal Shell II", _search_ms2,
    ),
    "remnant_2": WikiSource(
        "remnant_2", "Remnant 2", _search_r2,
    ),
    "dragons_dogma_2": WikiSource(
        "dragons_dogma_2", "Dragon's Dogma 2", _search_dd2,
    ),
    "enshrouded": WikiSource(
        "enshrouded", "Enshrouded", _search_enshrouded,
    ),
}


def search_wikis(query, *, game_id="", limit=12, source_limit=None):
    """Search one game or every registered wiki without cross-game fallback."""
    query = " ".join(str(query or "").split())[:100]
    limit = max(1, min(int(limit), 2000))
    sources = (
        (WIKI_SOURCES[game_id],) if game_id else tuple(WIKI_SOURCES.values())
    )
    results = []
    if source_limit is None:
        per_source_limit = limit if game_id else min(limit, 5)
    else:
        per_source_limit = max(1, min(int(source_limit), 500))
    for source in sources:
        try:
            results.extend(source.search(source.game_id, query, per_source_limit))
        except Exception as error:
            # Each wiki is an independent release/data boundary. A single
            # unavailable catalog must not turn global search into a 500.
            logger.warning(
                "Wiki search source unavailable: %s (%s)",
                source.game_id,
                error.__class__.__name__,
            )

    query_key = query.casefold()
    results.sort(key=lambda row: (
        0 if row["label"].casefold() == query_key else 1,
        0 if row["label"].casefold().startswith(query_key) else 1,
        row["label"].casefold(),
        row["game_label"].casefold(),
    ))
    if game_id:
        return [dict(row) for row in results[:limit]]
    selected = []
    per_game_counts = {}
    for row in results:
        count = per_game_counts.get(row["game_id"], 0)
        if count >= 3:
            continue
        selected.append(row)
        per_game_counts[row["game_id"]] = count + 1
        if len(selected) >= limit:
            break
    if len(selected) < limit:
        selected_keys = {
            (row["game_id"], row["type"], row["label"], row["url"])
            for row in selected
        }
        for row in results:
            key = (row["game_id"], row["type"], row["label"], row["url"])
            if key in selected_keys:
                continue
            selected.append(row)
            selected_keys.add(key)
            if len(selected) >= limit:
                break
    # Indexed rows are shared across requests; never hand out the originals.
    return [dict(row) for row in selected]


@add_web_user_context
@ratelimit(key="ip", rate="30/m", block=True)
@require_GET
def wiki_search_results(request):
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    game_id = str(request.GET.get("game") or "").strip()[:32]
    if game_id and game_id not in WIKI_SOURCES:
        game_id = ""
    rows = (
        search_wikis(
            query, game_id=game_id, limit=2000, source_limit=500,
        )
        if len(query) >= 2 else []
    )
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    scope_label = WIKI_SOURCES[game_id].label if game_id else "All QuestLog wikis"
    return render(request, "questlog_web/wiki_search_results.html", {
        "web_user": request.web_user,
        "active_page": "wiki_search",
        "wiki_search_query": query,
        "wiki_search_game": game_id,
        "wiki_search_game_label": WIKI_SOURCES[game_id].label if game_id else "",
        "search_scope_label": scope_label,
        "search_results": page,
        "search_result_count": len(rows),
    })


@ratelimit(key="ip", rate="60/m", block=True)
@require_GET
def api_wiki_search(request):
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    game_id = str(request.GET.get("game") or "").strip()[:32]
    if len(query) < 2:
        return JsonResponse(
            {"error": "Enter at least two characters."}, status=400,
        )
    if game_id and game_id not in WIKI_SOURCES:
        return JsonResponse({"error": "Unsupported game scope."}, status=400)
    try:
        limit = int(request.GET.get("limit") or 12)
    except (TypeError, ValueError):
        limit = 12
    limit = max(1, min(limit, 20))
    results = search_wikis(query, game_id=game_id, limit=limit)
    response = JsonResponse({
        "query": query,
        "scope": game_id or "all",
        "scope_label": WIKI_SOURCES[game_id].label if game_id else "All wikis",
        "results": results,
    })
    response["Cache-Control"] = "private, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response
