"""Shared spell-detail data access for Soulslike game apps."""

from functools import lru_cache
import json
import math
from pathlib import Path
import re
from urllib.parse import urlencode

from sqlalchemy import text

from app.db import get_db_session


_MAGIC_ACQUISITIONS_PATH = (
    Path(__file__).resolve().parents[1]
    / "elden_ring" / "data" / "magic_acquisitions.json"
)

_KNOWN_SPELL_ACQUISITIONS = {
    "Adula's Moonblade": {
        "location_region": "Moonlight Altar",
        "location_subarea": "Cathedral of Manus Celes",
        "acquisition_type": "Boss reward",
        "acquisition_detail": (
            "Defeat Glintstone Dragon Adula at the Cathedral of Manus Celes "
            "on Moonlight Altar."
        ),
        "map_layer": "lands_between",
        "map_x": 1765.6,
        "map_y": 5802.5,
        "map_kind": "boss",
        "map_query": "Glintstone Dragon Adula",
    },
}


def _combat_profile_rows(combat_profile):
    """Group identical regulation contacts without implying a hit sequence."""
    grouped = []
    indexes = {}
    for mode in (combat_profile or {}).get("modes") or []:
        key = (
            str(mode.get("label") or "Contact"),
            float(mode.get("flat_stance") or 0),
        )
        if key not in indexes:
            indexes[key] = len(grouped)
            grouped.append({
                "label": key[0],
                "stance_damage": key[1],
                "variant_count": 0,
                "verified_contacts": 0,
            })
        row = grouped[indexes[key]]
        row["variant_count"] += 1
        row["verified_contacts"] += len(mode.get("contacts") or [])
    return grouped


def _combat_presentation(spell_name, combat_profile):
    """Translate verified regulation contacts into player-facing terms."""
    rows = _combat_profile_rows(combat_profile)
    if spell_name == "Adula's Moonblade":
        by_stance = {row["stance_damage"]: row for row in rows}
        if 8.5 in by_stance and 3.5 in by_stance:
            return {
                "rows": [
                    {"label": "Magic blade hit", "stance_damage": 8.5},
                    {"label": "Frost projectile hit", "stance_damage": 3.5},
                ],
                "note": (
                    "The blade and its frost projectile are separate contacts. "
                    "The repeated 8.5 regulation records support different "
                    "direct-contact cast references; they do not mean the spell "
                    "hits six times."
                ),
            }

    # A repeated label with different values cannot be explained safely without
    # a spell-specific action/contact mapping. Hide it instead of inventing
    # player-facing names for internal regulation branches.
    labels = {}
    for row in rows:
        labels.setdefault(row["label"], set()).add(row["stance_damage"])
    if any(len(values) > 1 for values in labels.values()):
        return {"rows": [], "note": ""}
    return {
        "rows": [
            {"label": row["label"], "stance_damage": row["stance_damage"]}
            for row in rows
        ],
        "note": "",
    }


