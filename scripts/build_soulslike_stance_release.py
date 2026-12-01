#!/usr/bin/env python3
"""Build compact, provenance-pinned ER/ERR player stance-move data."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import zipfile
from pathlib import Path


MOVE_JUDGES = {
    "normal": ((0, "Light attack"),),
    "heavy": ((100, "Heavy attack"), (105, "Charged heavy attack")),
    "jump": ((150, "Jumping light attack"), (160, "Jumping heavy attack")),
}

# ERR's export has blank SwordArtsParam names for some native Fated-weapon
# skills. Preserve player-facing names separately from hit-chain verification:
# a name may be known while the current handoff still lacks the TAE/action link
# required to prove which AtkParam contacts belong to one skill use.
NATIVE_SKILLS = {
    "err": {
        1063: {"name": "Flamelost Upheaval", "attack_ids": ()},
    },
}

STATUS_EFFECT_FIELDS = {
    "poison": "poizonAttackPower",
    "scarlet_rot": "diseaseAttackPower",
    "bleed": "bloodAttackPower",
    "death_blight": "curseAttackPower",
    "frost": "freezeAttackPower",
    "sleep": "sleepAttackPower",
    "madness": "madnessAttackPower",
}


def member(archive: zipfile.ZipFile, suffix: str) -> str:
    return next(name for name in archive.namelist() if name.endswith(suffix))


def load(archive: zipfile.ZipFile, prefix: str, category: str) -> dict:
    current = f"data/{prefix}/{category}.json"
    if current in archive.namelist():
        return json.loads(archive.read(current))
    return json.loads(archive.read(member(archive, f"{prefix}_{category}.json")))


def validate_manifest(archive: zipfile.ZipFile) -> tuple[str, int]:
    if 'handoff.json' in archive.namelist() and 'manifest.json' in archive.namelist():
        from scripts.install_err_2381_map_handoff import _manifest, _members
        _members(archive, 2 * 1024**3)
        manifest = _manifest(archive)
        return hashlib.sha256(archive.read('manifest.json')).hexdigest(), len(manifest['files'])
    manifest_name = member(archive, "manifest_files.json")
    raw = archive.read(manifest_name)
    payload = json.loads(raw)
    entries = payload.get("files", []) if isinstance(payload, dict) else payload
    base = manifest_name.rsplit("/", 1)[0] if "/" in manifest_name else ""
    names = {name.replace("\\", "/"): name for name in archive.namelist()}
    verified = 0
    for entry in entries:
        relative = str(entry.get("file") or entry.get("path") or "").replace("\\", "/")
        if not relative or relative == "manifest_files.json" or relative.startswith("msb_maps_probe/"):
            continue
        actual_name = names.get(f"{base}/{relative}" if base else relative) or names.get(relative)
        if not actual_name:
            raise RuntimeError(f"Manifest member is missing: {relative}")
        data = archive.read(actual_name)
        if len(data) != int(entry["bytes"]) or hashlib.sha256(data).hexdigest() != str(entry["sha256"]).casefold():
            raise RuntimeError(f"Manifest validation failed: {relative}")
        verified += 1
    return hashlib.sha256(raw).hexdigest(), verified


def load_skill_chain_archive(archive_path: Path) -> dict:
    """Load the separately delivered skill-chain investigation bundle."""
    members = {
        "elden_ring": "vanilla_2026_09_01_skill_attack_chains.json",
        "err": "err_2_3_2_2_skill_attack_chains.json",
    }
    action_members = {
        "elden_ring": "vanilla_2026_09_01_c0000_action_events.json",
        "err": "err_2_3_2_2_c0000_action_events.json",
    }
    result = {}
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        for game_key, name in members.items():
            if name not in names:
                raise RuntimeError(f"Skill-chain archive member is missing: {name}")
            raw = archive.read(name)
            payload = json.loads(raw)
            expected_game = "elden_ring" if game_key == "elden_ring" else "err"
            if payload.get("game") != expected_game:
                raise RuntimeError(f"Unexpected game in {name}: {payload.get('game')}")
            action_name = action_members[game_key]
            action_payload = None
            action_sha256 = None
            if action_name in names:
                action_raw = archive.read(action_name)
                action_payload = json.loads(action_raw)
                if action_payload.get("game") != expected_game:
                    raise RuntimeError(
                        f"Unexpected game in {action_name}: {action_payload.get('game')}"
                    )
                action_sha256 = hashlib.sha256(action_raw).hexdigest()
            result[game_key] = {
                "payload": payload,
                "member": name,
                "member_sha256": hashlib.sha256(raw).hexdigest(),
                "action_event_bridge": action_payload is not None,
                "action_member": action_name if action_payload is not None else None,
                "action_member_sha256": action_sha256,
                "action_counts": (action_payload or {}).get("counts") or {},
            }
    result["archive_name"] = archive_path.name
    result["archive_sha256"] = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    return result


def attack_value(row: dict) -> dict:
    fields = row["fields"]
    return {
        "source_id": int(row["id"]),
        "source_name": str(row.get("name") or ""),
        "weapon_multiplier": round(
            float(fields.get("atkSuperArmorCorrection", 0)) / 100, 6
        ),
        "flat_stance": round(float(fields.get("atkSuperArmor", 0)), 6),
        # Weapon status is a point-valued SpEffect, so moves scale the weapon's
        # listed buildup with AtkParam_Pc's point correction rather than its
        # physical motion value or stance multiplier.
        "weapon_status_multiplier": round(
            float(fields.get("statusAilmentAtkPowerCorrectRate_byPoint", 0))
            / 100,
            6,
        ),
    }


def aggregate_mode(label: str, rows: list[dict]) -> dict:
    contacts = [attack_value(row) for row in rows]
    return {
        "label": label,
        "contacts": contacts,
        "weapon_multiplier": round(sum(
            float(contact["weapon_multiplier"]) for contact in contacts
        ), 6),
        "flat_stance": round(sum(
            float(contact["flat_stance"]) for contact in contacts
        ), 6),
        "weapon_status_multiplier": round(sum(
            float(contact["weapon_status_multiplier"]) for contact in contacts
        ), 6),
    }


def grouped_consecutive(rows: list[dict]) -> list[list[dict]]:
    groups = []
    for row in sorted(rows, key=lambda item: int(item["id"])):
        if not groups or int(row["id"]) - int(groups[-1][-1]["id"]) > 1:
            groups.append([])
        groups[-1].append(row)
    return groups


def build_game(archive_path: Path, prefix: str, regulation_path: Path,
               calculation_version: str, stance_version: str,
               game_key: str, skill_chain_source: dict) -> dict:
    regulation = json.loads(regulation_path.read_text(encoding="utf-8"))
    with zipfile.ZipFile(archive_path) as archive:
        manifest_sha256, verified_files = validate_manifest(archive)
        weapon_rows = {
            int(row["id"]): row for row in load(archive, prefix, "weapon")["rows"]
        }
        reinforce_rows = {
            int(row["id"]): row
            for row in load(archive, prefix, "reinforce_weapon")["rows"]
        }
        attack_rows = {
            int(row["id"]): row for row in load(archive, prefix, "atk_pc")["rows"]
        }
        behavior_rows = load(archive, prefix, "behavior_pc")["rows"]
        bullet_rows = {
            int(row["id"]): row for row in load(archive, prefix, "bullet")["rows"]
        }
        sp_effect_rows = {
            int(row["id"]): row
            for row in load(archive, prefix, "sp_effect")["rows"]
        }
        magic_rows = load(archive, prefix, "magic")["rows"]

    # Some params contain later anonymous helper rows for the same
    # variation/judge. Prefer the named player attack rather than allowing a
    # helper row to overwrite the real move link.
    behavior = {}
    for row in behavior_rows:
        fields = row["fields"]
        if int(fields.get("refType", -1)) != 0:
            continue
        key = (
            int(fields.get("variationId", -1)),
            int(fields.get("behaviorJudgeId", -1)),
        )
        attack_id = int(fields.get("refId", -1))
        candidate = attack_rows.get(attack_id)
        if not candidate:
            continue
        current = attack_rows.get(behavior.get(key, -1))
        if current and str(current.get("name") or "").strip():
            continue
        behavior[key] = attack_id
    weapons = {}
    profiles = {}
    move_sets = {}
    for name, variants in regulation.get("weapons", {}).items():
        stance_variants = {}
        for affinity, variant in variants.items():
            source = weapon_rows.get(int(variant["regulation_id"]))
            if not source:
                continue
            fields = source["fields"]
            variation = int(fields.get("behaviorVariationId", 0))
            generic = math.floor(variation / 100) * 100
            if str(variation) not in move_sets:
                moves = {}
                for family, judges in MOVE_JUDGES.items():
                    options = []
                    for judge, label in judges:
                        attack_id = behavior.get((variation, judge))
                        if attack_id is None:
                            attack_id = behavior.get((generic, judge))
                        row = attack_rows.get(attack_id)
                        if row:
                            options.append({"label": label, **attack_value(row)})
                    if options:
                        moves[family] = options
                move_sets[str(variation)] = moves
            reinforce_id = int(fields.get("reinforceTypeId", 0))
            if str(reinforce_id) not in profiles:
                rates = []
                for level in range(int(variant.get("max_upgrade", 25)) + 1):
                    reinforce = reinforce_rows.get(reinforce_id + level)
                    if not reinforce:
                        break
                    rates.append(round(float(
                        reinforce["fields"].get("saWeaponAtkRate", 1)
                    ), 6))
                profiles[str(reinforce_id)] = rates
            stance_variants[affinity] = {
                "base_stance": round(float(fields.get("saWeaponDamage", 0)), 6),
                "behavior_variation_id": variation,
                "reinforce_type_id": reinforce_id,
                "native_skill_id": int(fields.get("swordArtsParamId", -1)),
            }
        if stance_variants:
            weapons[name] = stance_variants

    def bullet_attacks(bullet_id: int) -> list[dict]:
        """Follow a Bullet HitBulletID chain to every stance-bearing hit."""
        rows = []
        seen = set()
        current_id = bullet_id
        while current_id in bullet_rows and current_id not in seen:
            seen.add(current_id)
            bullet = bullet_rows[current_id]["fields"]
            attack = attack_rows.get(int(bullet.get("atkId_Bullet", -1)))
            if attack and (
                float(attack["fields"].get("atkSuperArmorCorrection", 0))
                or float(attack["fields"].get("atkSuperArmor", 0))
            ):
                rows.append(attack)
            current_id = int(bullet.get("HitBulletID", -1))
        return rows

    def status_effects(effect_ids) -> dict:
        values = {}
        for effect_id in effect_ids:
            row = sp_effect_rows.get(int(effect_id or -1))
            fields = (row or {}).get("fields") or {}
            for status, field in STATUS_EFFECT_FIELDS.items():
                amount = float(fields.get(field) or 0)
                if amount:
                    values[status] = values.get(status, 0) + amount
        return {
            status: round(amount, 6) for status, amount in values.items()
        }

    def status_effects_use_scaling(effect_ids) -> bool:
        return any(bool(
            ((sp_effect_rows.get(int(effect_id or -1)) or {}).get("fields") or {})
            .get("isUseStatusAilmentAtkPowerCorrect")
        ) for effect_id in effect_ids)

    def attack_status_contact(row: dict) -> dict | None:
        fields = row.get("fields") or {}
        effect_ids = [fields.get(f"spEffectId{index}", -1) for index in range(5)]
        values = status_effects(effect_ids)
        if not values:
            return None
        return {
            "source_id": int(row["id"]),
            "source_name": str(row.get("name") or ""),
            "status": values,
            "repeatable": False,
            "requires_status_scaling": status_effects_use_scaling(effect_ids),
        }

    def bullet_status_contacts(bullet_id: int) -> list[dict]:
        contacts = []
        seen = set()
        current_id = bullet_id
        while current_id in bullet_rows and current_id not in seen:
            seen.add(current_id)
            row = bullet_rows[current_id]
            fields = row.get("fields") or {}
            effect_ids = [
                fields.get(f"spEffectId{index}", -1) for index in range(5)
            ]
            values = status_effects(effect_ids)
            if values:
                contacts.append({
                    "source_id": int(row["id"]),
                    "source_name": str(row.get("name") or ""),
                    "status": values,
                    "repeatable": bool(fields.get("isEndlessHit")),
                    "requires_status_scaling": status_effects_use_scaling(
                        effect_ids
                    ),
                    "life_seconds": round(float(fields.get("life") or 0), 3),
                    "hit_interval_seconds": round(float(
                        fields.get("dmgHitRecordLifeTime") or 0
                    ), 3),
                })
            current_id = int(fields.get("HitBulletID", -1))
        return contacts

    spells = {}
    for spell in magic_rows:
        references = []
        for index in range(1, 11):
            reference = int(spell["fields"].get(f"refId{index}", -1))
            rows = ([attack_rows[reference]] if reference in attack_rows else
                    bullet_attacks(reference))
            if rows:
                references.append({
                    "reference": reference,
                    "rows": rows,
                    "consume_type": int(
                        spell["fields"].get(f"consumeType{index}", 0)
                    ),
                    "root_name": str(
                        (bullet_rows.get(reference) or {}).get("name") or ""
                    ),
                    "status_contacts": (
                        [contact] if reference in attack_rows and (
                            contact := attack_status_contact(attack_rows[reference])
                        ) else bullet_status_contacts(reference)
                    ),
                })
        modes = []
        if references:
            # consumeType 0 starts a cast variant; continuation rows belong to
            # the same simultaneous projectile/contact group.
            groups = []
            for reference in references:
                if not groups or reference["consume_type"] == 0:
                    groups.append([])
                groups[-1].append(reference)
            has_charged = any(
                "charged" in group[0]["root_name"].casefold()
                for group in groups
            )
            signatures = set()
            for mode_index, group in enumerate(groups):
                contacts = [row for reference in group for row in reference["rows"]]
                signature = tuple(int(row["id"]) for row in contacts)
                if signature in signatures:
                    continue
                signatures.add(signature)
                root_name = group[0]["root_name"].casefold()
                label = (
                    "Charged cast" if "charged" in root_name else
                    "Uncharged cast" if has_charged else
                    "Cast" if mode_index == 0 else f"Cast variant {mode_index + 1}"
                )
                if len(contacts) > 1:
                    label += f"  -  {len(contacts)} resolved contacts"
                mode = aggregate_mode(label, contacts)
                mode["status_contacts"] = [
                    contact
                    for reference in group
                    for contact in reference.get("status_contacts") or []
                ]
                modes.append(mode)
        if modes:
            spells[str(spell["id"])] = {
                "name": str(spell.get("name") or "").replace("[Sorcery] ", "").replace("[Incantation] ", ""),
                "modes": modes,
            }

    chain_payload = skill_chain_source[game_key]["payload"]
    chain_by_name = {}
    for chain in chain_payload.get("skills") or []:
        for value in (chain.get("name"), chain.get("sword_art_name")):
            key = str(value or "").strip().casefold()
            if key:
                chain_by_name.setdefault(key, chain)

    skill_rows = {}
    for row in attack_rows.values():
        source_name = str(row.get("name") or "")
        if not source_name.startswith("[AOW] "):
            continue
        name = source_name[6:].strip()
        skill_rows.setdefault(name, []).append(row)
    skills = {}
    for name, rows in skill_rows.items():
        groups = grouped_consecutive(rows)
        chain = chain_by_name.get(name.casefold()) or {}
        skills[name] = {
            "modes": [
                aggregate_mode(
                    "Skill use" if len(groups) == 1 else f"Skill action {index}",
                    group,
                )
                for index, group in enumerate(groups, 1)
            ],
            "chain_confidence": chain.get("confidence") or "legacy_named_attack_rows",
            "candidate_count": int(chain.get("candidate_count") or 0),
        }


    native_skills = {}
    for skill_id, skill in NATIVE_SKILLS.get(game_key, {}).items():
        attack_ids = skill.get("attack_ids") or ()
        rows = [attack_rows[attack_id] for attack_id in attack_ids if attack_id in attack_rows]
        native_skills[str(skill_id)] = {
            "name": skill["name"],
            "modes": [aggregate_mode("Skill use", rows)] if rows else [],
            "hit_chain_verified": bool(rows) and len(rows) == len(attack_ids),
            "chain_confidence": (
                "verified_native_attack_ids" if rows and len(rows) == len(attack_ids)
                else "unresolved_needs_tae_action_mapping"
            ),
            "verification_note": (
                "Flamelost Upheaval is equipped. The new Reforged action "
                "export still does not link this skill to its opening hit or "
                "follow-ups, so an exact stance-break count is not shown yet."
            ),
        }

    return {
        "calculation_release": calculation_version,
        "stance_source_release": stance_version,
        "source_archive": archive_path.name,
        "source_manifest_sha256": manifest_sha256,
        "verified_manifest_files": verified_files,
        "weapons": weapons,
        "profiles": profiles,
        "move_sets": move_sets,
        "spells": spells,
        "skills": skills,
        "native_skills": native_skills,
        "skill_chain_source": {
            "archive": skill_chain_source["archive_name"],
            "archive_sha256": skill_chain_source["archive_sha256"],
            "member": skill_chain_source[game_key]["member"],
            "member_sha256": skill_chain_source[game_key]["member_sha256"],
            "counts": chain_payload.get("counts") or {},
            "action_event_bridge": skill_chain_source[game_key]["action_event_bridge"],
            "action_member": skill_chain_source[game_key]["action_member"],
            "action_member_sha256": skill_chain_source[game_key]["action_member_sha256"],
            "action_counts": skill_chain_source[game_key]["action_counts"],
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vanilla-archive", type=Path, required=True)
    parser.add_argument("--err-archive", type=Path, required=True)
    parser.add_argument("--vanilla-regulation", type=Path, required=True)
    parser.add_argument("--err-regulation", type=Path, required=True)
    parser.add_argument("--skill-chains-archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    skill_chain_source = load_skill_chain_archive(args.skill_chains_archive)
    payload = {
        "formula": "base_stance * upgrade_multiplier * weapon_multiplier + flat_stance",
        "games": {
            "elden_ring": build_game(
                args.vanilla_archive, "vanilla_2026_09_01",
                args.vanilla_regulation, "1.17", "1.17", "elden_ring",
                skill_chain_source,
            ),
            "err": build_game(
                args.err_archive, "err_2_3_2_2", args.err_regulation,
                "2.3.4.0", "2.3.4.0", "err", skill_chain_source,
            ),
        },
    }
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
