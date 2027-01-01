"""Versioned, owner-bound read endpoints for Corvus."""

from __future__ import annotations

import base64
from collections import Counter
from copy import deepcopy
import hashlib
import json
import re
from functools import lru_cache
import logging
from pathlib import Path
from urllib.parse import quote, urlencode

from django.http import JsonResponse
from django.utils.text import slugify
from django_ratelimit.decorators import ratelimit
from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from app.questlog_web.soulslike_build_history import snapshot_from_row
from app.questlog_web.landing_context import build_landing_game_capabilities
from app.questlog_web.views_er_err_catalog import (
    catalog_detail_url,
    catalog_rows,
)

from .auth import (
    CORVUS_CALCULATE_SCOPE,
    CORVUS_READ_SCOPE,
    corvus_calculate_required,
    corvus_read_required,
)
from .build_analysis import (
    ANALYSIS_SCHEMA,
    BOSS_COMPARE_SCHEMA,
    BOSS_MATCHUP_SCHEMA,
    CALCULATOR_VERSION,
    COMPARE_SCHEMA,
    BuildAnalysisError,
    analyze_build,
    boss_matchup_analysis,
    compare_boss_matchups,
    compare_analyses,
)
from .build_audit import (
    BUILD_AUDIT_OBJECTIVES,
    BUILD_AUDIT_SCHEMA,
    BUILD_AUDIT_SECTIONS,
    build_audit as calculate_build_audit,
)
from .comparisons import (
    BUILD_AUDIT_COMPARE_SCHEMA,
    WEAPON_COMPARE_OBJECTIVES,
    WEAPON_COMPARE_SCHEMA,
    compare_build_audits,
    compare_weapons,
)
from .crimson_desert import (
    CD_BUILD_ANALYSIS_SCHEMA,
    CD_BUILD_COMPARE_SCHEMA,
    CD_DOMAIN_SCHEMA,
    CD_ITEM_ANALYSIS_SCHEMA,
    CD_ITEM_COMPARE_SCHEMA,
    CD_MANIFEST_SCHEMA,
    CD_RELEASE,
    analyze_crimson_desert_build,
    analyze_crimson_desert_item,
    compare_crimson_desert_builds,
    compare_crimson_desert_items,
    crimson_desert_domain as calculate_crimson_desert_domain,
    crimson_desert_domain_rows,
    crimson_desert_manifest as calculate_crimson_desert_manifest,
    crimson_desert_public_catalog_rows,
    CD_SOURCE_DOMAINS,
)
from .err_deep import (
    CATALYST_RANKINGS_SCHEMA,
    ERR_CATALOG_DOMAINS,
    ERR_REGULATION_DOMAINS,
    WEAPON_RANKINGS_SCHEMA,
    err_deep_manifest,
    err_regulation_domain,
    catalyst_rankings,
    weapon_rankings,
)
from .registry import GAME_ALIASES, OWNED_RESOURCES
from .steam_activity import discovery as steam_activity_discovery
from .spell_analysis import (
    SPELL_COMPARE_SCHEMA,
    SPELL_OBJECTIVES,
    compare_spells,
)


SCHEMA_VERSION = "questlog.corvus.v1"
DEFAULT_LIMIT = 100
MAX_LIMIT = 250
CATALOG_GAMES = frozenset({
    "crimson_desert", "dragons_dogma_2", "elden_ring", "enshrouded",
    "err", "ffxiv", "helldivers_2", "mortal_shell_2", "nrftw",
    "remnant_2", "erv",
})
logger = logging.getLogger(__name__)
PUBLIC_BASE_URL = "https://questlog.casual-heroes.com"
GAME_DATABASE_URLS = {
    'erv': '/soulslike/database/elden-ring-vins/',
    "elden_ring": "/soulslike/database/elden-ring/",
    "err": "/soulslike/database/elden-ring-reforged/",
    "mortal_shell_2": "/soulslike/database/mortal-shell-2/",
    "nrftw": "/soulslike/database/no-rest-for-the-wicked/",
    "remnant_2": "/soulslike/database/?game=remnant_2",
    "crimson_desert": "/soulslike/database/crimson-desert/",
    "dragons_dogma_2": "/soulslike/database/dragons-dogma-2/",
    "enshrouded": "/survival/enshrouded/wiki/",
    "ffxiv": "/ffxiv/tools/",
    "helldivers_2": "/helldivers-2/",
}
ANALYSIS_GAMES = frozenset({"elden_ring", "err"})
ANALYSIS_BUILD_TABLES = {
    "elden_ring": "sl_er_builds",
    "err": "sl_err_builds",
}
ANALYSIS_SNAPSHOT_FIELDS = frozenset({
    "name", "description", "class_id", "class_name", "total_level",
    "level_override_enabled", "playstyle_tag", "is_public", "spells",
    "spirit_ash_name", "spirit_ash_upgrade", "tear_1_name", "tear_2_name",
    "scadutree_level", "weapon_upgrade_levels", "helm_id", "helm_name",
    "chest_id", "chest_name", "gauntlet_id", "gauntlet_name", "leg_id",
    "leg_name", "fortune_name", "minor_fortune_name", "curio_selections",
    "rune_inventory", "binding_runes",
    *(f"talisman_{index}_{suffix}" for index in range(1, 5)
      for suffix in ("id", "name")),
    *(f"{slot}_{suffix}" for slot in ("rh1", "rh2", "rh3", "lh1", "lh2", "lh3")
      for suffix in (
          "weapon_id", "weapon_name", "aow_name", "affinity",
          "enkindle_affix", "enkindle_rarity",
      )),
    "vigor", "mind", "endurance", "strength", "dexterity",
    "intelligence", "faith", "arcane",
})


def _limit(request):
    try:
        return max(1, min(int(request.GET.get("limit", DEFAULT_LIMIT)), MAX_LIMIT))
    except (TypeError, ValueError):
        return DEFAULT_LIMIT


def _offset(request):
    try:
        return max(0, min(int(request.GET.get("offset", 0)), 100_000))
    except (TypeError, ValueError):
        return 0


def _category(request):
    return " ".join(str(request.GET.get("category") or "").split())[:96]


def _decode_json_fields(row):
    result = dict(row)
    explicit_json = {
        "spells", "weapon_upgrade_levels", "binding_runes",
        "curio_selections", "rune_inventory", "card_ids",
    }
    for key, value in tuple(result.items()):
        if (
            not key.endswith("_json") and key not in explicit_json
        ) or not isinstance(value, str):
            continue
        try:
            target = key[:-5] if key.endswith("_json") else key
            result[target] = json.loads(value)
        except (TypeError, ValueError):
            result[target] = None
        if key.endswith("_json"):
            result.pop(key, None)
    return result


def _json_safe(value, *, _active=None, _depth=0):
    if _depth > 6:
        return None
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        active = _active if _active is not None else set()
        marker = id(value)
        if marker in active:
            return None
        active.add(marker)
        try:
            if isinstance(value, dict):
                return {
                    str(key): _json_safe(item, _active=active, _depth=_depth + 1)
                    for key, item in value.items()
                }
            return [
                _json_safe(item, _active=active, _depth=_depth + 1)
                for item in list(value)[:100]
            ]
        finally:
            active.remove(marker)
    if isinstance(value, Path):
        return str(value)
    return value


def _absolute_url(path):
    value = str(path or "").strip()
    if not value:
        return ""
    if value.startswith(("https://", "http://")):
        return value
    return PUBLIC_BASE_URL + "/" + value.lstrip("/")


def _localized_english(value):
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, dict):
        return ""
    locales = value.get("locales")
    if isinstance(locales, dict):
        return str(locales.get("en") or next(iter(locales.values()), "")).strip()
    return str(value.get("en") or value.get("text") or value.get("label") or "").strip()


def _record_name(row):
    for key in (
        "name", "label", "canonical_label", "display_name", "title",
        "boss_name", "character_name", "source_name", "internal_name",
        "key",
    ):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        localized = _localized_english(value)
        if localized:
            return localized
    presentation = row.get("presentation")
    if isinstance(presentation, dict):
        presented = (
            _localized_english(presentation.get("name"))
            or str(presentation.get("internal_name") or "").strip()
        )
        if presented:
            return presented
    identifier = next((
        row.get(key) for key in (
            "regulation_id", "id", "quantum_guid", "guid", "source_id",
        ) if row.get(key) not in (None, "")
    ), None)
    if identifier is not None:
        category = str(row.get("type") or row.get("entity_type") or "record")
        return f"{category.replace('_', ' ').replace('.', ' ').title()} {identifier}"
    return "Unnamed record"


def _record_key(row):
    for key in (
        "stable_id", "route_key", "source_id", "item_id", "record_id",
        "activity_id", "regulation_id", "id", "key", "slug", "guid",
        "quantum_guid", "name",
    ):
        value = row.get(key)
        if value not in (None, "") and not isinstance(value, (dict, list)):
            return str(value)
    return _record_name(row)


def _record_category(row):
    return str(row.get("type") or row.get("entity_type") or "records")[:96]


def _encode_record_id(category, key):
    payload = f"{category}\0{key}".encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_record_id(record_id):
    value = str(record_id or "")[:1024]
    try:
        padding = "=" * (-len(value) % 4)
        payload = base64.b64decode(
            value + padding, altchars=b"-_", validate=True,
        ).decode("utf-8")
        category, key = payload.split("\0", 1)
    except (ValueError, UnicodeDecodeError):
        return None, None
    if not category or not key or len(category) > 96 or len(key) > 512:
        return None, None
    return category, key


def _summary(row):
    for key in ("summary", "description", "effect", "lore", "caption"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:500]
        localized = _localized_english(value)
        if localized:
            return " ".join(localized.split())[:500]
    presentation = row.get("presentation")
    if isinstance(presentation, dict):
        value = _localized_english(presentation.get("description"))
        if value:
            return " ".join(value.split())[:500]
    return ""


def _query_url(root, category, name):
    separator = "&" if "?" in root else "?"
    params = {"category": category}
    if name:
        params["q"] = name
    return root + separator + urlencode(params)


def _canonical_record_path(game, category, row):
    root = GAME_DATABASE_URLS[game]
    if game == 'erv':
        # Route IDs come exclusively from the validated, game-owned index.
        route_id = str(row.get('route_id') or '')
        if re.fullmatch(r'[a-f0-9]{24}', route_id):
            return f'{root}{quote(category, safe="")}/{route_id}/'
        return root
    name = _record_name(row)
    key = _record_key(row)
    if game in {"elden_ring", "err"}:
        if category == "builds":
            return "/soulslike/builds/?" + urlencode({"game": game})
        if category == "bosses" and key:
            return (
                f"/soulslike/database/bosses/{quote(str(key), safe='')}/?"
                + urlencode({"game": game})
            )
        if row.get("route_key"):
            entity_type = str(
                row.get("catalog_entity_type") or category
            ).strip()
            if entity_type:
                return (
                    f"{root}{quote(entity_type, safe='')}/"
                    f"{quote(str(row['route_key']), safe='')}/"
                )
        return _query_url(root, category, name)
    if game == "dragons_dogma_2" and row.get("route_key"):
        return f"{root}{quote(category, safe='')}/{quote(str(row['route_key']), safe='')}/"
    if game == "enshrouded" and row.get("route_key"):
        return f"{root}{quote(category, safe='')}/{quote(str(row['route_key']), safe='')}/"
    if game == "remnant_2" and row.get("id") is not None:
        return f"/soulslike/database/remnant-2/{quote(category, safe='')}/{row['id']}/"
    if game == "mortal_shell_2":
        if category == "weapons":
            return f"/soulslike/mortal-shell-2/weapons/{quote(key, safe='')}/"
        if category == "bosses":
            return f"/soulslike/mortal-shell-2/bosses/{quote(str(row.get('source_id') or key), safe='')}/"
        return _query_url(root, category, name)
    if game == "nrftw":
        if category == "items.items" and row.get("id"):
            item_slug = f"{slugify(name) or 'item'}-{row['id']}"
            return f"{root}items/{quote(item_slug, safe='')}/"
        if category == "entities.entities" and str(row.get("tier") or "").casefold() in {"boss", "miniboss"}:
            boss_slug = f"{slugify(name) or 'boss'}-{row.get('id') or key}"
            return f"{root}bosses/{quote(boss_slug, safe='')}/"
        return _query_url(root, category.split(".")[-1], name)
    if game == "crimson_desert":
        if row.get("id") not in (None, ""):
            return (
                f"{root}{quote(category, safe='')}/"
                f"{quote(str(row['id']), safe='')}/"
            )
        return f"{root}{quote(category, safe='')}/?{urlencode({'q': name})}"
    if game == "ffxiv":
        targets = {
            "gathering_nodes": "/ffxiv/tools/gathering/",
            "duties": "/ffxiv/tools/collection/",
            "minions": "/ffxiv/tools/collection/",
            "mounts": "/ffxiv/tools/collection/",
        }
        return targets.get(category, root)
    if game == "helldivers_2":
        targets = {
            "planets": "/helldivers-2/planets/",
            "weapons": "/helldivers-2/armory/",
            "armor": "/helldivers-2/armory/",
        }
        return targets.get(category, root)
    return root


