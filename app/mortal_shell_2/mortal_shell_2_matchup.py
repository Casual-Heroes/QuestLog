"""Source-bound Mortal Shell II boss matchup presentation.

Mortal Shell II does not use Elden Ring's AR/defense formulas.  This adapter
therefore shares the product shape of the ER/ERR matchup while exposing only
values that exist in the activated MS2 release.  In particular, weapon
progression is a multiplier, not standalone hit damage.
"""

from __future__ import annotations

import math
import re

from .mortal_shell_2_builds import present_snapshot
from .mortal_shell_2_reference import build_reference_data
from .mortal_shell_2_releases import (
    load_current_artifact_csv, load_current_artifact_json,
    load_release_artifact_json,
)


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _display(value):
    value = _number(value)
    if value is None:
        return " - "
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _weapon_metric(weapon, key):
    if not weapon:
        return None
    for metric in weapon.get("metrics") or []:
        if str(metric.get("label") or "").casefold() == key.casefold():
            return metric
    return None


def _equipped_tarstone_source_metric(weapon, source_id, tag):
    """Return a selected source mechanic without treating it as unconditional."""
    for stone in (weapon or {}).get("tarstones") or []:
        if str(stone.get("source_id") or "") != source_id:
            continue
        selected = stone.get("selected_effect") or {}
        for metric in selected.get("source_metrics") or selected.get("metrics") or []:
            if str(metric.get("tag") or "") == tag:
                return metric
    return None


def _hit_window_kind(window):
    """Classify native notify windows without inheriting the attack payload."""
    notify_name = str((window or {}).get("notify_name") or "")
    state_class = str((window or {}).get("state_class") or "")
    identity = " ".join((
        notify_name,
        state_class,
    )).casefold()
    if "chainsawhitcheck" in identity:
        return "conditional_chainsaw"
    if (
        notify_name.casefold() == "hit check"
        and state_class.casefold().startswith("spartaanimnotifystate_")
        and "hitcheck" in state_class.casefold()
    ):
        return "ordinary_weapon_hit"
    return "unclassified_conditional"


def _projectile_payload_rows(component):
    """Describe distinct sidearm payloads without inventing burst counts."""
    grouped = {}
    for ability in component.get("granted_abilities") or []:
        if not isinstance(ability, dict):
            continue
        ability_id = str(
            ((ability.get("reference") or {}).get("object_name")) or ""
        ).removesuffix("_C")
        folded = ability_id.casefold()
        primary = "attack_primary" in folded or (
            "attack" in folded and "handler" not in folded
        )
        label = "Primary projectile impact" if primary else "Conditional ability payload"
        for payload in ability.get("damage_payloads") or []:
            if not isinstance(payload, dict) or payload.get("kind") != "HealthDamage":
                continue
            multiplier = _number(payload.get("multiplier")) or 1
            key = (label, multiplier, payload.get("serialized_multiplier") is True)
            grouped.setdefault(key, {
                "label": label,
                "multiplier": multiplier,
                "multiplier_display": _display(multiplier),
                "serialized_multiplier": key[2],
                "payload_count": 0,
            })["payload_count"] += 1
    return list(grouped.values())


def _resistance_plan(encounter):
    rows = [dict(row) for row in encounter.get("resistances") or []]
    known_statuses = {
        str(row.get("label") or row.get("key") or "").strip().casefold()
        for row in rows
    }
    for status in encounter.get("immune_statuses") or []:
        label = str(status or "").strip()
        if not label or label.casefold() in known_statuses:
            continue
        rows.append({
            "key": label.casefold().replace(" ", "_"),
            "label": label,
            "value": None,
            "display": "Immune",
            "mitigation": 1.0,
            "immune": True,
            "triggerable": False,
        })
        known_statuses.add(label.casefold())
    available = [
        row for row in rows
        if _number(row.get("value")) is not None and not row.get("immune")
    ]
    if not available:
        for row in rows:
            row.update({
                "easiest": False,
                "hardest": False,
                "relative_percent": 100,
                "rating": "Immune" if row.get("immune") else "Unavailable",
            })
            if row.get("immune"):
                row["display"] = "Immune"
        return rows
    low = min(float(row["value"]) for row in available)
    high = max(float(row["value"]) for row in available)
    for row in rows:
        value = _number(row.get("value"))
        if row.get("immune"):
            row.update({
                "easiest": False, "hardest": True,
                "relative_percent": 100, "rating": "Immune",
                "display": "Immune",
            })
            continue
        row["easiest"] = value == low
        row["hardest"] = value == high and high != low
        row["relative_percent"] = (
            100 if high <= 0 else max(8, round((value or 0) / high * 100))
        )
        row["rating"] = (
            "Lowest resistance" if row["easiest"]
            else "Highest resistance" if row["hardest"]
            else "Middle resistance"
        )
    return rows


def _public_shell_poise_formula(action_id, formula):
    """Turn every classified action-state poise result into player copy."""
    classified = {
        "faithful-doubles": "Inherits poise from the copied weapon attack",
        "stray-doubles": "Inherits poise from the copied weapon attack",
        "lingering-shadow": (
            "No direct poise damage; follow-up Shadow Strike deals 150"
        ),
        "miracle": (
            "No direct poise damage; follow-up attacks deal 20–100 per contact"
        ),
        "stone-stun": (
            "No poise damage; deals 15 break per qualifying hit"
        ),
        "shoulder-bash": "80 × selected Anguish multiplier",
        "exodus-of-thorns": (
            "Per thorn: 4 × selected Pain/Torment multiplier"
        ),
    }
    if action_id in classified:
        return classified[action_id]
    if formula:
        return str(formula).replace("stagger", "poise")
    # All null poise rows in this release are handled above. This wording is a
    # safe future fallback and does not misclassify a null as missing data.
    return "No direct poise damage for this action state"


def _shell_action_context(encounter, loadout, release):
    """Return target-compatible Shell actions without inventing one best Shell."""
    contract = load_current_artifact_json(
        "datasets/shell_target_matchups_v3/shell_target_matchups_v3.json",
        release=release,
    ) or {}
    formulas = load_current_artifact_json(
        "datasets/shell_action_formulas/shell_action_formulas.json",
        release=release,
    ) or {}
    if (
        contract.get("dataset") != "ms2_shell_target_matchups_v3"
        or int(contract.get("row_count") or 0) != 1612
    ):
        return {"available": False, "actions": [], "coverage": 0}
    target_keys = {
        str(encounter.get("public_target_id") or "").casefold(),
        str(encounter.get("source_id") or "").casefold(),
        str(encounter.get("source_id") or "").casefold().removesuffix("base"),
        *(str(value).casefold() for value in encounter.get("profile_lookup_keys") or []),
    }
    target_keys.discard("")
    selected_shell = str(((loadout or {}).get("shell") or {}).get("name") or "")
    selected_shell_key = selected_shell.split(",", 1)[0].strip().casefold()
    formula_by_action = {
        str(row.get("action_id") or ""): row
        for row in formulas.get("rows") or [] if isinstance(row, dict)
    }
    actions = []
    seen = set()
    for row in contract.get("rows") or []:
        if not isinstance(row, dict):
            continue
        row_target = str(row.get("target_id") or "").casefold()
        if row_target not in target_keys:
            continue
        shell_name = str(row.get("public_shell_name") or "")
        shell_key = shell_name.split(",", 1)[0].strip().casefold()
        if selected_shell_key and shell_key != selected_shell_key:
            continue
        action_id = str(row.get("action_id") or "")
        key = (shell_name, action_id)
        if not action_id or key in seen:
            continue
        seen.add(key)
        formula = formula_by_action.get(action_id) or {}
        poise_formula = formula.get("poise_damage_formula")
        actions.append({
            "action_id": action_id,
            "action_state": formula.get("action_state"),
            "name": row.get("public_action_name") or formula.get("public_action_name"),
            "shell_id": str(row.get("shell_id") or formula.get("shell_id") or ""),
            "shell_name": shell_name,
            "readiness": (
                row.get("formula_readiness") or formula.get("readiness")
            ),
            "health_formula": formula.get("health_damage_formula"),
            "poise_formula": poise_formula,
            "poise_display": _public_shell_poise_formula(
                action_id, poise_formula,
            ),
            "break_formula": formula.get("break_damage_formula"),
            "status_formula": formula.get("status_buildup_formula"),
            "required_inputs": list(formula.get("required_inputs") or []),
            "notes": list(formula.get("site_notes") or []),
            "routes": list(row.get("attack_routes") or []),
            "verified": str(row.get("formula_readiness") or "").startswith("verified"),
        })
    actions.sort(key=lambda item: (
        item["shell_name"].casefold(), str(item["name"] or "").casefold()
    ))
    return {
        "available": bool(actions),
        "actions": actions,
        "coverage": len(actions),
        "selected_shell": selected_shell,
        "scope_note": (
            "Direct action channels are shown separately from defensive and "
            "utility effects. No universal best Shell is invented."
        ),
    }


