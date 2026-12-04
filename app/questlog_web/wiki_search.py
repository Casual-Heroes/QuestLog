"""Unified, public search across QuestLog's player-facing game references."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
import time
import unicodedata
from urllib.parse import urlencode

from django.http import HttpResponse, JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit
from sqlalchemy.exc import SQLAlchemyError

from .helpers import add_web_user_context, get_web_user


logger = logging.getLogger(__name__)

# Result and cost limits. These are deliberately module constants so they can
# be tuned (and asserted by tests) in one place.
DROPDOWN_LIMIT = 12
FULL_PAGE_LIMIT = 200          # aggregate results behind the full results page
FULL_PAGE_SOURCE_LIMIT = 100   # per-source candidates feeding that page
RESULTS_PER_PAGE = 30
GLOBAL_BUDGET_SECONDS = 1.5    # soft wall-clock budget for one global search
SLOW_SOURCE_SECONDS = 0.5      # log a warning when one source takes this long
RESULT_CACHE_TTL_SECONDS = 45
RESULT_CACHE_MAX_ENTRIES = 256
API_RATE = "45/m"
PAGE_RATE = "15/m"

_clock = time.monotonic


@dataclass(frozen=True)
class WikiSource:
    game_id: str
    label: str
    search: object
    # Optional cheaper variant used when searching every wiki at once.
    global_search: object = None


@dataclass(frozen=True)
class SearchOutcome:
    """Results plus which sources could not contribute."""

    results: list
    failed: tuple = ()
    skipped: tuple = ()
    source_count: int = 0

    @property
    def degraded(self):
        return bool(self.failed or self.skipped)

    @property
    def all_failed(self):
        return self.source_count > 0 and len(self.failed) >= self.source_count


def _truncate(text, limit):
    """Cut at a word boundary and mark the cut, instead of mid-word."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    if " " in cut:
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip(" ,;:.-") + "\u2026"


def _display_text(value, limit):
    normalized = " ".join(str(value or "").replace("_", " ").split())
    return _truncate(normalized, limit)


def _summary(value, limit=180):
    return _display_text(value, limit)


# Raw catalogue/entity type keys that title-case badly ("Npc", "Good").
_KIND_LABELS = {
    "npc": "NPC", "npcs": "NPC",
    "good": "Item", "goods": "Item",
    "quest": "Quest", "quests": "Quest",
    "location": "Location", "locations": "Location",
}


def _kind_label(value):
    key = str(value or "").strip().casefold().replace(" ", "_")
    return _KIND_LABELS.get(key) or _display_text(value or "Reference", 80)


def _is_same_origin_path(value):
    """True only for ``/path`` URLs: no scheme, host, ``//`` or backslashes."""
    value = str(value or "")
    return (
        value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and not any(unicodedata.category(char)[0] == "C" for char in value)
    )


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


_RESULT_CACHE = {}
_RESULT_GUARD = threading.Lock()


def clear_result_cache():
    """Drop cached result sets but keep the prebuilt indexes."""
    with _RESULT_GUARD:
        _RESULT_CACHE.clear()


def clear_search_caches():
    """Drop every prebuilt index and cached result set."""
    with _INDEX_GUARD:
        _INDEX_CACHE.clear()
    clear_result_cache()


def _stat_fingerprint(path):
    """``(mtime_ns, size)`` for a data file, or ``None`` if unreadable."""
    try:
        stat = path.stat()
    except (AttributeError, OSError):
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _search_index(index, query, limit):
    """Filter and rank prebuilt ``(haystack, result)`` pairs."""
    terms = query.casefold().split()
    hits = [
        row for haystack, row in index
        if all(term in haystack for term in terms)
    ]
    return _rank_results(hits, query, limit)


