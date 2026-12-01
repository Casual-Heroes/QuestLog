"""Authoritative, non-persistent ER/ERR build analysis for Corvus.

The module deliberately consumes the same immutable regulation bundles and
weapon calculator used by QuestLog's builder.  It does not query arbitrary
tables, save builds, infer conditional effects, or ask a model to perform game
math.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re
from urllib.parse import quote, urlencode

from django.http import Http404

from app.questlog_web.er_err_regulation_release import (
    boss_missing_v2_receipt_digest,
)
from app.questlog_web.soulslike_database_release import (
    _boss_affinity_scope,
    _boss_detail_payload,
    _boss_weapon_type_choices,
    _builder_name_key,
    _equipped_stance_moves,
    _err_builder_regulation,
    _err_low_equip_attack_multiplier,
    _public_boss_key,
    _regulation_weapon_ar,
    _regulation_weapon_name_map,
    _saved_build_matchup_context,
    _vanilla_blue_dancer_multiplier,
    _vanilla_builder_regulation,
)


ANALYSIS_SCHEMA = "questlog.build-analysis.v1"
COMPARE_SCHEMA = "questlog.build-compare.v1"
BOSS_MATCHUP_SCHEMA = "questlog.boss-matchup.v1"
BOSS_COMPARE_SCHEMA = "questlog.boss-matchup-compare.v2"
CALCULATOR_VERSION = "er-err-server-1"
SUPPORTED_GAMES = frozenset({"elden_ring", "err"})
STAT_FIELDS = (
    "vigor", "mind", "endurance", "strength", "dexterity",
    "intelligence", "faith", "arcane",
)
WEAPON_SLOTS = ("rh1", "rh2", "rh3", "lh1", "lh2", "lh3")
ARMOR_SLOTS = ("helm", "chest", "gauntlet", "leg")
MAX_SNAPSHOT_BYTES = 64 * 1024


class BuildAnalysisError(ValueError):
    """A bounded, player-correctable analysis request failure."""

    def __init__(self, code, message, *, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def canonical_digest(value):
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _questlog_url(path):
    return f"https://questlog.casual-heroes.com{path}"


def _boss_database_url(game, boss_key, journey_cycle=0, phase=""):
    query = {"game": game, "ng_plus": journey_cycle, "scope": "melee"}
    if phase:
        query["phase"] = phase
    return _questlog_url(
        f"/soulslike/database/bosses/{quote(str(boss_key), safe='')}/?"
        + urlencode(query)
    )


def _weapon_database_url(game, name):
    return _questlog_url(
        f"/soulslike/database/weapons/{quote(str(name), safe='')}/?"
        + urlencode({"game": game})
    )


def _linked_weapon_rows(game, rows):
    linked = []
    for source in rows or []:
        row = deepcopy(source)
        name = row.get("name")
        if name:
            url = _weapon_database_url(game, name)
            row["database_url"] = url
            row["browser_action"] = {
                "action": "open_default_browser",
                "url": url,
                "allowed_host": "questlog.casual-heroes.com",
                "requires_user_action": True,
            }
        linked.append(row)
    return linked


def regulation_for(game):
    if game == "elden_ring":
        return _vanilla_builder_regulation()
    if game == "err":
        return _err_builder_regulation()
    raise BuildAnalysisError("unsupported_game", "Build analysis supports ER and ERR.")


def _number(value, default=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _integer(value, default=0, minimum=None, maximum=None):
    try:
        result = int(value)
    except (TypeError, ValueError):
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _equipment_name(item):
    if isinstance(item, dict):
        return str(item.get("name") or "").strip()
    return str(item or "").strip()


def _modifier_bundle():
    return {
        "statFlat": {},
        "hp": 1.0,
        "fp": 1.0,
        "stamina": 1.0,
        "eqload": 1.0,
        "poiseFlat": 0.0,
        "poiseMult": 1.0,
        "attack": {str(index): 1.0 for index in range(5)},
        "conditional": [],
    }


def _merge_modifiers(target, source, *, source_name=""):
    if not isinstance(source, dict):
        return
    for stat, value in (source.get("statFlat") or {}).items():
        if stat in STAT_FIELDS:
            target["statFlat"][stat] = (
                target["statFlat"].get(stat, 0) + _integer(value)
            )
    for key in ("hp", "fp", "stamina", "eqload", "poiseMult"):
        if source.get(key) is not None:
            target[key] *= _number(source[key], 1.0)
    target["poiseFlat"] += _number(source.get("poiseFlat"), 0.0)
    attacks = source.get("attack") or source.get("attackPve") or {}
    for damage_type, value in attacks.items():
        key = str(damage_type)
        if key in target["attack"]:
            target["attack"][key] *= _number(value, 1.0)
    if source.get("physicalEquipScaling") or source.get("elementalEquipScaling"):
        target["conditional"].append({
            "source": source_name,
            "effect": "equip_weight_attack_scaling",
            "status": "requires_equipped_weight_context",
        })


def _enkindling_modifiers(regulation, equipment):
    result = _modifier_bundle()
    per_slot_attack = {
        slot: {str(index): 1.0 for index in range(5)} for slot in WEAPON_SLOTS
    }
    contract = regulation.get("enkindling") or {}
    affixes = contract.get("affixes") or {}
    rarity_tiers = {
        str(key).casefold(): _integer(value, 0)
        for key, value in (contract.get("rarity_tiers") or {}).items()
    }
    damage_ids = {
        "physical": ("0",), "magic": ("1",), "fire": ("2",),
        "lightning": ("3",), "holy": ("4",),
        "all": ("0", "1", "2", "3", "4"),
    }
    seen = set()
    for slot in WEAPON_SLOTS:
        weapon = (equipment.get("weapons") or {}).get(slot) or {}
        selected = weapon.get("enkindling") or {}
        affix_name = str(selected.get("affix") or "")
        rarity = str(selected.get("rarity") or "common").casefold()
        max_tier = rarity_tiers.get(rarity, 1)
        tiers = affixes.get(affix_name) or {}
        for tier_key, effect in tiers.items():
            tier = _integer(tier_key, 0)
            if tier < 1 or tier > max_tier or not isinstance(effect, dict):
                continue
            effect_type = effect.get("type")
            if effect_type == "damage_mult":
                for damage_type in damage_ids.get(effect.get("damage_type"), ()):
                    per_slot_attack[slot][damage_type] *= _number(
                        effect.get("value"), 1.0,
                    )
            dedupe = (affix_name, tier)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            if effect_type == "stat_flat":
                stat = effect.get("stat")
                if stat in STAT_FIELDS:
                    result["statFlat"][stat] = (
                        result["statFlat"].get(stat, 0)
                        + _integer(effect.get("value"))
                    )
            elif effect_type == "stat_flat_multi":
                for stat, value in (effect.get("stats") or {}).items():
                    if stat in STAT_FIELDS:
                        result["statFlat"][stat] = (
                            result["statFlat"].get(stat, 0) + _integer(value)
                        )
            elif effect_type in {"hp_mult", "fp_mult", "stamina_mult"}:
                result[effect_type[:-5]] *= _number(effect.get("value"), 1.0)
            elif effect_type == "equip_load_mult":
                result["eqload"] *= _number(effect.get("value"), 1.0)
            elif effect_type == "hp_fp_stamina_mult":
                for key in ("hp", "fp", "stamina"):
                    result[key] *= _number(effect.get(key), 1.0)
            elif effect_type == "poise_flat":
                result["poiseFlat"] += _number(effect.get("value"))
            elif effect_type == "poise_and_equip_load":
                result["poiseFlat"] += _number(effect.get("poise"))
                result["eqload"] *= _number(effect.get("equip_load_mult"), 1.0)
            elif effect_type in {"damage_mult_vs_enemy_type", "damage_mult"}:
                result["conditional"].append({
                    "source": f"Enkindling: {affix_name} tier {tier}",
                    "effect": deepcopy(effect),
                    "status": "conditional_not_in_sheet_total",
                })
    return result, per_slot_attack


def _rune_modifiers(regulation, snapshot):
    result = {
        "hp": 1.0, "fp": 1.0, "stamina": 1.0, "eqload": 1.0,
        "statFlat": {},
    }
    contract = regulation.get("binding_rune_calculation_contract") or {}
    runes = contract.get("runes") or {}
    inventory = snapshot.get("rune_inventory") or []
    if isinstance(inventory, str):
        try:
            inventory = json.loads(inventory)
        except (TypeError, ValueError, json.JSONDecodeError):
            inventory = []
    for selected in inventory if isinstance(inventory, list) else []:
        if not isinstance(selected, dict):
            continue
        definition = runes.get(str(selected.get("name") or "")) or {}
        resource = definition.get("resource")
        levels = definition.get("multipliers_by_copies") or []
        copies = _integer(selected.get("copies"), 0, 0, 10)
        if resource in result and levels:
            result[resource] *= _number(levels[min(copies, len(levels) - 1)], 1.0)
        match = re.search(
            r"\+(\d+)\s+(?:\([^)]+\)\s+)?"
            r"(vigor|mind|endurance|strength|dexterity|intelligence|faith|arcane)\s*$",
            str(selected.get("effect") or ""),
            re.IGNORECASE,
        )
        if match and copies:
            stat = match.group(2).casefold()
            result["statFlat"][stat] = (
                result["statFlat"].get(stat, 0)
                + int(match.group(1)) * copies
            )
    return result


def _armor_totals(regulation, equipment):
    rows = []
    weight = 0.0
    poise = 0.0
    defense_factors = {}
    resistances = {}
    modifiers = _modifier_bundle()
    for slot in ARMOR_SLOTS:
        name = _equipment_name((equipment.get("armor") or {}).get(slot))
        if not name:
            continue
        row = (regulation.get("armor") or {}).get(name)
        if not row:
            rows.append({"slot": slot, "name": name, "status": "not_found"})
            continue
        rows.append({"slot": slot, "name": name, "status": "verified"})
        weight += _number(row.get("weight"))
        poise += _number(row.get("poise"))
        for key, value in (row.get("defense") or {}).items():
            percent = max(0.0, min(100.0, _number(value)))
            defense_factors[key] = defense_factors.get(key, 1.0) * (1 - percent / 100)
        for key, value in (row.get("resistances") or {}).items():
            resistances[key] = resistances.get(key, 0) + _integer(value)
        passive = row.get("passive") or {}
        _merge_modifiers(
            modifiers,
            passive.get("sheet_modifiers") or {},
            source_name=name,
        )
        if passive.get("conditional") or passive.get("triggered_modifiers"):
            modifiers["conditional"].append({
                "source": name,
                "effect": passive.get("descriptions") or [],
                "status": "conditional_not_in_sheet_total",
            })
    defense = {
        key: round(100 * (1 - factor), 3)
        for key, factor in defense_factors.items()
    }
    return {
        "items": rows,
        "weight": round(weight, 3),
        "poise": poise,
        "damage_negation_percent": defense,
        "resistances": resistances,
    }, modifiers


def _equipment_weight(regulation, equipment, armor_weight):
    total = armor_weight
    for slot in WEAPON_SLOTS:
        weapon = (equipment.get("weapons") or {}).get(slot) or {}
        name = _equipment_name(weapon)
        affinity = str(weapon.get("affinity") or "Standard")
        variants = (regulation.get("weapons") or {}).get(name) or {}
        variant = variants.get(affinity) or variants.get("Standard")
        if not variant and variants:
            variant = next(iter(variants.values()))
        total += _number((variant or {}).get("weight"))
    for item in (equipment.get("talismans") or []):
        row = (regulation.get("talismans") or {}).get(_equipment_name(item)) or {}
        total += _number(row.get("weight"))
    return round(total, 3)


def _derived_value(curves, key, stat):
    values = curves.get(key) or []
    index = max(0, min(len(values) - 1, _integer(stat, 1))) if values else 0
    return _number(values[index]) if values else 0.0


def _load_class(regulation, snapshot):
    class_id = snapshot.get("class_id")
    classes = regulation.get("classes") or {}
    rows = (
        classes.items()
        if isinstance(classes, dict)
        else ((str(row.get("name") or ""), row) for row in classes)
    )
    for name, row in rows:
        if str(row.get("id") or row.get("regulation_id") or "") == str(class_id or ""):
            return name, row
    class_name = str(snapshot.get("class_name") or "")
    if isinstance(classes, dict):
        return class_name, classes.get(class_name) or {}
    return class_name, next((
        row for row in classes
        if str(row.get("name") or "").casefold() == class_name.casefold()
    ), {})


def _minimum_level(regulation, snapshot, stats):
    _name, selected_class = _load_class(regulation, snapshot)
    class_level = _integer(selected_class.get("level"), 1, 1)
    points = sum(
        max(0, stats[key] - _integer(selected_class.get(key), stats[key], 1))
        for key in STAT_FIELDS
    )
    cap = 200 if regulation.get("game") == "err" else 713
    return min(cap, class_level + points)


def _weapon_results(game, regulation, snapshot, equipment, stats, matchup):
    from app.questlog_web.weapon_status_application import weapon_status_application
    results = {}
    status_totals = {}
    casting = {}
    upgrade_levels = snapshot.get("weapon_upgrade_levels") or {}
    if isinstance(upgrade_levels, str):
        try:
            upgrade_levels = json.loads(upgrade_levels)
        except (TypeError, ValueError, json.JSONDecodeError):
            upgrade_levels = {}
    for slot in WEAPON_SLOTS:
        weapon = (equipment.get("weapons") or {}).get(slot) or {}
        name = _equipment_name(weapon)
        if not name:
            continue
        requested_affinity = str(weapon.get("affinity") or "Standard")
        variants = (regulation.get("weapons") or {}).get(name) or {}
        variant = variants.get(requested_affinity) or variants.get("Standard")
        affinity = requested_affinity if requested_affinity in variants else "Standard"
        if not variant and variants:
            affinity, variant = next(iter(variants.items()))
        if not variant:
            results[slot] = {"name": name, "status": "not_found"}
            continue
        level = weapon.get("upgrade_level", upgrade_levels.get(slot))
        raw = _regulation_weapon_ar(regulation, variant, stats, game, level)
        slot_context = (matchup.get("per_slot") or {}).get(slot) or {}
        multipliers = {
            str(index): _number(
                (slot_context.get("attack") or {}).get(str(index)), 1.0,
            )
            for index in range(5)
        }
        role = str(variant.get("weapon_role") or "")
        for damage_type, value in (
            (matchup.get("role_attack") or {}).get(role) or {}
        ).items():
            if str(damage_type) in multipliers:
                multipliers[str(damage_type)] *= _number(value, 1.0)
        mode = slot_context.get("load_mode")
        if mode in {"add", "max"}:
            weight = _number(variant.get("weight"))
            fixed = _number(slot_context.get("load_fixed"))
            other = _number(slot_context.get("load_other"))
            load = fixed + (max(other, weight) if mode == "max" else weight)
            physical_curve = slot_context.get("physical_curve")
            elemental_curve = slot_context.get("elemental_curve")
            if physical_curve == "vanilla":
                multipliers["0"] *= _vanilla_blue_dancer_multiplier(load)
            elif physical_curve == "err":
                multipliers["0"] *= _err_low_equip_attack_multiplier(load)
            if elemental_curve == "err":
                elemental = _err_low_equip_attack_multiplier(load)
                for index in range(1, 5):
                    multipliers[str(index)] *= elemental
        channels = {}
        for damage_type, value in (raw.get("raw_breakdown") or {}).items():
            flat = _number(
                (slot_context.get("flat_attack") or {}).get(str(damage_type)),
            )
            channels[str(damage_type)] = int(
                (_number(value) + flat)
                * multipliers.get(str(damage_type), 1.0)
                + 0.000000001
            )
        total = sum(channels.values())
        status = dict(raw.get("status_buildup") or {})
        for key, value in (slot_context.get("status_additions") or {}).items():
            status[key] = _integer(status.get(key)) + _integer(value)
        for key, value in (slot_context.get("status_multipliers") or {}).items():
            if key in status:
                status[key] = int(status[key] * _number(value, 1.0) + 0.000000001)
        for key, value in status.items():
            status_totals[key] = max(status_totals.get(key, 0), _integer(value))
        if raw.get("sorcery_scaling") is not None:
            casting[f"{slot}:sorcery"] = raw["sorcery_scaling"]
        if raw.get("incantation_scaling") is not None:
            casting[f"{slot}:incantation"] = raw["incantation_scaling"]
        results[slot] = {
            "name": name,
            "affinity": affinity,
            "upgrade_level": raw.get("upgrade_level"),
            "maximum_upgrade": raw.get("max_upgrade"),
            "ar": total,
            "ar_channels": channels,
            "unmodified_ar": raw.get("ar"),
            "status_buildup": status,
            "status_application": weapon_status_application(game, name, affinity, status),
            "attribute_damage_contributions": raw.get('attribute_damage_contributions') or {},
            "casting_attribute_contributions": raw.get('casting_attribute_contributions') or {},
            "spell_scaling_by_damage_type": raw.get('spell_scaling') or {},
            "sorcery_scaling": raw.get("sorcery_scaling"),
            "incantation_scaling": raw.get("incantation_scaling"),
            "requirements_met": raw.get("requirements_met"),
            "unmet_requirements": raw.get("unmet") or [],
            "attack_multipliers": multipliers,
            "stance_context": {
                "role_multiplier": _number(
                    (matchup.get("role_stance") or {}).get(role), 1.0,
                ),
                "flat_addition": _number(slot_context.get("stance_addition")),
                "status": "requires_attack_selection",
            },
            "regulation_id": variant.get("regulation_id"),
            "status": "verified",
        }
    return results, status_totals, casting


def _matchup_payload(regulation, snapshot, equipment):
    """Translate the saved/local snapshot into the website calculator shape."""

    weapons = {}
    upgrades = snapshot.get("weapon_upgrade_levels") or {}
    if isinstance(upgrades, str):
        try:
            upgrades = json.loads(upgrades)
        except (TypeError, ValueError, json.JSONDecodeError):
            upgrades = {}
    for slot in WEAPON_SLOTS:
        item = deepcopy((equipment.get("weapons") or {}).get(slot) or {})
        if item:
            weapons[slot] = item
        weapons[f"{slot}_affinity"] = item.get("affinity") or "Standard"
        weapons[f"{slot}_upgrade_level"] = item.get(
            "upgrade_level", upgrades.get(slot) if isinstance(upgrades, dict) else None,
        )
        enkindling = item.get("enkindling") or {}
        weapons[f"{slot}_enkindle_affix"] = enkindling.get("affix")
        weapons[f"{slot}_enkindle_rarity"] = str(
            enkindling.get("rarity") or "common"
        ).casefold()
    talismans = []
    for item in equipment.get("talismans") or []:
        name = _equipment_name(item)
        catalog = (regulation.get("talismans") or {}).get(name) or {}
        talismans.append({
            **deepcopy(item),
            "name": name,
            "weight": _number(catalog.get("weight")),
        })
    return {
        "stats": {key: _integer(snapshot.get(key), 10, 1, 99) for key in STAT_FIELDS},
        "tag": snapshot.get("playstyle_tag") or "pve",
        "weapons": weapons,
        "armor": deepcopy(equipment.get("armor") or {}),
        "talismans": talismans,
        "tear_1_name": snapshot.get("tear_1_name"),
        "tear_2_name": snapshot.get("tear_2_name"),
        "scadutree_level": snapshot.get("scadutree_level") or 0,
        "fortune_name": snapshot.get("fortune_name") or "",
        "minor_fortune_name": snapshot.get("minor_fortune_name") or "",
        "rune_inventory": deepcopy(snapshot.get("rune_inventory") or []),
    }


def analyze_build(game, snapshot, equipment, *, build=None):
    """Return one deterministic, evidence-bearing ER/ERR analysis document."""

    if game not in SUPPORTED_GAMES:
        raise BuildAnalysisError("unsupported_game", "Build analysis supports ER and ERR.")
    if not isinstance(snapshot, dict) or not isinstance(equipment, dict):
        raise BuildAnalysisError("invalid_snapshot", "A build snapshot is required.")
    if len(json.dumps(snapshot, default=str).encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        raise BuildAnalysisError("snapshot_too_large", "The build snapshot is too large.", status=413)

    regulation = regulation_for(game)
    talisman_mods = _modifier_bundle()
    for item in equipment.get("talismans") or []:
        name = _equipment_name(item)
        row = (regulation.get("talismans") or {}).get(name) or {}
        _merge_modifiers(talisman_mods, row.get("modifiers") or {}, source_name=name)

    fortune_mods = _modifier_bundle()
    if game == "err":
        fortune_name = str(snapshot.get("fortune_name") or "")
        fortunes = (
            regulation.get("fortune_calculation_contract", {})
            .get("main_fortunes", {})
        )
        _merge_modifiers(
            fortune_mods, fortunes.get(fortune_name) or {},
            source_name=fortune_name,
        )
    enkindling_mods, _slot_attack = _enkindling_modifiers(regulation, equipment)
    local_armor, armor_mods = _armor_totals(regulation, equipment)
    runes = _rune_modifiers(regulation, snapshot)

    modifiers = _modifier_bundle()
    for source in (talisman_mods, fortune_mods, enkindling_mods, armor_mods):
        _merge_modifiers(modifiers, source)
        modifiers["conditional"].extend(source.get("conditional") or [])
    _merge_modifiers(modifiers, runes, source_name="Binding Runes")
    matchup = _saved_build_matchup_context(
        game,
        _matchup_payload(regulation, snapshot, equipment),
    )
    stats = {
        key: _integer((matchup.get("stats") or {}).get(key), 10, 1, 99)
        for key in STAT_FIELDS
    }

    curves = regulation.get("derived_curves") or {}
    hp = math.floor(
        _derived_value(curves, "vigor_hp", stats["vigor"])
        * modifiers["hp"]
    )
    fp = math.floor(
        _derived_value(curves, "mind_fp", stats["mind"])
        * modifiers["fp"]
    )
    stamina = math.floor(
        _derived_value(curves, "endurance_stamina", stats["endurance"])
        * modifiers["stamina"]
    )
    if game == "err":
        maximum_load = round(100 * modifiers["eqload"], 1)
    else:
        maximum_load = math.floor(
            _derived_value(curves, "endurance_equip_load", stats["endurance"])
            * modifiers["eqload"] * 10
        ) / 10
    matchup_armor = matchup.get("armor") or {}
    armor_totals = matchup_armor.get("totals") or {}
    equipped_weight = _equipment_weight(
        regulation, equipment,
        _number(armor_totals.get("weight"), local_armor["weight"]),
    )
    load_ratio = equipped_weight / maximum_load if maximum_load else None
    roll = (
        "light" if load_ratio is not None and load_ratio < 0.3 else
        "medium" if load_ratio is not None and load_ratio < 0.7 else
        "heavy" if load_ratio is not None and load_ratio <= 1 else
        "overloaded" if load_ratio is not None else "unknown"
    )

    weapons, status_buildup, casting = _weapon_results(
        game, regulation, snapshot, equipment, stats, matchup,
    )
    armor = matchup_armor or {
        "pieces": [],
        "totals": {},
        "defense_boundary": "Armor data is unavailable.",
    }
    armor.setdefault("totals", {})["effective_poise"] = round(
        (_number(armor.get("totals", {}).get("poise")) + modifiers["poiseFlat"])
        * modifiers["poiseMult"], 3,
    )
    base_stats = {
        key: _integer(snapshot.get(key), 10, 1, 99)
        for key in STAT_FIELDS
    }
    minimum_level = _minimum_level(regulation, snapshot, base_stats)
    # Rune level belongs to the saved character, not to temporary or equipped
    # stat modifiers. Keep effective stats available for every downstream
    # calculation, but never turn their net gain into additional rune levels.
    level = _integer(snapshot.get("total_level"), minimum_level, 1)

    release_digest = str(regulation.get("regulation_sha256") or "")
    evidence = [{
        "source": "QuestLog immutable builder regulation",
        "game": game,
        "game_version": regulation.get("regulation_version"),
        "regulation_sha256": release_digest,
        "calculator": "_regulation_weapon_ar",
        "calculator_version": CALCULATOR_VERSION,
    }]
    for slot, weapon in weapons.items():
        if weapon.get("status") == "verified":
            evidence.append({
                "source": "EquipParamWeapon",
                "slot": slot,
                "row_id": weapon.get("regulation_id"),
                "name": weapon.get("name"),
                "fields": [
                    "attack", "scaling", "requirements", "reinforce_type_id",
                    "aec_id", "status",
                ],
            })
    for item in armor.get("pieces") or []:
        armor_row = (regulation.get("armor") or {}).get(item.get("name")) or {}
        evidence.append({
            "source": "EquipParamProtector",
            "slot": item.get("slot"),
            "row_id": armor_row.get("regulation_id"),
            "name": item.get("name"),
            "fields": ["defense", "resistances", "poise", "weight"],
        })
    limitations = []
    if snapshot.get("minor_fortune_name"):
        limitations.append({
            "field": "minor_fortune",
            "status": "conditional_not_in_sheet_total",
            "reason": "Minor Fortune effects require their combat condition.",
        })
    if snapshot.get("curio_selections"):
        limitations.append({
            "field": "curios",
            "status": "not_exposed_by_calculator",
            "reason": "The active release does not expose one deterministic Curio sheet contract.",
        })

    document = {
        "schema": ANALYSIS_SCHEMA,
        "game": "elden_ring_reforged" if game == "err" else "elden_ring",
        "game_key": game,
        "game_version": regulation.get("regulation_version"),
        "regulation_sha256": release_digest,
        "calculator_version": CALCULATOR_VERSION,
        "input_digest": canonical_digest({"game": game, "snapshot": snapshot}),
        "build": build or {"id": None, "name": snapshot.get("name") or "Unsaved build"},
        "hydrated_equipment": equipment,
        "calculated": {
            "level": level,
            "minimum_level": minimum_level,
            "base_stats": base_stats,
            "effective_stats": stats,
            "stat_modifiers": {
                key: stats[key] - base_stats[key]
                for key in STAT_FIELDS
                if stats[key] != base_stats[key]
            },
            "resources": {"hp": hp, "fp": fp, "stamina": stamina},
            "equip_load": {
                "equipped_weight": equipped_weight,
                "maximum": maximum_load,
                "ratio": round(load_ratio, 5) if load_ratio is not None else None,
                "roll": roll,
            },
            "weapon_ar": weapons,
            "spell_scaling": casting,
            "defenses": armor,
            "status_buildup": status_buildup,
            "stance_damage": {
                "status": "requires_attack_selection",
                "reason": "Stance damage is move-specific and cannot be inferred from equipment alone.",
                "weapon_context": {
                    slot: row.get("stance_context")
                    for slot, row in weapons.items()
                    if row.get("stance_context")
                },
            },
            "buffed_values": {
                "status": "deterministic_build_state_only",
                "combat_state": matchup.get("combat_state") or {},
                "physick_active": matchup.get("physick_active", False),
                "reason": "Temporary effects are inactive unless a future request supplies explicit combat state.",
            },
            "conditional_multipliers": {
                "effects": matchup.get("effects") or [],
                "boundaries": matchup.get("boundaries") or [],
                "coverage": matchup.get("coverage") or [],
            },
        },
        "limitations": limitations,
        "evidence": evidence,
    }
    document["result_digest"] = canonical_digest(document)
    return document


def compare_analyses(left, right, metrics=None):
    allowed = {
        "level", "weapon_ar", "spell_scaling", "defenses",
        "status_buildup", "survivability", "resource_efficiency",
        "equip_load", "effective_stats",
    }
    selected = list(dict.fromkeys(metrics or sorted(allowed)))
    unknown = [metric for metric in selected if metric not in allowed]
    if unknown:
        raise BuildAnalysisError(
            "unsupported_metrics",
            "Unsupported comparison metrics: " + ", ".join(unknown),
        )
    left_values = left["calculated"]
    right_values = right["calculated"]
    differences = []
    for metric in selected:
        if metric == "survivability":
            before = {
                "resources": left_values.get("resources"),
                "defenses": left_values.get("defenses"),
            }
            after = {
                "resources": right_values.get("resources"),
                "defenses": right_values.get("defenses"),
            }
        elif metric == "resource_efficiency":
            before = after = {
                "status": "requires_action_cost_context",
                "reason": (
                    "Resource efficiency requires a selected spell, skill, "
                    "or action cost and cannot be inferred from a build alone."
                ),
            }
        else:
            before = left_values.get(metric)
            after = right_values.get(metric)
        differences.append({
            "metric": metric,
            "left": before,
            "right": after,
            "changed": canonical_digest(before) != canonical_digest(after),
        })
    result = {
        "schema": COMPARE_SCHEMA,
        "calculator_version": CALCULATOR_VERSION,
        "left": left,
        "right": right,
        "metrics": selected,
        "differences": differences,
    }
    result["result_digest"] = canonical_digest(result)
    return result


def boss_matchup_analysis(game, snapshot, equipment, boss, *, options=None,
                          build=None):
    """Run the website's version-pinned boss engine for one exact build."""

    options = options or {}
    boss_key = _public_boss_key((boss or {}).get("key"))
    if not boss_key:
        raise BuildAnalysisError("invalid_boss", "A valid boss key is required.")
    regulation = regulation_for(game)
    journey_cycle = _integer((boss or {}).get("journey_cycle"), 0, 0, 7)
    phase = str((boss or {}).get("phase") or "")[:32]
    physick_active = bool(options.get("physick_active", False))
    active_effect_ids = options.get("active_effect_ids") or []
    if (
        not isinstance(active_effect_ids, list)
        or len(active_effect_ids) > 32
        or not all(isinstance(value, (str, int)) for value in active_effect_ids)
    ):
        raise BuildAnalysisError(
            "invalid_active_effects",
            "active_effect_ids must contain at most 32 identifiers.",
        )

    calculator_input = _matchup_payload(regulation, snapshot, equipment)
    context = _saved_build_matchup_context(
        game, calculator_input, boss_key, physick_active,
        tuple(str(value)[:64] for value in active_effect_ids),
    )
    stats = context["stats"]
    equipped_names = []
    equipped_specs = []
    skill_specs = []
    for slot in WEAPON_SLOTS:
        weapon = (equipment.get("weapons") or {}).get(slot) or {}
        name = _equipment_name(weapon)
        if not name:
            continue
        equipped_names.append(name)
        slot_context = (context.get("per_slot") or {}).get(slot) or {}
        equipped_specs.append({
            "slot": slot,
            "name": name,
            "affinity": str(weapon.get("affinity") or "Standard")[:64],
            "upgrade_level": _integer(weapon.get("upgrade_level"), 0, 0, 25),
            "attack_multipliers": deepcopy(slot_context.get("attack") or {}),
            "flat_attack": deepcopy(slot_context.get("flat_attack") or {}),
            "status_additions": deepcopy(
                slot_context.get("status_additions") or {}
            ),
            "status_multipliers": deepcopy(
                slot_context.get("status_multipliers") or {}
            ),
            "stance_addition": _number(slot_context.get("stance_addition")),
            "enkindling": deepcopy(weapon.get("enkindling") or {}),
            "equip_attack_context": {
                "load_mode": slot_context.get("load_mode") or "",
                "physical_curve": slot_context.get("physical_curve") or "",
                "elemental_curve": slot_context.get("elemental_curve") or "",
                "load_fixed": _number(slot_context.get("load_fixed")),
                "load_other": _number(slot_context.get("load_other")),
            },
        })
        if weapon.get("ash_of_war"):
            skill_specs.append({"slot": slot, "name": weapon["ash_of_war"]})

    scope = str(options.get("weapon_scope") or "all")[:16]
    if scope not in {"all", "melee", "ranged", "casting", "shields"}:
        raise BuildAnalysisError("invalid_weapon_scope", "Unsupported weapon scope.")
    affinity = _boss_affinity_scope(
        game, scope, options.get("affinity") or "best", strict=True,
    )
    if affinity is None:
        raise BuildAnalysisError("invalid_affinity", "Unsupported affinity.")
    material = str(options.get("upgrade_material") or "all")[:16]
    if material not in {"all", "smithing", "somber"}:
        raise BuildAnalysisError(
            "invalid_upgrade_material", "Unsupported upgrade material.",
        )
    weapon_type = str(options.get("weapon_type") or "all")[:32]
    available_types = {
        row["value"] for row in _boss_weapon_type_choices(game, scope)
    }
    if weapon_type != "all" and weapon_type not in available_types:
        raise BuildAnalysisError("invalid_weapon_type", "Unsupported weapon type.")
    weapon_query = str(options.get("weapon_query") or "")[:100].casefold()
    limit = _integer(options.get("limit"), 25, 1, 100)

    reference_upgrade = 0
    reference_max = 0
    if equipped_specs:
        first = equipped_specs[0]
        canonical = _regulation_weapon_name_map(regulation, game).get(
            _builder_name_key(first["name"])
        )
        variants = (regulation.get("weapons") or {}).get(canonical) or {}
        variant = variants.get(first["affinity"]) or variants.get("Standard")
        if not variant and variants:
            variant = next(iter(variants.values()))
        reference_max = _integer((variant or {}).get("max_upgrade"), 0, 0, 25)
        reference_upgrade = min(first["upgrade_level"], reference_max)
    upgrade_scope = "equal" if reference_max else "maximum"

    try:
        payload = _boss_detail_payload(
            game, boss_key, stats, equipped_names, scope, affinity, True,
            upgrade_scope, reference_upgrade, reference_max, equipped_specs,
            material, (), bool(options.get("include_unusable", False)),
            {str(index): 1.0 for index in range(5)}, {}, weapon_type,
            weapon_query, context.get("role_attack") or {}, journey_cycle,
            phase,
        )
    except Http404:
        raise BuildAnalysisError(
            "boss_profile_not_found",
            "A verified boss combat profile was not found.",
            status=404,
        )

    spells = snapshot.get("spells") or []
    if isinstance(spells, str):
        try:
            spells = json.loads(spells)
        except (TypeError, ValueError, json.JSONDecodeError):
            spells = []
    if not isinstance(spells, list):
        spells = []
    spell_specs = [{
        "name": str(value.get("name") if isinstance(value, dict) else value)[:160],
    } for value in spells[:20] if value]
    stance_specs = payload.get("equipped") or equipped_specs
    boss_release_archive_digest = boss_missing_v2_receipt_digest()
    boss_database_url = _boss_database_url(
        game, boss_key, payload["journey_cycle"], payload["encounter_phase"],
    )
    equipped_rows = _linked_weapon_rows(game, payload["equipped"])
    from app.questlog_web.weapon_filtering import filter_weapon_rows
    try:
        rankings = filter_weapon_rows(payload['rankings'], {
            'innate_status': options.get('innate_status', ''),
        }, stats, affinity)
    except ValueError as error:
        raise BuildAnalysisError('invalid_innate_status', str(error)) from None
    ranking_rows = _linked_weapon_rows(game, rankings[:limit])
    result = {
        "schema": BOSS_MATCHUP_SCHEMA,
        "game": "elden_ring_reforged" if game == "err" else "elden_ring",
        "game_key": game,
        "game_version": payload["regulation_version"],
        "release_payload_digest": payload["release_payload_digest"],
        "boss_release_archive_digest": boss_release_archive_digest,
        "calculator_contract": "soulslike-boss-matchup-v2",
        "build": build or {"id": None, "name": snapshot.get("name") or "Unsaved build"},
        "boss": {
            "key": boss_key,
            "profile": payload["boss"],
            "combat_profile_complete": payload["combat_profile_complete"],
            "combat_profile_note": payload["combat_profile_note"],
            "journey_cycle": payload["journey_cycle"],
            "encounter_phase": payload["encounter_phase"],
            "phase_options": payload["phase_options"],
            "map_url": payload["boss_map_url"],
            "database_url": boss_database_url,
            "browser_action": {
                "action": "open_default_browser",
                "url": boss_database_url,
                "allowed_host": "questlog.casual-heroes.com",
                "requires_user_action": True,
            },
        },
        "build_context": {
            "stats": stats,
            "applied_effects": context.get("effects") or [],
            "available_conditional_effects": context.get("combat_effects") or [],
            "combat_state": context.get("combat_state") or {},
            "armor": context.get("armor") or {},
            "physick": {
                "active": context.get("physick_active", False),
                "selected_tears": context.get("physick_tears") or [],
                "preview": context.get("physick_preview") or [],
            },
            "coverage": context.get("coverage") or [],
            "boundaries": context.get("boundaries") or [],
        },
        "damage": {
            "rows": payload["damage_rows"],
            "best_label": payload["best_damage_label"],
            "best_heading": payload["best_damage_heading"],
            "best_summary": payload["best_damage_summary"],
            "worst_label": payload["worst_damage_label"],
        },
        "status": payload["status_rows"],
        "rankings": ranking_rows,
        "equipped": equipped_rows,
        "stance_moves": _equipped_stance_moves(
            game, stance_specs, skill_specs, spell_specs,
            (payload.get("boss") or {}).get("stance"),
        ),
        "comparison": {
            "weapon_scope": scope,
            "weapon_type": weapon_type,
            "affinity": affinity,
            "upgrade_scope": upgrade_scope,
            "reference_upgrade": reference_upgrade,
            "reference_max_upgrade": reference_max,
            "upgrade_material": material,
        },
        "evidence": [{
            "source": "QuestLog boss matchup engine",
            "release_payload_digest": payload["release_payload_digest"],
            "boss_release_archive_digest": boss_release_archive_digest,
            "calculator_contract": "soulslike-boss-matchup-v2",
        }],
    }
    result["result_digest"] = canonical_digest(result)
    return result


