"""Decoded ERR spell comparison using pinned Magic, Bullet, and AtkParam rows."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import re
from urllib.parse import quote

from app.questlog_web.er_err_regulation_release import category_payload
from app.questlog_web.soulslike_combat_contracts import (
    conditional_effect_contract,
)
from app.questlog_web.soulslike_database_release import _err_builder_regulation
from app.questlog_web.views_er_err_catalog import (
    catalog_detail_url,
    catalog_rows,
)

from .build_analysis import BuildAnalysisError, canonical_digest
from .err_deep import _weapon_candidate, err_release_identity


SPELL_COMPARE_SCHEMA = "questlog.spell-compare.v1"
SPELL_OBJECTIVES = frozenset({
    "relative_power", "power_per_fp", "power_per_slot", "damage_per_fp",
    "damage_per_slot", "stance", "stance_per_fp",
})
_ATTACK_CHANNELS = {
    "physical": "atkPhys", "magic": "atkMag", "fire": "atkFire",
    "lightning": "atkThun", "holy": "atkDark",
}
_DAMAGE_RATE_FIELDS = {
    "physical": "physicsAttackRate", "magic": "magicAttackRate",
    "fire": "fireAttackRate", "lightning": "thunderAttackRate",
    "holy": "darkAttackRate",
}

_SPELL_EFFECT_FIELDS = {
    "effectEndurance": None,
    "motionInterval": None,
    "changeHpPoint": 0,
    "changeHpRate": 0,
    "hpRecoverRate": 1,
    "physicsAttackPower": 0,
    "magicAttackPower": 0,
    "fireAttackPower": 0,
    "thunderAttackPower": 0,
    "darkAttackPower": 0,
    "physicsAttackPowerRate": 1,
    "magicAttackPowerRate": 1,
    "fireAttackPowerRate": 1,
    "thunderAttackPowerRate": 1,
    "darkAttackPowerRate": 1,
    "slashDamageCutRate": 1,
    "blowDamageCutRate": 1,
    "thrustDamageCutRate": 1,
    "magicDamageCutRate": 1,
    "fireDamageCutRate": 1,
    "thunderDamageCutRate": 1,
    "darkDamageCutRate": 1,
    "defEnemyDmgCorrectRate_Physics": 1,
    "defEnemyDmgCorrectRate_Magic": 1,
    "defEnemyDmgCorrectRate_Fire": 1,
    "defEnemyDmgCorrectRate_Thunder": 1,
    "defEnemyDmgCorrectRate_Dark": 1,
    "defPlayerDmgCorrectRate_Physics": 1,
    "defPlayerDmgCorrectRate_Magic": 1,
    "defPlayerDmgCorrectRate_Fire": 1,
    "defPlayerDmgCorrectRate_Thunder": 1,
    "defPlayerDmgCorrectRate_Dark": 1,
    "changeHpEstusFlaskCorrectRate": 1,
    "staminaAttackRate": 1,
    "guardStaminaCutRate": 1,
    "poizonAttackPower": 0,
    "diseaseAttackPower": 0,
    "bloodAttackPower": 0,
    "freezeAttackPower": 0,
    "sleepAttackPower": 0,
    "madnessAttackPower": 0,
    "maxHpRate": 1,
    "maxMpRate": 1,
    "maxStaminaRate": 1,
    "equipWeightChangeRate": 1,
    "changeStrengthPoint": 0,
    "changeDexterityPoint": 0,
    "changeMagicPoint": 0,
    "changeFaithPoint": 0,
    "changeLuckPoint": 0,
    "sightSearchRate": 1,
    "hearingSearchRate": 1,
    "fallDamageRate": 1,
    "wepParamChange": 0,
    "stateInfo": 0,
}


def _name_key(value):
    value = re.sub(r"^\[[^]]+]\s*", "", str(value or "").strip())
    return " ".join(value.replace("’", "'").casefold().split())


@lru_cache(maxsize=None)
def _index(category):
    return {int(row["id"]): row for row in category_payload("err", category)["rows"]}


def _effect_chain(effect_id, *, slot, visited=None, depth=0):
    """Return a bounded, calculation-relevant Magic -> SpEffect chain."""
    if visited is None:
        visited = set()
    effect_id = int(effect_id or -1)
    if effect_id < 0 or effect_id in visited or depth > 4:
        return []
    row = _index("sp_effect").get(effect_id)
    if not row:
        return []
    visited.add(effect_id)
    fields = row.get("fields") or {}
    values = {}
    for field, default in _SPELL_EFFECT_FIELDS.items():
        value = fields.get(field)
        if value is None:
            continue
        if default is not None and abs(float(value) - float(default)) < 0.000001:
            continue
        values[field] = value
    result = [{
        "magic_reference_slot": slot,
        "sp_effect_id": effect_id,
        "sp_effect_name": row.get("name") or "",
        "chain_depth": depth,
        "values": values,
    }]
    for reference in ("cycleOccurrenceSpEffectId", "atkOccurrenceSpEffectId"):
        child_id = int(fields.get(reference) or -1)
        if child_id < 0:
            continue
        result.extend(_effect_chain(
            child_id, slot=slot, visited=visited, depth=depth + 1,
        ))
    return result


def _attack_component(attack_id, *, slot, source, projectile_count=1,
                      bullet_id=None, bullet_name="", bullet_fields=None,
                      chain_depth=0, chain_relation=None):
    attack = _index("atk_pc").get(int(attack_id or -1)) or {}
    attack_fields = attack.get("fields") or {}
    if not attack_fields:
        return None
    count = max(1, int(projectile_count or 1))
    channel_motion = {
        name: float(attack_fields.get(field) or 0) * count
        for name, field in _ATTACK_CHANNELS.items()
        if float(attack_fields.get(field) or 0)
    }
    bullet_fields = bullet_fields or {}
    return {
        "magic_reference_slot": slot,
        "reference_type": source,
        "chain_depth": chain_depth,
        "chain_relation": chain_relation,
        "included_in_relative_power": chain_depth == 0,
        "bullet_id": bullet_id,
        "bullet_name": bullet_name,
        "attack_id": int(attack_id),
        "attack_name": attack.get("name") or "",
        "projectile_count": count,
        "motion_values": channel_motion,
        "stance_damage": float(attack_fields.get("atkSuperArmor") or 0) * count,
        "stamina_damage": float(attack_fields.get("atkStam") or 0) * count,
        "child_bullet_id": bullet_fields.get("HitBulletID"),
        "interval_bullet_id": bullet_fields.get("intervalCreateBulletId"),
    }


def _bullet_components(bullet_id, *, slot, visited=None, depth=0,
                       relation="magic_reference"):
    """Expose a bounded Bullet graph without guessing recursive hit counts."""
    if visited is None:
        visited = set()
    bullet_id = int(bullet_id or -1)
    if bullet_id < 0 or bullet_id in visited or depth > 4:
        return []
    bullet = _index("bullet").get(bullet_id)
    if not bullet:
        return []
    visited.add(bullet_id)
    fields = bullet.get("fields") or {}
    result = []
    component = _attack_component(
        fields.get("atkId_Bullet"), slot=slot, source="bullet",
        projectile_count=max(1, int(fields.get("numShoot") or 1)),
        bullet_id=bullet_id, bullet_name=bullet.get("name") or "",
        bullet_fields=fields, chain_depth=depth, chain_relation=relation,
    )
    if component:
        result.append(component)
    for field, child_relation in (
        ("HitBulletID", "hit_bullet"),
        ("intervalCreateBulletId", "interval_bullet"),
    ):
        child_id = int(fields.get(field) or -1)
        if child_id < 0:
            continue
        result.extend(_bullet_components(
            child_id, slot=slot, visited=visited, depth=depth + 1,
            relation=child_relation,
        ))
    return result


@lru_cache(maxsize=1)
def _spell_category_index():
    result = {}
    for row in category_payload("err", "magic").get("rows") or []:
        name = _name_key(row.get("name"))
        fields = row.get("fields") or {}
        categories = tuple(dict.fromkeys(
            int(value) for value in (
                fields.get("subCategory1"), fields.get("subCategory2"),
                fields.get("subCategory3"),
            ) if value not in (None, 0, -1)
        ))
        if name and categories:
            result.setdefault(name, categories)
    return result


@lru_cache(maxsize=1)
def _held_spell_effect_index():
    effects = {
        int(row["id"]): row.get("fields") or {}
        for row in category_payload("err", "sp_effect").get("rows") or []
    }
    result = {}
    for weapon in category_payload("err", "weapon").get("rows") or []:
        fields = weapon.get("fields") or {}
        rows = []
        seen = set()
        for effect_id in (
            fields.get("residentSpEffectId"),
            fields.get("residentSpEffectId1"),
            fields.get("residentSpEffectId2"),
        ):
            effect = effects.get(int(effect_id or -1)) or {}
            spell_types = []
            if effect.get("magParamChange"):
                spell_types.append("Sorcery")
            if effect.get("miracleParamChange"):
                spell_types.append("Incantation")
            if not spell_types:
                continue
            categories = tuple(dict.fromkeys(
                int(value) for value in (
                    effect.get("magicSubCategoryChange1"),
                    effect.get("magicSubCategoryChange2"),
                    effect.get("magicSubCategoryChange3"),
                ) if value not in (None, 0, -1)
            ))
            damage = {
                channel: float(effect.get(field) or 1)
                for channel, field in _DAMAGE_RATE_FIELDS.items()
            }
            signature = (tuple(spell_types), categories, tuple(damage.items()))
            if signature in seen or all(abs(value - 1) < 0.000001 for value in damage.values()):
                continue
            seen.add(signature)
            rows.append({
                "source_speffect_id": int(effect_id),
                "spell_types": spell_types,
                "school_category_ids": list(categories),
                "damage_multipliers": damage,
            })
        if rows:
            result[int(weapon["id"])] = rows
    return result


def _spell_type(raw_name):
    match = re.match(r"^\[([^]]+)]", str(raw_name or ""))
    return match.group(1) if match else "Unknown"


@lru_cache(maxsize=1)
def _player_spell_goods():
    return {
        _name_key(row.get("name")): deepcopy(row)
        for row in catalog_rows("err", "goods")
        if row.get("kind") in {"Incantation", "Sorcery"}
    }


def _spell_catalog(regulation):
    """Join every player-facing ERR spell name to its raw Magic row."""
    result = deepcopy(regulation.get("magic") or {})
    raw_magic = _index("magic")
    for goods in _player_spell_goods().values():
        name = str(goods.get("name") or "").strip()
        magic = raw_magic.get(int(goods.get("id") or -1)) or {}
        fields = magic.get("fields") or {}
        if not name or not fields:
            continue
        result.setdefault(name, {
            "fp_cost": fields.get("mp"),
            "regulation_id": goods.get("id"),
            "requirements": {
                "arc": int(fields.get("requirementLuck") or 0),
                "fai": int(fields.get("requirementFaith") or 0),
                "int": int(fields.get("requirementIntellect") or 0),
            },
            "slots": fields.get("slotLength"),
            "spell_type": goods.get("kind"),
            "stamina_cost": fields.get("stamina"),
        })
    return result


def _conditional_spell_row(requested, catalyst):
    """Resolve non-projectile spells backed by a decoded combat contract."""
    contract = conditional_effect_contract("err", "spell", requested)
    goods = _player_spell_goods().get(_name_key(requested))
    if not contract or not goods:
        return None
    spell_type = str(goods.get("kind") or "Unknown")
    magic = _index("magic").get(int(goods.get("id") or -1)) or {}
    fields = magic.get("fields") or {}
    scaling = None
    if catalyst:
        scaling = (
            catalyst.get("sorcery_scaling")
            if spell_type == "Sorcery"
            else catalyst.get("incantation_scaling")
        )
    coating = deepcopy(contract.get("weapon_coating") or {})
    cast_event = deepcopy(coating.get("cast_event") or {})
    route = catalog_detail_url("err", "goods", goods.get("route_key"))
    return {
        "name": goods["name"],
        "spell_type": spell_type,
        "regulation_id": None,
        "source_sp_effect_id": contract.get("source_id"),
        "requirements": {
            "arc": int(fields.get("requirementLuck") or 0),
            "fai": int(fields.get("requirementFaith") or 0),
            "int": int(fields.get("requirementIntellect") or 0),
        },
        "fp_cost": fields.get("mp"),
        "stamina_cost": fields.get("stamina"),
        "slots": fields.get("slotLength"),
        "school_category_ids": [],
        "direct_components": [],
        "deterministic_effects": [],
        "direct_motion_totals": {},
        "direct_stance_total": float(cast_event.get("stance") or 0),
        "catalyst_scaling": scaling,
        "held_damage_multipliers": {
            key: 1.0 for key in _ATTACK_CHANNELS
        },
        "applied_held_effects": [],
        "relative_power_index": None,
        "relative_power_per_fp": None,
        "relative_power_per_slot": None,
        "stance_per_fp": None,
        "calculation_mode": "conditional_effect_contract",
        "conditional_effect_contract": deepcopy(contract),
        "catalog_evidence": {
            "stable_id": goods.get("stable_id"),
            "description": goods.get("description"),
            "acquisitions": deepcopy(goods.get("acquisitions") or []),
        },
        "database_url": "https://questlog.casual-heroes.com" + route,
    }


def _catalyst(analysis, regulation, selector):
    if selector is None:
        return None
    if not isinstance(selector, dict):
        raise BuildAnalysisError("invalid_catalyst", "catalyst must be an object.")
    unknown = sorted(set(selector) - {"name", "affinity", "upgrade_level"})
    if unknown:
        raise BuildAnalysisError(
            "unknown_catalyst_fields",
            "Unsupported catalyst fields: " + ", ".join(unknown),
        )
    requested_name = _name_key(selector.get("name"))
    name = next((value for value in regulation["weapons"] if _name_key(value) == requested_name), None)
    if name is None:
        raise BuildAnalysisError("unknown_catalyst", "Unknown ERR catalyst.")
    variants = regulation["weapons"][name]
    requested_affinity = str(selector.get("affinity") or "Standard").casefold()
    affinity = next((value for value in variants if value.casefold() == requested_affinity), None)
    if affinity is None:
        raise BuildAnalysisError("unknown_affinity", "Unknown catalyst affinity.")
    candidate = _weapon_candidate(
        regulation, name, affinity, variants[affinity],
        analysis["calculated"]["effective_stats"],
        upgrade_level=selector.get("upgrade_level"),
    )
    candidate["held_spell_effects"] = deepcopy(
        _held_spell_effect_index().get(int(candidate["regulation_id"])) or []
    )
    if candidate.get("sorcery_scaling") is None and candidate.get("incantation_scaling") is None:
        raise BuildAnalysisError(
            "not_a_catalyst", "The selected weapon has no decoded spell scaling.",
        )
    return candidate


def _held_multiplier(catalyst, spell_type, categories):
    multipliers = {key: 1.0 for key in _ATTACK_CHANNELS}
    applied = []
    if not catalyst:
        return multipliers, applied
    for effect in catalyst.get("held_spell_effects") or []:
        if spell_type not in (effect.get("spell_types") or []):
            continue
        effect_categories = set(effect.get("school_category_ids") or [])
        if effect_categories and not effect_categories.intersection(categories):
            continue
        damage = effect.get("damage_multipliers") or {}
        for name in _ATTACK_CHANNELS:
            multipliers[name] *= float(damage.get(name) or 1)
        applied.append(deepcopy(effect))
    return multipliers, applied


def compare_spells(analysis, names, *, catalyst=None, objectives=None):
    if analysis.get("game_key") != "err":
        raise BuildAnalysisError(
            "unsupported_game", "Spell comparison currently supports ERR.",
        )
    if not isinstance(names, list) or not 1 <= len(names) <= 4 or not all(
        isinstance(name, str) for name in names
    ):
        raise BuildAnalysisError(
            "invalid_spells", "spells must contain one to four names.",
        )
    regulation = _err_builder_regulation()
    raw_magic = _index("magic")
    catalog = _spell_catalog(regulation)
    catalyst_row = _catalyst(analysis, regulation, catalyst)
    rows = []
    seen = set()
    for requested in names:
        conditional_row = _conditional_spell_row(requested, catalyst_row)
        name = (conditional_row or {}).get("name")
        if name is None:
            name = next((
                value for value in catalog
                if _name_key(value) == _name_key(requested)
            ), None)
        if name is None or name in seen:
            raise BuildAnalysisError(
                "unknown_or_duplicate_spell", f"Unknown or duplicate ERR spell: {requested[:80]}.",
            )
        seen.add(name)
        if conditional_row:
            rows.append(conditional_row)
            continue
        display = catalog[name]
        magic = raw_magic.get(int(display.get("regulation_id") or -1)) or {}
        fields = magic.get("fields") or {}
        categories = list(dict.fromkeys(
            int(value) for value in (
                fields.get("subCategory1"), fields.get("subCategory2"),
                fields.get("subCategory3"),
            ) if value not in (None, 0, -1)
        )) or list(_spell_category_index().get(_name_key(name), ()))
        spell_type = display.get("spell_type") or _spell_type(magic.get("name"))
        components = []
        deterministic_effects = []
        totals = {key: 0.0 for key in _ATTACK_CHANNELS}
        total_stance = 0.0
        for index in range(1, 11):
            category = int(fields.get(f"refCategory{index}") or 0)
            reference_id = int(fields.get(f"refId{index}") or -1)
            if category == 2 and index <= 8:
                deterministic_effects.extend(_effect_chain(
                    reference_id, slot=index,
                ))
                continue
            if category == 0:
                component = _attack_component(
                    reference_id, slot=index, source="direct_attack",
                )
                if component:
                    components.append(component)
                continue
            if category != 1:
                continue
            components.extend(_bullet_components(reference_id, slot=index))
        for component in components:
            if not component["included_in_relative_power"]:
                continue
            for channel, value in component["motion_values"].items():
                totals[channel] += value
            total_stance += component["stance_damage"]
        held_multipliers, held_effects = _held_multiplier(
            catalyst_row, spell_type, set(categories),
        )
        scaling = None
        if catalyst_row:
            scaling = (
                catalyst_row.get("sorcery_scaling")
                if spell_type == "Sorcery"
                else catalyst_row.get("incantation_scaling")
            )
        relative_by_channel = {
            channel: round(value * float(scaling or 100) / 100 * held_multipliers[channel], 6)
            for channel, value in totals.items() if value
        }
        relative_power = round(sum(relative_by_channel.values()), 6)
        fp_cost = float(display.get("fp_cost") or 0)
        slots = int(display.get("slots") or 0)
        rows.append({
            "name": name,
            "spell_type": spell_type,
            "regulation_id": display.get("regulation_id"),
            "requirements": deepcopy(display.get("requirements") or {}),
            "fp_cost": display.get("fp_cost"),
            "stamina_cost": display.get("stamina_cost"),
            "slots": display.get("slots"),
            "school_category_ids": categories,
            "direct_components": components,
            "deterministic_effects": deterministic_effects,
            "direct_motion_totals": {key: value for key, value in totals.items() if value},
            "direct_stance_total": total_stance,
            "catalyst_scaling": scaling,
            "held_damage_multipliers": held_multipliers,
            "applied_held_effects": held_effects,
            "relative_power_index": relative_power,
            "relative_power_per_fp": round(relative_power / fp_cost, 6) if fp_cost else None,
            "relative_power_per_slot": (
                round(relative_power / slots, 6) if slots > 0 else None
            ),
            "stance_per_fp": round(total_stance / fp_cost, 6) if fp_cost else None,
            "calculation_mode": (
                "direct_and_sp_effect" if components and deterministic_effects
                else "direct_attack" if components
                else "sp_effect" if deterministic_effects
                else "metadata_only"
            ),
            "database_url": (
                "https://questlog.casual-heroes.com/soulslike/database/spells/"
                + quote(name, safe="") + "/?game=err"
            ),
        })
    rankings = {}
    keys = {
        "relative_power": "relative_power_index",
        "power_per_fp": "relative_power_per_fp",
        "power_per_slot": "relative_power_per_slot",
        "damage_per_fp": "relative_power_per_fp",
        "stance": "direct_stance_total",
        "stance_per_fp": "stance_per_fp",
        "damage_per_slot": "relative_power_per_slot",
    }
    for objective in objectives or ("relative_power",):
        key = keys[objective]
        ranked = sorted(rows, key=lambda row: (
            -(row.get(key) or 0), row["name"].casefold(),
        ))
        rankings[objective] = [
            {"rank": index, "spell": row["name"], "value": row.get(key)}
            for index, row in enumerate(ranked, 1)
        ]
    result = {
        "schema": SPELL_COMPARE_SCHEMA,
        "release": err_release_identity(regulation),
        "build": deepcopy(analysis.get("build") or {}),
        "catalyst": catalyst_row,
        "spells": rows,
        "objective_rankings": rankings,
        "overall_winner": None,
        "calculation_contract": {
            "relative_power_index": (
                "sum of direct Magic->Bullet->AtkParam motion values times "
                "decoded catalyst scaling and applicable held-school multiplier"
            ),
            "final_damage": False,
            "reason": (
                "Target defense/negation, recursive child bullets, charge state, "
                "and verified hit count are not inferred."
            ),
        },
    }
    result["result_digest"] = canonical_digest(result)
    return result