def _result(source, *, label, kind, url, summary="", icon_url=None):
    url = str(url or "")[:500]
    icon_url = str(icon_url)[:500] if icon_url else None
    safe_icon = _is_same_origin_path(icon_url)
    if icon_url and not safe_icon and source.game_id == "ffxiv":
        from app.ffxiv.header_search import is_catalog_icon_url

        safe_icon = is_catalog_icon_url(icon_url)
    return {
        "game_id": source.game_id,
        "game_label": source.label,
        "label": _display_text(label or "Unknown record", 200),
        "type": _kind_label(kind),
        "summary": _summary(summary),
        # Result destinations stay on QuestLog. FFXIV catalog icons may also
        # use their existing artwork endpoints.
        "url": url if _is_same_origin_path(url) else "",
        "icon_url": icon_url if safe_icon else None,
    }


def _rank_results(results, query, limit):
    query_key = query.casefold()
    results.sort(key=lambda row: (
        0 if row["label"].casefold() == query_key else 1,
        0 if row["label"].casefold().startswith(query_key) else 1,
        row["label"].casefold(),
    ))
    return results[:limit]


# (regulation key, database ``?category=`` key, label, icon category).
# The regulation keys and the database page's category keys differ for three
# groups: ``magic`` is the "spells" page, ``spirit_ashes`` is "spirits" and
# ``crystal_tears`` is "tears". Linking with the regulation key silently lands
# on the overview page, so test_wiki_search_links pins this mapping.
ER_REGULATION_GROUPS = (
    ("weapons", "weapons", "Weapon", "weapon"),
    ("armor", "armor", "Armor", "armor"),
    ("talismans", "talismans", "Talisman", "talisman"),
    ("magic", "spells", "Spell", "spell"),
    ("spirit_ashes", "spirits", "Spirit Ash", ""),
    ("crystal_tears", "tears", "Crystal Tear", ""),
)


# Catalogue entity types indexed for search; each must be a key of
# views_er_err_catalog._ENTITY_FILES or its detail URL is a 404.
ER_CATALOG_ENTITY_TYPES = ("goods", "npcs", "quests", "locations")


def _er_regulation_fingerprint(game_id):
    from . import soulslike_database_release as release

    path = (
        release._ERR_BUILDER_REGULATION_PATH
        if game_id == "err" else release._VANILLA_BUILDER_REGULATION_PATH
    )
    return _stat_fingerprint(path)


def _build_er_index(game_id):
    """Index regulation and catalogue records for one Elden Ring edition.

    Loading regulation parses roughly 8 MB of JSON and its loader returns a
    mutable dict that other pages edit in place, so the loader itself is not
    cached. Search keeps its own small, immutable name index instead.
    """
    from .er_err_site_release import item_icon_url
    from .views_er_err_catalog import (
        catalog_detail_url, catalog_rows, catalog_url_for_name,
    )
    from .soulslike_database_release import (
        _err_builder_regulation,
        _vanilla_builder_regulation,
    )

    source = WIKI_SOURCES[game_id]
    index = []
    regulation = (
        _err_builder_regulation()
        if game_id == "err" else _vanilla_builder_regulation()
    )
    database_slug = (
        "elden-ring-reforged" if game_id == "err" else "elden-ring"
    )
    for regulation_key, category, kind, icon_category in ER_REGULATION_GROUPS:
        rows = regulation.get(regulation_key) or {}
        if not isinstance(rows, dict):
            continue
        for name, row in rows.items():
            index.append((
                _haystack(name, kind, row.get("type")),
                _result(
                    source,
                    label=name,
                    kind=kind,
                    summary=row.get("type"),
                    url=(
                        catalog_url_for_name(game_id, category, name)
                        if category in {"armor", "talismans"} else ""
                    ) or f"/soulslike/database/{database_slug}/?" + urlencode({
                        "category": category, "q": name,
                    }),
                    icon_url=(
                        item_icon_url(game_id, icon_category, name)
                        if icon_category else None
                    ),
                ),
            ))
    for row in regulation.get("classes") or ():
        index.append((
            _haystack(row.get("name"), "Class"),
            _result(
                source,
                label=row.get("name"),
                kind="Class",
                url=f"/soulslike/database/{database_slug}/?" + urlencode({
                    "category": "classes", "q": row.get("name") or "",
                }),
            ),
        ))
    for entity_type in ER_CATALOG_ENTITY_TYPES:
        for row in catalog_rows(game_id, entity_type):
            if not row.get("route_key"):
                continue  # no detail page to link to
            if str(row.get("name") or "").startswith("[DEV]"):
                continue  # internal developer items are not player-facing
            index.append((
                _haystack(
                    row.get("name"), row.get("kind"),
                    row.get("description"), row.get("summary"),
                ),
                _result(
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
                ),
            ))
    return tuple(index)


