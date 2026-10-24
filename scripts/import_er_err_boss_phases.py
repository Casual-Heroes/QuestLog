#!/usr/bin/env python3
"""Build QuestLog's sanitized ER/ERR boss-phase runtime release.

The supplied phase handoff deliberately retains raw event evidence.  This
importer keeps that evidence out of the web payload, joins verified phase
identities to version-matched regulation rows, and emits only gameplay fields
needed by the site.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import zipfile
from pathlib import Path


PHASE_ARCHIVE_SHA256 = (
    "c6c77adcfdbfddbaa60408b6323f81b7199a58cd998370cc42a55bdb2ef8fb95"
)
INDEX_MEMBERS = {
    "elden_ring": (
        "er_1_17_1_boss_phase_index.json",
        "261e15b774004aa5dc0bd55d2f0b89977bd302adbb427f112d3252277d7c47ee",
        "1.17.1",
    ),
    "err": (
        "err_2_3_5_0_boss_phase_index.json",
        "d67aaf2502454be0e223abed096851732cb34b9de176e6375a1a7fca7db1cbed",
        "2.3.5.0",
    ),
}
REGULATION_ARCHIVES = {
    "elden_ring": (
        "377ae1e10b0fb5c7e1c55237d685bb6f0fccde1893743c1b751bcb0c1b50464f",
        "vanilla_1_17_1_npc.json",
        "vanilla_1_17_1_sp_effect.json",
    ),
    "err": (
        "96263b00b97e93dc58dc5f62d9d456ef31e37c9a2073249206f774bf34ec3018",
        "data/regulation_exports/err_2_3_5_0/err_2_3_5_0_npc.json",
        "data/regulation_exports/err_2_3_5_0/err_2_3_5_0_sp_effect.json",
    ),
}

# The handoff resolves event-facing phase identities.  These regulation joins
# use the matching, version-specific boss row families.  No cross-game row is
# ever accepted.
PHASE_NPC_ROWS = {
    "Rennala, Queen of the Full Moon (Raya Lucaria Academy)": (20300024, 20310024),
    "God-Devouring Serpent / Rykard (Volcano Manor)": (47100038, 47101038),
    "Fire Giant (Mountaintops of the Giants)": (47600050, 47601050),
    "Malenia, Blade of Miquella (Elphael, Brace of the Haligtree)": (21200056, 21202056),
    "Maliketh, the Black Blade (Crumbling Farum Azula)": (21100072, 21101072),
    "Hoarah Loux / Godfrey (Leyndell, Ashen Capital)": (47200070, 47210070),
    "Radagon of the Golden Order (Elden Throne)": (21900078, 22000078),
    "Elden Beast (Elden Throne)": (21900078, 22000078),
    "Messmer the Impaler (Scadu Altus)": (51301099, 51410099),
    "Scadutree Avatar (Scaduview)": (52300096, 52300296, 52300396),
    "Promised Consort Radahn (Enir-Ilim)": (52200089, 52201089),
}

SHARED_POOL_KEYS = {
    "Fire Giant (Mountaintops of the Giants)",
    "Maliketh, the Black Blade (Crumbling Farum Azula)",
    "Hoarah Loux / Godfrey (Leyndell, Ashen Capital)",
    "Messmer the Impaler (Scadu Altus)",
    "Promised Consort Radahn (Enir-Ilim)",
}
FULL_REFILL_KEYS = {
    "Malenia, Blade of Miquella (Elphael, Brace of the Haligtree)",
}
POOL_ROW_INDEX = {
    key: 1 for key in SHARED_POOL_KEYS
}

STATUS_FIELDS = {
    "poison": ("resist_poison", "resistCorrectId_poison"),
    "scarlet_rot": ("resist_desease", "resistCorrectId_disease"),
    "bleed": ("resist_blood", "resistCorrectId_blood"),
    "frost": ("resist_freeze", "resistCorrectId_freeze"),
    "sleep": ("resist_sleep", "resistCorrectId_sleep"),
    "madness": ("resist_madness", "resistCorrectId_madness"),
    "death_blight": ("resist_curse", "resistCorrectId_curse"),
}
DAMAGE_RATE_FIELDS = {
    "physical": "neutralDamageCutRate",
    "slash": "slashDamageCutRate",
    "strike": "blowDamageCutRate",
    "pierce": "thrustDamageCutRate",
    "magic": "magicDamageCutRate",
    "fire": "fireDamageCutRate",
    "lightning": "thunderDamageCutRate",
    "holy": "darkDamageCutRate",
}
DEFENSE_FIELDS = {
    "physical": "def_phys",
    "magic": "def_mag",
    "fire": "def_fire",
    "lightning": "def_thunder",
    "holy": "def_dark",
}
KNOWN_DLC_AREA_EFFECT_IDS = {
    20007070, 20007090, 20007120, 20007130, 20007190,
}


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def file_digest(path: Path) -> str:
    return digest(path.read_bytes())


def load_zip_json(archive: zipfile.ZipFile, member: str) -> tuple[dict, bytes]:
    raw = archive.read(member)
    return json.loads(raw), raw


def row_map(payload: dict) -> dict[int, dict]:
    return {int(row["id"]): row for row in payload["rows"]}


def resident_effect_ids(fields: dict) -> list[int]:
    return sorted({
        int(value)
        for field, value in fields.items()
        if field.startswith("spEffectID")
        and isinstance(value, (int, float))
        and int(value) > 0
    })


def area_effect(fields: dict, effects: dict[int, dict]) -> tuple[int | None, dict]:
    for effect_id in resident_effect_ids(fields):
        row = effects.get(effect_id) or {}
        name = str(row.get("name") or "")
        rate = float((row.get("fields") or {}).get("maxHpRate") or 1)
        if (
            name.startswith("Area Scaling")
            or name.startswith("SOTE - Area Scaling")
            or effect_id in KNOWN_DLC_AREA_EFFECT_IDS
        ) and rate > 1:
            return effect_id, row
    return None, {}


def negation(rate: object) -> float:
    value = round((1 - float(rate or 1)) * 100, 3)
    return 0.0 if value == 0 else value


def phase_profile(
    label: str,
    combat_row: dict,
    hp_row: dict,
    effects: dict[int, dict],
    transition_ratio: float | None,
) -> dict:
    fields = combat_row["fields"]
    hp_fields = hp_row["fields"]
    hp_effect_id, hp_effect = area_effect(hp_fields, effects)
    combat_effect_id, combat_effect = area_effect(fields, effects)
    hp_multiplier = float(
        (hp_effect.get("fields") or {}).get("maxHpRate") or 1
    )
    base_hp = int(float(hp_fields.get("hp") or 0))
    area_scaled_hp = math.floor(base_hp * hp_multiplier)
    defense_rates = combat_effect.get("fields") or {}
    base_defense = {
        key: float(fields.get(source) or 0)
        for key, source in DEFENSE_FIELDS.items()
    }
    scaled_defense = {
        key: round(
            base_defense[key]
            * float(defense_rates.get({
                "physical": "physicsDiffenceRate",
                "magic": "magicDiffenceRate",
                "fire": "fireDiffenceRate",
                "lightning": "thunderDiffenceRate",
                "holy": "darkDiffenceRate",
            }[key]) or 1),
            6,
        )
        for key in DEFENSE_FIELDS
    }
    statuses = {}
    for key, (threshold_field, correction_field) in STATUS_FIELDS.items():
        correction_id = fields.get(correction_field)
        statuses[key] = {
            "base_threshold": fields.get(threshold_field),
            "correction_param_id": correction_id,
            "immune": correction_id is None or int(correction_id) < 0,
        }
    return {
        "label": label,
        "name": label.split("·", 1)[-1].strip(),
        "npc_param_id": int(combat_row["id"]),
        "base_hp": base_hp,
        "area_scaled_hp": area_scaled_hp,
        "displayed_max_hp": area_scaled_hp,
        "effective_damage": None,
        "transition_ratio": transition_ratio,
        "transition_percent": (
            round(transition_ratio * 100) if transition_ratio is not None else None
        ),
        "stamina": fields.get("stamina"),
        "stance": fields.get("superArmorDurability"),
        "stance_recovery": fields.get("superArmorRecoverCorrection"),
        "base_defense": base_defense,
        "damage_negation": {
            key: negation(fields.get(source))
            for key, source in DAMAGE_RATE_FIELDS.items()
        },
        "status_resistance": statuses,
        "resident_sp_effect_ids": resident_effect_ids(fields),
        "area_scaling": {
            "source_sp_effect_id": combat_effect_id,
            "source_name": combat_effect.get("name") or "Area scaling",
            "hp_multiplier": hp_multiplier,
            "area_scaled_hp": area_scaled_hp,
            "scaled_defense": scaled_defense,
            "scope": "resident_area_scaling",
            "final_encounter_hp": False,
        },
    }


def transition_ratio(record: dict, phase_index: int) -> float | None:
    if phase_index == 0:
        return None
    previous = (record.get("phases") or [])[phase_index - 1]
    ratio = previous.get("observed_hp_transition_ratio")
    if ratio is not None:
        return float(ratio)
    for transition in record.get("transitions") or []:
        for condition in transition.get("hp_ratio_conditions") or []:
            if condition.get("ratio") is not None:
                return float(condition["ratio"])
    for note in record.get("phase_notes") or []:
        for condition in note.get("conditions") or []:
            if condition.get("ratio") is not None:
                return float(condition["ratio"])
    return None


def health_model(key: str) -> str:
    if key in SHARED_POOL_KEYS:
        return "shared_health_pool"
    if key in FULL_REFILL_KEYS:
        return "full_refill"
    if key.startswith("Asimi, the Sovereign Eternal"):
        return "discarded_remainder"
    return "separate_phase_pools"


def sanitized_record(record: dict, npc_rows: dict, effects: dict) -> dict:
    phases = record.get("phases") or []
    result = {
        "phase_presentation": record["phase_presentation"],
        "phase_contract_status": record["phase_contract_status"],
        "phase_health_model": health_model(record["key"]),
        "phase_sequence": [
            {
                "ordinal": phase["ordinal"],
                "name": phase.get("name") or "Phase",
                "begins_at_percent": (
                    round(ratio * 100) if (ratio := transition_ratio(
                        record, index,
                    )) is not None else None
                ),
            }
            for index, phase in enumerate(phases)
        ],
        "phase_behavior_thresholds": sorted({
            float(condition["ratio"])
            for note in record.get("phase_notes") or []
            for condition in note.get("conditions") or []
            if condition.get("ratio") is not None
        }, reverse=True),
    }
    result["phase_behavior_percentages"] = [
        round(ratio * 100) for ratio in result["phase_behavior_thresholds"]
    ]
    if record["phase_presentation"] == "encounter_components":
        result["encounter_components"] = result["phase_sequence"]
    if record["phase_presentation"] == "encounter_roster":
        roster = record.get("dynamic_roster") or {}
        result["encounter_roster"] = {
            "hostiles": [
                row.get("name") for row in roster.get("possible_hostiles") or []
                if row.get("name")
            ],
            "allies": [
                row.get("name") for row in roster.get("possible_allies") or []
                if row.get("name")
            ],
        }
    if record["phase_presentation"] != "selectable_phase_cards":
        return result
    row_ids = PHASE_NPC_ROWS.get(record["key"])
    if row_ids is None:
        # Asimi's newer map-linked rows are maintained by its independently
        # verified override.  This release adds only presentation metadata.
        if record["key"].startswith("Asimi, the Sovereign Eternal"):
            return result
        raise ValueError(f"Missing phase row contract: {record['key']}")
    if len(row_ids) != len(phases):
        raise ValueError(f"Phase count mismatch: {record['key']}")
    missing = [row_id for row_id in row_ids if row_id not in npc_rows]
    if missing:
        raise ValueError(f"Missing NpcParam rows for {record['key']}: {missing}")
    pool_index = POOL_ROW_INDEX.get(record["key"])
    profiles = {}
    for index, (phase, row_id) in enumerate(zip(phases, row_ids)):
        hp_row_id = row_ids[pool_index] if pool_index is not None else row_id
        key = f"phase_{index + 1}"
        profiles[key] = phase_profile(
            f"Phase {index + 1} · {phase.get('name') or 'Phase'}",
            npc_rows[row_id],
            npc_rows[hp_row_id],
            effects,
            transition_ratio(record, index),
        )
    result["default_phase"] = "phase_1"
    result["phase_profiles"] = profiles
    return result


def build_game(index: dict, npc_payload: dict, effect_payload: dict) -> dict:
    npc_rows = row_map(npc_payload)
    effects = row_map(effect_payload)
    linked = {
        row["key"]: sanitized_record(row, npc_rows, effects)
        for row in index["bosses"]
        if row["phase_contract_status"] == "event_contract_linked"
    }
    selectable = {
        key: row for key, row in linked.items()
        if row["phase_presentation"] == "selectable_phase_cards"
    }
    unresolved = [
        key for key, row in selectable.items()
        if not row.get("phase_profiles") and not key.startswith("Asimi,")
    ]
    if unresolved:
        raise ValueError(f"Unresolved selectable phase profiles: {unresolved}")
    return {
        "game_version": index["game_version"],
        "catalog_bosses": index["summary"]["catalog_bosses"],
        "event_linked_bosses": len(linked),
        "bosses": linked,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase_archive", type=Path)
    parser.add_argument("--er-regulation", required=True, type=Path)
    parser.add_argument("--err-regulation", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if file_digest(args.phase_archive) != PHASE_ARCHIVE_SHA256:
        raise ValueError("Boss phase archive checksum mismatch")
    regulation_paths = {
        "elden_ring": args.er_regulation,
        "err": args.err_regulation,
    }
    games = {}
    with zipfile.ZipFile(args.phase_archive) as phase_archive:
        for game, (member, expected_hash, version) in INDEX_MEMBERS.items():
            index, raw = load_zip_json(phase_archive, member)
            if digest(raw) != expected_hash:
                raise ValueError(f"{game} phase index checksum mismatch")
            if (
                index.get("schema") != "questlog.soulslike.boss_phase_index.v1"
                or index.get("game_version") != version
                or len(index.get("bosses") or [])
                != len({row["key"] for row in index.get("bosses") or []})
            ):
                raise ValueError(f"Invalid {game} phase index")
            regulation_path = regulation_paths[game]
            expected_zip, npc_member, effect_member = REGULATION_ARCHIVES[game]
            if file_digest(regulation_path) != expected_zip:
                raise ValueError(f"{game} regulation archive checksum mismatch")
            with zipfile.ZipFile(regulation_path) as regulation:
                npc, unused_npc_raw = load_zip_json(regulation, npc_member)
                effects, unused_effect_raw = load_zip_json(regulation, effect_member)
            games[game] = build_game(index, npc, effects)
    payload = {
        "schema": "questlog.soulslike.boss_phases.v1",
        "source_archive_sha256": PHASE_ARCHIVE_SHA256,
        "source_index_sha256": {
            game: values[1] for game, values in INDEX_MEMBERS.items()
        },
        "source_regulation_sha256": {
            game: values[0] for game, values in REGULATION_ARCHIVES.items()
        },
        "games": games,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        game: {
            "event_linked": row["event_linked_bosses"],
            "selectable": sum(
                boss["phase_presentation"] == "selectable_phase_cards"
                for boss in row["bosses"].values()
            ),
        }
        for game, row in games.items()
    }, indent=2))


if __name__ == "__main__":
    main()