def _fixed_formula_value(value):
    """Read a formula only when the entire expression is one fixed number."""
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", str(value or ""))
    return float(match.group(1)) if match else None


def _selected_shell_upgrade_level(loadout, name):
    for upgrade in (loadout or {}).get("shell_upgrades") or []:
        if str(upgrade.get("name") or "").casefold() == name.casefold():
            return int(upgrade.get("selected_level") or 0)
    return 0


def _shell_poise_result(encounter, loadout, shell_actions):
    """Resolve the selected Shell's action formula into player-facing poise."""
    boss_poise = _number(encounter.get("poise"))
    poise_immune = encounter.get("poise_immune") is True
    actions = {
        str(row.get("action_id") or ""): row
        for row in (shell_actions or {}).get("actions") or []
    }
    shell = (loadout or {}).get("shell") or {}
    shell_id = str(shell.get("source_id") or "").casefold()

    def result(
        headline, detail, *, action=None, poise=None, kind="formula",
        calculate_uses=True,
    ):
        uses = None
        if (
            calculate_uses and not poise_immune and boss_poise and boss_poise > 0
            and poise and poise > 0
        ):
            uses = int(math.ceil(boss_poise / poise))
        if uses:
            headline = f"{uses} {'use' if uses == 1 else 'uses'} to stagger"
        return {
            "shell_ability_kind": kind,
            "shell_ability_action": (action or {}).get("name") or "Shell ability",
            "shell_ability_headline": headline,
            "shell_ability_detail": detail,
            "shell_ability_poise": poise,
            "shell_ability_poise_display": _display(poise),
            "shell_ability_uses": uses,
            "shell_ability_formula": (action or {}).get("poise_formula"),
        }

    if shell_id == "tiel":
        action = actions.get("shadow-strike") or {}
        return result(
            "150 poise damage",
            "Lingering Shadow has no direct poise hit; its follow-up "
            "Shadow Strike deals 150 poise damage.",
            action=action, poise=150, kind="follow_up",
        )
    if shell_id == "harros":
        action = actions.get("stone-stun") or {}
        return result(
            "15 break per qualifying hit",
            "Stone Stun deals no poise damage. Each qualifying hit against "
            "the petrified target deals 15 break damage instead.",
            action=action, kind="break_only",
        )
    if shell_id == "smert":
        action = actions.get("miracle") or {}
        return result(
            "20–100 poise per contact",
            "Miracle's activation has no direct poise hit. Its subsequent "
            "attacks deal 20–100 poise damage per contact.",
            action=action, kind="follow_up_range",
        )
    if shell_id == "genessa":
        action = actions.get("faithful-doubles") or actions.get("stray-doubles") or {}
        return result(
            "Inherits copied attack poise",
            "Genessa's doubles inherit poise damage from the weapon attack "
            "they copy.",
            action=action, kind="inherited",
        )
    if shell_id == "thorn":
        action = actions.get("exodus-of-thorns") or {}
        torment_level = _selected_shell_upgrade_level(loadout, "Torment")
        if torment_level:
            return result(
                "4–12 poise per thorn",
                "Each thorn deals 4 poise, scaling up to 12 with Pain and "
                "the selected Torment upgrade. The total depends on how many "
                "thorns connect.",
                action=action, kind="variable",
            )
        return result(
            "4 poise per thorn",
            "Each thorn deals 4 poise damage. The total depends on how many "
            "thorns connect.",
            action=action, poise=4, kind="per_contact", calculate_uses=False,
        )

    primary_action_ids = {
        "eredrim": "shoulder-bash",
        "gragu": "staggering-blow",
        "necrophage": "retribution",
        "knightlady": "biosampler",
    }
    action = actions.get(primary_action_ids.get(shell_id, "")) or {}
    poise = _fixed_formula_value(action.get("poise_formula"))
    if shell_id == "eredrim" and action:
        anguish_level = _selected_shell_upgrade_level(loadout, "Anguish")
        # The action inventory resolves Anguish's stagger multiplier as
        # 1x/1x/10x across its three selected ranks.
        multiplier = 10 if anguish_level >= 3 else 1
        poise = 80 * multiplier
        detail = (
            f"Shoulder Bash deals {poise:g} poise damage with the selected "
            f"Anguish rank ({multiplier}× stagger multiplier)."
        )
        return result(
            f"{poise:g} poise damage", detail,
            action=action, poise=poise, kind="fixed",
        )
    if poise is not None:
        detail = f"{action.get('name') or 'This action'} deals {_display(poise)} poise damage."
        if shell_id == "necrophage":
            detail += " Its overheated state deals 150 poise damage."
        return result(
            f"{_display(poise)} poise damage", detail,
            action=action, poise=poise, kind="fixed",
        )
    if action.get("poise_formula"):
        formula = str(action["poise_formula"]).replace("stagger", "poise")
        return result(
            formula,
            "This result uses the selected progression and combat state.",
            action=action, kind="variable",
        )
    return result(
        "Choose a Shell action",
        "Select a Shell to see its verified poise or break behavior.",
        kind="not_selected",
    )


def _break_matchup(encounter, loadout, shell_actions=None):
    calculations = (loadout or {}).get("calculations") or {}
    boss_poise = _number(encounter.get("poise"))
    poise_immune = encounter.get("poise_immune") is True
    action_result = _shell_poise_result(encounter, loadout, shell_actions)
    # Older handoffs did not publish action formulas. Retain their summary
    # value only as a compatibility fallback, never ahead of action data.
    if not (shell_actions or {}).get("actions"):
        ability_poise = _number(calculations.get("shell_ability_poise_damage"))
        if ability_poise is not None:
            uses = (
                int(math.ceil(boss_poise / ability_poise))
                if not poise_immune and boss_poise and ability_poise > 0
                else None
            )
            action_result = {
                "shell_ability_kind": "legacy_summary",
                "shell_ability_action": "Shell ability",
                "shell_ability_headline": (
                    f"{uses} {'use' if uses == 1 else 'uses'} to stagger"
                    if uses else f"{_display(ability_poise)} poise damage"
                ),
                "shell_ability_detail": (
                    f"Each use deals {_display(ability_poise)} poise damage."
                ),
                "shell_ability_poise": ability_poise,
                "shell_ability_poise_display": _display(ability_poise),
                "shell_ability_uses": uses,
                "shell_ability_formula": None,
            }
    return {
        "boss_poise": boss_poise,
        "boss_poise_display": _display(boss_poise),
        "poise_immune": poise_immune,
        "break_resistance": encounter.get("break_resistance"),
        "break_resistance_display": encounter.get(
            "break_resistance_display", " - "
        ),
        "parry_resistance": encounter.get("parry_resistance"),
        "parry_resistance_display": encounter.get(
            "parry_resistance_display", " - "
        ),
        "exact_weapon_hits_available": False,
        **action_result,
    }