def _search_er_catalog(game_id, query, limit):
    index = _cached_index(
        game_id, _er_regulation_fingerprint(game_id),
        lambda: _build_er_index(game_id),
    )
    return _search_index(index, query, limit)


def _dd2_public_rows(rows):
    """Keep only DD2 records the public site is willing to show by name.

    Mirrors the filters the Dragon's Dogma 2 site search and Fluxer embeds
    apply, and additionally drops concealed rows outright: the global header
    search must never confirm that a spoiler-hidden record exists, not even
    under its safe placeholder label.
    """
    from app.dragons_dogma_2.catalog import dd2_skill_is_public
    from app.dragons_dogma_2.views import _dd2_monster_only_rows

    rows = [row for row in rows if not row.get("is_concealed")]
    if any(row.get("entity_type") == "enemy" for row in rows):
        rows = _dd2_monster_only_rows(rows)
    public = []
    for row in rows:
        entity_type = row.get("entity_type")
        payload = row.get("payload") or {}
        if (
            entity_type in {"weapon", "armor", "ring"}
            and payload.get("content_scope") == "preloaded_end_catalog_unconfirmed"
        ):
            continue
        if entity_type in {"skill", "augment"} and not dd2_skill_is_public(
            payload, row.get("label") or row.get("canonical_label"),
        ):
            continue
        public.append(row)
    return public


def _search_dd2(game_id, query, limit, *, allow_fuzzy=True):
    from app.dragons_dogma_2.game_wiki import search_entities, wiki_adapter
    from app.dragons_dogma_2.views import _usable_icon_keys

    source = WIKI_SOURCES[game_id]
    # reveal=False is deliberate. Unlike the DD2 database's own search (which
    # passes reveal=True), the header search is a cross-site, anonymous
    # surface, so spoiler-hidden records stay concealed and are then dropped
    # by _dd2_public_rows. Over-fetch because that filter removes rows.
    _release, rows = search_entities(
        game_id, query, limit=min(50, max(limit * 2, limit + 10)),
        reveal=False, allow_fuzzy=allow_fuzzy,
    )
    rows = _dd2_public_rows(rows)[:limit]
    adapter = wiki_adapter(game_id)
    usable_icons = _usable_icon_keys(
        game_id, (row.get("icon_stable_id") for row in rows),
    )
    return [_result(
        source,
        label=row.get("label"),
        kind=str(row.get("entity_type") or "reference").replace("_", " ").title(),
        # content_scope is an internal data-provenance tag (for example
        # "preloaded_end_catalog_unconfirmed"), not player-facing copy.
        summary="",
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
    ) for row in rows]


def _search_dd2_global(game_id, query, limit):
    """Global search: exact/prefix/substring only, no fuzzy label scan."""
    return _search_dd2(game_id, query, limit, allow_fuzzy=False)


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


def _build_r2_index(source, catalog_map, categories):
    detail_categories = {"archetypes", "bosses", "aberrations"}
    index = []
    for category, rows in catalog_map.items():
        category_label = categories[category][0]
        for row in rows:
            if category in detail_categories:
                url = reverse("questlog_web_database_r2_detail", kwargs={
                    "category": category, "item_id": row["id"],
                })
            else:
                url = "/soulslike/database/remnant-2/?" + urlencode({
                    "category": category, "q": row.get("name") or "",
                })
            index.append((
                _haystack(
                    row.get("name"), row.get("description"), category_label,
                ),
                _result(
                    source,
                    label=row.get("name"),
                    kind=category_label,
                    summary=row.get("description"),
                    url=url,
                    icon_url=row.get("image_path"),
                ),
            ))
    return tuple(index)


def _search_r2(game_id, query, limit):
    from app.remnant_2.catalog import BUILD_ID, CATEGORIES, catalogs

    source = WIKI_SOURCES[game_id]
    catalog_map = catalogs()
    index = _cached_index(
        game_id, (BUILD_ID, id(catalog_map)),
        lambda: _build_r2_index(source, catalog_map, CATEGORIES),
    )
    return _search_index(index, query, limit)