def _category_path(game, category):
    root = GAME_DATABASE_URLS[game]
    if game in {"elden_ring", "err"} and category == "builds":
        return "/soulslike/builds/?" + urlencode({"game": game})
    if game in {"dragons_dogma_2", "enshrouded", "crimson_desert", "erv"}:
        return f"{root}{quote(category, safe='')}/"
    if game == "ffxiv":
        return _canonical_record_path(game, category, {})
    if game == "helldivers_2":
        return _canonical_record_path(game, category, {})
    if game == "nrftw":
        dataset, _, section = category.partition(".")
        if dataset == "world" and section:
            return f"/soulslike/nrftw/world/{quote(section, safe='')}/"
        known = {
            "items.items": "items", "entities.entities": "bosses",
            "elements.gems": "gems",
        }
        return _query_url(root, known.get(category, section or dataset), "")
    return _query_url(root, category, "")


def _record_with_evidence(game, row):
    category = _record_category(row)
    name = _record_name(row)
    if game in {"elden_ring", "err"} and category == "weapons":
        from app.questlog_web.soulslike_database_release import (
            _weapon_map_url,
            weapon_acquisition_records,
        )

        acquisitions = weapon_acquisition_records(game, name, row.get("regulation_id"))
        return {
            **row,
            "name": name,
            "acquisitions": acquisitions,
            "acquisition_summary": next((
                str(acquisition.get("label") or "").strip()
                for acquisition in acquisitions
                if acquisition.get("label")
            ), ""),
            "map_url": _weapon_map_url(game, name, acquisitions),
        }
    if game in {"elden_ring", "err"} and category in {"armor", "talismans"}:
        if category == "armor":
            from app.questlog_web.er_err_armor_release import (
                armor_record, armor_world_markers,
            )
            source = armor_record(game, name)
            markers = armor_world_markers(game)
        else:
            from app.questlog_web.er_err_talisman_release import (
                talisman_record, talisman_world_markers,
            )
            source = talisman_record(game, name)
            markers = talisman_world_markers(game)
        if not source:
            return row
        acquisitions = list(source.get("acquisitions") or ())
        if game == "err":
            from app.questlog_web.views_er_err_catalog import _equipment_acquisition_rows

            noun = "armor" if category == "armor" else "talisman"
            acquisitions.extend(
                method for method in _equipment_acquisition_rows(game, source, noun)
                if method["source_type"] in {"named_event_reward", "reviewed_event"}
            )
        matching_markers = [
            marker for marker in markers
            if _name_key(marker.get("label")) == _name_key(name)
        ]
        map_url = ""
        if matching_markers:
            game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
            map_url = (
                f"/soulslike/database/{game_slug}/map/?"
                + urlencode({"marker": matching_markers[0]["id"]})
            )
        summary = _release_acquisition_summary(source)
        if game == "elden_ring" and matching_markers:
            from app.questlog_web.er_base_map import marker_label
            summary = marker_label(matching_markers[0]) or summary
        return {
            **row,
            "acquisitions": acquisitions,
            "exact_locations": list(source.get("exact_locations") or []),
            "encounter_reward_placements": list(
                source.get("encounter_reward_placements") or []
            ),
            "acquisition_summary": summary,
            "map_url": map_url,
            "map_markers": matching_markers,
        }
    if game == "mortal_shell_2" and category == "weapons":
        candidates = [
            name, row.get("source_id"), row.get("internal_source_id"),
            *(row.get("legacy_source_ids") or []),
        ]
        evidence_index = _ms2_weapon_map_evidence()
        evidence = next((
            evidence_index.get(_name_key(candidate))
            for candidate in candidates if candidate
            if evidence_index.get(_name_key(candidate))
        ), None)
        if evidence:
            return {**row, **evidence}
    return row


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


def _release_acquisition_summary(source):
    acquisitions = source.get("acquisitions") or []
    exact_locations = source.get("exact_locations") or []
    encounters = source.get("encounter_reward_placements") or []
    source_types = {row.get("source_type") for row in acquisitions}
    first_placement = next((
        placement
        for acquisition in acquisitions
        for placement in acquisition.get("placements") or []
        if placement.get("map_id")
    ), None)
    if first_placement:
        return f"Verified map acquisition ({first_placement['map_id']})"
    if exact_locations:
        location = exact_locations[0]
        location_type = str(
            location.get("location_type") or "exact location"
        ).replace("_", " ")
        return (
            f"Verified {location_type} "
            f"({location.get('map_id') or 'map unresolved'})"
        )
    if encounters:
        return f"Verified encounter reward ({encounters[0].get('map_id') or 'map unresolved'})"
    if "shop" in source_types:
        return "Verified merchant purchase"
    if "enemy_lot" in source_types:
        return "Verified enemy drop"
    if acquisitions:
        return "Verified acquisition record"
    return ""


def _nested_values(value, wanted_key):
    matches = []
    if isinstance(value, dict):
        if str(value.get("Name") or "").casefold() == wanted_key.casefold():
            if "Value" in value:
                matches.append(value["Value"])
        for key, item in value.items():
            if str(key).casefold() == wanted_key.casefold():
                matches.append(item)
            matches.extend(_nested_values(item, wanted_key))
    elif isinstance(value, (list, tuple)):
        for item in value:
            matches.extend(_nested_values(item, wanted_key))
    return matches


@lru_cache(maxsize=1)
def _ms2_weapon_map_evidence():
    """Return verified map-merchant evidence from the active MS2 release."""
    from app.mortal_shell_2.mortal_shell_2_releases import active_release

    release = active_release()
    relative = "asset_catalog/weapons.jsonl"
    artifact = ((release or {}).get("artifacts") or {}).get(relative)
    if not release or not isinstance(artifact, dict):
        return {}
    try:
        path = (Path(release["_directory"]) / relative).resolve()
        path.relative_to(Path(release["_directory"]).resolve())
        content = path.read_bytes()
        if (
            len(content) != int(artifact["bytes"])
            or hashlib.sha256(content).hexdigest() != str(artifact["sha256"])
        ):
            return {}
    except (OSError, KeyError, TypeError, ValueError):
        return {}
    records = {}
    for raw_line in content.splitlines():
        if b"ID_Map_Weapon_" not in raw_line:
            continue
        try:
            source = json.loads(raw_line)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        asset_id = str(source.get("asset_id") or "")
        if not asset_id.startswith("ID_Map_Weapon_"):
            continue
        weapon_tags = [
            str(value).removeprefix("Weapon.")
            for value in _nested_values(source, "TagName")
            if str(value).startswith("Weapon.")
        ]
        if not weapon_tags:
            continue
        prices = [
            int(value) for value in _nested_values(source, "Cost")
            if isinstance(value, (int, float)) and value >= 0
        ]
        name = weapon_tags[0]
        price = prices[0] if prices else None
        price_text = f" for {price:,} gold" if price is not None else ""
        acquisition = {
            "source_type": "weapon_map_merchant",
            "source_label": "Map merchant",
            "label": f"Weapon-location map sold by the generic map merchant{price_text}",
            "description": (
                "This purchase reveals the weapon location; the extracted "
                "record does not provide the weapon's world coordinates."
            ),
            "price": price,
            "currency": "gold" if price is not None else "",
            "source_asset": asset_id,
            "evidence": "Dialogue.Merchant.Map",
        }
        records[_name_key(name)] = {
            "acquisition_summary": acquisition["label"],
            "acquisitions": [acquisition],
        }
    return records


def _evidence_list(value):
    if value in (None, "", [], (), {}):
        return []
    if isinstance(value, (list, tuple)):
        return [item for item in value if item not in (None, "", {}, [])]
    return [value]


def _location_evidence(row):
    acquisitions = _evidence_list(row.get("acquisitions"))
    acquisitions.extend(_evidence_list(row.get("acquisition")))
    hint = str(next((
        row.get(key) for key in (
            "acquisition_hint", "acquisition_detail", "how_to_get",
            "obtained_from", "drop_note", "uses_source_label",
        ) if row.get(key)
    ), "")).strip()
    if hint and not acquisitions:
        acquisitions.append({
            "source_type": "acquisition_hint",
            "label": hint,
        })
    acquisition_types = _evidence_list(row.get("acquisition_types"))
    related_contexts = _evidence_list(row.get("related_contexts"))
    if (acquisition_types or related_contexts) and not acquisitions:
        acquisitions.append({
            "source_type": "catalog_relationship",
            "acquisition_types": acquisition_types,
            "related_contexts": related_contexts,
        })
    rewarded_by = _evidence_list(row.get("rewarded_by_quests"))
    if rewarded_by:
        acquisitions.append({
            "source_type": "quest_reward",
            "quests": rewarded_by,
        })
    locations = []
    for key in ("locations", "event_locations", "exact_locations"):
        locations.extend(_evidence_list(row.get(key)))
    direct_location = row.get("location")
    region = row.get("region")
    if (
        direct_location not in (None, "", [], {})
        or region not in (None, "", [], {})
    ):
        locations.append({"location": direct_location, "region": region})
    coords = row.get("coords")
    if coords not in (None, "", [], {}):
        locations.append({"coordinates": coords})
    position = row.get("position") or row.get("map_coordinates")
    if position not in (None, "", [], {}):
        locations.append({"position": position})
    payload = row.get("payload")
    if isinstance(payload, dict):
        for area in _nested_values(payload, "player_facing_areas"):
            locations.extend(_evidence_list(area))
        for area in _nested_values(payload, "player_facing_area_name"):
            if area:
                locations.append({"location": area})
    summary = str(row.get("acquisition_summary") or hint).strip()[:500]
    encounters = _evidence_list(row.get("encounter_reward_placements"))
    map_url = _absolute_url(row.get("map_url") or "")
    has_evidence = bool(summary or acquisitions or locations or encounters or map_url or row.get("location_context"))
    return {
        "status": "available" if has_evidence else "not_exposed_by_active_release",
        "acquisition_summary": summary,
        "acquisitions": _json_safe(acquisitions),
        "locations": _json_safe(locations),
        "encounter_reward_placements": _json_safe(encounters),
        "map_url": map_url,
        **({"named_locations": _json_safe(row["location_context"])}
           if row.get("location_context") else {}),
    }


def _public_record(game, row, *, include_vins_detail=False):
    if game == 'erv' and include_vins_detail:
        from app.elden_ring_vins.release import record as vins_record
        from app.elden_ring_vins.knowledge import enrich_record
        supplied = vins_record(row['stable_id'])
        if supplied is None:
            raise ValueError('Unknown Vins record')
        supplied=enrich_record(supplied)
        locations = supplied.pop('location_records', [])
        row = {**supplied, **row, 'locations': locations[:25],
               'location_count': len(locations),
               'locations_url': '/api/v1/corvus/erv/locations/?' + urlencode({'record_id': row['stable_id']}),
               'calculation_support': row['type'] == 'weapons',
               'calculation_scope': 'native_weapon_sheet_only' if row['type'] == 'weapons' else None}
        if row['type'] == 'bosses':
            from app.elden_ring_vins.boss_contracts import phases_for
            try:
                row['base_combat_phases'] = phases_for(row['stable_id'])
                row['combat_profile_scope'] = 'base_npc_only_before_resident_and_event_effects'
            except OSError:
                row['base_combat_phases'] = []
                row['combat_profile_scope'] = 'unavailable'
        row['record_data_url']='/api/v1/corvus/games/erv/records/'+_encode_record_id(_record_category(row),_record_key(row))+'/data/'
        row['complete_evidence_requires_record_data']=True
    if game in {"elden_ring", "err"} and _record_category(row) == "builds":
        if include_vins_detail:
            from .public_builds import enrich_public_build
            row = enrich_public_build(game, row)
        row = {**row,
               "record_data_url": f"/api/v1/corvus/games/{game}/records/"
                   + _encode_record_id("builds", _record_key(row)) + "/data/",
               "complete_evidence_requires_record_data": True}
    row = _record_with_evidence(game, row)
    category = _record_category(row)
    key = _record_key(row)
    canonical_path = _canonical_record_path(game, category, row)
    canonical_url = _absolute_url(canonical_path)
    record = {
        "record_id": _encode_record_id(category, key),
        "game": game,
        "category": category,
        "name": _record_name(row),
        "summary": _summary(row),
        "canonical_url": canonical_url,
        "database_url": (
            canonical_url if game == "crimson_desert"
            else _absolute_url(GAME_DATABASE_URLS[game])
        ),
        "location_evidence": _location_evidence(row),
        "relationships": _record_relationships(row),
        "browser_action": {
            "action": "open_default_browser",
            "url": canonical_url,
            "allowed_host": "questlog.casual-heroes.com",
            "requires_user_action": True,
        },
        # The reviewed CD quest feed is a small, schema-bounded JSON projection.
        # Preserve its full objective graph (some activities exceed100 nodes),
        # rather than silently applying the generic list/depth truncation.
        "data": json.loads(json.dumps(row)) if (
            game == 'crimson_desert' and category in {'quests', 'activities'}
            and row.get('quest_revision') == 'player-quests-r2'
        ) else _json_safe(row),
    }
    if game in {"elden_ring", "err"} and category == "builds" and row.get("record_digest"):
        record["record_digest"] = row["record_digest"]
    if game in {"elden_ring", "err"} and category == "bosses" and key:
        record["agent_actions"] = {
            "boss_matchup": {
                "boss_key": str(key),
                "method": "POST",
                "url": "/api/v1/corvus/boss-matchup/",
                "compare_url": "/api/v1/corvus/boss-compare/",
                "required_scope": CORVUS_CALCULATE_SCOPE,
            }
        }
    if game in {'elden_ring', 'err'} and category == 'weapons':
        from .err_deep import reference_weapon_profile
        record['reference_profile'] = reference_weapon_profile(game, record['name'])
        record['agent_actions'] = {'weapon_compare': {
            'method': 'POST', 'url': '/api/v1/corvus/weapon-compare/',
            'required_scope': CORVUS_CALCULATE_SCOPE, 'game': game,
            'weapon_name': record['name'], 'supports_reference_stats_without_build': True,
        }}
    return record