def compare_boss_matchups(left, right):
    """Build a holistic, non-aggregated comparison for one encounter."""

    left_matchup = left.get("matchup") or {}
    right_matchup = right.get("matchup") or {}
    left_analysis = left.get("analysis") or {}
    right_analysis = right.get("analysis") or {}
    left_boss = left_matchup.get("boss") or {}
    right_boss = right_matchup.get("boss") or {}
    if (
        left_matchup.get("game_key") != right_matchup.get("game_key")
        or left_boss.get("key") != right_boss.get("key")
        or left_boss.get("journey_cycle") != right_boss.get("journey_cycle")
        or left_boss.get("encounter_phase") != right_boss.get("encounter_phase")
    ):
        raise BuildAnalysisError(
            "boss_matchup_mismatch",
            "Both matchups must use the same game, boss, phase, and Journey cycle.",
        )

    def best_equipped(document):
        eligible = [
            row for row in document.get("equipped") or []
            if row.get("requirements_met") is not False
            and isinstance(row.get("normalized_damage"), (int, float))
        ]
        return max(
            eligible,
            key=lambda row: (
                float(row.get("normalized_damage") or 0),
                float(row.get("negation_adjusted_ar") or 0),
                str(row.get("name") or ""),
            ),
            default=None,
        )

    left_best = best_equipped(left_matchup)
    right_best = best_equipped(right_matchup)
    damage_comparison = {
        "status": "unresolved",
        "leader": None,
        "reason": "Both builds need a usable equipped weapon result.",
        "metric": "normalized_damage_at_100_motion",
        "is_dps": False,
    }
    if left_best and right_best:
        left_damage = float(left_best["normalized_damage"])
        right_damage = float(right_best["normalized_damage"])
        difference = round(abs(left_damage - right_damage), 6)
        if left_damage == right_damage:
            leader = "tie"
        else:
            leader = "left" if left_damage > right_damage else "right"
        baseline = min(left_damage, right_damage)
        damage_comparison = {
            "status": "verified",
            "leader": leader,
            "metric": "normalized_damage_at_100_motion",
            "is_dps": False,
            "difference": difference,
            "difference_percent_over_lower": (
                round(difference / baseline * 100, 4) if baseline > 0 else None
            ),
            "left": {
                "build": left_matchup.get("build"),
                "weapon": left_best,
            },
            "right": {
                "build": right_matchup.get("build"),
                "weapon": right_best,
            },
            "reason": (
                "Compared QuestLog's defense-adjusted 100-motion baseline for "
                "each build's strongest usable equipped weapon. This is not DPS "
                "and does not assume an unselected attack animation."
            ),
        }

    def calculated(side_analysis):
        return side_analysis.get("calculated") or {}

    def maximum_weapon_ar(side_analysis):
        rows = [
            row for row in (calculated(side_analysis).get("weapon_ar") or {}).values()
            if row.get("status") == "verified"
            and row.get("requirements_met") is not False
            and isinstance(row.get("ar"), (int, float))
        ]
        return max(rows, key=lambda row: row["ar"], default=None)

    def casting_value(side_analysis, kind):
        values = [
            value for key, value in (
                calculated(side_analysis).get("spell_scaling") or {}
            ).items()
            if key.endswith(f":{kind}") and isinstance(value, (int, float))
        ]
        return max(values, default=None)

    def scalar_dimension(key, label, left_value, right_value, unit=""):
        leader = None
        if isinstance(left_value, (int, float)) and isinstance(
            right_value, (int, float)
        ):
            leader = (
                "tie" if left_value == right_value
                else "left" if left_value > right_value else "right"
            )
        return {
            "key": key,
            "label": label,
            "left": left_value,
            "right": right_value,
            "unit": unit,
            "leader": leader,
            "aggregate_weight": None,
        }

    left_values = calculated(left_analysis)
    right_values = calculated(right_analysis)
    left_resources = left_values.get("resources") or {}
    right_resources = right_values.get("resources") or {}
    left_weapon = maximum_weapon_ar(left_analysis)
    right_weapon = maximum_weapon_ar(right_analysis)
    left_defenses = left_values.get("defenses") or {}
    right_defenses = right_values.get("defenses") or {}
    left_poise = (left_defenses.get("totals") or {}).get("effective_poise")
    right_poise = (right_defenses.get("totals") or {}).get("effective_poise")
    scorecard = [
        {
            "key": "boss_adjusted_weapon_hit",
            "label": "Boss-adjusted equipped weapon hit",
            "left": (left_best or {}).get("normalized_damage"),
            "right": (right_best or {}).get("normalized_damage"),
            "leader": damage_comparison.get("leader"),
            "unit": "normalized 100-motion damage",
            "aggregate_weight": None,
        },
        scalar_dimension(
            "weapon_ar", "Highest usable equipped weapon AR",
            (left_weapon or {}).get("ar"), (right_weapon or {}).get("ar"), "AR",
        ),
        scalar_dimension(
            "sorcery_scaling", "Sorcery scaling",
            casting_value(left_analysis, "sorcery"),
            casting_value(right_analysis, "sorcery"), "scaling",
        ),
        scalar_dimension(
            "incantation_scaling", "Incantation scaling",
            casting_value(left_analysis, "incantation"),
            casting_value(right_analysis, "incantation"), "scaling",
        ),
        scalar_dimension(
            "hp", "Health", left_resources.get("hp"),
            right_resources.get("hp"), "HP",
        ),
        scalar_dimension(
            "fp", "Focus resource", left_resources.get("fp"),
            right_resources.get("fp"), "FP",
        ),
        scalar_dimension(
            "stamina", "Stamina", left_resources.get("stamina"),
            right_resources.get("stamina"), "stamina",
        ),
        scalar_dimension(
            "poise", "Armor poise", left_poise, right_poise, "poise",
        ),
    ]

    holistic = {
        "overall_winner": None,
        "status": "objective_required",
        "reason": (
            "QuestLog does not collapse offense, casting, survivability, "
            "resources, status, stance, mobility, and conditional uptime into "
            "one arbitrary score. The player or agent must state the objective "
            "and constraints before recommending one build."
        ),
        "scorecard": scorecard,
        "non_scalar_dimensions": {
            "defenses": {
                "left": left_defenses,
                "right": right_defenses,
            },
            "status_buildup": {
                "left": left_values.get("status_buildup") or {},
                "right": right_values.get("status_buildup") or {},
            },
            "stance_moves": {
                "left": left_matchup.get("stance_moves") or [],
                "right": right_matchup.get("stance_moves") or [],
            },
            "equip_load": {
                "left": left_values.get("equip_load") or {},
                "right": right_values.get("equip_load") or {},
            },
            "conditional_effects": {
                "left": (left_matchup.get("build_context") or {}).get(
                    "available_conditional_effects"
                ) or [],
                "right": (right_matchup.get("build_context") or {}).get(
                    "available_conditional_effects"
                ) or [],
            },
            "calculation_boundaries": {
                "left": left_analysis.get("limitations") or [],
                "right": right_analysis.get("limitations") or [],
            },
        },
    }

    result = {
        "schema": BOSS_COMPARE_SCHEMA,
        "game": left_matchup.get("game"),
        "game_key": left_matchup.get("game_key"),
        "boss": left_boss,
        "left": left,
        "right": right,
        "damage_comparison": damage_comparison,
        "holistic_assessment": holistic,
        "evidence": {
            "left_matchup_digest": left_matchup.get("result_digest"),
            "right_matchup_digest": right_matchup.get("result_digest"),
            "left_analysis_digest": left_analysis.get("result_digest"),
            "right_analysis_digest": right_analysis.get("result_digest"),
            "calculator_contract": "soulslike-boss-matchup-v2",
        },
    }
    result["result_digest"] = canonical_digest(result)
    return result