# The database page accepts these ``?category=`` keys; "items" is not one of
# them (it falls back to the overview) and has its own page instead.
MS2_DATABASE_CATEGORIES = frozenset({"weapons", "shells", "tarstones", "bosses"})


def _ms2_url(category, name):
    if category in MS2_DATABASE_CATEGORIES:
        return "/soulslike/database/mortal-shell-2/?" + urlencode({
            "category": category, "q": name,
        })
    return reverse("questlog_web_ms2_items")


def _build_ms2_index(source):
    from app.mortal_shell_2.mortal_shell_2_reference import (
        item_reference_rows,
        shell_reference_rows,
        tarstone_reference_rows,
        weapon_reference_rows,
    )
    from app.mortal_shell_2.mortal_shell_2_releases import (
        mortal_shell_2_boss_registry,
    )

    groups = (
        ("weapons", "Weapon", weapon_reference_rows()),
        ("shells", "Shell", shell_reference_rows()),
        ("tarstones", "Tarstone", tarstone_reference_rows()),
        ("items", "Item", item_reference_rows()),
        ("bosses", "Boss", mortal_shell_2_boss_registry()),
    )
    index = []
    for category, label, rows in groups:
        for row in rows:
            name = row.get("name") or row.get("display_name")
            if not name:
                continue
            index.append((
                _haystack(
                    name, row.get("description"), row.get("effect"), label,
                ),
                _result(
                    source,
                    label=name,
                    kind=label,
                    summary=row.get("description") or row.get("effect"),
                    url=_ms2_url(category, name),
                ),
            ))
    return tuple(index)


def _ms2_fingerprint():
    from app.mortal_shell_2 import (
        mortal_shell_2_reference,
        mortal_shell_2_releases,
    )

    # Rows come from the bundled site-runtime JSON when present and otherwise
    # from the activated release on disk, so both feed the fingerprint. The
    # release lookup reads two small JSON files and returns None when invalid.
    release = mortal_shell_2_releases.active_release() or {}
    return (
        _stat_fingerprint(mortal_shell_2_reference._SITE_RUNTIME_PATH),
        release.get("release_id"),
        release.get("manifest_sha256"),
    )


def _search_ms2(game_id, query, limit):
    source = WIKI_SOURCES[game_id]
    index = _cached_index(
        game_id, _ms2_fingerprint(), lambda: _build_ms2_index(source),
    )
    return _search_index(index, query, limit)


def _search_ffxiv(game_id, query, limit):
    from app.ffxiv.header_search import catalog_results

    source = WIKI_SOURCES[game_id]
    return _rank_results([_result(source, **row) for row in catalog_results(query, limit)], query, limit)


WIKI_SOURCES = {
    "ffxiv": WikiSource("ffxiv", "Final Fantasy XIV", _search_ffxiv),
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
        global_search=_search_dd2_global,
    ),
    "enshrouded": WikiSource(
        "enshrouded", "Enshrouded", _search_enshrouded,
    ),
}


def _normalize_query(value):
    """Collapse whitespace and drop control/format characters.

    ``str.split()`` leaves characters such as NUL or BEL in place, so a query
    made only of them would otherwise pass the two-character minimum.
    """
    text = "".join(
        " " if unicodedata.category(char)[0] == "C" else char
        for char in str(value or "")
    )
    return " ".join(text.split())[:100]


def _result_cache_get(key):
    with _RESULT_GUARD:
        entry = _RESULT_CACHE.get(key)
        if entry is None:
            return None
        expires_at, rows = entry
        if expires_at <= _clock():
            _RESULT_CACHE.pop(key, None)
            return None
        return rows