def _record_relationships(row):
    """Expose typed, player-facing relationships without discarding source data."""
    compatible = row.get("compatible_upgrades")
    relationships = {}
    if isinstance(compatible, (list, tuple)):
        relationships["compatible_tarstones"] = _json_safe(compatible)
        relationships["compatible_tarstone_count"] = len(compatible)
        impact_groups = {}
        for option in compatible:
            if not isinstance(option, dict):
                continue
            impacts = []
            for level in option.get("levels") or []:
                for metric in level.get("source_metrics") or level.get("metrics") or []:
                    label = str(metric.get("impact_label") or "").strip()
                    if label and label not in impacts:
                        impacts.append(label)
            for impact in impacts or ["Utility"]:
                impact_groups.setdefault(impact, []).append({
                    "source_id": option.get("source_id"),
                    "name": option.get("name"),
                    "category": option.get("category"),
                    "slot": option.get("slot"),
                    "description": option.get("description"),
                    "max_level": option.get("max_level"),
                })
        relationships["tarstones_by_impact"] = impact_groups
    for source_key, public_key in (
        ("related_records", "related_records"),
        ("related_items", "related_items"),
        ("rewards", "rewards"),
        ("reward_items", "reward_items"),
        ("quest_rewards", "quest_rewards"),
        ("rewarded_by_quests", "rewarded_by_quests"),
        ("acquisitions", "acquisitions"),
    ):
        value = row.get(source_key)
        if isinstance(value, (list, tuple)) and value:
            relationships[public_key] = _json_safe(value)
    return relationships


def _typed_rows(category, values):
    if isinstance(values, dict):
        values = (
            {"key": key, **value} if isinstance(value, dict)
            else {"key": key, "value": value}
            for key, value in values.items()
        )
    if not isinstance(values, (list, tuple)) and not hasattr(values, "__iter__"):
        return []
    return [
        {**dict(row), "type": category}
        for row in values
        if isinstance(row, dict)
    ]


def _er_err_boss_rows(game):
    from app.questlog_web.soulslike_boss_catalog import (
        player_facing_boss,
        supplemental_bosses,
    )

    mode = "err" if game == "err" else "vanilla"
    with get_db_session() as db:
        records = db.execute(text("""
            SELECT boss_key, boss_name, location, region, tier, sort_order
            FROM sl_boss_registry
            WHERE game='elden_ring' AND game_mode=:mode
            ORDER BY sort_order
        """), {"mode": mode}).mappings().all()
    rows = [{
        "key": row["boss_key"],
        "name": row["boss_name"],
        "location": row["location"],
        "region": row["region"],
        "tier": row["tier"],
    } for row in records]
    existing = {row["key"] for row in rows}
    rows.extend(
        row for row in supplemental_bosses("elden_ring", mode)
        if row.get("key") not in existing
    )
    return [player_facing_boss(row) for row in rows]


def _err_special_rows():
    """Load the fixed, player-facing ERR systems represented by site tables."""
    queries = {
        "curios": (
            "SELECT name, trigger_condition, effect_rank1, "
            "effect_rank2, effect_rank3, acquisition_detail "
            "FROM sl_err_curios WHERE section='curio' ORDER BY name"
        ),
        "fortunes": (
            "SELECT id, name, fortune_type, description, buffs, drawbacks, "
            "unique_effects, how_to_unlock, minor_effects "
            "FROM sl_err_fortunes ORDER BY fortune_type, name"
        ),
        "runeforging": (
            "SELECT name, rune_type, effect, max_forge_level, ng_plus_only "
            "FROM sl_err_binding_runes ORDER BY rune_type, name"
        ),
        "enkindling": (
            "SELECT name, affinity, effect_1_star, effect_2_star, "
            "effect_3_star, static_effect_1, static_effect_2, static_effect_3 "
            "FROM sl_err_enkindling_affixes ORDER BY name"
        ),
        "affinities": (
            "SELECT name, whetblade, scaling_increase_stat AS scaling_stat, "
            "damage_type_change, effect, is_new_to_err AS is_new "
            "FROM sl_err_affinities WHERE name != '__GENERAL__' ORDER BY name"
        ),
    }
    rows = []
    with get_db_session() as db:
        for category, statement in queries.items():
            values = db.execute(text(statement)).mappings().all()
            for value in values:
                row = {**dict(value), "type": category}
                for key in (
                    "buffs", "drawbacks", "static_effect_1",
                    "static_effect_2", "static_effect_3",
                ):
                    raw = row.get(key)
                    if isinstance(raw, str) and raw:
                        try:
                            row[key] = json.loads(raw)
                        except (TypeError, ValueError, json.JSONDecodeError):
                            pass
                rows.append(row)
    return rows


def _catalog_access_error(request, game):
    """Legacy and new catalog transports honor the same game-hub policy."""
    from .game_services import authorize_game
    try:
        authorize_game(game,request.corvus_principal.actor)
    except BuildAnalysisError as exc:
        return _analysis_error(exc)
    return None


def _custom_catalog_rows(game):
    # Static release data may be cached; publication/ban state must stay live.
    rows = _static_catalog_rows(game)
    if game not in {"elden_ring", "err"}:
        return rows
    from .public_builds import public_build_rows
    return [*rows, *(_decode_json_fields(row) for row in public_build_rows(game))]


def _err_public_catalog_row(row):
    """Expose active ERR catalog identity without internal acquisition pins."""
    from app.questlog_web.err_combat_release import VERSION
    data = dict(row)
    data.pop('release_versions', None)
    data['catalog_version'] = VERSION
    from app.questlog_web.views_er_err_catalog import err_public_location_context
    named_locations = err_public_location_context(data)
    if named_locations:
        data['location_context'] = named_locations
    return data


@lru_cache(maxsize=9)
def _static_catalog_rows(game):
    """Return records from tracked, game-owned public catalog adapters."""
    if game == 'erv':
        from app.elden_ring_vins.release import records as vins_records
        return vins_records()
    if game in {"elden_ring", "err"}:
        rows = []
        from app.questlog_web.views_er_err_catalog import catalog_rows

        # The public gateway mirrors the same release-pinned catalogs rendered
        # by the website. The thinner builder payload remains available through
        # the ERR calculation domains, but cannot be the completeness authority
        # for searchable records (DLC ammo, spells, Tears, and system rows may
        # intentionally exist only in the richer site catalogs).
        for category in (
            "weapons", "armor", "talismans", "goods", "npcs", "quests",
            "locations", "ashes", "classes", "spirits", "tears",
            "affinities",
        ):
            rows.extend(
                {
                    **dict(row), "type": category,
                    "catalog_entity_type": category,
                }
                for row in catalog_rows(game, category)
            )
        rows.extend({
            **dict(row), "type": "spells", "catalog_entity_type": "goods",
        } for row in catalog_rows(game, "goods") if row.get("kind") in {
            "Incantation", "Sorcery",
        } and not str(row.get("name") or "").startswith("[DEV]"))
        rows.extend(
            {**dict(row), "type": "bosses"}
            for row in _er_err_boss_rows(game)
        )
        if game == "err":
            for category in (
                "curios", "fortunes", "runeforging", "enkindling",
            ):
                rows.extend({
                    **dict(row), "type": category,
                    "catalog_entity_type": category,
                } for row in catalog_rows(game, category))
            from app.elden_ring_reforged.difficulty import (
                err_difficulty_challenge_contract,
            )
            difficulty = err_difficulty_challenge_contract()
            for section in (
                "difficulty_modes", "challenges", "enemy_scaling",
                "site_rules",
            ):
                rows.extend({
                    **row, "type": "difficulty", "difficulty_section": section,
                } for row in _typed_rows(
                    "difficulty", difficulty.get(section) or [],
                ))
        return tuple(_err_public_catalog_row(row) for row in rows) if game == "err" else tuple(rows)
    if game == "mortal_shell_2":
        from app.mortal_shell_2.mortal_shell_2_reference import (
            build_reference_data,
            item_reference_rows,
            permanent_pickup_reference,
            seal_reference,
            shell_reference_rows,
            tarstone_reference_rows,
        )
        from app.mortal_shell_2.mortal_shell_2_releases import (
            mortal_shell_2_boss_registry,
        )

        rows = []
        references = build_reference_data()
        rows.extend(_typed_rows("weapons", references.get("weapons") or []))
        rows.extend(_typed_rows("shells", shell_reference_rows()))
        rows.extend(_typed_rows("tarstones", tarstone_reference_rows()))
        rows.extend(_typed_rows("items", item_reference_rows()))
        permanent = permanent_pickup_reference()
        rows.extend(_typed_rows("permanent_pickups", permanent.get("items") or []))
        rows.extend(_typed_rows("seals", seal_reference().get("seals") or []))
        progression = references.get("character_progression") or {}
        for section, values in progression.items():
            if isinstance(values, (dict, list, tuple)):
                rows.extend(_typed_rows(f"character_progression.{section}", values))
        rows.append({
            "type": "tarstone_system",
            "key": "tarstone-system",
            "name": "Tarstone system",
            **dict(references.get("tarstone_system") or {}),
        })
        rows.extend(_typed_rows("bosses", mortal_shell_2_boss_registry()))
        return tuple(rows)
    if game == "nrftw":
        from app.no_rest_for_the_wicked.releases import load_dataset

        rows = []
        for dataset in (
            "nrftw_items", "nrftw_entities", "nrftw_world",
            "nrftw_systems", "nrftw_gathering", "nrftw_quest_chains",
            "nrftw_elements", "nrftw_calculations",
            "nrftw_modifiers", "nrftw_balance", "nrftw_calculator_config",
        ):
            payload = load_dataset(dataset)
            if isinstance(payload, dict):
                dataset_type = dataset.removeprefix("nrftw_")
                for section, values in payload.items():
                    category = f"{dataset_type}.{section}"
                    if isinstance(values, (dict, list, tuple)):
                        rows.extend(_typed_rows(category, values))
                    else:
                        rows.append({
                            "type": f"{dataset_type}.metadata",
                            "key": section,
                            "value": values,
                        })
            else:
                rows.extend(_typed_rows(
                    dataset.removeprefix("nrftw_"), payload or [],
                ))
        return tuple(rows)
    if game == "remnant_2":
        from app.remnant_2.catalog import catalogs

        return tuple(
            row
            for category, values in catalogs().items()
            for row in _typed_rows(category, values)
        )
    if game == "enshrouded":
        from app.enshrouded.catalog import catalog

        return tuple(
            row
            for category, values in catalog()["by_category"].items()
            for row in _typed_rows(category, values)
        )
    if game == "crimson_desert":
        return tuple(
            {**dict(row), "type": row['category']}
            for row in crimson_desert_public_catalog_rows()
        )
    if game == "helldivers_2":
        from app.helldivers_2.catalog import load_catalog

        payload = load_catalog()
        return tuple(
            {**dict(row), "type": category}
            for category, values in payload.items()
            for row in values
            if isinstance(row, dict)
        )
    if game == "ffxiv":
        data_root = Path(__file__).resolve().parents[1] / "ffxiv" / "static" / "data"
        rows = []
        for category in ("duties", "gathering_nodes", "minions", "mounts"):
            path = data_root / f"ffxiv_{category}.json"
            with path.open(encoding="utf-8") as source:
                values = json.load(source)
            rows.extend(
                {**dict(row), "type": category}
                for row in values
                if isinstance(row, dict)
            )
        return tuple(rows)
    return ()


def _dd2_catalog_page(query, limit, offset, *, category="", record_key=""):
    """Page the active public DD2 release without loading its full catalog."""
    conditions = []
    params = {"game": "dragons_dogma_2", "limit": limit, "offset": offset}
    if query:
        conditions.append("(canonical_label LIKE :query OR search_text LIKE :query)")
        escaped_query = query.replace("%", "\\%").replace("_", "\\_")
        params["query"] = "%" + escaped_query + "%"
    if category:
        conditions.append("entity_type=:category")
        params["category"] = category
    if record_key:
        conditions.append("stable_id=:record_key")
        params["record_key"] = record_key
    where = "".join(f" AND {condition}" for condition in conditions)
    with get_db_session() as db:
        release_id = db.execute(text("""
            SELECT id FROM sl_wiki_releases
            WHERE game_id=:game AND status='active'
            ORDER BY activated_at DESC, id DESC LIMIT 1
        """), params).scalar()
        if not release_id:
            return []
        params["release_id"] = release_id
        records = db.execute(text(f"""
            SELECT stable_id, route_key, entity_type, canonical_label,
                   safe_label, content_scope, icon_stable_id, payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND is_public=1
              AND spoiler_hidden=0 {where}
            ORDER BY entity_type, canonical_label, stable_id
            LIMIT :limit OFFSET :offset
        """), params).mappings().all()
    return [
        {"type": row["entity_type"], **_decode_json_fields(row)}
        for row in records
    ]