def _component_label(value):
    label = str(value or "").removeprefix("WP_")
    parts = [part for part in label.split("_") if part]
    if len(parts) > 1:
        parts = parts[1:]
    return " ".join(parts) or "Weapon component"


def _boss_progression(encounter, release, ng_plus):
    published_levels = encounter.get("health_by_ng_plus") or []
    if published_levels:
        available_levels = published_levels
        selected = next((
            item for item in published_levels
            if int(item.get("ng_plus") or 0) == ng_plus
        ), None)
        if selected is None:
            contract = load_current_artifact_json(
                "datasets/ng_plus/ng_plus_contract.json", release=release,
            ) or {}
            profile = next((
                row for row in contract.get("profiles") or []
                if str(row.get("target_id") or "").casefold() in {
                    str(encounter.get("public_target_id") or "").casefold(),
                    str(encounter.get("source_id") or "").casefold(),
                    str(encounter.get("source_id") or "").casefold().removesuffix("base"),
                }
            ), None)
            available_levels = (profile or {}).get("levels") or published_levels
            selected = _extended_ng_plus_level(
                available_levels, ng_plus,
                _number(encounter.get("health")),
            )
        return {
            "available": True,
            "level": ng_plus,
            "levels": _journey_choices(available_levels, ng_plus),
            "health": _number(
                (selected or {}).get("health_raw", (selected or {}).get("health"))
            ),
            "multiplier": _number(
                (selected or {}).get(
                    "enemy_health_multiplier", (selected or {}).get("multiplier")
                )
            ),
        }
    if not (release or {}).get("release_id"):
        return {
            "available": False, "level": ng_plus, "levels": [],
            "health": None, "multiplier": None,
        }
    contract = load_current_artifact_json(
        "datasets/boss_matchups/boss_matchup_contract.json", release=release,
    ) or {}
    source_id = str(encounter.get("source_id") or "").casefold()
    candidates = [source_id, source_id.removesuffix("base")]
    row = next((
        item for item in contract.get("bosses") or []
        if str(item.get("boss_id") or "").casefold() in candidates
    ), None)
    levels = (row or {}).get("ng_plus_health") or []
    selected = next((
        item for item in levels if int(item.get("ng_plus") or 0) == ng_plus
    ), None)
    return {
        "available": bool(levels),
        "level": ng_plus,
        "levels": _journey_choices(levels, ng_plus),
        "health": _number((selected or {}).get("health")),
        "multiplier": _number((selected or {}).get("multiplier")),
    }


def _extended_ng_plus_level(levels, ng_plus, base_health=None):
    """Evaluate the authored cycle-with-offset curve beyond its table preview."""
    levels = [row for row in levels or [] if isinstance(row, dict)]
    exact = next((
        row for row in levels if int(row.get("ng_plus") or 0) == ng_plus
    ), None)
    if exact is not None:
        return dict(exact)
    indexed = {int(row.get("ng_plus") or 0): row for row in levels}
    if ng_plus < 1 or not all(level in indexed for level in range(1, 11)):
        return None
    cycle, position = divmod(ng_plus - 1, 10)
    authored = indexed[position + 1]
    authored_multiplier = _number(
        authored.get("enemy_health_multiplier", authored.get("multiplier"))
    )
    if authored_multiplier is None:
        return None
    multiplier = authored_multiplier + (1.5 * cycle)
    base = _number(base_health)
    return {
        "ng_plus": ng_plus,
        "enemy_health_multiplier": multiplier,
        "multiplier": multiplier,
        "health_raw": base * multiplier if base is not None else None,
        "health": base * multiplier if base is not None else None,
    }


def _journey_choices(levels, selected_level):
    """Keep the selector useful for high journeys without pretending to cap it."""
    choices = [dict(row) for row in levels or [] if isinstance(row, dict)]
    known = {int(row.get("ng_plus") or 0) for row in choices}
    if selected_level not in known:
        extended = _extended_ng_plus_level(choices, selected_level)
        if extended:
            choices.append(extended)
    for row in choices:
        if row.get("health") is None and row.get("health_raw") is not None:
            row["health"] = row["health_raw"]
        if row.get("multiplier") is None and row.get("enemy_health_multiplier") is not None:
            row["multiplier"] = row["enemy_health_multiplier"]
    choices.sort(key=lambda row: int(row.get("ng_plus") or 0))
    return choices


