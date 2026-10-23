"""Publish ERR 2.3.6.3 v2-only named equipment to the SQL catalog."""

import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.views_pages import (
    _err_builder_regulation,
    _soulslike_aow_regulation,
    _variant_scaling_at_level,
)


WEAPONS = {
    "Stoneshield Claws": {
        "regulation_id": 32400000,
        "weapon_type": "Greatshield",
        "location_region": "Ainsel River / Lake of Rot",
    },
}


def _catalog_scaling_grade(value):
    grade = str(value or "-").strip().upper()
    return grade[:1] if grade[:1] in {"S", "A", "B", "C", "D", "E"} else "-"


class Command(BaseCommand):
    help = "Sync ERR 2.3.6.3 v2-only named equipment into sl_weapons."

    def handle(self, *args, **options):
        regulation = _err_builder_regulation()
        if regulation.get("regulation_version") != "2.3.6.3":
            raise CommandError("The active ERR builder data is not version 2.3.6.3.")
        rules = _soulslike_aow_regulation()["games"]["err"]["weapon_rules"]
        now = int(time.time())
        inserted = 0
        updated = 0
        with get_engine().begin() as db:
            for name, presentation in WEAPONS.items():
                variants = regulation.get("weapons", {}).get(name) or {}
                standard = variants.get("Standard")
                rule = rules.get(name) or {}
                if (
                    not standard
                    or int(standard.get("regulation_id") or 0)
                    != presentation["regulation_id"]
                    or int(rule.get("regulation_id") or 0)
                    != presentation["regulation_id"]
                ):
                    raise CommandError(f"Verified ERR weapon data is incomplete: {name}")
                attack = standard.get("attack") or {}
                requirements = standard.get("requirements") or {}
                scaling = _variant_scaling_at_level(
                    regulation, standard, "err", 0,
                )["grades"]
                native_skill = rule.get("native_skill") or {}
                params = {
                    "game": "err",
                    "name": name,
                    "weapon_type": presentation["weapon_type"],
                    "physical_damage": int(attack.get("0", 0)),
                    "magic_damage": int(attack.get("1", 0)),
                    "fire_damage": int(attack.get("2", 0)),
                    "lightning_damage": int(attack.get("3", 0)),
                    "holy_damage": int(attack.get("4", 0)),
                    "weight": float(standard.get("weight", 0)),
                    **{
                        f"{stat}_scaling": _catalog_scaling_grade(scaling.get(stat))
                        for stat in ("str", "dex", "int", "fai", "arc")
                    },
                    **{
                        f"{stat}_requirement": int(requirements.get(stat, 0))
                        for stat in ("str", "dex", "int", "fai", "arc")
                    },
                    "special_ability": str(native_skill.get("name") or ""),
                    "is_somber": int(standard.get("max_upgrade") == 10),
                    "is_locked_skill": int(bool(rule.get("disable_gem_attr"))),
                    "location_region": presentation["location_region"],
                    "created_at": now,
                }
                existing = db.execute(text(
                    "SELECT id FROM sl_weapons WHERE game=:game AND name=:name "
                    "ORDER BY id LIMIT 1"
                ), params).scalar()
                if existing:
                    params["id"] = int(existing)
                    db.execute(text("""
                        UPDATE sl_weapons SET
                            weapon_type=:weapon_type,
                            physical_damage=:physical_damage,
                            magic_damage=:magic_damage,
                            fire_damage=:fire_damage,
                            lightning_damage=:lightning_damage,
                            holy_damage=:holy_damage,
                            weight=:weight,
                            str_scaling=:str_scaling,
                            dex_scaling=:dex_scaling,
                            int_scaling=:int_scaling,
                            fai_scaling=:fai_scaling,
                            arc_scaling=:arc_scaling,
                            str_requirement=:str_requirement,
                            dex_requirement=:dex_requirement,
                            int_requirement=:int_requirement,
                            fai_requirement=:fai_requirement,
                            arc_requirement=:arc_requirement,
                            special_ability=:special_ability,
                            is_somber=:is_somber,
                            is_locked_skill=:is_locked_skill,
                            location_region=:location_region
                        WHERE id=:id
                    """), params)
                    updated += 1
                else:
                    db.execute(text("""
                        INSERT INTO sl_weapons (
                            game, name, weapon_type,
                            physical_damage, magic_damage, fire_damage,
                            lightning_damage, holy_damage, critical, weight,
                            str_scaling, dex_scaling, int_scaling,
                            fai_scaling, arc_scaling,
                            str_requirement, dex_requirement, int_requirement,
                            fai_requirement, arc_requirement,
                            special_ability, is_somber, is_locked_skill,
                            location_region, created_at
                        ) VALUES (
                            :game, :name, :weapon_type,
                            :physical_damage, :magic_damage, :fire_damage,
                            :lightning_damage, :holy_damage, 100, :weight,
                            :str_scaling, :dex_scaling, :int_scaling,
                            :fai_scaling, :arc_scaling,
                            :str_requirement, :dex_requirement,
                            :int_requirement, :fai_requirement,
                            :arc_requirement, :special_ability,
                            :is_somber, :is_locked_skill,
                            :location_region, :created_at
                        )
                    """), params)
                    inserted += 1

        self.stdout.write(self.style.SUCCESS(
            f"ERR 2.3.6.3 catalog sync complete: {inserted} inserted, "
            f"{updated} updated."
        ))