def _catalog_page(game, query, limit, offset, *, category=""):
    if game in {"elden_ring", "err"}:
        from .catalog_lookup import page
        return page(game, query, limit, offset, category)
    if game == "dragons_dogma_2":
        rows = _dd2_catalog_page(
            query, limit, offset, category=category,
        )
        return [_public_record(game, row) for row in rows]
    candidates = _filter_custom_rows(
        _custom_catalog_rows(game), query, prefer_names=game in {"elden_ring", "err"},
    )
    if category:
        candidates = [
            row for row in candidates if _record_category(row) == category
        ]
    return [
        _public_record(game, row)
        for row in candidates[offset:offset + limit]
    ]


def _catalog_categories(game):
    if game == "dragons_dogma_2":
        with get_db_session() as db:
            rows = db.execute(text("""
                SELECT entity_type, COUNT(*) AS record_count
                FROM sl_wiki_entities
                WHERE release_row_id=(
                    SELECT id FROM sl_wiki_releases
                    WHERE game_id='dragons_dogma_2' AND status='active'
                    ORDER BY activated_at DESC, id DESC LIMIT 1
                ) AND is_public=1 AND spoiler_hidden=0
                GROUP BY entity_type ORDER BY entity_type
            """)).mappings().all()
        counts = {row["entity_type"]: row["record_count"] for row in rows}
    elif game in {"elden_ring", "err"}:
        from .catalog_lookup import categories
        counts = categories(game)
    else:
        counts = Counter(
            _record_category(row) for row in _custom_catalog_rows(game)
        )
    return [{
        "key": category,
        "count": count,
        "database_url": _absolute_url(_category_path(game, category)),
        "records_url": (
            f"/api/v1/corvus/games/{game}/records/?"
            + urlencode({"category": category})
        ),
    } for category, count in sorted(counts.items())]


def _catalog_record(game, record_id):
    category, key = _decode_record_id(record_id)
    if not category:
        return None
    if game in {"elden_ring", "err"}:
        from .catalog_lookup import public_record
        return public_record(game, category, key)
    if game == "dragons_dogma_2":
        rows = _dd2_catalog_page(
            "", 1, 0, category=category, record_key=key,
        )
        return _public_record(game, rows[0]) if rows else None
    return next((
        _public_record(game, row, include_vins_detail=True)
        for row in _custom_catalog_rows(game)
        if _record_category(row) == category and _record_key(row) == key
    ), None)


def _filter_custom_rows(rows, query, *, prefer_names=False):
    terms = tuple(dict.fromkeys(query.casefold().split()))
    if not terms:
        return list(rows)
    selected = []
    for row in rows:
        haystack = " ".join(_search_field_values(row)).casefold()
        if all(term in haystack for term in terms):
            selected.append(row)
    if not prefer_names:
        return selected
    normalized_query = " ".join(query.casefold().split())
    def rank(row):
        name = " ".join(_record_name(row).casefold().split())
        if name == normalized_query:
            return 0
        if name.startswith(normalized_query):
            return 1
        if all(term in name for term in terms):
            return 2
        return 3
    return sorted(selected, key=rank)


def _search_field_values(row):
    """Return bounded identity, description, and evidence fields for search."""
    keys = (
        "type", "key", "id", "stable_id", "route_key", "source_id",
        "item_id", "activity_id", "name", "label", "canonical_label",
        "display_name", "source_name", "internal_name", "category",
        "description", "summary", "caption", "lore", "effect", "purpose",
        "location", "locations", "event_locations", "region", "coords",
        "position", "acquisition_summary", "acquisition_hint",
        "acquisition_detail", "how_to_get", "obtained_from", "drop_note",
        "acquisition_types", "related_contexts", "rewarded_by_quests",
        "rewards", "loot_rewards", "reward_items",
    )
    values = []
    for key in keys:
        values.extend(_bounded_search_values(row.get(key)))
    presentation = row.get("presentation")
    if isinstance(presentation, dict):
        values.append(str(presentation.get("internal_name") or ""))
        for key in ("name", "description"):
            localized = presentation.get(key)
            if isinstance(localized, dict):
                values.append(str(localized.get("key") or ""))
                locales = localized.get("locales")
                if isinstance(locales, dict):
                    values.append(str(locales.get("en") or ""))
    weapon = row.get("weapon")
    if isinstance(weapon, dict):
        values.extend(_bounded_search_values(weapon))
    return values


def _bounded_search_values(value, *, depth=0):
    if value in (None, "") or depth > 2:
        return []
    if isinstance(value, dict):
        values = []
        for key, item in list(value.items())[:50]:
            values.append(str(key)[:500])
            values.extend(_bounded_search_values(item, depth=depth + 1))
        return values
    if isinstance(value, (list, tuple, set, frozenset)):
        values = []
        for item in list(value)[:50]:
            values.extend(_bounded_search_values(item, depth=depth + 1))
        return values
    return [str(value)[:2_000]]


def _comparison_snapshot(record):
    """Flatten bounded scalar evidence for an explainable version comparison."""
    snapshot = {}

    def visit(value, prefix="", depth=0):
        if depth > 4 or len(snapshot) >= 400:
            return
        if isinstance(value, dict):
            for key, item in list(value.items())[:100]:
                path = f"{prefix}.{key}" if prefix else str(key)
                visit(item, path, depth + 1)
            return
        if isinstance(value, (list, tuple)):
            if len(value) <= 20 and all(
                item is None or isinstance(item, (str, int, float, bool))
                for item in value
            ):
                snapshot[prefix] = list(value)
            return
        if value is None or isinstance(value, (str, int, float, bool)):
            snapshot[prefix] = value

    visit(record.get("data") or {})
    evidence = record.get("location_evidence") or {}
    for key in ("status", "acquisition_summary", "map_url"):
        snapshot[f"location_evidence.{key}"] = evidence.get(key)
    return snapshot


def _comparison_differences(records):
    snapshots = {
        record["game"]: _comparison_snapshot(record) for record in records
    }
    fields = sorted({
        field for snapshot in snapshots.values() for field in snapshot
    })
    differences = []
    for field in fields:
        values = {
            game: snapshot.get(field) for game, snapshot in snapshots.items()
        }
        encoded = {
            json.dumps(value, sort_keys=True, default=str) for value in values.values()
        }
        if len(encoded) > 1:
            differences.append({"field": field, "values": values})
    return differences[:400]


def _resource_rows(resource, owner_id, *, limit, offset):
    records = []
    unavailable = []
    source_counts = {}
    with get_db_session() as db:
        existing = set(inspect(db.bind).get_table_names())
        for spec in OWNED_RESOURCES[resource]:
            if spec.table not in existing:
                unavailable.append(spec.key)
                continue
            columns = ", ".join(f"`{name}`" for name in spec.columns)
            statement = text(
                f"SELECT {columns} FROM `{spec.table}` "
                f"WHERE `{spec.owner_column}`=:owner "
                f"ORDER BY {spec.order_by} LIMIT :limit OFFSET :offset"
            )
            try:
                rows = db.execute(statement, {
                    "owner": owner_id,
                    "limit": limit,
                    "offset": offset,
                }).mappings().all()
            except SQLAlchemyError:
                unavailable.append(spec.key)
                continue
            source_counts[spec.key] = len(rows)
            decoded = [
                {"source": spec.key, **_decode_json_fields(row)} for row in rows
            ]
            if spec.key == "remnant_2" and decoded:
                build_ids = tuple(row["id"] for row in decoded)
                attachments = {
                    "armor": ("r2_build_armor", ("id", "build_id", "slot", "armor_id")),
                    "rings": ("r2_build_rings", ("id", "build_id", "slot", "ring_id")),
                    "weapons": (
                        "r2_build_weapons",
                        ("id", "build_id", "slot", "weapon_id", "mod_id", "mutator_id"),
                    ),
                }
                by_id = {row["id"]: row for row in decoded}
                for key, (table, child_columns) in attachments.items():
                    if table not in existing:
                        unavailable.append(f"remnant_2_{key}")
                        continue
                    selected = ", ".join(f"`{name}`" for name in child_columns)
                    child_query = text(
                        f"SELECT {selected} FROM `{table}` "
                        "WHERE `build_id` IN :build_ids ORDER BY `id`"
                    ).bindparams(bindparam("build_ids", expanding=True))
                    children = db.execute(
                        child_query, {"build_ids": build_ids}
                    ).mappings().all()
                    for row in decoded:
                        row[key] = []
                    for child in children:
                        by_id[child["build_id"]][key].append(dict(child))
            records.extend(decoded)
    return records, unavailable, source_counts


