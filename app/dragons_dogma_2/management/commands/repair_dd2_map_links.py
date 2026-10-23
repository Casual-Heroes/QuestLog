import json

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.dragons_dogma_2.catalog import GAME_ID
from app.dragons_dogma_2.game_wiki import stable_route_key


class Command(BaseCommand):
    help = "Repair canonical DD2 map links for the active extracted release."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        engine = get_engine()
        with engine.begin() as connection:
            release = connection.execute(text("""
                SELECT id, steam_build_id
                FROM sl_wiki_releases
                WHERE game_id=:game_id AND status='active'
                ORDER BY id DESC LIMIT 1
            """), {"game_id": GAME_ID}).mappings().first()
            if not release:
                raise CommandError("No active DD2 release exists.")

            family_rows = connection.execute(text("""
                SELECT DISTINCT family.stable_id
                FROM sl_wiki_entities family
                JOIN sl_wiki_relations relation
                  ON relation.release_row_id=family.release_row_id
                 AND relation.source_stable_id=family.stable_id
                 AND relation.relation_type='has_variant'
                JOIN sl_wiki_map_placements placement
                  ON placement.release_row_id=relation.release_row_id
                 AND placement.entity_stable_id=relation.target_stable_id
                 AND placement.placement_kind='enemy'
                 AND placement.is_public=1
                WHERE family.release_row_id=:release_id
                  AND family.entity_type='enemy'
                  AND family.canonical_label NOT IN (
                      'Enemy', 'Enemy family', 'Enemy variant'
                  )
                  AND family.is_public=0
            """), {"release_id": release["id"]}).mappings().all()

            region_rows = connection.execute(text("""
                SELECT region.stable_id, region.canonical_label,
                       region.content_scope, region.payload_json
                FROM sl_wiki_map_regions region
                WHERE region.release_row_id=:release_id
                  AND region.is_public=1
                  AND NOT EXISTS (
                      SELECT 1 FROM sl_wiki_entities entity
                      WHERE entity.release_row_id=region.release_row_id
                        AND entity.entity_type IN ('area', 'location')
                        AND LOWER(entity.canonical_label)=
                            LOWER(region.canonical_label)
                  )
                ORDER BY region.canonical_label
            """), {"release_id": release["id"]}).mappings().all()

            result = {
                "release_row_id": release["id"],
                "enemy_families_to_publish": len(family_rows),
                "region_entities_to_create": len(region_rows),
                "applied": bool(options["apply"]),
            }
            if not options["apply"]:
                self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
                return

            if family_rows:
                ids = [row["stable_id"] for row in family_rows]
                placeholders = []
                params = {"release_id": release["id"]}
                for index, stable_id in enumerate(ids):
                    key = f"family_{index}"
                    params[key] = stable_id
                    placeholders.append(f":{key}")
                connection.execute(text(f"""
                    UPDATE sl_wiki_entities
                    SET is_public=1, spoiler_hidden=0,
                        safe_label=canonical_label,
                        search_text=CONCAT_WS(' ', search_text, canonical_label)
                    WHERE release_row_id=:release_id
                      AND stable_id IN ({','.join(placeholders)})
                """), params)

            settlements = {"lorade castletown", "norgandian settlement"}
            for row in region_rows:
                label = str(row["canonical_label"] or "").strip()
                entity_type = (
                    "location" if label.casefold() in settlements else "area"
                )
                connection.execute(text("""
                    INSERT INTO sl_wiki_entities
                        (release_row_id, game_id, steam_build_id, entity_type,
                         stable_id, route_key, canonical_label, safe_label,
                         content_scope, icon_stable_id, spoiler_hidden,
                         is_public, search_text, payload_json)
                    VALUES
                        (:release_id, :game_id, :build_id, :entity_type,
                         :stable_id, :route_key, :label, :label,
                         :content_scope, NULL, 0, 1, :label, :payload_json)
                """), {
                    "release_id": release["id"], "game_id": GAME_ID,
                    "build_id": release["steam_build_id"],
                    "entity_type": entity_type,
                    "stable_id": row["stable_id"],
                    "route_key": stable_route_key(row["stable_id"]),
                    "label": label, "content_scope": row["content_scope"],
                    "payload_json": row["payload_json"],
                })

        self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
        self.stdout.write(self.style.SUCCESS("DD2 map links repaired."))
