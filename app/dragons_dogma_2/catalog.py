"""Dragon's Dogma 2 adapter for the reusable Game Hub wiki."""

from __future__ import annotations

import json
import re

from sqlalchemy import text

from app.public_errors import PublicInputError
from app.db import get_db_session
from .game_wiki import (
    WikiGameAdapter, active_release, register_wiki_adapter, stable_route_key,
)


GAME_ID = "dragons_dogma_2"
STEAM_BUILD_ID = 25290080
RELEASE_ID = "dd2-25290080-site-v7-map-platform-complete"
RELEASE_REVISION = 7
MANIFEST_SHA256 = "2313350c4bb34158b4885ac29606e0e05852db91862f0ea94dba2b3e10b75b47"
ARCHIVE_SHA256 = "d47928d37f98f50372da36a09f5f5db43077e1469d789ffddcea4ecbb2d232be"

ENTITY_TYPES = (
    "item", "weapon", "armor", "ring", "vocation", "skill", "augment",
    "enhancement", "location", "area", "map_marker", "enemy", "boss",
    "acquisition_source", "status_profile", "quest", "quest_reward", "npc",
    "npc_schedule", "affinity", "affinity_action", "pawn_badge", "merchant",
    "tutorial", "loading_tip", "pawn_inclination", "pawn_specialization",
    "pawn_generation_rule", "pawn_runtime_catalog",
)

BUILDER_SLOTS = (
    ("primary_weapon", "Primary weapon"),
    ("secondary_weapon", "Secondary weapon"),
    ("head", "Head armor"),
    ("body", "Body armor"),
    ("legs", "Leg armor"),
    ("cloak", "Cloak"),
    ("face", "Face equipment"),
    ("ring_1", "Ring 1"),
    ("ring_2", "Ring 2"),
)

THEME_TOKENS = {
    "canvas": "#11130F", "raised": "#1A1D17", "secondary": "#24271E",
    "text": "#D3C7A3", "bronze": "#A57A3B", "gold": "#C8A85A",
    "forest": "#65704B", "danger": "#8A493E", "magick": "#78939A",
}

ENHANCEMENT_STYLE_GUIDE = (
    {
        "id": "vermundian", "name": "Vermundian", "focus": "Balanced",
        "description": "Raises physical and magick stats evenly and tends to make equipment lighter.",
    },
    {
        "id": "battahli", "name": "Battahli", "focus": "Physical",
        "description": "Favors physical attack or defense, with less magick growth and heavier equipment.",
    },
    {
        "id": "elven", "name": "Elven", "focus": "Magick",
        "description": "Favors magick attack or defense, with less physical growth and lighter equipment.",
    },
    {
        "id": "dwarven", "name": "Dwarven", "focus": "Knockdown",
        "description": "Adds balanced combat stats plus knockdown power or resistance, but tends to add weight.",
    },
    {
        "id": "wyrmfire", "name": "Wyrmfire", "focus": "Final enhancement",
        "description": "The Rank 4 Dragonforged step adds final stats and halves the weight reached after regional enhancements.",
    },
)


WARFARER_JOB_ID = 10
# The supplied R7 vocation export labels its images job_1..job_10, while the
# extracted image sequence is zero-based: job_1 is Archer through job_9 being
# Warfarer, and job_10 is the generic unknown badge. The Fighter job_0 image
# is absent from the authority archive. Keep Fighter pointed at its correct
# expected job_0 identity; the UI falls back safely until that asset is added.
_VOCATION_ICON_INDEX = {
    1: 0,
    2: 1,
    3: 2,
    4: 3,
    5: 4,
    6: 5,
    7: 6,
    8: 7,
    9: 8,
    10: 9,
}
_REJECTED_SKILL_NAMES = frozenset({
    "blood bond", "cloudburst volley", "explosive escapade",
    "high benediction", "hindringe whirlpit", "numbing embrace",
    "rhapsodic rain", "true precision",
})
_MAISTER_SKILL_GUIDES = {
    "riotous fury": {
        "vocation": "Fighter",
        "npc": "Lennart",
        "location": "Melve",
        "tome": "Soldier's Code",
        "steps": (
            "Complete Readvent of Calamity after Monster Culling, then speak "
            "to Lennart again. If he withholds the tome, raise his affinity, "
            "rest, and return."
        ),
    },
    "heavenly shot": {
        "vocation": "Archer",
        "npc": "Taliesin",
        "location": "Arborist's Home, Sacred Arbor",
        "tome": "Hunter's Secret",
        "steps": (
            "Complete Gift of the Bow and A Trial of Archery, rest for at "
            "least one day, then speak to Taliesin again. If he withholds "
            "the tome, raise his affinity and return."
        ),
    },
    "blades of the pyre": {
        "vocation": "Thief",
        "npc": "Flaude",
        "location": "Old Noble Manor, Nameless Village",
        "tome": "Legend's Opus",
        "steps": (
            "During The Nameless Village, speak to Flaude in the manor and "
            "exhaust his dialogue. If he withholds the tome, raise his "
            "affinity, rest, and return."
        ),
    },
    "formless feint": {
        "vocation": "Thief",
        "npc": "Srail",
        "location": "Nameless Village Depths",
        "tome": "Pilferer's Handbook",
        "steps": (
            "Enter the hole beside the Old Noble Manor, complete the "
            "underground obstacle course, then exhaust Srail's dialogue."
        ),
    },
    "arc of might": {
        "vocation": "Warrior",
        "npc": "Beren",
        "location": "Beren's Childhood Home, south of Checkpoint Rest Town",
        "tome": "Champion's Fable",
        "steps": (
            "Complete Claw Them Into Shape and Beren's Final Lesson, defeat "
            "the cyclops, wait for Beren to move home, then speak to him. If "
            "he withholds the tome, raise his affinity and return."
        ),
    },
    "celestial paean": {
        "vocation": "Mage",
        "npc": "Eini",
        "location": "Eini's Home, north of Melve",
        "tome": "Enchanter's Almanac",
        "steps": (
            "Complete Spellbound successfully: give Trysha at least three "
            "genuine grimoires, restrain her during the magical outburst "
            "without killing her, return the next day, then speak to Eini."
        ),
    },
    "meteoron": {
        "vocation": "Sorcerer",
        "npc": "Trysha",
        "location": "Eini's Home, north of Melve",
        "tome": "Conjurer's Jottings",
        "steps": (
            "Complete Spellbound successfully: give Trysha at least three "
            "genuine grimoires, restrain her during the magical outburst "
            "without killing her, return the next day, then speak to Trysha."
        ),
    },
    "maelstrom": {
        "vocation": "Sorcerer",
        "npc": "Myrddin",
        "location": "Myrddin's Home, Checkpoint Rest Town",
        "tome": "Myrddin's Chronicle",
        "steps": (
            "Wear formal raiment to enter, start The Sorcerer's Appraisal, "
            "and give Myrddin at least three requested grimoires. Forgeries "
            "are accepted, preserving the genuine books for Spellbound. If "
            "he withholds the tome, raise his affinity, rest, and return."
        ),
    },
    "dragon's delusion": {
        "vocation": "Trickster",
        "npc": "Luz",
        "location": "Reverent Shrine, Battahl",
        "tome": "Theurgist's Rite",
        "steps": (
            "Speak to Luz's illusion inside the shrine to unlock Trickster. "
            "Then climb the ladder on the shrine's left side, walk around to "
            "the front of the roof, and speak to the real Luz."
        ),
    },
    "wild furie": {
        "vocation": "Mystic Spearhand",
        "npc": "Sigurd",
        "location": "Dragonsbreath Tower; later Coastal Hut, Harve Village",
        "tome": "Paladin's Enigmata",
        "steps": (
            "Meet Sigurd, defeat the Lesser Dragon with him at Dragonsbreath "
            "Tower, then speak to him. If he withholds the tome, find him at "
            "the Coastal Hut, raise his affinity, rest, and return."
        ),
    },
    "martyr's bolt": {
        "vocation": "Magick Archer",
        "npc": "Cliodhna",
        "location": "Windwalker's Home, Agamen Volcanic Island",
        "tome": "Spellbow's Paradox",
        "steps": (
            "Complete Put a Spring in Thy Step by escorting Gautstafr to "
            "Geyser Hamlet, then speak to Cliodhna again. If she withholds "
            "the tome, raise her affinity and return."
        ),
    },
    "rearmament": {
        "vocation": "Warfarer",
        "npc": "Lamond",
        "location": "Geyser Hamlet hot spring, Agamen Volcanic Island",
        "tome": "Grandmaster's Path",
        "steps": (
            "Complete The Sotted Sage by giving Lamond three Newt Liqueur, "
            "then keep speaking to him after the Warfarer vocation unlocks."
        ),
    },
}