@corvus_read_required
def manifest(request):
    games = build_landing_game_capabilities()
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "service": "QuestLog Corvus read gateway",
        "game_data_openapi_url": "/api/v1/corvus/game-data-openapi/",
        "authority": {
            "scope": CORVUS_READ_SCOPE,
            "granted_scopes": sorted(request.corvus_principal.scopes),
            "owner_user_id": request.corvus_principal.actor.id,
            "read_only": True,
            "non_persistent_calculation": (
                CORVUS_CALCULATE_SCOPE in request.corvus_principal.scopes
            ),
            "actor_override": False,
        },
        "games": [
            {
                "id": key,
                "name": value["name"],
                "capabilities": value.get("capabilities", []),
                "searchable": GAME_ALIASES.get(key, key) in CATALOG_GAMES,
                "categories_url": f"/api/v1/corvus/games/{key}/categories/",
                "search_url": f"/api/v1/corvus/games/{key}/search/?q={{query}}",
                "records_url": f"/api/v1/corvus/games/{key}/records/",
                "deep_manifest_url": f"/api/v1/corvus/games/{key}/manifest/",
            }
            for key, value in games.items()
        ],
        "resources": {
            'vins_reference': {
                'game': 'erv', 'version': '1.9.1',
                'categories_url': '/api/v1/corvus/games/erv/categories/',
                'records_url': '/api/v1/corvus/games/erv/records/',
                'search_url': '/api/v1/corvus/games/erv/search/?q={query}',
                'locations_url': '/api/v1/corvus/erv/locations/?record_id={stable_id}&offset={offset}&limit=25',
                'maximum_locations_per_page': 25,
                'calculations_supported': True, 'full_build_calculations_supported': False,
                'private_resources_supported': False,
                'weapon_analysis': {
                    'method': 'POST', 'url': '/api/v1/corvus/erv/weapon-analysis/',
                    'required_scope': CORVUS_CALCULATE_SCOPE,
                    'supports': ['native_weapon_sheet_ar', 'sorcery_scaling', 'incantation_scaling', 'attribute_contributions','verified_affinity_variants','weapon_status_buildup'],
                    'excludes': ['buffs', 'resident_effects', 'status_procs', 'boss_matchups', 'saved_builds'],
                    'persistent': False,
                },
            },
            "steam_activity": steam_activity_discovery(),
            "game_discovery": {"url":"/api/v1/corvus/discovery/manifest/","required_scope":CORVUS_READ_SCOPE},
            "steamquest_pick": {"method":"POST","url":"/api/v1/corvus/me/steamquest/pick/","required_scope":CORVUS_READ_SCOPE,"owner_only":True},
            "public": [
                "games", "knowledge", "game-categories", "game-search",
                "game-records", "game-record-detail", "err-deep-manifest",
                "err-deep-domains", "crimson-desert-deep-manifest",
                "crimson-desert-deep-domains",
            ],
            "private": list(OWNED_RESOURCES),
            "calculations": {
                "saved_build_analysis": {
                    "method": "GET",
                    "url": "/api/v1/corvus/me/builds/{game}/{build_id}/analysis/",
                    "required_scope": CORVUS_READ_SCOPE,
                },
                "snapshot_analysis": {
                    "method": "POST",
                    "url": "/api/v1/corvus/build-analysis/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                },
                "build_compare": {
                    "method": "POST",
                    "url": "/api/v1/corvus/build-compare/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                },
                "boss_matchup": {
                    "method": "POST",
                    "url": "/api/v1/corvus/boss-matchup/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                },
                "boss_compare": {
                    "method": "POST",
                    "url": "/api/v1/corvus/boss-compare/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "supports_saved_builds_and_snapshots": True,
                },
                "weapon_rankings": {
                    "method": "POST",
                    "url": "/api/v1/corvus/weapon-rankings/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "supported_games": ["err"],
                    "innate_status_filter": ["any", "none", "bleed", "frost", "poison", "scarlet_rot", "sleep", "madness", "death_blight"],
                    "supports_saved_builds_and_snapshots": True,
                },
                "weapon_compare": {
                    "method": "POST",
                    "url": "/api/v1/corvus/weapon-compare/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "maximum_weapons": 4,
                    "supported_games": ["elden_ring", "err"],
                    "supports_reference_stats_without_build": True,
                    "objectives": sorted(WEAPON_COMPARE_OBJECTIVES),
                    "reference_stats_default": 10,
                    "returns": ["damage_channels", "attribute_damage_contributions", "sorcery_scaling", "incantation_scaling", "status_buildup", "status_application"],
                    "supports_saved_builds_and_snapshots": True,
                },
                "catalyst_rankings": {
                    "method": "POST",
                    "url": "/api/v1/corvus/catalyst-rankings/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "supports_saved_builds_and_snapshots": True,
                },
                "build_audit": {
                    "method": "POST",
                    "url": "/api/v1/corvus/build-audit/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "supported_games": ["err"],
                    "supports_saved_builds_and_snapshots": True,
                    "deterministic_section_orchestration": True,
                },
                "build_audit_compare": {
                    "method": "POST",
                    "url": "/api/v1/corvus/build-audit-compare/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "maximum_sides": 2,
                    "supports_saved_builds_and_snapshots": True,
                },
                "spell_compare": {
                    "method": "POST",
                    "url": "/api/v1/corvus/spell-compare/",
                    "required_scope": CORVUS_CALCULATE_SCOPE,
                    "persistent": False,
                    "maximum_spells": 4,
                    "supported_objectives": sorted(SPELL_OBJECTIVES),
                    "supports_saved_builds_and_snapshots": True,
                },
                "supported_games": ["elden_ring", "err"],
                "analysis_schema": ANALYSIS_SCHEMA,
                "compare_schema": COMPARE_SCHEMA,
                "boss_matchup_schema": BOSS_MATCHUP_SCHEMA,
                "boss_compare_schema": BOSS_COMPARE_SCHEMA,
                "weapon_rankings_schema": WEAPON_RANKINGS_SCHEMA,
                "weapon_compare_schema": WEAPON_COMPARE_SCHEMA,
                "catalyst_rankings_schema": CATALYST_RANKINGS_SCHEMA,
                "build_audit_schema": BUILD_AUDIT_SCHEMA,
                "build_audit_compare_schema": BUILD_AUDIT_COMPARE_SCHEMA,
                "spell_compare_schema": SPELL_COMPARE_SCHEMA,
                "crimson_desert": {
                    "supported": True,
                    "manifest_url": "/api/v1/corvus/crimson-desert/manifest/",
                    "domain_schema": CD_DOMAIN_SCHEMA,
                    "manifest_schema": CD_MANIFEST_SCHEMA,
                    "saved_build_analysis": {
                        "method": "GET",
                        "url": "/api/v1/corvus/me/builds/crimson_desert/{build_id}/analysis/",
                        "schema": CD_BUILD_ANALYSIS_SCHEMA,
                    },
                    "snapshot_analysis": {
                        "method": "POST",
                        "url": "/api/v1/corvus/crimson-desert/build-analysis/",
                        "schema": CD_BUILD_ANALYSIS_SCHEMA,
                        "persistent": False,
                    },
                    "build_compare": {
                        "method": "POST",
                        "url": "/api/v1/corvus/crimson-desert/build-compare/",
                        "schema": CD_BUILD_COMPARE_SCHEMA,
                        "persistent": False,
                    },
                    "item_analysis": {
                        "method": "POST",
                        "url": "/api/v1/corvus/crimson-desert/item-analysis/",
                        "schema": CD_ITEM_ANALYSIS_SCHEMA,
                        "persistent": False,
                    },
                    "item_compare": {
                        "method": "POST",
                        "url": "/api/v1/corvus/crimson-desert/item-compare/",
                        "schema": CD_ITEM_COMPARE_SCHEMA,
                        "maximum_items": 4,
                        "persistent": False,
                    },
                },
                "calculator_version": CALCULATOR_VERSION,
            },
        },
        "limits": {
            "default_page_size": DEFAULT_LIMIT,
            "maximum_page_size": MAX_LIMIT,
            "maximum_calculation_request_bytes": 131072,
            "maximum_compare_sides": 2,
        },
        "knowledge_url": "/api/v1/corvus/knowledge/?q={query}&games={games}",
    })


@corvus_read_required
def games(request):
    rows = []
    for key, value in build_landing_game_capabilities().items():
        rows.append({
            "id": key,
            "name": value["name"],
            "description": value.get("copy", ""),
            "capabilities": value.get("capabilities", []),
            "hub_url": value.get("hub_href", ""),
            "searchable": GAME_ALIASES.get(key, key) in CATALOG_GAMES,
            "database_url": _absolute_url(
                GAME_DATABASE_URLS.get(GAME_ALIASES.get(key, key), "")
            ),
            "categories_url": f"/api/v1/corvus/games/{key}/categories/",
            "records_url": f"/api/v1/corvus/games/{key}/records/",
            "deep_manifest_url": f"/api/v1/corvus/games/{key}/manifest/",
        })
    return JsonResponse({"schema_version": SCHEMA_VERSION, "games": rows})


@corvus_read_required
def vins_locations(request):
    from app.elden_ring_vins.release import location_page
    denied=_catalog_access_error(request,'erv')
    if denied is not None:return denied
    if set(request.GET) - {'record_id', 'offset', 'limit'}:
        return JsonResponse({'error': {'code': 'invalid_query'}}, status=400)
    try:
        offset = int(request.GET.get('offset', 0))
        limit = int(request.GET.get('limit', 25))
        if not 0 <= offset <= 300000 or not 1 <= limit <= 25:
            raise ValueError
        result = location_page(str(request.GET.get('record_id') or ''), offset, limit)
    except (TypeError, ValueError):
        return JsonResponse({'error': {'code': 'invalid_query'}}, status=400)
    except OSError:
        return JsonResponse({'error': {'code': 'catalog_unavailable'}}, status=503)
    if result is None:
        return JsonResponse({'error': {'code': 'not_found'}}, status=404)
    return JsonResponse({'schema': 'questlog.erv-locations.v1', **result})


@corvus_read_required
def game_search(request, game):
    canonical = GAME_ALIASES.get(game)
    if not canonical or canonical not in CATALOG_GAMES:
        return JsonResponse(
            {"error": {"code": "unsupported_game_search", "message": "This game does not have a registered search adapter."}},
            status=404,
        )
    denied=_catalog_access_error(request,canonical)
    if denied is not None:return denied
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    category = _category(request)
    if len(query) < 2:
        return JsonResponse(
            {"error": {"code": "query_required", "message": "Enter at least two characters."}},
            status=400,
        )
    try:
        rows = _catalog_page(
            canonical, query, min(_limit(request), 200), 0,
            category=category,
        )
    except Exception as error:
        logger.warning(
            "Corvus game catalog unavailable: %s (%s)",
            canonical, error.__class__.__name__,
        )
        return JsonResponse(
            {"error": {"code": "catalog_unavailable", "message": "The game catalog is temporarily unavailable."}},
            status=503,
        )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "game": game,
        "query": query,
        "category": category,
        "results": rows,
        "partial": False,
        "failed_sources": [],
    })


@corvus_read_required
def game_records(request, game):
    """Browse the complete player-facing index for a registered game adapter."""
    canonical = GAME_ALIASES.get(game)
    if not canonical or canonical not in CATALOG_GAMES:
        return JsonResponse(
            {"error": {"code": "unsupported_game_catalog", "message": "This game does not have a registered catalog adapter."}},
            status=404,
        )
    denied=_catalog_access_error(request,canonical)
    if denied is not None:return denied
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    category = _category(request)
    limit = _limit(request)
    offset = _offset(request)
    try:
        rows = _catalog_page(
            canonical, query, limit, offset, category=category,
        )
    except Exception as error:
        logger.warning(
            "Corvus game catalog unavailable: %s (%s)",
            canonical, error.__class__.__name__,
        )
        return JsonResponse(
            {"error": {"code": "catalog_unavailable", "message": "The game catalog is temporarily unavailable."}},
            status=503,
        )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "game": game,
        "query": query,
        "category": category,
        "results": rows,
        "page": {
            "limit": limit,
            "offset": offset,
            "next_offset": offset + limit if len(rows) == limit else None,
        },
    })


@corvus_read_required
def game_categories(request, game):
    canonical = GAME_ALIASES.get(game)
    if not canonical or canonical not in CATALOG_GAMES:
        return JsonResponse(
            {"error": {"code": "unsupported_game_catalog", "message": "This game does not have a registered catalog adapter."}},
            status=404,
        )
    denied=_catalog_access_error(request,canonical)
    if denied is not None:return denied
    try:
        categories = _catalog_categories(canonical)
    except Exception as error:
        logger.warning(
            "Corvus game categories unavailable: %s (%s)",
            canonical, error.__class__.__name__,
        )
        return JsonResponse(
            {"error": {"code": "catalog_unavailable", "message": "The game catalog is temporarily unavailable."}},
            status=503,
        )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "game": game,
        "database_url": _absolute_url(GAME_DATABASE_URLS[canonical]),
        "categories": categories,
    })


@corvus_read_required
def game_record(request, game, record_id):
    canonical = GAME_ALIASES.get(game)
    if not canonical or canonical not in CATALOG_GAMES:
        return JsonResponse(
            {"error": {"code": "unsupported_game_catalog", "message": "This game does not have a registered catalog adapter."}},
            status=404,
        )
    denied=_catalog_access_error(request,canonical)
    if denied is not None:return denied
    try:
        record = _catalog_record(canonical, record_id)
    except Exception as error:
        logger.warning(
            "Corvus game record unavailable: %s (%s)",
            canonical, error.__class__.__name__,
        )
        return JsonResponse(
            {"error": {"code": "catalog_unavailable", "message": "The game catalog is temporarily unavailable."}},
            status=503,
        )
    if not record:
        return JsonResponse(
            {"error": {"code": "record_not_found", "message": "Game record not found."}},
            status=404,
        )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "game": game,
        "record": record,
    })


@corvus_read_required
def knowledge(request):
    """Resolve one question across one or more game datasets in one call."""
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    if len(query) < 2:
        return JsonResponse(
            {"error": {"code": "query_required", "message": "Enter at least two characters."}},
            status=400,
        )
    raw_games = str(request.GET.get("games") or "").strip()
    requested = [part.strip() for part in raw_games.split(",") if part.strip()]
    if not requested:
        requested = sorted(CATALOG_GAMES)
    games_to_query = []
    unsupported = []
    for game in requested[:20]:
        canonical = GAME_ALIASES.get(game)
        if not canonical or canonical not in CATALOG_GAMES:
            unsupported.append(game)
        elif canonical not in games_to_query:
            games_to_query.append(canonical)
    category = _category(request)
    per_game_limit = min(_limit(request), 50)
    results = []
    failed = []
    for game in games_to_query:
        if _catalog_access_error(request,game) is not None:
            failed.append(game)
            continue
        try:
            matches = _catalog_page(
                game, query, per_game_limit, 0, category=category,
            )
        except Exception as error:
            logger.warning(
                "Corvus knowledge catalog unavailable: %s (%s)",
                game, error.__class__.__name__,
            )
            failed.append(game)
            continue
        exact = [
            row for row in matches if _name_key(row.get("name")) == _name_key(query)
        ]
        results.extend(exact or matches)
    exact_variants = [
        row for row in results if _name_key(row.get("name")) == _name_key(query)
    ]
    comparable_games = {row["game"] for row in exact_variants}
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "query": query,
        "category": category,
        "games": games_to_query,
        "unsupported_games": unsupported,
        "failed_games": failed,
        "results": results,
        "comparison": {
            "available": len(comparable_games) > 1,
            "variants": exact_variants,
            "differences": _comparison_differences(exact_variants)
            if len(comparable_games) > 1 else [],
        },
    })


@ratelimit(key="ip", rate="120/m", method="GET", block=True)
@corvus_read_required
def err_manifest(request):
    """Advertise every bounded ERR deep-data and calculation domain."""
    return JsonResponse(err_deep_manifest())


@ratelimit(key="ip", rate="120/m", method="GET", block=True)
@corvus_read_required
def err_domain(request, domain):
    """Page one explicit decoded ERR domain without arbitrary table access."""
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    try:
        limit = max(1, min(int(request.GET.get("limit") or 25), 25))
    except (TypeError, ValueError):
        limit = 25
    offset = _offset(request)
    try:
        if domain in ERR_REGULATION_DOMAINS:
            result = err_regulation_domain(
                domain, query=query, limit=limit, offset=offset,
            )
        elif domain in ERR_CATALOG_DOMAINS:
            category = ERR_CATALOG_DOMAINS[domain]
            rows = _catalog_page(
                "err", query, limit, offset, category=category,
            )
            result = {
                "schema": "questlog.err.deep-data.v1",
                "game": "elden_ring_reforged",
                "game_key": "err",
                "domain": domain,
                "catalog_category": category,
                "query": query,
                "results": rows,
                "page": {
                    "limit": limit,
                    "offset": offset,
                    "next_offset": (
                        offset + limit if len(rows) == limit else None
                    ),
                },
            }
        else:
            raise BuildAnalysisError(
                "unknown_err_domain",
                "Unknown ERR deep-data domain.",
                status=404,
            )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    except Exception as error:
        logger.warning(
            "Corvus ERR domain unavailable: %s (%s)",
            domain, error.__class__.__name__,
        )
        return JsonResponse(
            {
                "error": {
                    "code": "err_domain_unavailable",
                    "message": "The ERR domain is temporarily unavailable.",
                }
            },
            status=503,
        )
    return JsonResponse(result)


@ratelimit(key="ip", rate="120/m", method="GET", block=True)
@corvus_read_required
def crimson_desert_manifest(request):
    """Advertise the release-pinned Crimson Desert data contract."""
    include_source=request.GET.get('include_source')=='1'
    if include_source and not getattr(request.corvus_principal.actor,'is_admin',False):
        return JsonResponse({'error':{'code':'archive_access_forbidden','message':'Source archives require administrator access.'}},status=403)
    return JsonResponse(calculate_crimson_desert_manifest(include_source=include_source))