def _result_cache_put(key, rows):
    now = _clock()
    with _RESULT_GUARD:
        if len(_RESULT_CACHE) >= RESULT_CACHE_MAX_ENTRIES:
            for stale in [
                name for name, (expires_at, _rows) in _RESULT_CACHE.items()
                if expires_at <= now
            ]:
                _RESULT_CACHE.pop(stale, None)
        while len(_RESULT_CACHE) >= RESULT_CACHE_MAX_ENTRIES:
            _RESULT_CACHE.pop(next(iter(_RESULT_CACHE)))  # oldest insert
        _RESULT_CACHE[key] = (now + RESULT_CACHE_TTL_SECONDS, rows)


def search_wikis_with_status(query, *, game_id="", limit=12, source_limit=None):
    """Search one game or every wiki; report which sources did not answer.

    Never falls back to another game when ``game_id`` is set. A source that
    raises is skipped (and reported in ``failed``) so one unavailable catalog
    cannot turn the whole search into a 500. A global search also stops
    starting new sources once ``GLOBAL_BUDGET_SECONDS`` has elapsed and
    reports them in ``skipped``. The budget is soft: a single source that is
    already running is not interrupted.
    """
    query = _normalize_query(query)
    limit = max(1, min(int(limit), 2000))
    sources = (
        (WIKI_SOURCES[game_id],) if game_id else tuple(WIKI_SOURCES.values())
    )
    if source_limit is None:
        per_source_limit = limit if game_id else min(limit, 5)
    else:
        per_source_limit = max(1, min(int(source_limit), 500))

    # Source identities keep results from different registries (for example
    # patched ones in tests) from ever being served for each other.
    cache_key = (
        game_id, query.casefold(), limit, per_source_limit,
        tuple((id(source.search), id(source.global_search)) for source in sources),
    )
    cached = _result_cache_get(cache_key)
    if cached is not None:
        return SearchOutcome(
            [dict(row) for row in cached], source_count=len(sources),
        )

    results = []
    failed = []
    skipped = []
    started = _clock()
    for source in sources:
        if not game_id and _clock() - started > GLOBAL_BUDGET_SECONDS:
            skipped.append(source.game_id)
            continue
        search = (
            (source.global_search or source.search) if not game_id
            else source.search
        )
        source_started = _clock()
        try:
            results.extend(search(source.game_id, query, per_source_limit))
        except Exception as error:
            # Each wiki is an independent release/data boundary. A single
            # unavailable catalog must not turn global search into a 500.
            failed.append(source.game_id)
            logger.warning(
                "Wiki search source unavailable: %s (%s)",
                source.game_id,
                error.__class__.__name__,
            )
        elapsed = _clock() - source_started
        if elapsed >= SLOW_SOURCE_SECONDS:
            logger.warning(
                "Wiki search source slow: %s took %.2fs",
                source.game_id, elapsed,
            )
    if skipped:
        logger.warning(
            "Wiki search budget exhausted; skipped: %s", ", ".join(skipped),
        )

    selected = _select_results(results, query, game_id, limit)
    outcome = SearchOutcome(
        [dict(row) for row in selected],
        failed=tuple(failed), skipped=tuple(skipped),
        source_count=len(sources),
    )
    if not outcome.degraded:
        _result_cache_put(cache_key, tuple(dict(row) for row in selected))
    return outcome


def _select_results(results, query, game_id, limit):
    results = [row for row in results if row.get("url")]
    query_key = query.casefold()
    results.sort(key=lambda row: (
        0 if row["label"].casefold() == query_key else 1,
        0 if row["label"].casefold().startswith(query_key) else 1,
        row["label"].casefold(),
        row["game_label"].casefold(),
    ))
    if game_id:
        return results[:limit]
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
    return selected


def search_wikis(query, *, game_id="", limit=12, source_limit=None):
    """Result rows only; see ``search_wikis_with_status`` for source health."""
    return search_wikis_with_status(
        query, game_id=game_id, limit=limit, source_limit=source_limit,
    ).results


def _rate_limited_response(*, as_json):
    message = "Too many searches. Please wait a moment and try again."
    if as_json:
        response = JsonResponse({"error": message}, status=429)
    else:
        response = HttpResponse(
            message, status=429, content_type="text/plain; charset=utf-8",
        )
    response["Retry-After"] = "60"  # both rates are per-minute windows
    response["Cache-Control"] = "no-store"
    return response