_INTERNAL_REF_RE = re.compile(r"<\s*REF\b[^>]*>", re.IGNORECASE)
_DISPLAY_ICON_RE = re.compile(r"<\s*ICON\b[^>]*>", re.IGNORECASE)
_DISPLAY_COLOR_RE = re.compile(r"</?\s*COLOR(?:\s+[^>]*)?>", re.IGNORECASE)
_REJECTED_TEXT_RE = re.compile(r"#\s*Rejected\s*#", re.IGNORECASE)
_INTERNAL_JOB_KEY = re.compile(r"job\d+", re.IGNORECASE)
_INTERNAL_NUMBERED_KEY = re.compile(r"[a-z]+\d+", re.IGNORECASE)
_INTERNAL_KEY_PART = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_INTERNAL_KEY_SUFFIX = re.compile(r"[a-z0-9_]+", re.IGNORECASE)


def _is_internal_text_key(value: str) -> bool:
    head, _, suffix = value.partition("_")
    if not _INTERNAL_KEY_SUFFIX.fullmatch(suffix):
        return False
    if _INTERNAL_JOB_KEY.fullmatch(head):
        return True
    if head.casefold() == "mes":
        part, _, rest = suffix.partition("_")
        if rest and _INTERNAL_KEY_PART.fullmatch(part):
            return True
    # A numbered prefix needs two nonempty suffix sections. The allowed
    # characters in each section already include underscores.
    return bool(_INTERNAL_NUMBERED_KEY.fullmatch(head) and "_" in suffix[1:-1])


_INTERNAL_LABELS = {"area", "map_marker", "placement"}
_UNRESOLVED_LABEL_RE = re.compile(
    r"^[?\uff1f]+(?:\s+schedule)?$", re.IGNORECASE,
)


def _public_text(value):
    """Return only player-facing text from localized DD2 catalog values."""
    if isinstance(value, dict):
        value = value.get("en") or ""
    text_value = " ".join(
        str(value or "").replace("\r", " ").replace("\n", " ").split()
    )
    if _INTERNAL_REF_RE.search(text_value):
        return ""
    text_value = " ".join(_DISPLAY_ICON_RE.sub("", text_value).split())
    text_value = " ".join(_DISPLAY_COLOR_RE.sub("", text_value).split())
    if _REJECTED_TEXT_RE.search(text_value):
        return ""
    if _is_internal_text_key(text_value):
        return ""
    if text_value.casefold() in _INTERNAL_LABELS:
        return ""
    if _UNRESOLVED_LABEL_RE.fullmatch(text_value):
        return ""
    return text_value