@ratelimit(key="ip", rate="120/m", method="GET", block=True)
@corvus_read_required
def crimson_desert_domain(request, domain):
    """Page one bounded Crimson Desert domain without arbitrary data access."""
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    if domain in CD_SOURCE_DOMAINS and not getattr(request.corvus_principal.actor,'is_admin',False):
        return JsonResponse({'error':{'code':'archive_access_forbidden','message':'Source archives require administrator access.'}},status=403)
    try:
        limit = max(1, min(int(request.GET.get("limit") or 25), 100))
    except (TypeError, ValueError):
        limit = 25
    try:
        result = calculate_crimson_desert_domain(
            domain, query=query, limit=limit, offset=_offset(request),
            record_index=request.GET.get('record_index'),part=request.GET.get('part') or 0,
            package=request.GET.get('package') or 'all',
            character=str(request.GET.get('character') or '').strip()[:40],
            identity=str(request.GET['id'])[:110] if 'id' in request.GET else None,
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    except Exception as error:
        logger.warning(
            "Corvus Crimson Desert domain unavailable: %s (%s)",
            domain, error.__class__.__name__,
        )
        return JsonResponse({
            "error": {
                "code": "crimson_desert_domain_unavailable",
                "message": "The Crimson Desert domain is temporarily unavailable.",
            }
        }, status=503)
    return JsonResponse(result)


@corvus_read_required
def me(request):
    actor = request.corvus_principal.actor
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "account": {
            "id": actor.id,
            "username": actor.username,
            "display_name": getattr(actor, "display_name", None),
        },
        "resources": {key: f"/api/v1/corvus/me/{key}/" for key in OWNED_RESOURCES},
    })


@corvus_read_required
def owned_resource(request, resource):
    if resource not in OWNED_RESOURCES:
        return JsonResponse(
            {"error": {"code": "resource_not_found", "message": "Unknown Corvus resource."}},
            status=404,
        )
    limit = _limit(request)
    offset = _offset(request)
    rows, unavailable, source_counts = _resource_rows(
        resource,
        request.corvus_principal.actor.id,
        limit=limit,
        offset=offset,
    )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "resource": resource,
        "owner_user_id": request.corvus_principal.actor.id,
        "results": rows,
        "page": {
            "limit_per_source": limit,
            "offset_per_source": offset,
            "next_offset": (
                offset + limit
                if any(count >= limit for count in source_counts.values())
                else None
            ),
        },
        "source_counts": source_counts,
        "unavailable_sources": unavailable,
    })


@ratelimit(key="ip", rate="120/m", method="GET", block=True)
@corvus_read_required
def crimson_desert_journeys(request):
    """Return only the caller's Crimson Desert Journey state and runs."""
    owner_id = int(request.corvus_principal.actor.id)
    limit = min(_limit(request), 100)
    offset = _offset(request)
    results = []
    unavailable = []
    with get_db_session() as db:
        existing = set(inspect(db.bind).get_table_names())
        if "web_journey_states" in existing:
            rows = db.execute(text("""
                SELECT id, game_key, source_type, source_id, current_goal,
                       next_action, current_objective_type, next_objective_type,
                       objective_queue_json, completed_objectives_json,
                       private_notes, created_at, updated_at
                FROM web_journey_states
                WHERE user_id=:owner AND game_key='crimson_desert'
                ORDER BY updated_at DESC, id DESC LIMIT :limit OFFSET :offset
            """), {
                "owner": owner_id, "limit": limit, "offset": offset,
            }).mappings().all()
            results.extend({
                "source": "journey_state", **_decode_json_fields(row),
            } for row in rows)
        else:
            unavailable.append("journey_state")
        if "sl_collection_sessions" in existing:
            rows = db.execute(text("""
                SELECT id, build_id, game, build_name,
                       game_mode, death_count, session_death_count,
                       last_death_boss, last_attempted_boss,
                       last_attempted_boss_key, is_archived, is_paused,
                       is_public, started_at, ended_at
                FROM sl_collection_sessions
                WHERE user_id=:owner AND game='crimson_desert'
                ORDER BY started_at DESC, id DESC LIMIT :limit OFFSET :offset
            """), {
                "owner": owner_id, "limit": limit, "offset": offset,
            }).mappings().all()
            results.extend({
                "source": "journey_run", **_decode_json_fields(row),
            } for row in rows)
        else:
            unavailable.append("journey_run")
    return JsonResponse({
        "schema": "questlog.crimson-desert.journeys.v1",
        "game": "crimson_desert",
        "release": CD_RELEASE,
        "owner_user_id": owner_id,
        "results": results,
        "unavailable_sources": unavailable,
        "page": {"limit_per_source": limit, "offset_per_source": offset},
    })


def _analysis_error(error):
    return JsonResponse(
        {"error": {"code": error.code, "message": error.message}},
        status=error.status,
    )


def _analysis_game(value):
    canonical = GAME_ALIASES.get(str(value or "").strip())
    if canonical not in ANALYSIS_GAMES:
        raise BuildAnalysisError(
            "unsupported_game",
            "Build analysis currently supports Elden Ring and Elden Ring Reforged.",
        )
    return canonical


def _analysis_json(request):
    if request.content_type != "application/json":
        raise BuildAnalysisError(
            "json_required", "Send application/json.", status=415,
        )
    if len(request.body or b"") > 128 * 1024:
        raise BuildAnalysisError(
            "request_too_large", "The calculation request is too large.", status=413,
        )
    try:
        payload = json.loads(request.body or b"{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        raise BuildAnalysisError("invalid_json", "The request body is not valid JSON.")
    if not isinstance(payload, dict):
        raise BuildAnalysisError("invalid_request", "The request body must be an object.")
    return payload


def _validated_analysis_snapshot(value):
    if not isinstance(value, dict):
        raise BuildAnalysisError("invalid_snapshot", "A build_snapshot object is required.")
    unknown = sorted(set(value) - ANALYSIS_SNAPSHOT_FIELDS)
    if unknown:
        raise BuildAnalysisError(
            "unknown_snapshot_fields",
            "Unsupported build fields: " + ", ".join(unknown[:20]),
        )
    return dict(value)


def _analysis_build_row(db, owner_user_id, game, build_id):
    table = ANALYSIS_BUILD_TABLES[game]
    row = db.execute(text(
        f"SELECT * FROM `{table}` "
        "WHERE `id`=:build_id AND `user_id`=:owner_user_id LIMIT 1"
    ), {
        "build_id": int(build_id),
        "owner_user_id": int(owner_user_id),
    }).mappings().first()
    if not row:
        # Intentionally identical for absent and foreign-owned IDs.
        raise BuildAnalysisError("build_not_found", "Build not found.", status=404)
    return dict(row)


def _analysis_item_names(db, table, ids, game):
    identifiers = sorted({int(value) for value in ids if value not in (None, "")})
    if not identifiers:
        return {}
    query = text(
        f"SELECT `id`, `name` FROM `{table}` "
        "WHERE `game`=:game AND `id` IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    return {
        int(row[0]): str(row[1])
        for row in db.execute(
            query, {"ids": identifiers, "game": game},
        ).fetchall()
    }


@lru_cache(maxsize=24)
def _analysis_catalog_indexes(game, category):
    """Index the same release-pinned records rendered by the public site."""
    by_id = {}
    by_name = {}
    for source in catalog_rows(game, category):
        row = dict(source)
        for key in ("id", "regulation_id"):
            try:
                identifier = int(row.get(key))
            except (TypeError, ValueError):
                continue
            by_id.setdefault(identifier, row)
        name = str(row.get("name") or "").strip().casefold()
        if name:
            by_name.setdefault(name, row)
    return by_id, by_name


def _analysis_catalog_record(game, category, *, item_id=None, name=""):
    if game in {"elden_ring", "err"}:
        from .catalog_lookup import analysis_record
        record = analysis_record(game, category, item_id, name)
        by_id, by_name = {}, {}
    else:
        by_id, by_name = _analysis_catalog_indexes(game, category)
        record = None
    try:
        if record is None and item_id not in (None, ""):
            record = by_id.get(int(item_id))
    except (TypeError, ValueError):
        pass
    if record is None and str(name or "").strip():
        record = by_name.get(str(name).strip().casefold())
    if record is None:
        return None
    result = deepcopy(record)
    route_key = result.get("route_key")
    if route_key:
        path = catalog_detail_url(game, category, route_key)
        url = f"{PUBLIC_BASE_URL}{path}"
        result["database_url"] = url
        result["browser_action"] = {
            "action": "open_default_browser",
            "url": url,
            "allowed_host": "questlog.casual-heroes.com",
            "requires_user_action": True,
        }
    return result


def _hydrated_catalog_selection(
    game, category, *, item_id=None, name="", context=None,
):
    record = _analysis_catalog_record(
        game, category, item_id=item_id, name=name,
    )
    if record is None:
        return {
            **(context or {}),
            "id": item_id,
            "name": str(name or "").strip(),
            "status": "unresolved",
            "resolution_error": {
                "code": "saved_selection_not_in_player_catalog",
                "category": category,
                "saved_id": item_id,
                "saved_name": str(name or "").strip(),
            },
        }
    return {
        **record,
        **(context or {}),
        "id": item_id if item_id not in (None, "") else record.get("id"),
        "name": record.get("name") or str(name or "").strip(),
        "status": "resolved",
    }


def _hydrate_analysis_equipment(db, snapshot, game):
    weapon_ids = [snapshot.get(f"{slot}_weapon_id") for slot in (
        "rh1", "rh2", "rh3", "lh1", "lh2", "lh3",
    )]
    armor_ids = [snapshot.get(f"{slot}_id") for slot in (
        "helm", "chest", "gauntlet", "leg",
    )]
    talisman_ids = [snapshot.get(f"talisman_{index}_id") for index in range(1, 5)]
    weapon_names = _analysis_item_names(db, "sl_weapons", weapon_ids, game)
    armor_names = _analysis_item_names(db, "sl_armor", armor_ids, game)
    talisman_names = _analysis_item_names(
        db, "sl_talismans", talisman_ids, game,
    )
    class_id = snapshot.get("class_id")
    if class_id not in (None, "") and not snapshot.get("class_name"):
        snapshot["class_name"] = _analysis_item_names(
            db, "sl_classes", [class_id], game,
        ).get(int(class_id), "")
    if game == "err":
        inventory = snapshot.get("rune_inventory") or []
        if isinstance(inventory, str):
            try:
                inventory = json.loads(inventory)
            except (TypeError, ValueError, json.JSONDecodeError):
                inventory = []
        requested = {
            str(row.get("name") or ""): row
            for row in inventory if isinstance(row, dict) and row.get("name")
        }
        if requested:
            def bounded_copies(name, maximum):
                try:
                    value = int(requested[name].get("copies") or 0)
                except (TypeError, ValueError):
                    value = 0
                return max(0, min(value, int(maximum or 0)))

            query = text(
                "SELECT `name`, `rune_type`, `effect`, `max_forge_level` "
                "FROM `sl_err_binding_runes` WHERE `name` IN :names"
            ).bindparams(bindparam("names", expanding=True))
            canonical = db.execute(
                query, {"names": tuple(requested)},
            ).mappings().all()
            snapshot["rune_inventory"] = [{
                "name": row["name"],
                "category": row["rune_type"] or "",
                "effect": row["effect"] or "",
                "copies": bounded_copies(
                    row["name"], row["max_forge_level"],
                ),
                "max_copies": int(row["max_forge_level"] or 0),
            } for row in canonical]
        else:
            snapshot["rune_inventory"] = []

    upgrades = snapshot.get("weapon_upgrade_levels") or {}
    if isinstance(upgrades, str):
        try:
            upgrades = json.loads(upgrades)
        except (TypeError, ValueError, json.JSONDecodeError):
            upgrades = {}
    weapons = {}
    resolution_errors = []
    for slot in ("rh1", "rh2", "rh3", "lh1", "lh2", "lh3"):
        item_id = snapshot.get(f"{slot}_weapon_id")
        name = str(snapshot.get(f"{slot}_weapon_name") or "").strip()
        if not name and item_id not in (None, ""):
            name = weapon_names.get(int(item_id), "")
        if not name and item_id in (None, ""):
            continue
        weapons[slot] = _hydrated_catalog_selection(
            game, "weapons", item_id=item_id, name=name, context={
                "slot": slot,
                "affinity": snapshot.get(f"{slot}_affinity") or "Standard",
                "ash_of_war": snapshot.get(f"{slot}_aow_name") or None,
                "upgrade_level": (
                    upgrades.get(slot) if isinstance(upgrades, dict) else None
                ),
                "enkindling": (
                    {
                        "affix": snapshot.get(f"{slot}_enkindle_affix"),
                        "rarity": snapshot.get(f"{slot}_enkindle_rarity"),
                    }
                    if game == "err" and snapshot.get(f"{slot}_enkindle_affix")
                    else None
                ),
            },
        )
        if weapons[slot]["status"] == "unresolved":
            resolution_errors.append(weapons[slot]["resolution_error"])
    armor = {}
    for slot in ("helm", "chest", "gauntlet", "leg"):
        item_id = snapshot.get(f"{slot}_id")
        name = str(snapshot.get(f"{slot}_name") or "").strip()
        if not name and item_id not in (None, ""):
            name = armor_names.get(int(item_id), "")
        if name or item_id not in (None, ""):
            armor[slot] = _hydrated_catalog_selection(
                game, "armor", item_id=item_id, name=name,
                context={"slot": slot},
            )
            if armor[slot]["status"] == "unresolved":
                resolution_errors.append(armor[slot]["resolution_error"])
    talismans = []
    for index in range(1, 5):
        item_id = snapshot.get(f"talisman_{index}_id")
        name = str(snapshot.get(f"talisman_{index}_name") or "").strip()
        if not name and item_id not in (None, ""):
            name = talisman_names.get(int(item_id), "")
        if name or item_id not in (None, ""):
            talisman = _hydrated_catalog_selection(
                game, "talismans", item_id=item_id, name=name,
                context={"slot": index},
            )
            talismans.append(talisman)
            if talisman["status"] == "unresolved":
                resolution_errors.append(talisman["resolution_error"])
    spell_values = snapshot.get("spells") or []
    if isinstance(spell_values, str):
        try:
            spell_values = json.loads(spell_values)
        except (TypeError, ValueError, json.JSONDecodeError):
            spell_values = []
    spell_ids = [value for value in spell_values if isinstance(value, int)]
    vanilla_ids = sorted({value for value in spell_ids if value < 10000})
    err_ids = sorted({value - 10000 for value in spell_ids if value >= 10000})
    spell_names = {}
    if vanilla_ids:
        query = text(
            "SELECT `id`, `name` FROM `sl_spells` "
            "WHERE `game`='elden_ring' AND `id` IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        spell_names.update({
            int(row[0]): str(row[1])
            for row in db.execute(query, {"ids": vanilla_ids}).fetchall()
        })
    if err_ids:
        query = text(
            "SELECT `id`, `name` FROM `sl_err_spells` WHERE `id` IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        spell_names.update({
            int(row[0]) + 10000: str(row[1])
            for row in db.execute(query, {"ids": err_ids}).fetchall()
        })
    spells = []
    for value in spell_ids:
        spell = _hydrated_catalog_selection(
            game, "goods", item_id=None, name=spell_names.get(value, ""),
            context={"id": value, "saved_spell_id": value},
        )
        spells.append(spell)
        if spell["status"] == "unresolved":
            resolution_errors.append(spell["resolution_error"])
    return {
        "weapons": weapons, "armor": armor, "talismans": talismans,
        "spells": spells, "resolution_errors": resolution_errors,
        "all_saved_selections_resolved": not resolution_errors,
    }