def _neutral_base_hit_context(
    encounter, primary, references, release, ng_plus=0, attack_class="melee",
    base_damage_bonus=0,
):
    """Resolve the release's component-safe neutral hit and attack contracts."""
    calculator = load_current_artifact_json(
        "datasets/weapon_combat/weapon_combat_contract.json", release=release,
    )
    attack_actions = load_current_artifact_json(
        "datasets/attack_contacts_v6/player_attack_actions_v3.json", release=release,
    )
    attack_contacts = load_current_artifact_json(
        "datasets/attack_contacts_v6/player_attack_contacts_v3.json", release=release,
    )
    attacks = attack_actions or load_current_artifact_json(
        "datasets/attack_events/player_attack_events.json", release=release,
    )
    target_contract = load_current_artifact_json(
        "datasets/target_adjustments/target_adjustment_contract.json",
        release=release,
    ) or {}
    sidearm_contract = load_current_artifact_json(
        "datasets/sidearm_execution_v3/sidearm_primary_execution.json",
        release=release,
    ) or {}
    sidearm_by_weapon = {
        str(row.get("weapon_id") or ""): row
        for row in sidearm_contract.get("rows") or [] if isinstance(row, dict)
    }
    # Backward compatibility for the earlier, partial handoff and its tests.
    if not isinstance(calculator, dict):
        calculator = load_release_artifact_json(
            "datasets/base_hit/neutral_base_hit_calculator.json", release=release,
        )
        attacks = load_release_artifact_json(
            "datasets/base_hit/attack_damage_multipliers.json", release=release,
        )
    if not isinstance(calculator, dict) or not isinstance(attacks, dict):
        return {"available": False, "components": [], "ranking": []}

    final_contract = calculator.get("dataset") == "ms2_weapon_combat_contract"
    scoped_damage_contract = bool((release or {}).get("damage_boss_profile"))
    chainsaw_stagger_metric = _equipped_tarstone_source_metric(
        primary,
        "Melee_WeaponAbility_ClockworkChainsaw",
        "UpgradeStat.ClockworkChainsaw.Chainsaw.StaggerDamage",
    )
    chainsaw_damage_metric = _equipped_tarstone_source_metric(
        primary,
        "Melee_WeaponAbility_ClockworkChainsaw",
        "UpgradeStat.ClockworkChainsaw.Chainsaw.Damage",
    )
    contact_contract = (
        isinstance(attack_actions, dict)
        and attack_actions.get("dataset") == "ms2_player_attack_actions_v3"
    )
    attack_rows = [
        row for row in attacks.get("actions" if contact_contract else "attacks") or []
        if isinstance(row, dict)
        and (not contact_contract or row.get("include_in_site_attack_roster") is True)
    ]
    attacks_by_id = {
        str(row.get("ability_id") or row.get("ability") or ""): row
        for row in attack_rows
    }
    selectors = {
        str(row.get("selector_id") or ""): row.get("attacks") or []
        for row in attacks.get("selectors") or [] if isinstance(row, dict)
    }
    contacts_by_action = {}
    if isinstance(attack_contacts, dict):
        for contact in attack_contacts.get("contacts") or []:
            if isinstance(contact, dict):
                contacts_by_action.setdefault(
                    str(contact.get("ability_id") or ""), []
                ).append(contact)

    weapon_rows = {
        str(row.get("weapon_id") or ""): row
        for row in calculator.get("weapons") or [] if isinstance(row, dict)
    }
    reference_names = {
        str(row.get("source_id") or ""): str(row.get("name") or row.get("source_id"))
        for row in references or []
    }
    reference_kinds = {
        str(row.get("source_id") or ""): row.get("kind")
        for row in references or []
    }
    boss_id = str(encounter.get("source_id") or "").casefold()
    boss_ids = {
        boss_id, boss_id.removesuffix("base"),
        str(encounter.get("public_target_id") or "").casefold(),
        str(encounter.get("internal_target_id") or "").casefold(),
        *(str(value).casefold() for value in (
            encounter.get("profile_lookup_keys") or []
        )),
    }
    boss_ids.discard("")
    adjusted_rows = load_current_artifact_csv(
        "datasets/native_damage/boss_adjusted_matchups.csv", release=release,
    ) or []
    boss_adjusted_rows = [
        row for row in adjusted_rows
        if str(row.get("boss_id") or "").casefold() in boss_ids
    ]
    selected_rows = [
        row for row in boss_adjusted_rows
        if int(row.get("ng_plus") or 0) == int(ng_plus or 0)
    ]
    # The published target profiles prove that NG+ changes health while their
    # damage contexts remain the same. The native adjusted table therefore
    # publishes its defense factors once at NG+0; reuse those factors at later
    # cycles while calculating hit counts against the selected NG+ health.
    if not selected_rows and boss_adjusted_rows:
        selected_rows = [
            row for row in boss_adjusted_rows
            if int(row.get("ng_plus") or 0) == 0
        ]
    # Moth Knight starts shielded. Keep the native melee/ranged contexts
    # separate so the second weapon is never scored with the melee reduction.
    shield_context = f"shield_{attack_class}"
    if any(row.get("context_id") == shield_context for row in selected_rows):
        selected_rows = [
            row for row in selected_rows
            if row.get("context_id") == shield_context
        ]
        target_context = f"Shielded · {attack_class}"
    else:
        selected_rows = [
            row for row in selected_rows if row.get("context_id") == "baseline"
        ]
        target_context = "Baseline boss state"
    profile_contexts = [
        row for row in encounter.get("damage_contexts") or []
        if isinstance(row, dict)
    ]
    profile_context = next((
        row for row in profile_contexts
        if row.get("context_id") == shield_context
    ), None)
    if profile_context is None:
        profile_context = next((
            row for row in profile_contexts
            if row.get("context_id") == "baseline"
            and row.get("attack_class") in (None, "", "any", attack_class)
        ), None)
    profile_target_factor = _number(
        (profile_context or {}).get("final_multiplier")
    )
    profile_damage_reduction = _number(
        (profile_context or {}).get("damage_reduction")
    )
    profile_incoming_multiplier = _number(
        (profile_context or {}).get("incoming_damage_multiplier")
    )
    if (
        profile_target_factor is None
        and profile_damage_reduction is not None
        and profile_incoming_multiplier is not None
    ):
        profile_target_factor = (
            (1 + profile_incoming_multiplier)
            * (1 - profile_damage_reduction)
        )
    if not selected_rows and profile_context:
        target_context = (
            f"Shielded · {attack_class}"
            if profile_context.get("context_id") == shield_context
            else "Baseline boss state"
        )
    adjusted_by_key = {
        (
            str(row.get("weapon_id") or ""),
            str(row.get("component_id") or row.get("component") or ""),
            int(row.get("weapon_level") or 0),
        ): row for row in selected_rows
    }

    def attack_label(ability_id):
        label = str(ability_id or "").removeprefix("GA_Player_Attack_")
        label = label.replace("_", " ")
        return label or "Attack"

    def weapon_attack_ids(row):
        if contact_contract:
            return [
                {
                    "id": str(item.get("ability_id") or ""),
                    "selector_id": str(item.get("selector_id") or ""),
                    "label": str(
                        (item.get("attack") or {}).get("display_name")
                        or "Weapon attack"
                    ),
                }
                for item in attack_rows
                if str(item.get("weapon_id") or "")
                == str(row.get("weapon_id") or "")
            ]
        ids = []
        selector_ids = set()
        for component in row.get("components") or []:
            for ability in component.get("granted_abilities") or []:
                name = str(((ability.get("reference") or {}).get("object_name")) or "")
                selector_ids.add(name.removesuffix("_C"))
        # Axatana's selectors are decoded even though its weapon object does not
        # serialize the grants. The selector names themselves provide the join.
        weapon_id = str(row.get("weapon_id") or "")
        folded_weapon_id = weapon_id.casefold()
        aliases = {folded_weapon_id}
        if folded_weapon_id == "daggeraxe":
            aliases.add("axedagger")
        if folded_weapon_id == "axatana":
            aliases.add("katanas")
        for selector_id in selectors:
            folded = selector_id.casefold()
            if any(alias in folded for alias in aliases):
                selector_ids.add(selector_id)
        for selector_id in sorted(selector_ids):
            for linked in selectors.get(selector_id) or []:
                ability_id = str(linked.get("ability_id") or "")
                if not ability_id or any(item["id"] == ability_id for item in ids):
                    continue
                folded = selector_id.casefold()
                if "light" in folded:
                    # MS2 names these selectors "Hold".  That describes the
                    # player input / alternate montage; it does not prove a
                    # conventional charge-damage bonus.  Several held attacks
                    # instead add another weapon contact or more poise damage.
                    family = "Held light attack" if "hold" in folded else "Light attack"
                elif "heavy" in folded:
                    family = "Held heavy attack" if "hold" in folded else "Heavy attack"
                else:
                    family = "Weapon attack"
                try:
                    position = int(linked.get("position")) + 1
                except (TypeError, ValueError):
                    position = None
                is_finisher = (
                    str(linked.get("list") or "") == "AdditionalAttacks"
                    or ability_id.casefold().endswith("_finisher")
                )
                ids.append({
                    "id": ability_id,
                    "selector_id": selector_id,
                    "label": (
                        f"{family} finisher" if is_finisher
                        else f"{family} {position}" if position else family
                    ),
                })
        return ids

    def resolve_weapon(weapon_id, level):
        row = weapon_rows.get(str(weapon_id or ""))
        ready = row and row.get(
            "neutral_per_hit_ready" if final_contract else "neutral_base_hit_ready"
        ) is True
        if not ready:
            return None
        multipliers = row.get("damage_multipliers") or []
        if not multipliers:
            return None
        level = max(0, min(int(level or 0), len(multipliers) - 1))
        level_multiplier = _number(multipliers[level])
        if level_multiplier is None:
            return None
        components = []
        component_rows = row.get("components" if final_contract else "base_damage_components") or []
        linked_attacks = weapon_attack_ids(row) if final_contract else []
        for component in component_rows:
            component_id = str(
                component.get("component_id")
                or component.get("weapon_object") or ""
            )
            # Axatana's two katana assets are the left and right halves of one
            # authored dual-katana form. Present that form once; each decoded
            # attack already publishes its complete contact count.
            if weapon_id == "axatana" and component_id == "axatana-right-katana":
                continue
            base = _number(component.get("base_damage"))
            if base is None:
                continue
            adjustment = adjusted_by_key.get((
                str(weapon_id or ""),
                component_id,
                level,
            ))
            if adjustment:
                damage_reduction = _number(adjustment.get("damage_reduction"))
                incoming_multiplier = _number(
                    adjustment.get("incoming_damage_multiplayer")
                )
                target_factor = (
                    (1 + incoming_multiplier) * (1 - damage_reduction)
                    if damage_reduction is not None
                    and incoming_multiplier is not None else None
                )
            else:
                damage_reduction = profile_damage_reduction
                incoming_multiplier = profile_incoming_multiplier
                target_factor = profile_target_factor
            target_ready = target_factor is not None
            moves = []
            compatible_attacks = linked_attacks
            object_name = str(
                component.get("internal_component_id")
                or component.get("weapon_object") or component_id
            )
            if len(component_rows) > 1 and linked_attacks:
                axatana_form = (
                    "axe" if component_id == "axatana-axe"
                    else "dual-katana"
                    if weapon_id == "axatana" else ""
                )
                component_selectors = {
                    str(((ability.get("reference") or {}).get("object_name")) or "")
                    .removesuffix("_C")
                    for ability in component.get("granted_abilities") or []
                    if isinstance(ability, dict)
                }
                row_has_component_selectors = any(
                    (candidate.get("granted_abilities") or [])
                    for candidate in component_rows
                )
                if axatana_form:
                    compatible_attacks = [
                        item for item in linked_attacks
                        if str(
                            (
                                (attacks_by_id.get(item["id"]) or {}).get(
                                    "attack" if contact_contract
                                    else "user_facing_attack"
                                ) or {}
                            ).get("form") or ""
                        ) == axatana_form
                    ]
                elif component_selectors:
                    compatible_attacks = [
                        item for item in linked_attacks
                        if item.get("selector_id") in component_selectors
                    ]
                elif row_has_component_selectors:
                    # A component with no granted attack selector must not
                    # inherit a sibling component's complete moveset.
                    compatible_attacks = []
                else:
                    object_tokens = [
                        token.casefold() for token in object_name.split("_")[2:]
                    ]
                    matched = [
                        item for item in linked_attacks
                        if any(token in item["id"].casefold() for token in object_tokens)
                    ]
                    if matched:
                        compatible_attacks = matched
            if final_contract:
                source_moves = []
                for item in compatible_attacks:
                    source = attacks_by_id.get(item["id"])
                    if not source:
                        continue
                    public_attack = (
                        source.get("attack") or {}
                        if contact_contract
                        else source.get("user_facing_attack") or {}
                    )
                    source_moves.append({
                        **source,
                        "_label": public_attack.get("display_name") or item["label"],
                    })
            else:
                source_moves = []
                for key, label in (("GA_Player_Attack_Light", "Light attack"),
                                   ("GA_Player_Attack_Heavy", "Heavy attack")):
                    source = attacks_by_id.get(key)
                    if source:
                        source_moves.append({**source, "_label": label, "_key": key})
            leveled_base_damage = (
                base * level_multiplier
                + (0 if scoped_damage_contract else float(base_damage_bonus or 0))
            )
            for move in source_moves:
                payload = move.get("payload") or move
                action_formula = move.get("health_formula") or {}
                action_contacts = contacts_by_action.get(
                    str(move.get("ability_id") or ""), []
                )
                if contact_contract:
                    multiplier = _number(
                        action_formula.get("weapon_base_multiplier_max")
                    )
                else:
                    multiplier = _number(payload.get("health_damage_multiplier"))
                if multiplier is None:
                    continue
                damage = leveled_base_damage * multiplier
                target_damage = damage * target_factor if target_ready else None
                health = _number(encounter.get("health"))
                evidence = move.get("montage_evidence") or {}
                hit_windows = evidence.get("hit_windows") or []
                classified_windows = [
                    (_hit_window_kind(window), window) for window in hit_windows
                ]
                chainsaw_windows = [
                    window for kind, window in classified_windows
                    if kind == "conditional_chainsaw"
                ]
                ordinary_windows = [
                    window for kind, window in classified_windows
                    if kind == "ordinary_weapon_hit"
                ]
                unclassified_windows = [
                    window for kind, window in classified_windows
                    if kind == "unclassified_conditional"
                ]
                notify_window_count = int(
                    move.get("contact_count")
                    if contact_contract else evidence.get("hit_window_count") or 1
                )
                # Old contracts did not publish individual window identities.
                # Only classify when that evidence exists; otherwise preserve
                # their verified aggregate contact count.
                window_count = (
                    notify_window_count if contact_contract
                    else len(ordinary_windows) if hit_windows else notify_window_count
                )
                chainsaw_window_count = len(chainsaw_windows)
                total_ready = (
                    bool(move.get("health_formula_resolved"))
                    if contact_contract else
                    bool(move.get("attack_total_ready")) if final_contract else True
                )
                # v3 publishes a sum across all verified contacts. Older event
                # rows publish a per-contact payload and require multiplication.
                total_damage = damage if contact_contract and total_ready else (
                    damage * window_count if total_ready else None
                )
                target_total_damage = None
                if total_ready and target_damage is not None:
                    target_total_damage = (
                        target_damage if contact_contract
                        else target_damage * window_count
                    )
                poise = (
                    _number(move.get("maximum_connected_poise_damage"))
                    if contact_contract else _number(payload.get("poise_damage"))
                )
                total_poise = poise if contact_contract else (
                    poise * window_count if total_ready and poise is not None else None
                )
                exact_contact_multipliers = [
                    _number(contact.get("multiplier_min"))
                    for contact in action_contacts
                    if _number(contact.get("multiplier_min")) is not None
                    and _number(contact.get("multiplier_min"))
                    == _number(contact.get("multiplier_max"))
                ]
                uniform_contact_multiplier = (
                    exact_contact_multipliers[0]
                    if len(exact_contact_multipliers) == window_count
                    and len(set(exact_contact_multipliers)) == 1
                    else None
                )
                exact_contact_poise = [
                    _number(contact.get("poise_damage"))
                    for contact in action_contacts
                    if _number(contact.get("poise_damage")) is not None
                ]
                uniform_contact_poise = (
                    exact_contact_poise[0]
                    if len(exact_contact_poise) == window_count
                    and len(set(exact_contact_poise)) == 1
                    else None
                )
                per_contact_damage = (
                    leveled_base_damage * uniform_contact_multiplier
                    if contact_contract and uniform_contact_multiplier is not None else
                    damage if not contact_contract else None
                )
                target_per_contact_damage = (
                    per_contact_damage * target_factor
                    if contact_contract and per_contact_damage is not None
                    and target_ready else
                    target_damage if not contact_contract else None
                )
                per_contact_poise = (
                    uniform_contact_poise
                    if contact_contract else
                    poise if not contact_contract else None
                )
                boss_poise = _number(encounter.get("poise"))
                poise_immune = encounter.get("poise_immune") is True
                chainsaw_stagger = _number(
                    (chainsaw_stagger_metric or {}).get("value")
                )
                chainsaw_damage_multiplier = _number(
                    (chainsaw_damage_metric or {}).get("value")
                )
                ability_id = str(move.get("ability_id") or move.get("_key") or "")
                moves.append({
                    "key": ability_id,
                    "label": move.get("_label") or attack_label(ability_id),
                    "is_finisher": ability_id.casefold().endswith("_finisher"),
                    "multiplier": multiplier,
                    "damage": per_contact_damage,
                    "damage_display": _display(per_contact_damage),
                    "window_count": window_count,
                    "ordinary_hit_count": window_count,
                    "notify_window_count": notify_window_count,
                    "chainsaw_window_count": chainsaw_window_count,
                    "unclassified_window_count": len(unclassified_windows),
                    "chainsaw_active": bool(chainsaw_stagger_metric),
                    "chainsaw_stagger_per_event": chainsaw_stagger,
                    "chainsaw_stagger_per_event_display": _display(chainsaw_stagger),
                    "chainsaw_stagger_total": (
                        chainsaw_stagger * chainsaw_window_count
                        if chainsaw_stagger is not None else None
                    ),
                    "chainsaw_stagger_total_display": _display(
                        chainsaw_stagger * chainsaw_window_count
                        if chainsaw_stagger is not None else None
                    ),
                    "chainsaw_damage_multiplier": chainsaw_damage_multiplier,
                    "chainsaw_damage_multiplier_display": _display(
                        chainsaw_damage_multiplier
                    ),
                    "continuous": any(
                        bool(window.get("continuous"))
                        for window in evidence.get("hit_windows") or []
                    ),
                    "attack_total_ready": total_ready,
                    "total_damage": total_damage,
                    "total_damage_display": _display(total_damage),
                    "target_damage": target_per_contact_damage,
                    "target_damage_display": _display(target_per_contact_damage),
                    "target_total_damage": target_total_damage,
                    "target_total_damage_display": _display(target_total_damage),
                    "damage_reduction": damage_reduction,
                    "damage_reduction_display": (
                        f"{damage_reduction * 100:.1f}%" if target_ready else " - "
                    ),
                    "hits_to_equal_health": (
                        int(math.ceil(health / (
                            target_total_damage
                            if target_total_damage is not None else total_damage
                        )))
                        if health and health > 0 and (
                            target_total_damage
                            if target_total_damage is not None else total_damage
                        ) and (
                            target_total_damage
                            if target_total_damage is not None else total_damage
                        ) > 0 else None
                    ),
                    "connected_hits_to_equal_health": (
                        int(math.ceil(health / (
                            target_damage
                            if target_damage is not None else damage
                        )))
                        if health and health > 0 and (
                            target_damage
                            if target_damage is not None else damage
                        ) and (
                            target_damage
                            if target_damage is not None else damage
                        ) > 0 else None
                    ),
                    "poise_damage": total_poise,
                    "poise_damage_display": _display(total_poise),
                    "poise_per_hit": per_contact_poise,
                    "poise_per_hit_display": _display(per_contact_poise),
                    "hits_to_break_poise": (
                        int(math.ceil(boss_poise / per_contact_poise))
                        if not poise_immune and boss_poise and boss_poise > 0
                        and per_contact_poise and per_contact_poise > 0
                        else None
                    ),
                    "uses_to_break_poise": (
                        int(math.ceil(boss_poise / total_poise))
                        if not poise_immune and boss_poise and boss_poise > 0
                        and total_poise and total_poise > 0
                        else None
                    ),
                    "target_poise_immune": poise_immune,
                    "confidence": (
                        "Estimated" if window_count > 1 else "Verified"
                    ),
                    "damage_range": bool(
                        contact_contract
                        and _number(action_formula.get("weapon_base_multiplier_min"))
                        != multiplier
                    ),
                    "minimum_total_damage": (
                        leveled_base_damage
                        * _number(action_formula.get("weapon_base_multiplier_min"))
                        if contact_contract
                        and _number(action_formula.get("weapon_base_multiplier_min"))
                        is not None else None
                    ),
                    "recommendation_eligible": not bool(
                        contact_contract and move.get("verified_player_charge")
                    ),
                })
            if attack_class == "ranged" and weapon_id in sidearm_by_weapon:
                activation = sidearm_by_weapon[weapon_id]
                projectile_count = int(
                    activation.get("projectiles_per_base_activation") or 0
                )
                if projectile_count > 0 and activation.get("burst_geometry_exact") is True:
                    activation_total = leveled_base_damage * projectile_count
                    target_activation_total = (
                        activation_total * target_factor if target_ready else None
                    )
                    moves = [{
                        "key": "primary-activation",
                        "label": "Primary activation",
                        "display_label": "Primary activation",
                        "is_finisher": False,
                        "multiplier": 1,
                        "damage": leveled_base_damage if projectile_count == 1 else None,
                        "damage_display": _display(
                            leveled_base_damage if projectile_count == 1 else None
                        ),
                        "window_count": projectile_count,
                        "ordinary_hit_count": projectile_count,
                        "notify_window_count": projectile_count,
                        "chainsaw_window_count": 0,
                        "unclassified_window_count": 0,
                        "attack_total_ready": True,
                        "total_damage": activation_total,
                        "total_damage_display": _display(activation_total),
                        "target_damage": (
                            leveled_base_damage * target_factor
                            if target_ready and projectile_count == 1 else None
                        ),
                        "target_damage_display": _display(
                            leveled_base_damage * target_factor
                            if target_ready and projectile_count == 1 else None
                        ),
                        "target_total_damage": target_activation_total,
                        "target_total_damage_display": _display(target_activation_total),
                        "hits_to_equal_health": (
                            int(math.ceil(_number(encounter.get("health")) / target_activation_total))
                            if _number(encounter.get("health"))
                            and target_activation_total and target_activation_total > 0
                            else None
                        ),
                        "connected_hits_to_equal_health": None,
                        "damage_reduction": damage_reduction,
                        "damage_reduction_display": (
                            f"{damage_reduction * 100:.1f}%"
                            if damage_reduction is not None else " - "
                        ),
                        "poise_damage": None,
                        "poise_damage_display": " - ",
                        "poise_per_hit": None,
                        "poise_per_hit_display": " - ",
                        "hits_to_break_poise": None,
                        "uses_to_break_poise": None,
                        "target_poise_immune": encounter.get("poise_immune") is True,
                        "confidence": (
                            "Estimated" if projectile_count > 1 else "Verified"
                        ),
                        "recommendation_eligible": True,
                        "resolve_cost": _number(
                            activation.get("resolve_cost_per_primary_activation")
                        ),
                        "resolve_cost_display": _display(
                            activation.get("resolve_cost_per_primary_activation")
                        ),
                        "sustained_dps_ready": False,
                    }]
            recommendation_moves = [
                move for move in moves if move.get("recommendation_eligible", True)
            ]
            strongest_damage = max(
                ((move["total_damage"] or move["damage"] or 0)
                 for move in recommendation_moves),
                default=leveled_base_damage,
            )
            strongest_target_damage = max(
                ((
                    move["target_total_damage"]
                    if move["target_total_damage"] is not None
                    else move["target_damage"]
                )
                 for move in recommendation_moves
                 if move["target_total_damage"] is not None
                 or move["target_damage"] is not None),
                default=(leveled_base_damage * target_factor)
                if target_ready else None,
            )
            compact_moves = []
            compact_index = {}
            for move in moves:
                key = (
                    move["label"], move["damage"], move["total_damage"],
                    move["target_damage"], move["target_total_damage"],
                    move["window_count"], move["chainsaw_window_count"],
                    move["poise_damage"],
                    move["uses_to_break_poise"], move["hits_to_equal_health"],
                )
                if key in compact_index:
                    compact_index[key]["variant_count"] += 1
                    continue
                display_move = {**move, "variant_count": 1}
                compact_index[key] = display_move
                compact_moves.append(display_move)

            # A selector can expose the same public combo name with different
            # montage contact counts. Keep the friendly move name, but make the
            # full-connect assumption visible anywhere those rows would
            # otherwise look like duplicates.
            label_counts = {}
            for move in compact_moves:
                label_counts[move["label"]] = label_counts.get(move["label"], 0) + 1
            for move in compact_moves:
                move["display_label"] = move["label"]
                if label_counts[move["label"]] > 1:
                    move["display_label"] = (
                        f'{move["label"]} · {move["window_count"]} hits'
                    )

            def move_damage(move):
                return (
                    move["target_total_damage"] or move["target_damage"]
                    or move["total_damage"] or move["damage"] or 0
                )

            best_damage_move = max(
                (move for move in compact_moves
                 if move.get("recommendation_eligible", True)),
                key=move_damage, default=None,
            )
            best_break_move = min(
                (move for move in compact_moves
                 if move["uses_to_break_poise"]
                 and move.get("recommendation_eligible", True)),
                key=lambda move: (
                    move["uses_to_break_poise"], -move_damage(move), move["label"],
                ),
                default=None,
            )
            direct_impact_damage = leveled_base_damage * (
                target_factor if target_ready else 1
            )
            target_health = _number(encounter.get("health"))
            components.append({
                "source_id": component_id,
                "label": (
                    "Axatana  -  Dual Katanas"
                    if weapon_id == "axatana"
                    and component_id == "axatana-left-katana" else
                    str(component.get("component_name") or "")
                    .replace("â€”", " - ").strip()
                    or _component_label(object_name)
                ),
                "base_damage": base,
                "base_damage_display": _display(base),
                "level_multiplier": level_multiplier,
                "level_multiplier_display": _display(level_multiplier),
                "character_base_damage_bonus": (
                    0 if scoped_damage_contract else float(base_damage_bonus or 0)
                ),
                "character_base_damage_bonus_display": _display(
                    0 if scoped_damage_contract else base_damage_bonus
                ),
                "leveled_base_damage": leveled_base_damage,
                "leveled_base_damage_display": _display(leveled_base_damage),
                "moves": moves,
                "compact_moves": compact_moves,
                "best_damage_move": best_damage_move,
                "best_break_move": best_break_move,
                "strongest_damage": strongest_damage,
                "strongest_damage_display": _display(strongest_damage),
                "target_adjusted_ready": target_ready,
                "target_adjustment_source": (
                    "weapon_matrix" if adjustment
                    else "published_target_profile" if target_ready else ""
                ),
                "target_factor": target_factor,
                "target_factor_display": (
                    f"{_display(target_factor)}×" if target_ready else " - "
                ),
                "target_context": target_context if target_ready else "",
                "damage_reduction": damage_reduction,
                "incoming_damage_multiplier": incoming_multiplier,
                "target_base_damage": (
                    leveled_base_damage * target_factor
                    if target_ready else None
                ),
                "target_base_damage_display": _display(
                    leveled_base_damage * target_factor
                    if target_ready else None
                ),
                "direct_impacts_to_equal_health": (
                    int(math.ceil(target_health / direct_impact_damage))
                    if target_health and target_health > 0
                    and direct_impact_damage > 0 else None
                ),
                "attack_total_ready": bool(row.get("attack_total_ready")),
                "strongest_target_damage": strongest_target_damage,
                "strongest_target_damage_display": _display(
                    strongest_target_damage,
                ),
                "delivery_kind": (
                    "projectile" if str(row.get("weapon_type") or "") == "sidearm"
                    else "melee"
                ),
                "base_poise_damage": _number(component.get("base_poise_damage")),
                "base_poise_damage_display": _display(
                    component.get("base_poise_damage")
                ),
                "projectile_values": [
                    {
                        "key": str(value.get("name") or ""),
                        "label": {
                            "SplashDamageAmount": "Splash damage value",
                            "SplashStaggerDamage": "Splash stagger value",
                            "ShouldBufferPayload": "Buffered payload",
                            "bHasDamageFalloff": "Damage falloff",
                        }.get(
                            str(value.get("name") or ""),
                            str(value.get("name") or "Projectile value"),
                        ),
                        "value": value.get("value"),
                        "display": (
                            "Yes" if value.get("value") is True
                            else "No" if value.get("value") is False
                            else _display(value.get("value"))
                        ),
                    }
                    for value in component.get("projectile_values") or []
                    if isinstance(value, dict)
                ],
                "projectile_payloads": _projectile_payload_rows(component),
            })
        return {
            "weapon_id": weapon_id,
            "name": reference_names.get(weapon_id, weapon_id),
            "level": level,
            "components": components,
        }

    selected = resolve_weapon(
        (primary or {}).get("source_id"), (primary or {}).get("level", 0),
    )
    selected_best_component = max(
        (selected or {}).get("components") or [],
        key=lambda item: (
            item["strongest_target_damage"]
            if item["strongest_target_damage"] is not None
            else item["strongest_damage"]
        ),
        default=None,
    )
    selected_level = int((primary or {}).get("level") or 0)
    ranking = []
    allowed_kinds = (
        {None, "sidearm", "support"}
        if attack_class == "ranged" else {None, "melee"}
    )
    for weapon_id in weapon_rows:
        if reference_kinds.get(weapon_id) not in allowed_kinds:
            continue
        resolved = resolve_weapon(weapon_id, selected_level)
        if not resolved or not resolved["components"]:
            continue
        if attack_class == "melee" and not any(
            component.get("moves") for component in resolved["components"]
        ):
            continue
        strongest = max(
            resolved["components"], key=lambda item: (
                item["strongest_target_damage"]
                if item["strongest_target_damage"] is not None
                else item["strongest_damage"]
            ),
        )
        ranked_damage = (
            strongest["strongest_target_damage"]
            if strongest["strongest_target_damage"] is not None
            else strongest["strongest_damage"]
        )
        ranking.append({
            "weapon_id": weapon_id,
            "name": resolved["name"],
            "level": resolved["level"],
            "component": strongest["label"],
            "action": (
                (strongest.get("best_damage_move") or {}).get("display_label")
                or (strongest.get("best_damage_move") or {}).get("label")
                or "Base component"
            ),
            "contacts": (
                (strongest.get("best_damage_move") or {}).get("window_count")
            ),
            "damage": ranked_damage,
            "damage_display": _display(ranked_damage),
            "target_adjusted": strongest["strongest_target_damage"] is not None,
            "equipped": weapon_id == (primary or {}).get("source_id"),
        })
    ranking.sort(key=lambda item: (-item["damage"], item["name"].casefold()))
    for index, row in enumerate(ranking, 1):
        row["rank"] = index
    best_ranked_weapon = ranking[0] if ranking else None
    equipped_ranked_weapon = next((
        row for row in ranking if row.get("equipped")
    ), None)
    best_ranked_gain_percent = None
    if (
        best_ranked_weapon and equipped_ranked_weapon
        and equipped_ranked_weapon["damage"] > 0
    ):
        best_ranked_gain_percent = max(
            0.0,
            (
                best_ranked_weapon["damage"]
                / equipped_ranked_weapon["damage"] - 1
            ) * 100,
        )
    profile_available = bool(
        encounter.get("profile_status") == "published"
        or encounter.get("combat_profile_available")
        or _number(encounter.get("health")) is not None
        or _number(encounter.get("poise")) is not None
        or encounter.get("resistances")
    )
    target_adjusted = any(
        component.get("target_adjusted_ready")
        for component in (selected or {}).get("components") or []
    )
    target_adjustment_source = next((
        component.get("target_adjustment_source")
        for component in (selected or {}).get("components") or []
        if component.get("target_adjustment_source")
    ), "")
    target_factor = next((
        component.get("target_factor")
        for component in (selected or {}).get("components") or []
        if component.get("target_factor") is not None
    ), None)
    target_damage_reduction = next((
        component.get("damage_reduction")
        for component in (selected or {}).get("components") or []
        if component.get("damage_reduction") is not None
    ), None)
    target_incoming_multiplier = next((
        component.get("incoming_damage_multiplier")
        for component in (selected or {}).get("components") or []
        if component.get("incoming_damage_multiplier") is not None
    ), None)
    native_order_verified = bool(
        target_contract.get("native_damage_order_verified") is True
        or (encounter.get("target_adjustment") or {}).get(
            "native_order_verified"
        ) is True
    )
    return {
        "available": bool(selected and selected["components"]),
        "selected": selected,
        "best_component": selected_best_component,
        "components": (selected or {}).get("components") or [],
        "moves": [row for component in (selected or {}).get("components") or [] for row in component["moves"]],
        "ranking": ranking,
        "best_ranked_weapon": best_ranked_weapon,
        "equipped_ranked_weapon": equipped_ranked_weapon,
        "best_ranked_gain_percent": best_ranked_gain_percent,
        "best_ranked_gain_percent_display": (
            f"{best_ranked_gain_percent:.1f}%"
            if best_ranked_gain_percent is not None else " - "
        ),
        "ready_weapon_count": len(ranking),
        "total_weapon_count": sum(
            1 for weapon_id in weapon_rows
            if reference_kinds.get(weapon_id) in allowed_kinds
        ),
        "attack_class": attack_class,
        "window_semantics": {
            kind: sum(
                1 for attack in attack_rows
                for window in (attack.get("montage_evidence") or {}).get(
                    "hit_windows"
                ) or []
                if _hit_window_kind(window) == kind
            )
            for kind in (
                "ordinary_weapon_hit", "conditional_chainsaw",
                "unclassified_conditional",
            )
        },
        "formula": ((calculator.get("formulas") or {}).get("neutral_per_hit") if final_contract else calculator.get("formula")),
        "target_profile_available": profile_available,
        "target_adjusted": target_adjusted,
        "damage_basis_label": (
            "Target-adjusted damage" if target_adjusted
            else "Raw damage estimate"
        ),
        "damage_basis_explanation": (
            (
                "The verified baseline target state has 0% damage reduction "
                "and a 0% incoming-damage modifier, producing a 1× final "
                "multiplier. This is target-adjusted damage; it matches the "
                "pre-defense number because this target has no baseline modifier."
                if target_factor == 1 else
                f"The published target profile applies a {_display(target_factor)}× "
                "final damage multiplier."
            )
            if target_adjusted
            and target_adjustment_source == "published_target_profile" else
            f"Uses {target_context.lower()} and the verified native "
            "weapon-by-target damage adjustment."
            if target_adjusted else
            "The target profile supplies health, poise, and status values, "
            "but no verified native damage adjustment is available for this "
            "encounter. Weapon damage is shown before target defenses."
            if profile_available else
            "No verified target combat profile or native damage adjustment is "
            "available. Weapon damage is shown before target defenses."
        ),
        "target_adjustment_source": target_adjustment_source,
        "target_factor": target_factor,
        "target_factor_display": (
            f"{_display(target_factor)}×" if target_factor is not None else " - "
        ),
        "target_damage_reduction_display": (
            f"{_display(target_damage_reduction * 100)}%"
            if target_damage_reduction is not None else " - "
        ),
        "target_incoming_multiplier_display": (
            f"{_display(target_incoming_multiplier * 100)}%"
            if target_incoming_multiplier is not None else " - "
        ),
        "native_order_verified": native_order_verified,
        "target_formula": str(
            target_contract.get("formula")
            or (encounter.get("target_adjustment") or {}).get("formula")
            or ""
        ),
        "target_context": target_context if selected_rows or profile_context else "",
        "attack_event_count": len(attack_rows) if final_contract else len(attacks_by_id),
    }


