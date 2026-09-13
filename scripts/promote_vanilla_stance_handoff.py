#!/usr/bin/env python3
"""Promote the vanilla 1.17.1 skill/stance handoff into QuestLog."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

from promote_err_handoff_contracts import (
    NON_DAMAGING_STANCE_SKILLS,
    canonical_write,
    direct_modes,
    formula_modes,
    refresh_contact_values,
    zip_json,
)


SITE_USABLE_POLICIES = {
    "site_usable_direct_stance",
    "site_usable_regulation_candidate_stance",
    "site_usable_weapon_context_formula",
}


def merge_modes(existing: dict, incoming: dict) -> dict:
    """Merge duplicate hotfix records without duplicating identical contacts."""
    result = {**existing, **incoming}
    modes = []
    seen = set()
    for mode in (existing.get("modes") or []) + (incoming.get("modes") or []):
        signature = json.dumps(mode, sort_keys=True, separators=(",", ":"))
        if signature in seen:
            continue
        seen.add(signature)
        modes.append(mode)
    result["modes"] = modes
    if existing.get("status_contacts") and not incoming.get("status_contacts"):
        result["status_contacts"] = existing["status_contacts"]
    return result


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--builder", type=Path, required=True)
    parser.add_argument("--aow", type=Path, required=True)
    parser.add_argument("--stance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    archive_sha = hashlib.sha256(args.handoff.read_bytes()).hexdigest()
    with zipfile.ZipFile(args.handoff) as archive:
        stance_contract, stance_sha = zip_json(
            archive, "vanilla_1_17_1_skill_stance_break.json",
        )
        route_contract, route_sha = zip_json(
            archive, "vanilla_1_17_1_skill_route_site_handoff.json",
        )
        chain_contract, chain_sha = zip_json(
            archive, "vanilla_1_17_1_skill_attack_chains.json",
        )
        attack_export, attack_sha = regulation_zip_json(
            archive, "vanilla_1_17_1_atk_pc.json",
        )
        weapon_export, weapon_sha = regulation_zip_json(
            archive, "vanilla_1_17_1_weapon.json",
        )

    stance = json.loads(args.stance.read_text(encoding="utf-8"))
    stance["weapon_context_formula"] = (
        "weapon.saWeaponDamage * atk.atkSuperArmorCorrection / 100"
    )
    stance["hits_to_break_formula"] = (
        "ceil(boss_stance / stance_damage)"
    )
    vanilla = stance["games"]["elden_ring"]
    vanilla["calculation_release"] = "1.17.1"
    vanilla["stance_source_release"] = "1.17.1"
    vanilla["source_archive"] = args.handoff.name
    vanilla["source_archive_sha256"] = archive_sha

    attack_rows = {int(row["id"]): row for row in attack_export["rows"]}
    refresh_contact_values(vanilla, attack_rows)

    builder = json.loads(args.builder.read_text(encoding="utf-8"))
    weapon_rows = {int(row["id"]): row for row in weapon_export["rows"]}
    for name, variants in vanilla.get("weapons", {}).items():
        builder_variants = builder.get("weapons", {}).get(name) or {}
        for affinity, stance_variant in variants.items():
            calculation = builder_variants.get(affinity) or {}
            source = weapon_rows.get(int(calculation.get("regulation_id") or -1))
            if not source:
                continue
            fields = source.get("fields") or {}
            stance_variant["base_stance"] = round(
                float(fields.get("saWeaponDamage") or 0), 6,
            )
            stance_variant["behavior_variation_id"] = int(
                fields.get("behaviorVariationId") or 0
            )
            stance_variant["native_skill_id"] = int(
                fields.get("swordArtsParamId") or -1
            )

    aow = json.loads(args.aow.read_text(encoding="utf-8"))["games"]["elden_ring"]
    ash_names_by_skill = {
        int(value["sword_arts_id"]): name
        for name, value in (aow.get("ashes") or {}).items()
        if value.get("sword_arts_id") is not None
    }

    candidate_variations_by_skill: dict[int, dict[int, set[int]]] = {}
    for chain in chain_contract.get("skills") or []:
        skill_id = int(chain["sword_art_id"])
        by_attack = candidate_variations_by_skill.setdefault(skill_id, {})
        for candidate in chain.get("candidates") or []:
            target = candidate.get("target") or {}
            target_row = target.get("attack_row") or target.get("row") or {}
            target_row = target_row.get("attack_row") or target_row
            attack_id = target_row.get("id")
            variation_id = (candidate.get("behavior_fields") or {}).get(
                "variationId"
            )
            if attack_id is None or variation_id is None:
                continue
            by_attack.setdefault(int(attack_id), set()).add(int(variation_id))

    old_skills = vanilla.get("skills") or {}
    published_skills = {}
    native_skills = {}
    source_ids = []
    excluded_ids = []
    unlabeled_ids = []
    for record in stance_contract.get("records") or []:
        policy = str(record.get("policy") or "")
        if policy not in SITE_USABLE_POLICIES:
            continue
        skill_id = int(record["sword_art_id"])
        source_ids.append(skill_id)
        name = ash_names_by_skill.get(skill_id)
        source_name = name or str(record.get("skill_name") or "")
        if source_name in NON_DAMAGING_STANCE_SKILLS:
            excluded_ids.append(skill_id)
            continue
        modes = (
            formula_modes(
                record, candidate_variations_by_skill.get(skill_id) or {},
            )
            if policy == "site_usable_weapon_context_formula"
            else direct_modes(
                record.get("events") or [],
                candidate=policy == "site_usable_regulation_candidate_stance",
            )
        )
        if not modes:
            continue
        branches = record.get("branches") or []
        payload = {
            "modes": modes,
            "chain_confidence": record.get("route_confidence"),
            "hit_chain_verified": bool(branches) and all(
                branch.get("sequence_stance_damage") is not None
                for branch in branches
            ),
            "stance_policy": policy,
            "verification_note": (
                "Calculated from the equipped weapon's saWeaponDamage and the verified attack correction. Candidate routes are restricted to their matching weapon variation."
                if policy == "site_usable_weapon_context_formula"
                else
                "Direct stance-bearing contacts from the vanilla 1.17.1 handoff; incomplete branches are not summed as one skill use."
                if policy == "site_usable_direct_stance"
                else
                "Direct stance values are verified, but their sequence route remains a regulation candidate."
            ),
        }
        if name:
            old = old_skills.get(name) or {}
            if old.get("status_contacts"):
                payload["status_contacts"] = old["status_contacts"]
            published_skills[name] = merge_modes(
                published_skills.get(name) or {}, payload,
            )
            continue
        if record.get("fixed_weapon_names") and re.fullmatch(
            r"SwordArt \d+", source_name,
        ):
            source_name = f"{record['fixed_weapon_names'][0]} skill"
        if not source_name or re.fullmatch(r"SwordArt \d+", source_name):
            source_name = f"Skill {skill_id} (unlabeled)"
            unlabeled_ids.append(skill_id)
        key = str(skill_id)
        native_skills[key] = {
            "name": source_name,
            **merge_modes(native_skills.get(key) or {}, payload),
        }

    published_spells = {}
    for record in stance_contract.get("spell_records") or []:
        if record.get("policy") != "site_usable_spell_ref_stance":
            continue
        modes = direct_modes(record.get("events") or [])
        if not modes:
            continue
        spell_id = str(int(record["spell_id"]))
        old = (vanilla.get("spells") or {}).get(spell_id) or {}
        name = re.sub(
            r"^\[(?:Sorcery|Incantation)\]\s*", "",
            str(record.get("spell_name") or ""),
        )
        published_spells[spell_id] = {
            **old,
            "name": name or old.get("name") or f"Spell {spell_id}",
            "modes": modes,
            "stance_policy": record["policy"],
            "route_confidence": record.get("route_confidence"),
            "hit_chain_verified": True,
        }

    vanilla["skills"] = published_skills
    vanilla["native_skills"] = native_skills
    vanilla["spells"] = published_spells
    source_unique = set(source_ids)
    published_unique = source_unique - set(excluded_ids)
    vanilla["skill_stance_source"] = {
        "schema": stance_contract.get("schema"),
        "sha256": stance_sha,
        "route_schema": route_contract.get("schema"),
        "route_sha256": route_sha,
        "attack_chain_sha256": chain_sha,
        "attack_export_sha256": attack_sha,
        "weapon_export_sha256": weapon_sha,
        "counts": stance_contract.get("counts") or {},
        "spell_counts": stance_contract.get("spell_counts") or {},
        "source_site_usable_sword_art_ids": sorted(source_unique),
        "published_sword_art_ids": sorted(published_unique),
        "excluded_non_damaging_sword_art_ids": sorted(set(excluded_ids)),
        "site_usable_total": sum(
            int((stance_contract.get("counts") or {}).get(key, 0))
            for key in SITE_USABLE_POLICIES
        ),
        "published_attack_total": len(published_unique),
        "unlabeled_sword_art_ids": sorted(set(unlabeled_ids)),
        "policy": "Only site-usable rows are promoted; ambiguous and shared action routes remain hidden.",
    }
    vanilla.pop("spell_stance_source", None)
    canonical_write(args.output, stance)


if __name__ == "__main__":
    main()