def _analyze_saved_build(owner_user_id, game, build_id):
    with get_db_session() as db:
        row = _analysis_build_row(db, owner_user_id, game, build_id)
        snapshot = snapshot_from_row(row, game)
        equipment = _hydrate_analysis_equipment(db, snapshot, game)
    return analyze_build(
        game,
        snapshot,
        equipment,
        build={
            "id": int(row["id"]),
            "name": row.get("name") or "Untitled Build",
            "revision": int(row.get("updated_at") or row.get("created_at") or 0),
        },
    )


def _analyze_snapshot(owner_user_id, game, snapshot):
    snapshot = _validated_analysis_snapshot(snapshot)
    with get_db_session() as db:
        equipment = _hydrate_analysis_equipment(db, snapshot, game)
    return analyze_build(game, snapshot, equipment)


def _crimson_desert_saved_analysis(owner_user_id, build_id):
    from app.crimson_desert.builds import snapshot_from_row as cd_snapshot_from_row

    with get_db_session() as db:
        row = db.execute(text(
            "SELECT id, name, description, snapshot_json, source_release_id, "
            "created_at, updated_at FROM cd_builds "
            "WHERE id=:build_id AND user_id=:owner_user_id LIMIT 1"
        ), {
            "build_id": int(build_id),
            "owner_user_id": int(owner_user_id),
        }).mappings().first()
    if not row:
        raise BuildAnalysisError("build_not_found", "Build not found.", status=404)
    snapshot = cd_snapshot_from_row(row)
    return analyze_crimson_desert_build(snapshot, build={
        "id": int(row["id"]),
        "name": row.get("name") or "Crimson Desert Build",
        "revision": int(row.get("updated_at") or row.get("created_at") or 0),
        "source_release_id": row.get("source_release_id"),
        "persistent": True,
    })


def _crimson_desert_analysis_side(owner_user_id, selector):
    if not isinstance(selector, dict):
        raise BuildAnalysisError(
            "invalid_comparison_side", "Each comparison side must be an object.",
        )
    unknown = sorted(set(selector) - {"saved_build_id", "build_snapshot"})
    if unknown:
        raise BuildAnalysisError(
            "unknown_comparison_fields",
            "Unsupported comparison fields: " + ", ".join(unknown),
        )
    has_saved = selector.get("saved_build_id") not in (None, "")
    has_snapshot = selector.get("build_snapshot") is not None
    if has_saved == has_snapshot:
        raise BuildAnalysisError(
            "ambiguous_comparison_side",
            "Choose exactly one saved_build_id or build_snapshot per side.",
        )
    if has_saved:
        try:
            build_id = int(selector["saved_build_id"])
        except (TypeError, ValueError) as error:
            raise BuildAnalysisError(
                "invalid_build_id", "The saved build ID is invalid.",
            ) from error
        return _crimson_desert_saved_analysis(owner_user_id, build_id)
    return analyze_crimson_desert_build(selector["build_snapshot"])


def _boss_matchup_inputs(owner_user_id, game, selector):
    if not isinstance(selector, dict):
        raise BuildAnalysisError(
            "invalid_build_selector", "A build selector object is required.",
        )
    unknown = sorted(set(selector) - {"saved_build_id", "build_snapshot"})
    if unknown:
        raise BuildAnalysisError(
            "unknown_build_selector_fields",
            "Unsupported build selector fields: " + ", ".join(unknown),
        )
    has_saved = selector.get("saved_build_id") not in (None, "")
    has_snapshot = selector.get("build_snapshot") is not None
    if has_saved == has_snapshot:
        raise BuildAnalysisError(
            "ambiguous_build_selector",
            "Choose exactly one saved_build_id or build_snapshot.",
        )
    if has_saved:
        try:
            build_id = int(selector["saved_build_id"])
        except (TypeError, ValueError):
            raise BuildAnalysisError("invalid_build_id", "The saved build ID is invalid.")
        with get_db_session() as db:
            row = _analysis_build_row(db, owner_user_id, game, build_id)
            snapshot = snapshot_from_row(row, game)
            equipment = _hydrate_analysis_equipment(db, snapshot, game)
        build = {
            "id": int(row["id"]),
            "name": row.get("name") or "Untitled Build",
            "revision": int(row.get("updated_at") or row.get("created_at") or 0),
        }
        return snapshot, equipment, build
    snapshot = _validated_analysis_snapshot(selector["build_snapshot"])
    with get_db_session() as db:
        equipment = _hydrate_analysis_equipment(db, snapshot, game)
    return snapshot, equipment, None


def _analysis_side(owner_user_id, default_game, side):
    if not isinstance(side, dict):
        raise BuildAnalysisError("invalid_comparison_side", "Each comparison side must be an object.")
    unknown = sorted(set(side) - {"game", "saved_build_id", "build_snapshot"})
    if unknown:
        raise BuildAnalysisError(
            "unknown_comparison_fields",
            "Unsupported comparison fields: " + ", ".join(unknown),
        )
    game = _analysis_game(side.get("game") or default_game)
    has_saved = side.get("saved_build_id") not in (None, "")
    has_snapshot = side.get("build_snapshot") is not None
    if has_saved == has_snapshot:
        raise BuildAnalysisError(
            "ambiguous_comparison_side",
            "Choose exactly one saved_build_id or build_snapshot per side.",
        )
    if has_saved:
        try:
            build_id = int(side["saved_build_id"])
        except (TypeError, ValueError):
            raise BuildAnalysisError("invalid_build_id", "The saved build ID is invalid.")
        return _analyze_saved_build(owner_user_id, game, build_id)
    return _analyze_snapshot(owner_user_id, game, side["build_snapshot"])


@ratelimit(key="ip", rate="120/m", method="GET", block=True)
@corvus_read_required
def build_analysis_saved(request, game, build_id):
    """Analyze one exact owner build without mutating or listing other builds."""
    try:
        if GAME_ALIASES.get(str(game or "").strip()) == "crimson_desert":
            return JsonResponse(_crimson_desert_saved_analysis(
                request.corvus_principal.actor.id, build_id,
            ))
        canonical = _analysis_game(game)
        analysis = _analyze_saved_build(
            request.corvus_principal.actor.id, canonical, build_id,
        )
    except (BuildAnalysisError, TypeError, ValueError) as error:
        if not isinstance(error, BuildAnalysisError):
            error = BuildAnalysisError("invalid_build_id", "The saved build ID is invalid.")
        return _analysis_error(error)
    return JsonResponse(analysis)


@ratelimit(key="ip", rate="60/m", method="POST", block=True)
@corvus_calculate_required
def crimson_desert_build_analysis(request):
    """Calculate one Crimson Desert snapshot without saving it."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"build_snapshot"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        result = analyze_crimson_desert_build(payload.get("build_snapshot"))
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="30/m", method="POST", block=True)
@corvus_calculate_required
def crimson_desert_build_compare(request):
    """Compare two authorized or non-persistent Crimson Desert snapshots."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"left", "right"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        owner_id = request.corvus_principal.actor.id
        result = compare_crimson_desert_builds(
            _crimson_desert_analysis_side(owner_id, payload.get("left")),
            _crimson_desert_analysis_side(owner_id, payload.get("right")),
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="60/m", method="POST", block=True)
@corvus_calculate_required
def crimson_desert_item_analysis(request):
    """Resolve exact verified item stats at one enhancement level."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(
            set(payload) - {"item_id", "name", "enhancement_level"}
        )
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        result = analyze_crimson_desert_item(**payload)
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="30/m", method="POST", block=True)
@corvus_calculate_required
def crimson_desert_item_compare(request):
    """Compare two to four items using only verified tier components."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"items"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        result = compare_crimson_desert_items(payload.get("items"))
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="60/m", method="POST", block=True)
@corvus_calculate_required
def build_analysis(request):
    """Calculate one validated snapshot without saving any state."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"game", "build_snapshot"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game"))
        analysis = _analyze_snapshot(
            request.corvus_principal.actor.id,
            game,
            payload.get("build_snapshot"),
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(analysis)


@ratelimit(key="ip", rate="30/m", method="POST", block=True)
@corvus_calculate_required
def build_compare(request):
    """Compare two owner-authorized or caller-supplied snapshots in memory."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"game", "left", "right", "metrics"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        default_game = payload.get("game")
        owner_id = request.corvus_principal.actor.id
        left = _analysis_side(owner_id, default_game, payload.get("left"))
        right = _analysis_side(owner_id, default_game, payload.get("right"))
        metrics = payload.get("metrics")
        if metrics is not None and (
            not isinstance(metrics, list)
            or len(metrics) > 20
            or not all(isinstance(metric, str) for metric in metrics)
        ):
            raise BuildAnalysisError(
                "invalid_metrics", "metrics must be a list of at most 20 names.",
            )
        comparison = compare_analyses(left, right, metrics)
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(comparison)


def _validated_boss_selector(value):
    if not isinstance(value, dict):
        raise BuildAnalysisError("invalid_boss", "A boss object is required.")
    unknown = sorted(set(value) - {"key", "journey_cycle", "phase"})
    if unknown:
        raise BuildAnalysisError(
            "unknown_boss_fields",
            "Unsupported boss fields: " + ", ".join(unknown),
        )
    return dict(value)


def _validated_boss_options(value):
    value = value or {}
    if not isinstance(value, dict):
        raise BuildAnalysisError("invalid_options", "options must be an object.")
    allowed = {
        "weapon_scope", "affinity", "upgrade_material", "weapon_type",
        "weapon_query", "include_unusable", "limit", "physick_active",
        "active_effect_ids", "innate_status",
    }
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise BuildAnalysisError(
            "unknown_option_fields",
            "Unsupported option fields: " + ", ".join(unknown),
        )
    return dict(value)