def _name_key(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


@lru_cache(maxsize=1)
def _magic_acquisitions():
    with _MAGIC_ACQUISITIONS_PATH.open(encoding="utf-8") as source:
        payload = json.load(source)
    rows = {
        _name_key(row["name"]): row for row in payload.get("records") or []
    }
    aliases = {
        _name_key("Aspect of the Crucible: Breath"):
            _name_key("Aspects of the Crucible: Breath"),
        _name_key("Aspect of the Crucible: Horns"):
            _name_key("Aspects of the Crucible: Horns"),
        _name_key("Gurrang's Beast Claw"):
            _name_key("Gurranq's Beast Claw"),
    }
    for alias, canonical in aliases.items():
        if canonical in rows:
            rows[alias] = rows[canonical]
    return rows


def _acquisition_type(detail):
    value = str(detail or "").casefold()
    if "purchas" in value or "sold by" in value:
        return "Purchase"
    if "remembrance" in value or "reward" in value or "trade" in value:
        return "Reward"
    if "drop" in value or "defeat" in value:
        return "Enemy or boss drop"
    if "quest" in value:
        return "Quest reward"
    return "World discovery"


def _apply_reference_acquisition(record):
    row = _magic_acquisitions().get(_name_key(record.get("name")))
    if not row:
        return
    detail = row.get("acquisition") or ""
    if detail and not record.get("acquisition_detail"):
        record["acquisition_detail"] = detail
    if detail and not record.get("acquisition_type"):
        record["acquisition_type"] = _acquisition_type(detail)


@lru_cache(maxsize=2)
def _map_regions(game):
    from app.questlog_web.er_err_site_release import map_payload

    return tuple(
        marker for marker in map_payload(game).get("markers", [])
        if marker.get("kind") == "region"
    )


def _apply_map_acquisition(record, game):
    from app.questlog_web.er_err_site_release import map_item_acquisitions

    rows = map_item_acquisitions(game, "spell", record.get("name"))
    if not rows:
        return
    row = rows[0]
    layer = row.get("map_layer") or "lands_between"
    x, y = float(row.get("map_x") or 0), float(row.get("map_y") or 0)
    regions = [r for r in _map_regions(game) if r.get("layer") == layer]
    if regions and not record.get("location_region"):
        nearest = min(
            regions,
            key=lambda region: math.hypot(
                float(region.get("x") or 0) - x,
                float(region.get("y") or 0) - y,
            ),
        )
        record["location_region"] = nearest.get("label") or ""
    if not record.get("acquisition_type"):
        record["acquisition_type"] = str(
            row.get("source_type") or "Mapped acquisition"
        ).replace("_", " ").title()
    if row.get("description") and not record.get("acquisition_detail"):
        record["acquisition_detail"] = row["description"]
    game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    record["map_url"] = (
        f"/soulslike/database/{game_slug}/map/?"
        + urlencode({
            "layer": layer,
            "x": round(x),
            "y": round(y),
            "zoom": 8,
            "kinds": "spell",
            "q": record.get("name") or "",
        })
    )


def _apply_known_acquisition(record, game):
    acquisition = _KNOWN_SPELL_ACQUISITIONS.get(record.get("name"))
    if not acquisition:
        return
    for key in (
        "location_region", "location_subarea", "acquisition_type",
        "acquisition_detail",
    ):
        if not record.get(key):
            record[key] = acquisition[key]
    game_slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    record["map_url"] = (
        f"/soulslike/database/{game_slug}/map/"
        f"?layer={acquisition['map_layer']}"
        f"&x={round(acquisition['map_x'])}&y={round(acquisition['map_y'])}"
        f"&zoom=8&kinds={acquisition['map_kind']}"
        f"&q=Glintstone+Dragon+Adula"
    )


def spell_detail_record(game: str, spell_id: int):
    """Return one source-backed Elden Ring or Reforged spell record."""
    if game not in {"elden_ring", "err"} or spell_id < 1:
        return None

    if game == "err":
        from app.questlog_web.err_23101 import spell_detail
        if new_spell := spell_detail(spell_id):
            return new_spell

    is_err_exclusive = game == "err" and spell_id >= 10000
    with get_db_session() as db:
        if is_err_exclusive:
            row = db.execute(
                text(
                    """
                    SELECT id, name, spell_type, fp_cost,
                           slots_used AS slots_required,
                           int_req AS int_requirement,
                           fai_req AS fai_requirement,
                           arc_req AS arc_requirement,
                           school, effect AS description,
                           acquisition AS acquisition_detail,
                           notes, is_new_to_err, is_generator,
                           is_mystic_ash, fp_on_hit
                    FROM sl_err_spells
                    WHERE id=:spell_id
                    LIMIT 1
                    """
                ),
                {"spell_id": spell_id - 10000},
            ).mappings().first()
        else:
            row = db.execute(
                text(
                    """
                SELECT id, name, spell_type, fp_cost, fp_cost_charged,
                       slots_required, int_requirement, fai_requirement,
                       arc_requirement, damage_type, image_url, description,
                       location_region, location_subarea, acquisition_type,
                       acquisition_detail, boss_required, is_missable,
                       ng_plus_only, spoiler_level, school
                FROM sl_spells
                WHERE game='elden_ring' AND id=:spell_id
                LIMIT 1
                    """
                ),
                {"spell_id": spell_id},
            ).mappings().first()
    if not row:
        return None

    record = dict(row)
    if is_err_exclusive:
        record["id"] = spell_id
        record.setdefault("acquisition_type", "Elden Ring Reforged")
        record.setdefault("damage_type", "")
        record.setdefault("image_url", "")
        record.setdefault("location_region", "")
        record.setdefault("location_subarea", "")
        record.setdefault("boss_required", "")
        record.setdefault("is_missable", False)
        record.setdefault("ng_plus_only", False)
        record.setdefault("fp_cost_charged", None)

    from app.questlog_web.views_pages import (
        _builder_name_key,
        _er_err_icon,
        _err_builder_regulation,
        _vanilla_builder_regulation,
    )
    from app.questlog_web.soulslike_database_release import (
        _soulslike_stance_moves,
    )

    regulation = (
        _err_builder_regulation() if game == "err"
        else _vanilla_builder_regulation()
    )
    current = next(
        (
            values
            for name, values in (regulation.get("magic") or {}).items()
            if _builder_name_key(name) == _builder_name_key(record["name"])
        ),
        {},
    )
    requirements = current.get("requirements") or {}
    combat_profile = (
        (_soulslike_stance_moves().get("games") or {})
        .get(game, {})
        .get("spells", {})
        .get(str(current.get("regulation_id")), {})
    )
    combat_presentation = _combat_presentation(record["name"], combat_profile)
    if game == "err":
        from app.elden_ring_reforged.spell_acquisitions import spell_acquisition

        record.update(spell_acquisition(record["name"]))
        record["show_acquisition_routes"] = True
    else:
        _apply_known_acquisition(record, game)
        _apply_reference_acquisition(record)
        _apply_map_acquisition(record, game)
    record.update(
        {
            "fp_cost": current.get("fp_cost", record.get("fp_cost") or 0),
            "stamina_cost": current.get("stamina_cost"),
            "slots_required": current.get(
                "slots", record.get("slots_required") or 0
            ),
            "int_requirement": requirements.get(
                "int", record.get("int_requirement") or 0
            ),
            "fai_requirement": requirements.get(
                "fai", record.get("fai_requirement") or 0
            ),
            "arc_requirement": requirements.get(
                "arc", record.get("arc_requirement") or 0
            ),
            "image_url": _er_err_icon(
                game, "spell", record["name"], record.get("image_url")
            ),
            "regulation_id": current.get("regulation_id"),
            "regulation_verified": bool(current),
            "regulation_version": regulation.get("regulation_version"),
            "combat_profile": combat_profile,
            "combat_profile_rows": combat_presentation["rows"],
            "combat_profile_note": combat_presentation["note"],
            "is_err_exclusive": is_err_exclusive,
        }
    )
    return record