def _search_request(request, query, game_id, limit, *, source_limit=None):
    outcome = search_wikis_with_status(query, game_id=game_id, limit=limit, source_limit=source_limit)
    if game_id != "ffxiv":
        return outcome

    from app.ffxiv.header_search import community_results

    try:
        viewer = request.web_user if hasattr(request, "web_user") else get_web_user(request)
        live_rows = community_results(query, viewer, limit=limit)
    except SQLAlchemyError as error:
        logger.warning("FFXIV community search unavailable (%s)", error.__class__.__name__)
        return SearchOutcome(outcome.results, (*outcome.failed, "ffxiv_community"), outcome.skipped, 2)

    source = WIKI_SOURCES[game_id]
    rows = [*outcome.results, *(_result(source, **row) for row in live_rows)]
    return SearchOutcome(_select_results(rows, query, game_id, limit), outcome.failed, outcome.skipped, 2)


@ratelimit(key="ip", rate=PAGE_RATE, block=False)
@require_GET
def wiki_search_results(request):
    # Rate limit first: a throttled request must not pay for the session,
    # database and reward bookkeeping that add_web_user_context performs.
    if getattr(request, "limited", False):
        return _rate_limited_response(as_json=False)
    return _render_wiki_search_results(request)


@add_web_user_context
def _render_wiki_search_results(request):
    query = _normalize_query(request.GET.get("q"))
    game_id = str(request.GET.get("game") or "").strip()[:32]
    if game_id and game_id not in WIKI_SOURCES:
        game_id = ""
    outcome = (
        _search_request(
            request, query, game_id, FULL_PAGE_LIMIT,
            source_limit=FULL_PAGE_SOURCE_LIMIT,
        )
        if len(query) >= 2 else SearchOutcome([])
    )
    rows = outcome.results
    page = Paginator(rows, RESULTS_PER_PAGE).get_page(request.GET.get("page"))
    scope_label = WIKI_SOURCES[game_id].label if game_id else "All QuestLog wikis"
    response = render(request, "questlog_web/wiki_search_results.html", {
        "web_user": request.web_user,
        "active_page": "wiki_search",
        "wiki_search_query": query,
        "wiki_search_game": game_id,
        "wiki_search_game_label": WIKI_SOURCES[game_id].label if game_id else "",
        "search_scope_label": scope_label,
        "search_results": page,
        "search_result_count": len(rows),
        "search_result_capped": len(rows) >= FULL_PAGE_LIMIT,
        "search_result_cap": FULL_PAGE_LIMIT,
        "search_unavailable": outcome.all_failed,
        "search_partial": outcome.degraded and not outcome.all_failed,
    })
    if game_id == "ffxiv":
        response["Cache-Control"] = "private, no-store"
    return response


@ratelimit(key="ip", rate=API_RATE, block=False)
@require_GET
def api_wiki_search(request):
    if getattr(request, "limited", False):
        return _rate_limited_response(as_json=True)
    query = _normalize_query(request.GET.get("q"))
    game_id = str(request.GET.get("game") or "").strip()[:32]
    if len(query) < 2:
        return JsonResponse(
            {"error": "Enter at least two characters."}, status=400,
        )
    if game_id and game_id not in WIKI_SOURCES:
        return JsonResponse({"error": "Unsupported game scope."}, status=400)
    try:
        limit = int(request.GET.get("limit") or DROPDOWN_LIMIT)
    except (TypeError, ValueError):
        limit = DROPDOWN_LIMIT
    limit = max(1, min(limit, 20))
    outcome = _search_request(request, query, game_id, limit)
    response = JsonResponse({
        "query": query,
        "scope": game_id or "all",
        "scope_label": WIKI_SOURCES[game_id].label if game_id else "All wikis",
        "results": outcome.results,
        # True when every wiki failed: "no results" would be misleading.
        "unavailable": outcome.all_failed,
        # True when some, but not all, wikis did not answer.
        "partial": outcome.degraded and not outcome.all_failed,
    })
    # Never let the browser cache an answer that is missing sources.
    response["Cache-Control"] = (
        "no-store" if outcome.degraded or game_id == "ffxiv" else "private, max-age=60"
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