@ratelimit(key="ip", rate="30/m", method="POST", block=True)
@corvus_calculate_required
def boss_matchup(request):
    """Evaluate one authorized ER/ERR build with the website boss engine."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"game", "boss", "build", "options"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game"))
        boss = _validated_boss_selector(payload.get("boss"))
        options = _validated_boss_options(payload.get("options"))
        snapshot, equipment, build = _boss_matchup_inputs(
            request.corvus_principal.actor.id,
            game,
            payload.get("build"),
        )
        result = boss_matchup_analysis(
            game, snapshot, equipment, boss, options=options, build=build,
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


def _boss_compare_side(owner_id, game, boss, value):
    if not isinstance(value, dict):
        raise BuildAnalysisError(
            "invalid_matchup_side", "Each comparison side must be an object.",
        )
    unknown = sorted(set(value) - {"label", "build", "options"})
    if unknown:
        raise BuildAnalysisError(
            "unknown_matchup_side_fields",
            "Unsupported comparison-side fields: " + ", ".join(unknown),
        )
    label = str(value.get("label") or "")[:80]
    options = _validated_boss_options(value.get("options"))
    snapshot, equipment, build = _boss_matchup_inputs(
        owner_id, game, value.get("build"),
    )
    if label:
        build = {**(build or {"id": None}), "name": label}
    return {
        "analysis": analyze_build(
            game, snapshot, equipment, build=build,
        ),
        "matchup": boss_matchup_analysis(
            game, snapshot, equipment, boss, options=options, build=build,
        ),
    }


@ratelimit(key="ip", rate="15/m", method="POST", block=True)
@corvus_calculate_required
def boss_compare(request):
    """Compare two owned/snapshot builds against one exact boss profile."""
    try:
        payload = _analysis_json(request)
        unknown = sorted(set(payload) - {"game", "boss", "left", "right"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game"))
        boss = _validated_boss_selector(payload.get("boss"))
        owner_id = request.corvus_principal.actor.id
        left = _boss_compare_side(owner_id, game, boss, payload.get("left"))
        right = _boss_compare_side(owner_id, game, boss, payload.get("right"))
        result = compare_boss_matchups(left, right)
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="15/m", method="POST", block=True)
@corvus_calculate_required
def weapon_rankings_view(request):
    """Rank ERR weapons or compatible dual-wield pairs for one owned build."""
    try:
        payload = _analysis_json(request)
        allowed = {
            "game", "saved_build_id", "build_snapshot", "build",
            "affinity", "wield_mode", "weapon_scope", "objective",
            "include_unusable", "limit", "offset", "innate_status",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game") or "err")
        if game != "err":
            raise BuildAnalysisError(
                "unsupported_game", "Weapon rankings currently support ERR.",
            )
        selector = payload.get("build")
        if selector is None:
            selector = {
                key: payload[key]
                for key in ("saved_build_id", "build_snapshot")
                if key in payload
            }
        analysis = _analysis_side(
            request.corvus_principal.actor.id, game, selector,
        )
        try:
            limit = max(1, min(int(payload.get("limit") or 25), 100))
            offset = max(0, min(int(payload.get("offset") or 0), 100_000))
        except (TypeError, ValueError):
            raise BuildAnalysisError(
                "invalid_pagination", "limit and offset must be integers.",
            )
        result = weapon_rankings(
            analysis,
            affinity=payload.get("affinity"),
            wield_mode=str(payload.get("wield_mode") or "dual_wield"),
            weapon_scope=str(payload.get("weapon_scope") or "melee"),
            objective=str(payload.get("objective") or "sheet_ar"),
            include_unusable=bool(payload.get("include_unusable", False)),
            innate_status=payload.get('innate_status',''),
            limit=limit,
            offset=offset,
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="20/m", method="POST", block=True)
@corvus_calculate_required
def weapon_compare(request):
    """Compare up to four weapons with isolated ER/ERR site calculators."""
    try:
        payload = _analysis_json(request)
        allowed = {
            "game", "saved_build_id", "build_snapshot", "build",
            "weapons", "objectives",
            "reference_stats",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game") or "err")
        if game not in ('err', 'elden_ring'):
            raise BuildAnalysisError('unsupported_game', 'Weapon comparison supports ER and ERR.')
        selector = payload.get("build")
        if selector is not None and any(key in payload for key in ('saved_build_id', 'build_snapshot')):
            raise BuildAnalysisError('ambiguous_build', 'Choose one build selector.')
        if selector is None:
            selector = {
                key: payload[key]
                for key in ("saved_build_id", "build_snapshot") if key in payload
            }
        objectives = _validated_build_audit_list(
            payload.get("objectives"), name="objectives",
            allowed=WEAPON_COMPARE_OBJECTIVES, default=("sheet_ar",),
        )
        if selector:
            if 'reference_stats' in payload:
                raise BuildAnalysisError('ambiguous_build', 'Reference stats cannot override a selected build.')
            analysis = _analysis_side(request.corvus_principal.actor.id, game, selector)
            if analysis.get('game_key') != game:
                raise BuildAnalysisError('game_mismatch', 'The selected build must match the requested game.')
        else:
            if any(key in payload for key in ('build', 'saved_build_id', 'build_snapshot')):
                raise BuildAnalysisError('invalid_build', 'A supplied build selector must not be empty.')
            reference = payload.get('reference_stats', {})
            fields = ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')
            if not isinstance(reference, dict) or set(reference) - set(fields) or any(
                type(value) is not int or not 1 <= value <= 99 for value in reference.values()
            ):
                raise BuildAnalysisError('invalid_reference_stats', 'Reference stats must be named integer attributes from 1 to 99.')
            analysis = {'game_key': game, 'build': {'source': 'reference_stats', 'saved': False},
                        'calculated': {'effective_stats': {field: reference.get(field, 10) for field in fields}}}
        result = compare_weapons(
            analysis, payload.get("weapons"), objectives,
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="20/m", method="POST", block=True)
@corvus_calculate_required
def catalyst_rankings_view(request):
    """Rank all ERR catalyst affinities for one owned build or snapshot."""
    try:
        payload = _analysis_json(request)
        allowed = {"game", "saved_build_id", "build_snapshot", "build", "limit"}
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game") or "err")
        if game != "err":
            raise BuildAnalysisError(
                "unsupported_game", "Catalyst rankings currently support ERR.",
            )
        selector = payload.get("build")
        if selector is None:
            selector = {
                key: payload[key]
                for key in ("saved_build_id", "build_snapshot") if key in payload
            }
        try:
            limit = max(1, min(int(payload.get("limit") or 25), 100))
        except (TypeError, ValueError):
            raise BuildAnalysisError("invalid_limit", "limit must be an integer.")
        analysis = _analysis_side(
            request.corvus_principal.actor.id, game, selector,
        )
        result = catalyst_rankings(analysis, limit=limit)
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


@ratelimit(key="ip", rate="20/m", method="POST", block=True)
@corvus_calculate_required
def spell_compare(request):
    """Compare up to four decoded ERR spells for one build and catalyst."""
    try:
        payload = _analysis_json(request)
        allowed = {
            "game", "saved_build_id", "build_snapshot", "build",
            "spells", "catalyst", "objectives",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game") or "err")
        if game != "err":
            raise BuildAnalysisError(
                "unsupported_game", "Spell comparison currently supports ERR.",
            )
        selector = payload.get("build")
        if selector is None:
            selector = {
                key: payload[key]
                for key in ("saved_build_id", "build_snapshot") if key in payload
            }
        objectives = _validated_build_audit_list(
            payload.get("objectives"), name="objectives",
            allowed=SPELL_OBJECTIVES, default=("relative_power",),
        )
        analysis = _analysis_side(
            request.corvus_principal.actor.id, game, selector,
        )
        result = compare_spells(
            analysis, payload.get("spells"), catalyst=payload.get("catalyst"),
            objectives=objectives,
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


def _validated_build_audit_list(value, *, name, allowed, default):
    if value is None:
        return list(default)
    if (
        not isinstance(value, list) or not value or len(value) > len(allowed)
        or not all(isinstance(item, str) for item in value)
    ):
        raise BuildAnalysisError(
            f"invalid_{name}",
            f"{name} must be a non-empty list of supported names.",
        )
    normalized = list(dict.fromkeys(value))
    unknown = sorted(set(normalized) - set(allowed))
    if unknown:
        raise BuildAnalysisError(
            f"unsupported_{name}",
            f"Unsupported {name}: " + ", ".join(unknown),
        )
    return normalized


def _validated_build_audit_constraints(value):
    value = value or {}
    if not isinstance(value, dict):
        raise BuildAnalysisError(
            "invalid_constraints", "constraints must be an object.",
        )
    allowed = {
        "preserve_rune_level", "owned_items_only", "requirements_met",
        "roll_type", "physick_active",
    }
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise BuildAnalysisError(
            "unknown_constraint_fields",
            "Unsupported constraint fields: " + ", ".join(unknown),
        )
    for key in (
        "preserve_rune_level", "owned_items_only", "requirements_met",
        "physick_active",
    ):
        if key in value and not isinstance(value[key], bool):
            raise BuildAnalysisError(
                "invalid_constraint", f"{key} must be true or false.",
            )
    roll_type = str(value.get("roll_type") or "medium")
    if roll_type not in {"light", "medium", "heavy", "any"}:
        raise BuildAnalysisError(
            "invalid_roll_type", "Use light, medium, heavy, or any.",
        )
    return {
        "preserve_rune_level": value.get("preserve_rune_level", True),
        "owned_items_only": value.get("owned_items_only", False),
        "requirements_met": value.get("requirements_met", True),
        "roll_type": roll_type,
        "physick_active": value.get("physick_active", False),
    }


@ratelimit(key="ip", rate="6/m", method="POST", block=True)
@corvus_calculate_required
def build_audit(request):
    """Run every requested ERR audit section before returning synthesis data."""
    try:
        payload = _analysis_json(request)
        allowed = {
            "game", "saved_build_id", "build_snapshot", "build",
            "objectives", "affinity", "wield_mode", "sections",
            "constraints",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game") or "err")
        if game != "err":
            raise BuildAnalysisError(
                "unsupported_game", "Build audits currently support ERR.",
            )
        selector = payload.get("build")
        if selector is None:
            selector = {
                key: payload[key]
                for key in ("saved_build_id", "build_snapshot")
                if key in payload
            }
        objectives = _validated_build_audit_list(
            payload.get("objectives"), name="objectives",
            allowed=BUILD_AUDIT_OBJECTIVES,
            default=("madness", "sheet_ar", "stance", "survivability", "lightweight"),
        )
        sections = _validated_build_audit_list(
            payload.get("sections"), name="sections",
            allowed=BUILD_AUDIT_SECTIONS, default=BUILD_AUDIT_SECTIONS,
        )
        affinity = str(payload.get("affinity") or "Frenzied").strip()[:80]
        wield_mode = str(payload.get("wield_mode") or "dual_wield")
        if wield_mode not in {"single", "dual_wield"}:
            raise BuildAnalysisError(
                "unsupported_wield_mode", "Use single or dual_wield.",
            )
        constraints = _validated_build_audit_constraints(
            payload.get("constraints"),
        )
        if constraints["owned_items_only"]:
            raise BuildAnalysisError(
                "unsupported_owned_items_constraint",
                "The active ERR build data does not expose a complete "
                "owner-item inventory, so owned_items_only cannot be enforced.",
            )
        snapshot, equipment, build = _boss_matchup_inputs(
            request.corvus_principal.actor.id, game, selector,
        )
        analysis = analyze_build(
            game, snapshot, equipment, build=build,
        )
        result = calculate_build_audit(
            analysis, snapshot, equipment,
            objectives=objectives,
            affinity=affinity,
            wield_mode=wield_mode,
            sections=sections,
            constraints=constraints,
        )
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)


def _build_audit_side(owner_id, game, selector, *, objectives, affinity,
                      wield_mode, sections, constraints):
    snapshot, equipment, build = _boss_matchup_inputs(
        owner_id, game, selector,
    )
    analysis = analyze_build(game, snapshot, equipment, build=build)
    return calculate_build_audit(
        analysis, snapshot, equipment,
        objectives=objectives,
        affinity=affinity,
        wield_mode=wield_mode,
        sections=sections,
        constraints=constraints,
    )


@ratelimit(key="ip", rate="3/m", method="POST", block=True)
@corvus_calculate_required
def build_audit_compare(request):
    """Compare two full ERR audits from owned builds or snapshots."""
    try:
        payload = _analysis_json(request)
        allowed = {
            "game", "left", "right", "objectives", "affinity",
            "wield_mode", "sections", "constraints",
        }
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise BuildAnalysisError(
                "unknown_request_fields",
                "Unsupported request fields: " + ", ".join(unknown),
            )
        game = _analysis_game(payload.get("game") or "err")
        if game != "err":
            raise BuildAnalysisError(
                "unsupported_game", "Build-audit comparison currently supports ERR.",
            )
        objectives = _validated_build_audit_list(
            payload.get("objectives"), name="objectives",
            allowed=BUILD_AUDIT_OBJECTIVES,
            default=("madness", "sheet_ar", "stance", "survivability", "lightweight"),
        )
        sections = _validated_build_audit_list(
            payload.get("sections"), name="sections",
            allowed=BUILD_AUDIT_SECTIONS, default=BUILD_AUDIT_SECTIONS,
        )
        constraints = _validated_build_audit_constraints(payload.get("constraints"))
        if constraints["owned_items_only"]:
            raise BuildAnalysisError(
                "unsupported_owned_items_constraint",
                "The active ERR build data does not expose a complete owner-item inventory.",
            )
        affinity = str(payload.get("affinity") or "Frenzied").strip()[:80]
        wield_mode = str(payload.get("wield_mode") or "dual_wield")
        if wield_mode not in {"single", "dual_wield"}:
            raise BuildAnalysisError(
                "unsupported_wield_mode", "Use single or dual_wield.",
            )
        owner_id = request.corvus_principal.actor.id
        left = _build_audit_side(
            owner_id, game, payload.get("left"), objectives=objectives,
            affinity=affinity, wield_mode=wield_mode, sections=sections,
            constraints=constraints,
        )
        right = _build_audit_side(
            owner_id, game, payload.get("right"), objectives=objectives,
            affinity=affinity, wield_mode=wield_mode, sections=sections,
            constraints=constraints,
        )
        result = compare_build_audits(left, right)
    except BuildAnalysisError as error:
        return _analysis_error(error)
    return JsonResponse(result)
