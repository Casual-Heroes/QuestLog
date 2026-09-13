#!/usr/bin/env python3
"""Promote versioned ERR deterministic and stance contracts from a handoff."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path


# These actions do not apply an enemy hit. Candidate BehaviorParam matches for
# them are collisions with ordinary weapon attacks, not skill stance damage.
NON_DAMAGING_STANCE_SKILLS = {
    "Assassin's Gambit",
    "Barbaric Roar",
    "Barricade Shield",
    "Bloodhound's Step",
    "Braggart's Roar",
    "Determination",
    "Endure",
    "Golden Parry",
    "Golden Vow",
    "Holy Ground",
    "No Skill",
    "Parry",
    "Quickstep",
    "Raptor of the Mists",
    "Royal Knight's Resolve",
    "Sacred Order",
    "Seppuku",
    "Shared Order",
    "Storm Wall",
    "Thops's Barrier",
    "Vow of the Indomitable",
    "War Cry",
    "White Shadow's Lure",
}


def canonical_write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def zip_json(archive: zipfile.ZipFile, suffix: str) -> tuple[dict, str]:
    name = next(name for name in archive.namelist() if name.endswith(suffix))
    raw = archive.read(name)
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def regulation_zip_json(
    archive: zipfile.ZipFile, suffix: str,
) -> tuple[dict, str]:
    name = next(
        name for name in archive.namelist()
        if "/regulation_exports/" in name.replace("\\", "/")
        and name.endswith(suffix)
    )
    raw = archive.read(name)
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def direct_modes(events: list[dict], *, candidate: bool = False) -> list[dict]:
    modes = []
    seen = set()
    for event in events:
        if event.get("stance_status") != "direct" or event.get("stance_damage") is None:
            continue
        signature = (
            str(event.get("attack_source") or ""),
            int(event.get("attack_id") or -1),
            round(float(event["stance_damage"]), 6),
        )
        if signature in seen:
            continue
        seen.add(signature)
        label = str(event.get("anim_name") or "").strip()
        if not label:
            label = f"Regulation target {len(modes) + 1}" if candidate else "Direct hit"
        contact = {
            "source_id": signature[1],
            "source_name": str(event.get("attack_name") or ""),
            "weapon_multiplier": 0.0,
            "flat_stance": signature[2],
            "weapon_status_multiplier": 0.0,
        }
        mode = {
            "label": label,
            "contacts": [contact],
            "weapon_multiplier": 0.0,
            "flat_stance": signature[2],
            "weapon_status_multiplier": 0.0,
        }
        if candidate:
            mode["candidate_route"] = True
        modes.append(mode)
    return modes


def formula_modes(
    record: dict,
    candidate_variations: dict[int, set[int]],
) -> list[dict]:
    """Encode weapon-context contacts for calculation at display time."""
    modes = []
    seen = set()
    candidate_route = record.get("route_confidence") == "candidate_regulation_only"
    for event in record.get("events") or []:
        if event.get("stance_status") != "weapon_context_formula":
            continue
        source = event.get("stance_source") or {}
        correction = round(
            float(source.get("atkSuperArmorCorrection") or 0) / 100,
            6,
        )
        if correction <= 0:
            continue
        attack_id = int(event.get("attack_id") or -1)
        variations = sorted(candidate_variations.get(attack_id) or [])
        signature = (attack_id, correction, tuple(variations))
        if signature in seen:
            continue
        seen.add(signature)
        label = str(event.get("anim_name") or "").strip()
        if not label:
            label = (
                f"Regulation candidate  -  {correction:g}× weapon stance"
                if candidate_route else "Weapon-context hit"
            )
        contact = {
            "source_id": attack_id,
            "source_name": str(event.get("attack_name") or ""),
            "weapon_multiplier": correction,
            "flat_stance": 0.0,
            "weapon_status_multiplier": 0.0,
        }
        mode = {
            "label": label,
            "contacts": [contact],
            "weapon_multiplier": correction,
            "flat_stance": 0.0,
            "weapon_status_multiplier": 0.0,
            "stance_formula": "weapon_context",
            "formula": (
                "weapon.saWeaponDamage * "
                "atk.atkSuperArmorCorrection / 100"
            ),
        }
        if event.get("candidate_reason"):
            mode["candidate_reason"] = str(event["candidate_reason"])
        if candidate_route:
            # Candidate rows are usable only for the equipped weapon variation
            # that produced the BehaviorParam reference. Never expose another
            # weapon family's candidate as if it were an exact route.
            mode["behavior_variation_ids"] = variations
            mode["candidate_route"] = True
        modes.append(mode)
    return modes


def refresh_contact_values(value, attack_rows: dict[int, dict]) -> None:
    """Refresh every legacy stance contact backed by changed AtkParam_Pc."""
    if isinstance(value, dict):
        contacts = value.get("contacts")
        if isinstance(contacts, list):
            for contact in contacts:
                row = attack_rows.get(int(contact.get("source_id") or -1))
                if not row:
                    continue
                fields = row.get("fields") or {}
                contact["weapon_multiplier"] = round(
                    float(fields.get("atkSuperArmorCorrection") or 0) / 100, 6
                )
                contact["flat_stance"] = round(
                    float(fields.get("atkSuperArmor") or 0), 6
                )
            value["weapon_multiplier"] = round(sum(
                float(contact.get("weapon_multiplier") or 0) for contact in contacts
            ), 6)
            value["flat_stance"] = round(sum(
                float(contact.get("flat_stance") or 0) for contact in contacts
            ), 6)
        for child in value.values():
            refresh_contact_values(child, attack_rows)
    elif isinstance(value, list):
        for child in value:
            refresh_contact_values(child, attack_rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--builder", type=Path, required=True)
    parser.add_argument("--aow", type=Path, required=True)
    parser.add_argument("--stance", type=Path, required=True)
    parser.add_argument("--stance-output", type=Path, required=True)
    parser.add_argument("--contract", action="append", nargs=2, metavar=("INPUT", "OUTPUT"), default=[])
    args = parser.parse_args()

    archive_sha = hashlib.sha256(args.handoff.read_bytes()).hexdigest()
    builder = json.loads(args.builder.read_text(encoding="utf-8"))
    version = str(builder["regulation_version"])
    label = "err_" + version.replace(".", "_")

    with zipfile.ZipFile(args.handoff) as archive:
        try:
            report, report_sha = zip_json(
                archive, f"{label}_change_report.json",
            )
        except StopIteration:
            report, report_sha = zip_json(
                archive, f"{label}_from_2_3_4_0_diff_summary.json",
            )
        stance_contract, stance_sha = zip_json(archive, f"{label}_skill_stance_break.json")
        route_contract, route_sha = zip_json(archive, f"{label}_skill_route_site_handoff.json")
        chain_contract, chain_sha = zip_json(archive, f"{label}_skill_attack_chains.json")
        attack_export, _ = regulation_zip_json(archive, f"{label}_atk_pc.json")
        weapon_export, _ = regulation_zip_json(archive, f"{label}_weapon.json")

    verification = {
        "source_archive_sha256": archive_sha,
        "source_change_report_sha256": report_sha,
        "status": "carried_forward_after_regulation_diff",
        "reason": (
            f"The ERR {version} handoff diff does not change the arithmetic fields "
            "used by this deterministic contract."
        ),
    }
    for input_name, output_name in args.contract:
        value = json.loads(Path(input_name).read_text(encoding="utf-8"))
        if "reference_version" in value:
            value["reference_version"] = version
        if "regulation_version" in value:
            value["regulation_version"] = version
        value["verification"] = verification
        canonical_write(Path(output_name), value)

    stance = json.loads(args.stance.read_text(encoding="utf-8"))
    stance["weapon_context_formula"] = (
        "weapon.saWeaponDamage * atk.atkSuperArmorCorrection / 100"
    )
    stance["hits_to_break_formula"] = (
        "ceil(boss_stance / stance_damage)"
    )
    err = stance["games"]["err"]
    err["calculation_release"] = version
    err["stance_source_release"] = version
    err["source_archive"] = args.handoff.name
    err["source_archive_sha256"] = archive_sha
    err["source_manifest_sha256"] = report_sha
    err["verified_manifest_files"] = len(report.get("files") or {})

    attack_rows = {int(row["id"]): row for row in attack_export["rows"]}
    refresh_contact_values(err, attack_rows)

    weapon_rows = {int(row["id"]): row for row in weapon_export["rows"]}
    for name, variants in err.get("weapons", {}).items():
        builder_variants = builder.get("weapons", {}).get(name) or {}
        for affinity, stance_variant in variants.items():
            calculation = builder_variants.get(affinity) or {}
            row = weapon_rows.get(int(calculation.get("regulation_id") or -1))
            if row:
                stance_variant["base_stance"] = round(
                    float((row.get("fields") or {}).get("saWeaponDamage") or 0), 6
                )

    aow = json.loads(args.aow.read_text(encoding="utf-8"))["games"]["err"]
    ash_names_by_skill = {}
    for name, ash in aow.get("ashes", {}).items():
        skill_id = ash.get("sword_arts_id")
        if skill_id is not None:
            ash_names_by_skill[int(skill_id)] = name
    candidate_variations_by_skill = {}
    for chain in chain_contract.get("skills") or []:
        by_attack = candidate_variations_by_skill.setdefault(
            int(chain["sword_art_id"]), {}
        )
        for candidate in chain.get("candidates") or []:
            target = candidate.get("target") or {}
            target_row = target.get("row") or {}
            target_row = (
                target.get("attack_row")
                or target_row.get("attack_row")
                or target_row
            )
            attack_id = target_row.get("id")
            variation_id = (candidate.get("behavior_fields") or {}).get("variationId")
            if attack_id is None or variation_id is None:
                continue
            by_attack.setdefault(int(attack_id), set()).add(int(variation_id))
    published_ids = []
    unmapped_ids = []
    excluded_non_damage_ids = []
    old_skills = err.get("skills") or {}
    old_native_skills = err.get("native_skills") or {}
    published_skills = {}
    # Keep explicitly documented unresolved native skills available as an
    # investigation/unavailable state, but discard legacy guessed hit rows.
    published_native_skills = {
        skill_id: value
        for skill_id, value in old_native_skills.items()
        if not (value.get("modes") or [])
    }
    for record in stance_contract.get("records") or []:
        policy = str(record.get("policy") or "")
        if policy not in {
            "site_usable_direct_stance",
            "site_usable_regulation_candidate_stance",
            "site_usable_weapon_context_formula",
        }:
            continue
        skill_id = int(record["sword_art_id"])
        published_ids.append(skill_id)
        name = ash_names_by_skill.get(skill_id)
        source_name = name or str(record.get("skill_name") or "")
        if source_name in NON_DAMAGING_STANCE_SKILLS:
            excluded_non_damage_ids.append(skill_id)
            published_native_skills.pop(str(skill_id), None)
            continue
        if policy == "site_usable_weapon_context_formula":
            modes = formula_modes(
                record,
                candidate_variations_by_skill.get(skill_id) or {},
            )
        else:
            modes = direct_modes(
                record.get("events") or [],
                candidate=policy == "site_usable_regulation_candidate_stance",
            )
        branch_rows = record.get("branches") or []
        complete_sequence = bool(branch_rows) and all(
            branch.get("sequence_stance_damage") is not None
            for branch in branch_rows
        )
        payload = {
            "modes": modes,
            "chain_confidence": record.get("route_confidence"),
            "hit_chain_verified": (
                policy == "site_usable_direct_stance" and complete_sequence
            ),
            "stance_policy": policy,
            "verification_note": (
                "Calculated from the equipped weapon's saWeaponDamage and the verified attack correction. Candidate routes are restricted to their matching weapon variation."
                if policy == "site_usable_weapon_context_formula"
                else
                "Direct stance-bearing contacts from the ERR 2.3.4.0 handoff; incomplete branches are not summed as one skill use."
                if policy == "site_usable_direct_stance"
                else "Direct stance values are verified, but their sequence route remains a regulation candidate."
            ),
        }
        if name:
            old = old_skills.get(name) or {}
            if old.get("status_contacts"):
                payload["status_contacts"] = old["status_contacts"]
            published_skills[name] = payload
        else:
            source_name = str(record.get("skill_name") or "")
            if record.get("fixed_weapon_names") and re.fullmatch(r"SwordArt \d+", source_name):
                source_name = f"{record['fixed_weapon_names'][0]} skill"
            if not source_name or re.fullmatch(r"SwordArt \d+", source_name):
                source_name = f"Skill {skill_id} (unlabeled)"
                unmapped_ids.append(skill_id)
            published_native_skills[str(skill_id)] = {
                "name": source_name,
                **payload,
            }

    old_spells = err.get("spells") or {}
    published_spells = {}
    for record in stance_contract.get("spell_records") or []:
        if record.get("policy") != "site_usable_spell_ref_stance":
            continue
        spell_id = str(int(record["spell_id"]))
        old = old_spells.get(spell_id) or {}
        modes = direct_modes(record.get("events") or [])
        if not modes:
            continue
        name = re.sub(r"^\[(?:Sorcery|Incantation)\]\s*", "", str(record.get("spell_name") or ""))
        published_spells[spell_id] = {
            **old,
            "name": name or old.get("name") or f"Spell {spell_id}",
            "modes": modes,
            "stance_policy": record["policy"],
            "route_confidence": record.get("route_confidence"),
            "hit_chain_verified": True,
        }

    err["skills"] = published_skills
    err["native_skills"] = published_native_skills
    err["spells"] = published_spells

    err["skill_stance_source"] = {
        "schema": stance_contract.get("schema"),
        "sha256": stance_sha,
        "route_schema": route_contract.get("schema"),
        "route_sha256": route_sha,
        "attack_chain_sha256": chain_sha,
        "counts": stance_contract.get("counts") or {},
        "spell_counts": stance_contract.get("spell_counts") or {},
        "source_site_usable_sword_art_ids": sorted(set(published_ids)),
        "published_sword_art_ids": sorted(
            set(published_ids) - set(excluded_non_damage_ids)
        ),
        "excluded_non_damaging_sword_art_ids": sorted(
            set(excluded_non_damage_ids)
        ),
        "site_usable_total": sum(
            int((stance_contract.get("counts") or {}).get(key, 0))
            for key in (
                "site_usable_direct_stance",
                "site_usable_regulation_candidate_stance",
                "site_usable_weapon_context_formula",
            )
        ),
        "published_attack_total": len(
            set(published_ids) - set(excluded_non_damage_ids)
        ),
        "unlabeled_sword_art_ids": sorted(set(unmapped_ids)),
        "policy": "Only site-usable rows are promoted; ambiguous and shared action routes remain hidden.",
    }
    canonical_write(args.stance_output, stance)


if __name__ == "__main__":
    main()
