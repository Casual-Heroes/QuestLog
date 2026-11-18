"""Regulation-backed held-weapon bonuses for spell casting tools."""

from __future__ import annotations

from functools import lru_cache
import re
import unicodedata

from .er_err_regulation_release import category_payload


_DAMAGE_RATE_FIELDS = {
    "0": "physicsAttackRate",
    "1": "magicAttackRate",
    "2": "fireAttackRate",
    "3": "thunderAttackRate",
    "4": "darkAttackRate",
}


def _name_key(value: object) -> str:
    value = re.sub(r"^\[[^]]+]\s*", "", str(value or "").strip())
    value = unicodedata.normalize("NFKD", value)
    return "".join(
        character for character in value
        if not unicodedata.combining(character)
    ).casefold().replace("’", "'").strip()


@lru_cache(maxsize=2)
def regulation_spell_categories(game: str) -> dict[str, tuple[int, ...]]:
    """Return MagicParam school/category ids keyed by public spell name."""
    if game not in {"er", "err"}:
        return {}
    result = {}
    for row in category_payload(game, "magic").get("rows") or []:
        name = _name_key(row.get("name"))
        if not name or name.startswith("npc:"):
            continue
        fields = row.get("fields") or {}
        categories = tuple(dict.fromkeys(
            int(value)
            for value in (
                fields.get("subCategory1"),
                fields.get("subCategory2"),
                fields.get("subCategory3"),
            )
            if value not in (None, 0, -1)
        ))
        if categories:
            result.setdefault(name, categories)
    return result


def spell_categories_for_name(game: str, name: object) -> tuple[int, ...]:
    """Look up a public spell name while ignoring regulation type prefixes."""
    return regulation_spell_categories(game).get(_name_key(name), ())


@lru_cache(maxsize=2)
def regulation_held_spell_effects(game: str) -> dict[int, tuple[dict, ...]]:
    """Return spell modifiers granted while a regulation weapon is held."""
    if game not in {"er", "err"}:
        return {}
    weapons = category_payload(game, "weapon").get("rows") or []
    if game == 'err':
        from .err_combat_release import sp_effect_fields
        identifiers = {
            int((weapon.get('fields') or {}).get(field) or -1)
            for weapon in weapons
            for field in ('residentSpEffectId', 'residentSpEffectId1', 'residentSpEffectId2')
        }
        fields = ('magParamChange', 'miracleParamChange', 'magicSubCategoryChange1',
                  'magicSubCategoryChange2', 'magicSubCategoryChange3', *_DAMAGE_RATE_FIELDS.values())
        effects = sp_effect_fields(identifiers, fields)
    else:
        effects = {
            int(row["id"]): row.get("fields") or {}
            for row in category_payload(game, "sp_effect").get("rows") or []
        }
    result = {}
    for weapon in weapons:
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
                int(value)
                for value in (
                    effect.get("magicSubCategoryChange1"),
                    effect.get("magicSubCategoryChange2"),
                    effect.get("magicSubCategoryChange3"),
                )
                if value not in (None, 0, -1)
            ))
            damage = {
                key: float(effect.get(field) or 1)
                for key, field in _DAMAGE_RATE_FIELDS.items()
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
            result[int(weapon["id"])] = tuple(rows)
    return result


def attach_held_spell_effects(regulation: dict, game: str) -> None:
    """Attach immutable held-spell effects to builder weapon variants."""
    by_weapon_id = regulation_held_spell_effects(game)
    for variants in (regulation.get("weapons") or {}).values():
        for variant in variants.values():
            if not isinstance(variant, dict):
                continue
            effects = by_weapon_id.get(int(variant.get("regulation_id") or -1))
            if effects:
                variant["held_spell_effects"] = [dict(effect) for effect in effects]