def _clean_public_content(value):
    if isinstance(value, dict):
        return {
            key: item if key == "key" else _clean_public_content(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_clean_public_content(item) for item in value]
    if isinstance(value, str):
        return _public_text(value)
    return value


def _text(value):
    return _public_text(value)


def _skill_name(payload, label=""):
    return _public_text(label or (payload.get("name") or {}).get("en"))


def dd2_skill_is_public(payload, label=""):
    """Exclude authority records explicitly rejected for player display."""
    return _skill_name(payload, label).casefold() not in _REJECTED_SKILL_NAMES


def dd2_skill_is_maister(payload, label=""):
    """Identify tome-taught Maister skills from the supplied item authority."""
    return bool(dd2_maister_skill_guide(payload, label))


def dd2_maister_skill_guide(payload, label=""):
    """Return the player-facing unlock guide for a base-game Maister skill."""
    return _MAISTER_SKILL_GUIDES.get(
        _skill_name(payload, label).casefold(), {}
    ).copy()


def dd2_skill_is_compatible(payload, vocation_id, label=""):
    """Apply DD2 vocation ownership plus Warfarer's inherited-skill rules."""
    try:
        vocation_id = int(vocation_id)
    except (TypeError, ValueError):
        return False
    if not dd2_skill_is_public(payload, label):
        return False
    expected = f"dd2:vocation:{vocation_id}"
    refs = payload.get("vocation_refs") or payload.get("relations") or []
    if expected in {str(row.get("entity_id")) for row in refs}:
        return True
    if vocation_id != WARFARER_JOB_ID:
        return False
    return (
        str(payload.get("skill_family") or "") in {"custom", "core"}
        and not dd2_skill_is_maister(payload, label)
    )


def _quest_guide(log_entries):
    """Turn game log strings into a player-readable objective list."""
    objectives = {}
    completion_notes = []
    summary = ""
    for entry in log_entries:
        key = str(entry.get("key") or "").lower()
        text = _text(entry.get("en"))
        if not text:
            continue
        if "_log_summary" in key and not summary:
            summary = text
        elif "_log_task_" in key:
            suffix = key.rsplit("_log_task_", 1)[1]
            objective_id = suffix.removesuffix("_detail")
            objective = objectives.setdefault(objective_id, {
                "title": "", "detail": "",
            })
            objective["detail" if suffix.endswith("_detail") else "title"] = text
        elif "_log_report_" in key and key.endswith("_detail"):
            completion_notes.append(text)
    return {
        "summary": summary,
        "objectives": [
            value for _key, value in sorted(objectives.items())
            if value["title"] or value["detail"]
        ],
        "completion_notes": completion_notes,
    }


_DD2_STATUS_LABELS = {
    "Sleep": "Sleep", "FireSpread": "Burning", "OilSpread": "Tarred",
    "Wet": "Drenched", "Oil": "Tarred", "Frostbite": "Frostbite",
    "Freeze": "Frozen", "Faint": "Unconscious", "Electric": "Shocked",
    "VirulentPoison": "Blighted", "Stone": "Petrification",
    "WetElectric": "Drenched shock", "Silence": "Silence", "Blind": "Blindness",
}


def _dd2_enemy_page(payload):
    """Project combat authority fields into a compact player-facing guide."""
    family_variants = payload.get("combat_variants") or []
    exact_variant_selected = bool(payload.get("selected_variant_id"))
    modes = payload.get("combat_modes") or []
    if payload.get("family_id"):
        modes = [payload.get("default_combat") or {}]
    normal = next(
        (row for row in modes if row.get("mode") == "normal"),
        modes[0] if modes else {},
    )
    stats = normal.get("combat_stats") or {}
    vitality = normal.get("vitality") or {}
    weakness_data = normal.get("weaknesses") or {}
    weak = (weakness_data.get("weaknesses") or {}).get("elements") or []
    resistant = (weakness_data.get("resistances") or {}).get("elements") or []

    status_data = normal.get("status_buildup") or {}
    status_inputs = status_data.get("status_matchup_inputs") or []
    if not status_inputs:
        status_profile = payload.get("status_profile") or {}
        if payload.get("family_id"):
            status_profile = {
                "combat_modes": [payload.get("default_status") or {}],
            }
        status_mode = next(
            (
                row for row in status_profile.get("combat_modes") or []
                if row.get("mode") == "normal"
            ),
            {},
        )
        status_inputs = status_mode.get("status_matchup_inputs") or []
    status_map = {}
    for row in status_inputs:
        name = _DD2_STATUS_LABELS.get(str(row.get("status_name") or ""))
        thresholds = [
            entry.get("threshold")
            for entry in row.get("buildup_endurance") or []
            if entry.get("enabled") and isinstance(entry.get("threshold"), (int, float))
            and 0 < entry["threshold"] < 99999
        ]
        if name and thresholds:
            threshold = min(thresholds)
            current = status_map.get(name.casefold())
            if not current or threshold < current["threshold"]:
                status_map[name.casefold()] = {
                    "name": name,
                    "threshold": threshold,
                    # A threshold of 1 is an application-triggered DD2 state,
                    # not an ordinary buildup resistance value.
                    "trigger_label": (
                        "Triggers on application"
                        if threshold == 1 else f"{threshold:g} buildup"
                    ),
                    "triggers_on_application": threshold == 1,
                }
                if threshold == 1:
                    status_map[name.casefold()]["mechanic_note"] = (
                        "Can occur when its required condition is applied; "
                        "this is not a comparable buildup threshold."
                    )
    status_reactions = sorted(
        (row for row in status_map.values() if row["triggers_on_application"]),
        key=lambda row: row["name"],
    )
    comparable_statuses = sorted(
        (row for row in status_map.values() if not row["triggers_on_application"]),
        key=lambda row: (row["threshold"], row["name"]),
    )
    statuses = sorted(
        status_map.values(), key=lambda row: (row["threshold"], row["name"]),
    )

    locations_data = payload.get("locations") or {}
    areas = []
    location_details = []
    seen_areas = set()
    if isinstance(locations_data, list):
        for row in locations_data:
            name = _public_text(row.get("name"))
            if name and name.casefold() not in seen_areas:
                seen_areas.add(name.casefold())
                areas.append(name)
                attributed = row.get("variant_entity_ids") or []
                location_details.append({
                    "name": name,
                    "variant_count": len(attributed),
                    "variant_scope": (
                        "Selected variant" if exact_variant_selected
                        else "All variants" if len(attributed) == payload.get("variant_count")
                        else f"{len(attributed)} variant{'s' if len(attributed) != 1 else ''}"
                    ),
                })
        locations_data = {}
    for row in locations_data.get("player_facing_areas") or []:
        name = _public_text(row.get("name"))
        if name and name.casefold() not in seen_areas:
            seen_areas.add(name.casefold())
            areas.append(name)
    for row in locations_data.get("quest_locations") or []:
        name = _public_text(row.get("name"))
        if name and name.casefold() not in seen_areas:
            seen_areas.add(name.casefold())
            areas.append(name)
    dynamic_route = _public_text(
        (locations_data.get("dynamic_encounter") or {}).get(
            "player_facing_route"
        )
    )
    if dynamic_route and dynamic_route.casefold() not in seen_areas:
        seen_areas.add(dynamic_route.casefold())
        areas.append(dynamic_route)

    drop_map = {}
    family_drops = payload.get("drops") if isinstance(payload.get("drops"), list) else None
    for row in family_drops or (payload.get("acquisition") or {}).get("drops") or []:
        name = _public_text(row.get("item_name"))
        if not name:
            continue
        drop = row.get("drop") or {}
        rate = drop.get("rate") if isinstance(drop.get("rate"), (int, float)) else None
        quantity = drop.get("quantity") if isinstance(drop.get("quantity"), int) else None
        attributed = row.get("variant_entity_ids") or []
        key = (
            name.casefold(), quantity, rate,
            tuple(sorted(str(value) for value in attributed)),
        ) if family_drops is not None else name.casefold()
        current = drop_map.get(key)
        if family_drops is not None or not current or (rate or -1) > (current.get("rate") or -1):
            drop_map[key] = {
                "name": name, "rate": rate, "quantity": quantity,
                "variant_count": len(attributed),
                "variant_scope": (
                    "Selected variant" if exact_variant_selected
                    else "All variants" if len(attributed) == payload.get("variant_count")
                    else f"{len(attributed)} variant{'s' if len(attributed) != 1 else ''}"
                ) if family_drops is not None else "",
            }

    regions = []
    for row in vitality.get("regions") or []:
        # A numeric runtime region index is not an anatomical name.  Only put
        # a body region in the player guide when the authority actually names
        # it (for example Head, Wing, or Tail).
        label = _public_text(
            row.get("region_name") or row.get("body_part_name")
            or row.get("name") or row.get("label")
        )
        hp = row.get("max_hp")
        if label and isinstance(hp, (int, float)) and hp > 0:
            regions.append({"label": label, "hp": hp})

    has_data = bool(stats or vitality or weak or resistant or statuses or areas or drop_map)
    if not has_data:
        return {}
    elemental_matchups = [
        {"name": str(value).replace("_", " ").title(), "result": "weak"}
        for value in weak
    ] + [
        {"name": str(value).replace("_", " ").title(), "result": "resists"}
        for value in resistant if value not in weak
    ]
    combat_modes = []
    for row in modes:
        mode = str(row.get("mode") or "").strip()
        if not mode or mode in {item["value"] for item in combat_modes}:
            continue
        combat_modes.append({
            "value": mode,
            "label": "Hard Mode" if mode == "hardmode" else mode.replace("_", " ").title(),
        })
    readiness = payload.get("matchup_readiness") or payload.get("readiness") or {}
    acquisition = payload.get("acquisition") or {}
    drop_availability = payload.get("drop_availability") or {}
    if (
        not drop_availability
        and acquisition.get("drop_table_status")
        == "verified_no_direct_enemy_drop_table_record"
    ):
        drop_availability = {
            "status": acquisition["drop_table_status"],
            "display": (
                "The audited game data has no direct corpse-drop table for "
                "this exact encounter. Rewards from other variants, quests, "
                "events, and scripted objectives are shown separately when "
                "an exact link exists."
            ),
        }
    health_summary = payload.get("health_summary") or {}
    selected_variant_id = (
        payload.get("selected_variant_id")
        or payload.get("representative_variant_id")
    )
    variant_options = []
    for index, variant in enumerate(family_variants, 1):
        variant_normal = variant.get("normal") or {}
        variant_stats = variant_normal.get("combat_stats") or {}
        variant_hp = (variant_normal.get("vitality") or {}).get("hp")
        variant_options.append({
            "id": stable_route_key(variant.get("entity_id")),
            "label": (
                f"Variant {index} · {variant_hp:,.0f} HP · "
                f"{variant_stats.get('defense', 0):,.0f} physical / "
                f"{variant_stats.get('magick_defense', 0):,.0f} magick defense"
            ),
            "selected": variant.get("entity_id") == selected_variant_id,
        })
    return {
        "hp": vitality.get("hp"),
        "health_gauges": vitality.get("health_gauge_count"),
        "body_regions": vitality.get("body_region_count"),
        "physical_attack": stats.get("attack"),
        "magick_attack": stats.get("magick_attack"),
        "physical_defense": stats.get("defense"),
        "magick_defense": stats.get("magick_defense"),
        "stagger_power": stats.get("reaction_attack"),
        "stamina_damage": stats.get("stamina_attack"),
        "weaknesses": [str(value).replace("_", " ").title() for value in weak],
        "resistances": [str(value).replace("_", " ").title() for value in resistant],
        "hp_data_available": bool(readiness.get("hp")) or vitality.get("hp") is not None,
        "defense_data_available": bool(readiness.get("defenses")) or bool(stats),
        "status_data_available": bool(status_inputs),
        "elemental_data_available": bool(readiness.get("element_masks")) or bool(weakness_data),
        "location_data_available": bool(locations_data),
        "elemental_matchups": elemental_matchups,
        "combat_modes": combat_modes,
        "statuses": statuses,
        "comparable_statuses": comparable_statuses,
        "status_reactions": status_reactions,
        "easiest_status": min(
            comparable_statuses, key=lambda row: row["threshold"], default=None,
        ),
        "regions": regions,
        "locations": areas,
        "location_details": location_details,
        "drops": sorted(drop_map.values(), key=lambda row: row["name"].casefold()),
        "health_min": health_summary.get("minimum"),
        "health_max": health_summary.get("maximum"),
        "health_varies": bool(health_summary.get("varies_by_variant")),
        "variant_count": payload.get("variant_count") or len(family_variants),
        "variant_options": variant_options,
        "selected_variant_id": selected_variant_id,
        "selected_variant_token": (
            stable_route_key(selected_variant_id) if selected_variant_id else ""
        ),
        "selected_variant_label": payload.get("selected_variant_label"),
        "exact_variant_selected": exact_variant_selected,
        "status_scope_audited": bool(readiness.get("status_scope_audited")),
        "drop_scope_audited": bool(
            readiness.get("drop_scope_audited")
            or readiness.get("drop_coverage_audited")
            or acquisition.get("coverage_complete")
        ),
        "drop_availability": drop_availability,
    }


def select_enemy_family_variant(payload, variant_id=None):
    """Select one exact family variant without exposing internal identifiers."""
    if not payload.get("family_id"):
        return payload
    variants = payload.get("combat_variants") or []
    requested = str(variant_id or "")
    selected = next((
        row for row in variants
        if row.get("entity_id") == requested
        or stable_route_key(row.get("entity_id")) == requested
    ), None)
    if selected is None:
        representative = payload.get("representative_variant_id")
        selected = next(
            (row for row in variants if row.get("entity_id") == representative),
            variants[0] if variants else None,
        )
    if selected is None:
        return payload
    selected_id = selected.get("entity_id")
    value = dict(payload)
    value["default_combat"] = selected.get("normal") or {}
    value["default_status"] = selected.get("status") or {}
    value["selected_variant_id"] = selected_id
    value["selected_variant_label"] = "Selected variant"
    value["locations"] = [
        row for row in payload.get("locations") or []
        if selected_id in (row.get("variant_entity_ids") or [])
    ]
    value["drops"] = [
        row for row in payload.get("drops") or []
        if selected_id in (row.get("variant_entity_ids") or [])
    ]
    return value


def present_dd2_entity(value, reveal=False):
    entity_type = value.get("entity_type")
    source_label = value.get("canonical_label") or value.get("label")
    source_is_public_displayable = bool(_public_text(source_label))
    original_label = value.get("label") or value.get("canonical_label")
    public_label = _public_text(original_label)
    value["is_public_displayable"] = (
        source_is_public_displayable and bool(public_label)
    )
    value["label"] = public_label or (
        f"{str(value.get('entity_type') or 'Database').replace('_', ' ').title()} record"
    )
    value["canonical_label"] = _public_text(value.get("canonical_label"))
    value["safe_label"] = _public_text(value.get("safe_label"))
    payload = _clean_public_content(dict(value.get("payload") or {}))
    if value.get("entity_type") == "merchant":
        merchant = dict(payload.get("merchant") or {})
        inventory = merchant.get("inventory") or payload.get("inventory") or []
        presented_inventory = []
        for stock in inventory:
            stock = dict(stock)
            initial_stock = stock.get("initial_stock")
            restock_quantity = stock.get("restock_quantity")
            restock_days = stock.get("restock_days")
            if stock.get("unlimited_stock"):
                stock["availability_label"] = "Unlimited"
                stock["restock_label"] = "Always available"
            else:
                stock["availability_label"] = (
                    f"Maximum {initial_stock}"
                    if isinstance(initial_stock, int) else "Limited stock"
                )
                if (
                    isinstance(restock_quantity, int) and restock_quantity > 0
                    and isinstance(restock_days, int) and restock_days > 0
                ):
                    if restock_days == 1:
                        stock["restock_label"] = (
                            f"Up to {restock_quantity} return after "
                            "1 in-game day"
                        )
                    else:
                        stock["restock_label"] = (
                            f"Up to {restock_quantity} return after "
                            f"{restock_days} in-game days"
                        )
                else:
                    stock["restock_label"] = "Does not regularly restock"
            quest_id = stock.get("quest_id")
            quest_label = _text(stock.get("quest_label"))
            if quest_id == 11040:
                stock["requirement_label"] = "Enter the Unmoored World"
            elif quest_label:
                stock["requirement_label"] = f"Complete {quest_label}"
            elif stock.get("quest_ref"):
                stock["requirement_label"] = "Story progress required"
            else:
                stock["requirement_label"] = "Available immediately"
            presented_inventory.append(stock)
        merchant["inventory"] = presented_inventory
        payload["merchant"] = merchant
        payload["inventory"] = presented_inventory
    value["payload"] = payload
    value["description"] = _text(payload.get("description"))
    value["kind"] = str(payload.get("kind") or value.get("entity_type") or "")
    value["content_attribution"] = payload.get("content_attribution") or {}
    value["game_item_id"] = payload.get("game_item_id")
    value["weight_kg"] = payload.get("weight_kg")
    value["buy_price"] = payload.get("buy_price")
    value["sell_price"] = payload.get("sell_price")
    value["combat"] = payload.get("combat") or {}
    value["defenses"] = payload.get("defenses") or {}
    value["resistances"] = payload.get("resistances") or {}
    value["nonzero_defenses"] = {
        key: amount for key, amount in value["defenses"].items()
        if isinstance(amount, (int, float)) and amount != 0
    }
    value["nonzero_resistances"] = {
        key: amount for key, amount in value["resistances"].items()
        if isinstance(amount, (int, float)) and amount != 0
    }
    value["enhancement_steps"] = payload.get("steps") or []
    value["publication_status"] = payload.get("publication_status") or "publishable"
    value["structured_detail"] = value.get("entity_type") in {
        "quest", "quest_reward", "npc", "npc_schedule", "affinity",
        "affinity_action", "pawn_badge", "merchant", "tutorial", "loading_tip",
        "pawn_inclination", "pawn_specialization",
    }
    value["quest"] = payload.get("quest") or (payload if entity_type == "quest" else {})
    value["quest_log"] = payload.get("log_entries") or []
    value["quest_guide"] = _quest_guide(value["quest_log"])
    if entity_type == "quest":
        description = value["description"]
        label = value["label"]
        if value["quest_guide"]["summary"] and (
            not description or description.casefold() == label.casefold()
        ):
            value["description"] = value["quest_guide"]["summary"]
        elif description and description.casefold() == label.casefold():
            value["description"] = ""
        value["quest_id"] = payload.get("quest_id")
        value["quest_predecessor_refs"] = payload.get("predecessor_refs") or []
    value["quest_reward"] = payload.get("quest_reward") or {}
    value["schedule"] = payload.get("schedule") or {}
    value["affinity"] = payload.get("affinity") or {}
    value["badge"] = payload.get("badge") or {}
    value["merchant"] = payload.get("merchant") or {}
    value["tutorial"] = payload.get("tutorial") or {}
    value["loading_tip"] = payload.get("loading_tip") or {}
    value["pawn_inclination"] = payload.get("pawn_inclination") or {}
    value["pawn_specialization"] = payload.get("pawn_specialization") or {}
    value["enemy_page"] = (
        _dd2_enemy_page(payload)
        if value.get("entity_type") in {"enemy", "boss"} else {}
    )
    return value


DD2_ADAPTER = register_wiki_adapter(WikiGameAdapter(
    game_id=GAME_ID,
    display_name="Dragon's Dogma 2",
    route_slug="dragons-dogma-2",
    theme="dd2",
    entity_types=ENTITY_TYPES,
    builder_slots=BUILDER_SLOTS,
    presenter=present_dd2_entity,
))


def _active_entity_rows(entity_types, *, public_only=True):
    release = active_release(GAME_ID)
    if not release:
        return release, []
    placeholders = ",".join(f":type_{index}" for index, _ in enumerate(entity_types))
    params = {"release_id": release["id"]}
    params.update({f"type_{index}": value for index, value in enumerate(entity_types)})
    with get_db_session() as db:
        public_filter = "AND is_public=1" if public_only else ""
        rows = db.execute(text(f"""
            SELECT stable_id, entity_type, canonical_label, safe_label,
                   content_scope, icon_stable_id, spoiler_hidden, route_key,
                   payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id {public_filter}
              AND entity_type IN ({placeholders})
            ORDER BY canonical_label, stable_id
        """), params).mappings().all()
    values = []
    for row in rows:
        item = dict(row)
        try:
            item["payload"] = json.loads(item.pop("payload_json"))
        except (TypeError, ValueError, json.JSONDecodeError):
            item["payload"] = {}
        public_label = _public_text(item.get("canonical_label"))
        if not public_label:
            continue
        item["canonical_label"] = public_label
        item["safe_label"] = _public_text(item.get("safe_label")) or public_label
        item["payload"] = _clean_public_content(item["payload"])
        values.append(item)
    return release, values


def builder_catalog(reveal=False):
    release, rows = _active_entity_rows((
        "vocation", "weapon", "armor", "ring", "skill", "augment",
        "enhancement", "boss", "pawn_inclination", "pawn_specialization",
    ))
    if not release:
        return None
    grouped = {key: [] for key in (
        "vocations", "weapons", "armor", "rings", "skills", "augments",
        "enhancements", "bosses", "pawn_inclinations", "pawn_specializations",
    )}
    groups = {
        "vocation": "vocations", "weapon": "weapons", "armor": "armor",
        "ring": "rings", "skill": "skills", "augment": "augments",
        "enhancement": "enhancements", "boss": "bosses",
        "pawn_inclination": "pawn_inclinations",
        "pawn_specialization": "pawn_specializations",
    }
    for row in rows:
        payload = row["payload"]
        if (
            row["entity_type"] in {"weapon", "armor", "ring"}
            and payload.get("content_scope") == "preloaded_end_catalog_unconfirmed"
        ):
            # Runtime archives contain future/internal catalog stubs beside
            # equipment a player can actually obtain. Keep those records in
            # the database, but do not offer unconfirmed gear in a build tool.
            continue
        if (
            row["entity_type"] == "skill"
            and not dd2_skill_is_public(payload, row["canonical_label"])
        ):
            continue
        hidden = bool(row["spoiler_hidden"]) and not reveal
        # Concealed records stay out of selection controls entirely. A safe
        # label alone is not sufficient here because slot, mask, and stat
        # metadata can identify an otherwise hidden record.
        if hidden:
            continue
        catalog_row = {
            "id": row["stable_id"],
            "route_key": row["route_key"],
            "name": row["canonical_label"],
            "icon": payload.get("icon") or payload.get("icon_ref"),
            "game_item_id": payload.get("game_item_id"),
            "description": _text(payload.get("description")),
            "level": payload.get("level"),
            "weight_kg": payload.get("weight_kg"),
            "vocation_mask": payload.get("vocation_mask"),
            "equipment_slot_id": payload.get("equipment_slot_id"),
            "kind": payload.get("kind") or row["entity_type"],
            "skill_family": payload.get("skill_family"),
            "unlock_rank": payload.get("unlock_rank"),
            "pawn_eligible": payload.get("pawn_eligible"),
            "vocation_refs": payload.get("vocation_refs") or [],
            "is_maister_skill": (
                dd2_skill_is_maister(payload, row["canonical_label"])
                if row["entity_type"] == "skill" else False
            ),
            "warfarer_compatible": (
                dd2_skill_is_compatible(
                    payload, WARFARER_JOB_ID, row["canonical_label"],
                ) if row["entity_type"] == "skill" else False
            ),
            "enhancement_profile_id": payload.get("enhancement_profile_id"),
            "equipment": payload.get("equipment") or {},
            "combat": {
                key: (payload.get("combat") or {}).get(key)
                for key in (
                    "physical_attack", "magick_attack", "knockdown_power",
                    "knockdown_guard",
                )
                if (payload.get("combat") or {}).get(key) is not None
            },
            "defenses": {
                key: value
                for key, value in (
                    ("physical_defense", (payload.get("defenses") or {}).get(
                        "physical_defense", (payload.get("defenses") or {}).get("physical"),
                    )),
                    ("magick_defense", (payload.get("defenses") or {}).get(
                        "magick_defense", (payload.get("defenses") or {}).get("magick"),
                    )),
                )
                if value is not None
            },
            "steps": payload.get("steps") or [],
        }
        if row["entity_type"] == "vocation":
            try:
                job_id = int(str(row["stable_id"]).rsplit(":", 1)[-1])
            except (TypeError, ValueError):
                job_id = 0
            icon_index = _VOCATION_ICON_INDEX.get(job_id)
            if icon_index is None:
                catalog_row["icon"] = None
            else:
                icon = dict(catalog_row.get("icon") or {})
                icon["sprite_id"] = f"dd2:icon:vocation:job_{icon_index}"
                catalog_row["icon"] = icon
        if row["entity_type"] in {"pawn_inclination", "pawn_specialization"}:
            catalog_row = {
                "id": row["stable_id"],
                "route_key": row["route_key"],
                "name": row["canonical_label"],
                "description": _text(payload.get("description")),
            }
        if row["entity_type"] == "boss":
            fight = _dd2_enemy_page(payload)
            catalog_row = {
                "id": row["stable_id"],
                "route_key": row["route_key"],
                "name": row["canonical_label"],
                "hp": fight.get("hp"),
                "physical_defense": fight.get("physical_defense"),
                "magick_defense": fight.get("magick_defense"),
                "locations": list(fight.get("locations") or []),
            }
        # The full enhancement records include material icons, source metadata,
        # and every stat delta. The planner only needs the valid rank/style
        # pairs; keeping the full records here made the initial page about 10 MB.
        if row["entity_type"] == "enhancement":
            catalog_row = {
                "id": row["stable_id"],
                "name": row["canonical_label"],
                "steps": [
                    {
                        "rank": step.get("rank"),
                        "style_id": step.get("style_id"),
                        "style_name": step.get("style_name"),
                        "stat_deltas": {
                            key: (step.get("stat_deltas") or {}).get(key)
                            for key in (
                                "physical_attack", "magick_attack",
                                "physical_defense", "magick_defense",
                                "knockdown_power", "knockdown_guard",
                                "stagger_power", "stagger_guard",
                            )
                            if (step.get("stat_deltas") or {}).get(key)
                        },
                    }
                    for step in payload.get("steps") or []
                ],
            }
        grouped[groups[row["entity_type"]]].append(catalog_row)

    vocation_names = {
        int(str(row.get("id") or "0").rsplit(":", 1)[-1]): row.get("name")
        for row in grouped["vocations"]
        if str(row.get("id") or "").rsplit(":", 1)[-1].isdigit()
    }
    for group in ("weapons", "armor", "rings"):
        for item in grouped[group]:
            mask = int(item.get("vocation_mask") or 0)
            item["allowed_vocations"] = [
                name for job_id, name in sorted(vocation_names.items())
                if mask == 0 or job_id == WARFARER_JOB_ID or mask & (1 << job_id)
            ]
            item["requirement_label"] = (
                "Any vocation" if mask == 0
                else ", ".join(item["allowed_vocations"]) or "Vocation restricted"
            )
    # Merged runtime catalogs include base records, derived runtime copies, and
    # DLC/stat tiers with the same player-facing identity. The planner exposes
    # one usable item and its verified enhancement path, rather than pretending
    # every internal ID is a separate weapon or armor piece. Alias IDs remain
    # accepted so old saved builds continue to load.
    for group in ("weapons", "armor", "rings"):
        families = {}
        for row in grouped[group]:
            key = (
                str(row.get("name") or "").strip().casefold(),
                row.get("kind"), row.get("equipment_slot_id"),
            )
            families.setdefault(key, []).append(row)
        unique = []
        for variants in families.values():
            variants.sort(key=lambda item: (
                not bool(item.get("enhancement_profile_id")),
                int(item.get("game_item_id") or 2 ** 31),
                str(item.get("id") or ""),
            ))
            chosen = dict(variants[0])
            chosen["catalog_ids"] = [item["id"] for item in variants]
            combined_mask = 0
            for item in variants:
                combined_mask |= int(item.get("vocation_mask") or 0)
            chosen["vocation_mask"] = combined_mask
            chosen["allowed_vocations"] = [
                name for job_id, name in sorted(vocation_names.items())
                if combined_mask == 0
                or job_id == WARFARER_JOB_ID
                or combined_mask & (1 << job_id)
            ]
            chosen["requirement_label"] = (
                "Any vocation" if combined_mask == 0
                else ", ".join(chosen["allowed_vocations"])
                or "Vocation restricted"
            )
            unique.append(chosen)
        grouped[group] = sorted(unique, key=lambda item: item["name"].casefold())

    skill_families = {}
    for row in grouped["skills"]:
        key = (
            str(row.get("name") or "").strip().casefold(),
            str(row.get("skill_family") or ""),
        )
        skill_families.setdefault(key, []).append(row)
    unique_skills = []
    for variants in skill_families.values():
        variants.sort(key=lambda item: (
            int((item.get("unlock_rank") or 999999999) > 20),
            int(item.get("unlock_rank") or 999999999),
            str(item.get("id") or ""),
        ))
        chosen = dict(variants[0])
        chosen["catalog_ids"] = [item["id"] for item in variants]
        refs = []
        seen_refs = set()
        for variant in variants:
            for ref in variant.get("vocation_refs") or []:
                ref_id = str(ref.get("entity_id") or "")
                if not ref_id or ref_id in seen_refs:
                    continue
                seen_refs.add(ref_id)
                refs.append(ref)
        chosen["vocation_refs"] = refs
        try:
            unlock_rank = int(chosen.get("unlock_rank"))
        except (TypeError, ValueError):
            unlock_rank = -1
        chosen["builder_unlock_rank"] = (
            unlock_rank if 0 <= unlock_rank <= 9 else None
        )
        chosen["warfarer_compatible"] = dd2_skill_is_compatible(
            {
                "skill_family": chosen.get("skill_family"),
                "vocation_refs": refs,
            },
            WARFARER_JOB_ID,
            chosen.get("name"),
        )
        unique_skills.append(chosen)
    grouped["skills"] = sorted(
        unique_skills, key=lambda item: item["name"].casefold(),
    )
    for augment in grouped["augments"]:
        try:
            unlock_rank = int(augment.get("unlock_rank"))
        except (TypeError, ValueError):
            unlock_rank = -1
        augment["builder_unlock_rank"] = (
            unlock_rank if 0 <= unlock_rank <= 9 else None
        )

    boss_families = {}
    for boss in grouped["bosses"]:
        boss_families.setdefault(boss["name"].strip().casefold(), []).append(boss)
    grouped["bosses"] = []
    for variants in boss_families.values():
        variants.sort(key=lambda item: (
            int(item.get("hp") or 0),
            int(item.get("physical_defense") or 0),
            ", ".join(item.get("locations") or ()),
            item["id"],
        ))
        name = variants[0]["name"]
        presented = []
        for index, variant in enumerate(variants, 1):
            locations = list(dict.fromkeys(variant.get("locations") or ()))
            parts = []
            if variant.get("hp") is not None:
                parts.append(f"{variant['hp']:,.0f} HP")
            defenses = (variant.get("physical_defense"), variant.get("magick_defense"))
            if defenses[0] is not None and defenses[1] is not None:
                parts.append(f"{defenses[0]:,.0f} physical / {defenses[1]:,.0f} magick defense")
            if locations:
                additional_locations = len(locations) - 1
                parts.append(
                    locations[0]
                    if not additional_locations
                    else (
                        f"{locations[0]} + {additional_locations} other "
                        f"location{'s' if additional_locations != 1 else ''}"
                    )
                )
            presented.append({
                **variant,
                "label": " · ".join(parts) or f"Version {index}",
            })
        grouped["bosses"].append({
            "id": presented[0]["id"],
            "name": name,
            "variants": presented,
        })
    grouped["bosses"].sort(key=lambda item: item["name"].casefold())
    return {
        "schema_version": 1,
        "game_id": GAME_ID,
        "steam_build_id": release["steam_build_id"],
        "release_id": release["release_id"],
        "slots": tuple({"key": key, "label": label} for key, label in BUILDER_SLOTS),
        "enhancement_styles": ENHANCEMENT_STYLE_GUIDE,
        **grouped,
    }


def _catalog_index(catalog):
    result = {}
    for group in (
        "vocations", "weapons", "armor", "rings", "skills", "augments",
        "enhancements", "pawn_inclinations", "pawn_specializations",
    ):
        for row in catalog.get(group) or ():
            result[row["id"]] = (group, row)
            for alias_id in row.get("catalog_ids") or ():
                result[alias_id] = (group, row)
    return result


def _builder_unlock_rank(item):
    """Return a player-facing vocation rank, excluding runtime sentinels."""
    try:
        rank = int(item.get("unlock_rank"))
    except (TypeError, ValueError):
        return None
    return rank if 0 <= rank <= 9 else None


def normalize_build_state(payload):
    """Validate a complete DD2 state against the active build-pinned catalog."""
    if not isinstance(payload, dict):
        raise PublicInputError("The saved build is not valid.")
    planning_scope = str(payload.get("planning_scope") or "").strip().casefold()
    if planning_scope:
        member_keys = {
            "arisen": ("arisen",),
            "arisen_pawn": ("arisen", "main_pawn"),
            "full_party": (
                "arisen", "main_pawn", "hired_pawn_1", "hired_pawn_2",
            ),
        }
        if planning_scope not in member_keys:
            raise PublicInputError("Choose Arisen, Arisen + Pawn, or Full Party planning.")
        raw_members = payload.get("members") or {}
        if not isinstance(raw_members, dict):
            raise PublicInputError("Party members are not valid.")
        unexpected = set(raw_members) - set(member_keys[planning_scope])
        if unexpected:
            raise PublicInputError("One party member does not belong to this plan.")
        members = {}
        for key in member_keys[planning_scope]:
            raw_member = raw_members.get(key) or {}
            if not isinstance(raw_member, dict):
                raise PublicInputError("One party member is not valid.")
            if not raw_member.get("vocation_id"):
                continue
            member = {
                field: value for field, value in raw_member.items()
                if field not in {"planning_scope", "active_member", "members"}
            }
            member["planner_role"] = (
                "arisen" if key == "arisen" else "main_pawn"
            )
            members[key] = normalize_build_state(member)
        active_member = str(payload.get("active_member") or "arisen")
        if active_member not in member_keys[planning_scope]:
            active_member = next(iter(members), "arisen")
        return {
            "schema_version": 3,
            "game_id": GAME_ID,
            "source_release_id": builder_catalog(reveal=True)["release_id"],
            "planning_scope": planning_scope,
            "active_member": active_member,
            "members": members,
        }
    planner_role = str(payload.get("planner_role") or "arisen").strip().casefold()
    if planner_role not in {"arisen", "main_pawn", "party"}:
        raise PublicInputError("Choose Arisen, Main Pawn, or Party planning.")
    catalog = builder_catalog(reveal=True)
    if not catalog:
        raise PublicInputError("The Dragon's Dogma 2 catalog is not active.")
    by_id = _catalog_index(catalog)
    vocation_id = str(payload.get("vocation_id") or "")
    vocation_group, vocation = by_id.get(vocation_id, (None, None))
    if vocation_group != "vocations":
        raise PublicInputError("Choose a valid vocation.")
    if planner_role == "main_pawn" and not vocation.get("pawn_eligible"):
        raise PublicInputError("Choose a vocation available to Pawns.")
    job_id = int((vocation.get("id") or "0").rsplit(":", 1)[-1])
    vocation_bit = 1 << job_id

    vocation_ids = {
        str(row.get("id")): row
        for row in catalog.get("vocations") or ()
        if row.get("id")
    }
    raw_vocation_ranks = payload.get("vocation_ranks")
    has_explicit_vocation_ranks = raw_vocation_ranks is not None
    if raw_vocation_ranks is None:
        raw_vocation_ranks = {}
    if not isinstance(raw_vocation_ranks, dict):
        raise PublicInputError("Vocation ranks are not valid.")
    unexpected_rank_ids = set(map(str, raw_vocation_ranks)) - set(vocation_ids)
    if unexpected_rank_ids:
        raise PublicInputError("One vocation rank does not belong to this game.")
    vocation_ranks = {}
    try:
        for stable_id, value in raw_vocation_ranks.items():
            rank = int(value)
            if rank < 0 or rank > 9:
                raise ValueError
            if (
                planner_role == "main_pawn"
                and rank
                and not vocation_ids[str(stable_id)].get("pawn_eligible")
            ):
                raise PublicInputError("A Pawn cannot progress an Arisen-only vocation.")
            vocation_ranks[str(stable_id)] = rank
    except (TypeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc):
            raise
        raise PublicInputError("Vocation ranks must be between 0 and 9.") from exc
    vocation_ranks.setdefault(vocation_id, 1)
    if vocation_ranks[vocation_id] < 1:
        raise PublicInputError("The active vocation must be at least rank 1.")

    raw_slots = payload.get("slots") or {}
    if not isinstance(raw_slots, dict):
        raise PublicInputError("Equipment slots are not valid.")
    slot_keys = {key for key, _label in BUILDER_SLOTS}
    armor_slot_ids = {"head": 2, "body": 3, "legs": 4, "cloak": 5, "face": 7}
    slots = {}
    for slot, stable_id in raw_slots.items():
        if slot not in slot_keys or not stable_id:
            continue
        group, item = by_id.get(str(stable_id), (None, None))
        expected = "weapons" if "weapon" in slot else "rings" if slot.startswith("ring") else "armor"
        if group != expected:
            raise PublicInputError("One selected item does not fit its equipment slot.")
        if slot in armor_slot_ids and int(item.get("equipment_slot_id") or 0) != armor_slot_ids[slot]:
            raise PublicInputError("One selected armor item does not fit its equipment slot.")
        if slot.startswith("ring") and int(item.get("equipment_slot_id") or 0) != 6:
            raise PublicInputError("One selected ring does not fit its equipment slot.")
        mask = item.get("vocation_mask")
        if mask not in (None, 0) and int(mask) & vocation_bit == 0 and job_id != 10:
            raise PublicInputError("One selected item is incompatible with the vocation.")
        slots[slot] = item["id"]

    def selections(key, expected_group, maximum):
        raw = payload.get(key) or []
        if not isinstance(raw, list) or len(raw) > maximum:
            raise PublicInputError(f"The selected {key.replace('_', ' ')} are not valid.")
        result = []
        for stable_id in raw:
            group, item = by_id.get(str(stable_id), (None, None))
            if group != expected_group:
                raise PublicInputError(f"One selected {key.replace('_', ' ')} entry is invalid.")
            if expected_group == "skills":
                if not dd2_skill_is_compatible(item, job_id, item.get("name")):
                    raise PublicInputError("One selected skill is incompatible with the vocation.")
                required_rank = _builder_unlock_rank(item)
                if required_rank is None:
                    raise PublicInputError("One selected skill has no player vocation-rank unlock.")
                source_ids = [
                    str(ref.get("entity_id") or "")
                    for ref in item.get("vocation_refs") or ()
                ]
                eligible_ids = [
                    source_id for source_id in source_ids
                    if source_id == vocation_id or job_id == WARFARER_JOB_ID
                ] or [vocation_id]
            else:
                required_rank = _builder_unlock_rank(item)
                if required_rank is None:
                    raise PublicInputError("One selected augment has no player vocation-rank unlock.")
                eligible_ids = [
                    str(ref.get("entity_id") or "")
                    for ref in item.get("vocation_refs") or ()
                    if str(ref.get("entity_id") or "") in vocation_ids
                ]
            if not has_explicit_vocation_ranks:
                # Existing saved builds predate per-vocation rank tracking.
                # Preserve only the minimum ranks proven by their selections.
                for source_id in eligible_ids:
                    vocation_ranks[source_id] = max(
                        vocation_ranks.get(source_id, 0), required_rank,
                    )
            if not any(
                vocation_ranks.get(source_id, 0) >= required_rank
                for source_id in eligible_ids
            ):
                noun = "skill" if expected_group == "skills" else "augment"
                raise PublicInputError(
                    f"One selected {noun} is locked by its vocation rank."
                )
            result.append(item["id"])
        return list(dict.fromkeys(result))

    raw_paths = payload.get("enhancements") or {}
    if not isinstance(raw_paths, dict):
        raise PublicInputError("Enhancement selections are not valid.")
    enhancements = {}
    equipped = set(slots.values())
    for item_id, path in raw_paths.items():
        _alias_group, alias_item = by_id.get(str(item_id), (None, None))
        canonical_item_id = alias_item.get("id") if alias_item else str(item_id)
        if canonical_item_id not in equipped or not isinstance(path, list) or len(path) > 4:
            raise PublicInputError("One enhancement path is not valid for this loadout.")
        _group, item = by_id.get(canonical_item_id, (None, None))
        profile_id = item.get("enhancement_profile_id") if item else None
        profile_group, profile = by_id.get(str(profile_id), (None, None))
        if profile_group != "enhancements":
            raise PublicInputError("An enhancement profile is unavailable.")
        valid_steps = {
            (str(step.get("style_id")), int(step.get("rank") or 0))
            for step in profile.get("steps") or []
        }
        normalized_path = []
        for step in path:
            value = (str(step.get("style_id") or ""), int(step.get("rank") or 0))
            if value not in valid_steps:
                raise PublicInputError("An enhancement rank is not valid.")
            normalized_path.append({"style_id": value[0], "rank": value[1]})
        ranks = [row["rank"] for row in normalized_path]
        if ranks not in ([], [1], [1, 2], [1, 2, 3], [1, 2, 3, 4]):
            raise PublicInputError("Enhancement ranks must follow their atomic order.")
        if ranks and ranks[-1] == 4 and normalized_path[-1]["style_id"] != "wyrmfire":
            raise PublicInputError("Rank 4 must use the Wyrmfire step.")
        enhancements[canonical_item_id] = normalized_path

    try:
        level = max(1, min(int(payload.get("level") or 1), 999))
        leveling_vocation_id = int(payload.get("leveling_vocation_id") or job_id)
    except (TypeError, ValueError) as exc:
        raise PublicInputError("The level or growth vocation is invalid.") from exc
    if leveling_vocation_id not in range(1, 11):
        raise PublicInputError("The growth vocation is invalid.")
    pawn_growth_jobs = {
        int(str(row.get("id") or "0").rsplit(":", 1)[-1])
        for row in catalog.get("vocations") or []
        if row.get("pawn_eligible")
    }
    if planner_role == "main_pawn" and leveling_vocation_id not in pawn_growth_jobs:
        raise PublicInputError("Choose a growth vocation available to Pawns.")
    raw_leveling_path = payload.get("leveling_path")
    leveling_path = None
    if raw_leveling_path is not None:
        if not isinstance(raw_leveling_path, list) or len(raw_leveling_path) != level - 1:
            raise PublicInputError("The leveling path must contain one vocation per gained level.")
        try:
            leveling_path = [int(value) for value in raw_leveling_path]
        except (TypeError, ValueError) as exc:
            raise PublicInputError("The leveling path contains an invalid vocation.") from exc
        if any(value not in range(1, 11) for value in leveling_path):
            raise PublicInputError("The leveling path contains an invalid vocation.")
        if planner_role == "main_pawn" and any(
            value not in pawn_growth_jobs for value in leveling_path
        ):
            raise PublicInputError("The leveling path contains a vocation unavailable to Pawns.")

    result = {
        "schema_version": 2,
        "game_id": GAME_ID,
        "source_release_id": catalog["release_id"],
        "planner_role": planner_role,
        "vocation_id": vocation_id,
        "level": level,
        "leveling_vocation_id": leveling_vocation_id,
        "vocation_ranks": vocation_ranks,
        "slots": slots,
        "skills": selections("skills", "skills", 8),
        "augments": selections("augments", "augments", 6),
        "enhancements": enhancements,
    }
    equipped_weapon_slots = [
        key for key in ("primary_weapon", "secondary_weapon")
        if slots.get(key)
    ]
    active_weapon_slot = str(payload.get("active_weapon_slot") or "")
    if active_weapon_slot not in equipped_weapon_slots:
        active_weapon_slot = equipped_weapon_slots[0] if equipped_weapon_slots else ""
    if active_weapon_slot:
        result["active_weapon_slot"] = active_weapon_slot
    if planner_role == "main_pawn":
        inclination_id = str(payload.get("pawn_inclination_id") or "")
        inclination_group, inclination = by_id.get(inclination_id, (None, None))
        if inclination_group != "pawn_inclinations":
            raise PublicInputError("Choose one Pawn inclination.")
        specialization_id = str(payload.get("pawn_specialization_id") or "")
        if specialization_id:
            specialization_group, specialization = by_id.get(
                specialization_id, (None, None),
            )
            if specialization_group != "pawn_specializations":
                raise PublicInputError("Choose a valid Pawn specialization.")
            result["pawn_specialization_id"] = specialization["id"]
        result["pawn_inclination_id"] = inclination["id"]
    if leveling_path is not None:
        result["leveling_path"] = leveling_path
    return result
