from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


DDL = (
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_releases (
        id BIGINT NOT NULL AUTO_INCREMENT,
        game_id VARCHAR(64) NOT NULL,
        steam_build_id BIGINT NOT NULL,
        release_id VARCHAR(191) NOT NULL,
        schema_version VARCHAR(64) NOT NULL,
        manifest_sha256 CHAR(64) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'staged',
        import_receipt_json LONGTEXT NOT NULL,
        created_at BIGINT NOT NULL,
        activated_at BIGINT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_release_identity
            (game_id, steam_build_id, release_id),
        INDEX idx_sl_wiki_release_active (game_id, status, activated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_entities (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        game_id VARCHAR(64) NOT NULL,
        steam_build_id BIGINT NOT NULL,
        entity_type VARCHAR(64) NOT NULL,
        stable_id VARCHAR(191) NOT NULL,
        route_key VARCHAR(191) NOT NULL,
        canonical_label VARCHAR(255) NOT NULL,
        safe_label VARCHAR(255) NOT NULL,
        content_scope VARCHAR(64) NOT NULL DEFAULT 'unresolved',
        icon_stable_id VARCHAR(191) NULL,
        spoiler_hidden TINYINT(1) NOT NULL DEFAULT 0,
        is_public TINYINT(1) NOT NULL DEFAULT 1,
        search_text TEXT NOT NULL,
        payload_json LONGTEXT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_entity (release_row_id, stable_id),
        UNIQUE KEY uq_sl_wiki_route
            (release_row_id, entity_type, route_key),
        INDEX idx_sl_wiki_entity_list
            (release_row_id, entity_type, is_public, canonical_label),
        FULLTEXT KEY ft_sl_wiki_search (safe_label, search_text)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_relations (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        source_stable_id VARCHAR(191) NOT NULL,
        relation_type VARCHAR(64) NOT NULL,
        target_stable_id VARCHAR(191) NOT NULL,
        spoiler_hidden TINYINT(1) NOT NULL DEFAULT 0,
        payload_json LONGTEXT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_relation
            (release_row_id, source_stable_id, relation_type,
             target_stable_id),
        INDEX idx_sl_wiki_relation_target
            (release_row_id, target_stable_id, relation_type)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_assets (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        stable_id VARCHAR(191) NOT NULL,
        relative_path VARCHAR(512) NOT NULL,
        sha256 CHAR(64) NOT NULL,
        mime_type VARCHAR(64) NOT NULL,
        byte_count BIGINT NOT NULL,
        width INT NULL,
        height INT NULL,
        is_usable TINYINT(1) NOT NULL DEFAULT 0,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_asset (release_row_id, stable_id),
        UNIQUE KEY uq_sl_wiki_asset_path (release_row_id, relative_path)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_map_layers (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        layer_id VARCHAR(191) NOT NULL,
        content_scope VARCHAR(64) NOT NULL,
        asset_stable_id VARCHAR(191) NOT NULL,
        width INT NOT NULL,
        height INT NOT NULL,
        payload_json LONGTEXT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_map_layer (release_row_id, layer_id),
        INDEX idx_sl_wiki_map_layer_scope (release_row_id, content_scope)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_map_regions (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        stable_id VARCHAR(191) NOT NULL,
        canonical_label VARCHAR(255) NOT NULL,
        content_scope VARCHAR(64) NOT NULL,
        is_public TINYINT(1) NOT NULL DEFAULT 1,
        payload_json LONGTEXT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_map_region (release_row_id, stable_id),
        INDEX idx_sl_wiki_map_region_list
            (release_row_id, is_public, canonical_label)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_map_local_layers (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        stable_id VARCHAR(191) NOT NULL,
        location_stable_id VARCHAR(191) NOT NULL,
        content_scope VARCHAR(64) NOT NULL,
        floor_number INT NOT NULL,
        is_dungeon TINYINT(1) NOT NULL DEFAULT 0,
        payload_json LONGTEXT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_map_local_layer (release_row_id, stable_id),
        INDEX idx_sl_wiki_map_local_location
            (release_row_id, location_stable_id, floor_number)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_map_placements (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        stable_id VARCHAR(191) NOT NULL,
        entity_stable_id VARCHAR(191) NULL,
        placement_kind VARCHAR(64) NOT NULL,
        content_scope VARCHAR(64) NOT NULL,
        pixel_x DOUBLE NOT NULL,
        pixel_y DOUBLE NOT NULL,
        world_x DOUBLE NOT NULL,
        world_y DOUBLE NOT NULL,
        world_z DOUBLE NOT NULL,
        primary_region_id VARCHAR(191) NULL,
        primary_location_id VARCHAR(191) NULL,
        has_loot TINYINT(1) NOT NULL DEFAULT 0,
        has_quest_condition TINYINT(1) NOT NULL DEFAULT 0,
        spoiler_hidden TINYINT(1) NOT NULL DEFAULT 0,
        is_public TINYINT(1) NOT NULL DEFAULT 1,
        payload_json LONGTEXT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_map_placement (release_row_id, stable_id),
        INDEX idx_sl_wiki_map_viewport
            (release_row_id, is_public, content_scope, pixel_x, pixel_y),
        INDEX idx_sl_wiki_map_kind
            (release_row_id, placement_kind, is_public, pixel_x, pixel_y),
        INDEX idx_sl_wiki_map_entity
            (release_row_id, entity_stable_id, is_public),
        INDEX idx_sl_wiki_map_region
            (release_row_id, primary_region_id, is_public),
        INDEX idx_sl_wiki_map_location
            (release_row_id, primary_location_id, is_public),
        INDEX idx_sl_wiki_map_loot
            (release_row_id, has_loot, is_public, pixel_x, pixel_y)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_map_placement_refs (
        id BIGINT NOT NULL AUTO_INCREMENT,
        release_row_id BIGINT NOT NULL,
        placement_stable_id VARCHAR(191) NOT NULL,
        ref_type VARCHAR(16) NOT NULL,
        ref_stable_id VARCHAR(191) NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_map_placement_ref
            (release_row_id, placement_stable_id, ref_type, ref_stable_id),
        INDEX idx_sl_wiki_map_ref_lookup
            (release_row_id, ref_type, ref_stable_id, placement_stable_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_builds (
        id BIGINT NOT NULL AUTO_INCREMENT,
        user_id BIGINT NOT NULL,
        game_id VARCHAR(64) NOT NULL,
        source_release_id VARCHAR(191) NOT NULL,
        name VARCHAR(200) NOT NULL,
        description TEXT NULL,
        state_json LONGTEXT NOT NULL,
        is_public TINYINT(1) NOT NULL DEFAULT 0,
        share_token VARCHAR(64) NOT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_build_share (share_token),
        INDEX idx_sl_wiki_build_owner (user_id, game_id, updated_at),
        INDEX idx_sl_wiki_build_public (game_id, is_public, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_build_versions (
        id BIGINT NOT NULL AUTO_INCREMENT,
        build_id BIGINT NOT NULL,
        version_number INT NOT NULL,
        state_json LONGTEXT NOT NULL,
        changes_json LONGTEXT NOT NULL,
        change_reason VARCHAR(32) NOT NULL DEFAULT 'save',
        created_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_build_version (build_id, version_number),
        INDEX idx_sl_wiki_build_history (build_id, version_number)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_wiki_player_records (
        id BIGINT NOT NULL AUTO_INCREMENT,
        user_id BIGINT NOT NULL,
        game_id VARCHAR(64) NOT NULL,
        stable_id VARCHAR(191) NOT NULL,
        journey_token VARCHAR(100) NOT NULL DEFAULT '',
        record_state VARCHAR(24) NOT NULL DEFAULT 'saved',
        purpose VARCHAR(300) NULL,
        personal_note TEXT NULL,
        is_current_objective TINYINT(1) NOT NULL DEFAULT 0,
        is_up_next TINYINT(1) NOT NULL DEFAULT 0,
        is_checklist TINYINT(1) NOT NULL DEFAULT 0,
        connected_build_id BIGINT NULL,
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (id),
        UNIQUE KEY uq_sl_wiki_player_record
            (user_id, game_id, stable_id, journey_token),
        INDEX idx_sl_wiki_player_journey
            (user_id, game_id, journey_token, updated_at),
        INDEX idx_sl_wiki_player_resume
            (user_id, game_id, is_current_objective, is_up_next, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)

UPGRADES = (
    (
        "sl_wiki_relations",
        "spoiler_hidden",
        "ALTER TABLE sl_wiki_relations "
        "ADD COLUMN spoiler_hidden TINYINT(1) NOT NULL DEFAULT 0 "
        "AFTER target_stable_id",
    ),
)


class Command(BaseCommand):
    help = "Create reusable Game Hub wiki, asset, relation, and build tables."

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            for statement in DDL:
                connection.execute(text(statement))
            for table_name, column_name, statement in UPGRADES:
                exists = connection.execute(text("""
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema=DATABASE() AND table_name=:table_name
                      AND column_name=:column_name LIMIT 1
                """), {
                    "table_name": table_name, "column_name": column_name,
                }).first()
                if not exists:
                    connection.execute(text(statement))
        self.stdout.write(self.style.SUCCESS("Reusable game wiki storage is ready."))