def build_weapon_combat_context(weapon, release=None, level=20):
    """Expose verified neutral attack rows for an MS2 weapon detail page."""
    level = max(0, min(int(level or 0), 20))
    references = build_reference_data(release).get("weapons") or []
    context = _neutral_base_hit_context(
        {},
        {"source_id": weapon.get("source_id"), "level": level},
        references,
        release,
    )
    return {
        "combat_level": level,
        "weapon_combat": context,
    }


def build_matchup_context(
    encounter, snapshot=None, release=None, ng_plus=0, temporary_state=None,
):
    """Return an MS2-only matchup model for one encounter and loadout."""
    snapshot = snapshot or {}
    ng_plus = max(0, int(ng_plus or 0))
    progression = _boss_progression(encounter, release, ng_plus)
    encounter = dict(encounter)
    if progression["health"] is not None:
        encounter["health"] = progression["health"]
        encounter["health_display"] = _display(progression["health"])
    refs = build_reference_data(release)
    loadout = (
        present_snapshot(snapshot, release, temporary_state=temporary_state)
        if snapshot else None
    )
    passive_health_multiplier = _number(
        ((loadout or {}).get("calculations") or {}).get(
            "permanent_pickup_passive_enemy_health_multiplier"
        )
    )
    if (
        passive_health_multiplier is not None
        and passive_health_multiplier > 0
        and encounter.get("health") is not None
    ):
        encounter["unmodified_health"] = encounter["health"]
        encounter["unmodified_health_display"] = encounter.get(
            "health_display", _display(encounter["health"])
        )
        encounter["health"] = float(encounter["health"]) * passive_health_multiplier
        encounter["health_display"] = _display(encounter["health"])
        encounter["health_adjustment_label"] = (
            f"Equipped passive pickup: "
            f"{(1 - passive_health_multiplier) * 100:.0f}% lower max health"
        )
    primary = (loadout or {}).get("primary")
    sidearm = (loadout or {}).get("sidearm")
    character_base_damage_bonus = _number(
        ((loadout or {}).get("calculations") or {}).get(
            "character_base_damage_bonus"
        )
    ) or 0
    damage_metric = _weapon_metric(primary, "Damage")
    base_hit = _neutral_base_hit_context(
        encounter, primary, refs.get("weapons") or [], release, ng_plus,
        base_damage_bonus=character_base_damage_bonus,
    )
    sidearm_hit = _neutral_base_hit_context(
        encounter, sidearm, refs.get("weapons") or [], release, ng_plus,
        attack_class="ranged", base_damage_bonus=character_base_damage_bonus,
    ) if sidearm else {
        "available": False, "components": [], "moves": [], "ranking": [],
    }
    shell_actions = _shell_action_context(encounter, loadout, release)

    return {
        "encounter": encounter,
        "boss": encounter,
        "loadout": loadout,
        "primary": primary,
        "sidearm": sidearm,
        "primary_damage_metric": damage_metric,
        "base_hit": base_hit,
        "sidearm_hit": sidearm_hit,
        "status_plan": _resistance_plan(encounter),
        "break_matchup": _break_matchup(encounter, loadout, shell_actions),
        "shell_actions": shell_actions,
        "manual_shells": refs.get("shells") or [],
        "manual_weapons": refs.get("weapons") or [],
        "source_release": str((release or {}).get("steam_build_id") or ""),
        "boss_progression": progression,
        "boundaries": [
            "Weapon damage uses verified base component × weapon-level "
            "multiplier × selected attack multiplier for all 16 weapons.",
            "Harbinger Shell Health is an additive percentage of the selected "
            "Shell's base maximum health. Shell Ability Damage applies only to "
            "damage tagged as a Shell ability.",
            "Critical Chance and Critical Damage are shown from character "
            "progression, but ordinary matchup hits remain non-critical; no "
            "critical roll is invented for an attack.",
            "Charged branches require an explicit authored charge selection. "
            "They are not silently used to rank ordinary attacks.",
            "New Game Plus changes target health and enemy outgoing damage; "
            "it does not multiply player weapon damage or stop at NG+10.",
            "Harbinger level costs use the verified C_PlayerLevelingCost curve. "
            "Each level is evaluated and truncated separately before multi-level "
            "costs are summed.",
            "Boss-adjusted damage uses the verified native final-damage order "
            "where this encounter has a published combat profile; other fights "
            "remain explicitly neutral-only.",
            "The release links 95 player attacks to montages. Ordinary weapon "
            "hit windows and conditional notify windows are classified before "
            "any attack total is calculated.",
            "Poise damage triggers the PoiseBroken stagger state. Break Damage "
            "depletes Break Resistance toward the separate Broken/riposte state.",
            "Poise regeneration is blocked for five seconds after poise damage; "
            "contacts within one finisher do not naturally regenerate between hits.",
            "Boss defeat counts are not inferred from isolated attack rows. "
            "The current data identifies finisher entries but does not verify "
            "their input timing, interruption rules, or a full rotation model.",
            "Bleed, Frost, Shock, and Curse values are boss resistance values. "
            "Exact applications require the selected attack's buildup payload.",
            "Conditional Tarstone effects stay visible and are applied only when "
            "their trigger is part of the selected combat action.",
            "Permanent-pickup inventory and lifetime Found count are separate. "
            "Found count selects the authored familiarity stage; owning another "
            "copy does not increase familiarity.",
            "An equipped permanent pickup's active effect is a use action, not an "
            "always-on buff. Its passive stage is applied only to a supported "
            "matchup stat.",
            "Legendary Tar and Revered Gland healing increments and Weltcap's "
            "final proportional passive formula remain excluded until runtime "
            "validation supplies exact values.",
        ],
    }
