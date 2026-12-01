"""Explicit Corvus resource registry.

Only player-facing resources belong here.  Filesystem paths, arbitrary SQL,
admin data, moderation records, credentials, and cross-user discovery are not
gateway resources.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OwnedTable:
    key: str
    table: str
    owner_column: str
    columns: tuple[str, ...]
    order_by: str = "id DESC"


ER_BUILD_COLUMNS = (
    "id", "name", "description", "class_id", "vigor", "mind", "endurance",
    "strength", "dexterity", "intelligence", "faith", "arcane", "total_level",
    "level_override_enabled", "primary_weapon_id", "primary_weapon_affinity",
    "primary_aow_id", "secondary_weapon_id", "secondary_weapon_affinity",
    "secondary_aow_id", "shield_id", "shield_aow_id", "helm_id", "chest_id",
    "gauntlet_id", "leg_id", "talisman_1_id", "talisman_2_id", "talisman_3_id",
    "talisman_4_id", "spells", "playstyle_tag", "is_public", "share_token",
    "rh1_weapon_id", "rh2_weapon_id", "rh3_weapon_id", "lh1_weapon_id",
    "lh2_weapon_id", "lh3_weapon_id", "rh1_aow_name", "rh2_aow_name",
    "rh3_aow_name", "lh1_aow_name", "lh2_aow_name", "lh3_aow_name",
    "spirit_ash_name", "spirit_ash_upgrade", "tear_1_name", "tear_2_name",
    "scadutree_level", "rh1_affinity", "rh2_affinity", "rh3_affinity",
    "lh1_affinity", "lh2_affinity", "lh3_affinity", "weapon_upgrade_levels",
    "created_at", "updated_at",
)

ERR_BUILD_COLUMNS = ER_BUILD_COLUMNS[:-2] + (
    "primary_enkindling_level", "secondary_enkindling_level", "major_fortune_id",
    "minor_fortune_id", "binding_runes", "curio_selections", "rune_inventory",
    "fortune_name", "minor_fortune_name", "rh1_enkindle_affix",
    "rh1_enkindle_rarity", "rh2_enkindle_affix", "rh2_enkindle_rarity",
    "rh3_enkindle_affix", "rh3_enkindle_rarity", "lh1_enkindle_affix",
    "lh1_enkindle_rarity", "lh2_enkindle_affix", "lh2_enkindle_rarity",
    "lh3_enkindle_affix", "lh3_enkindle_rarity", "created_at", "updated_at",
)


GAME_ALIASES = {
    "ms2": "mortal_shell_2",
    'erv': 'erv', 'elden_ring_vins': 'erv', 'elden-ring-vins': 'erv',
    "elden_ring": "elden_ring",
    "elden-ring": "elden_ring",
    "elden_ring_reforged": "err",
    "elden-ring-reforged": "err",
    "err": "err",
    "mortal_shell_2": "mortal_shell_2",
    "mortal-shell-2": "mortal_shell_2",
    "no_rest_for_the_wicked": "nrftw",
    "no-rest-for-the-wicked": "nrftw",
    "nrftw": "nrftw",
    "remnant_2": "remnant_2",
    "remnant-2": "remnant_2",
    "dragons_dogma_2": "dragons_dogma_2",
    "dragons-dogma-2": "dragons_dogma_2",
    "enshrouded": "enshrouded",
    "ffxiv": "ffxiv",
    "crimson_desert": "crimson_desert",
    "crimson-desert": "crimson_desert",
    "helldivers_2": "helldivers_2",
    "helldivers-2": "helldivers_2",
}


OWNED_RESOURCES = {
    "builds": (
        OwnedTable(
            "elden_ring", "sl_er_builds", "user_id",
            ER_BUILD_COLUMNS,
        ),
        OwnedTable(
            "elden_ring_reforged", "sl_err_builds", "user_id",
            ERR_BUILD_COLUMNS,
        ),
        OwnedTable(
            "soulslike_v2", "sl_builds_v2", "user_id",
            ("id", "game_key", "catalog_release_id", "schema_version", "name",
             "description", "payload_json", "playstyle_tag", "is_public",
             "share_token", "archived_at", "created_at", "updated_at"),
        ),
        OwnedTable(
            "mortal_shell_2", "ms2_builds", "user_id",
            ("id", "name", "description", "snapshot_json", "is_public",
             "share_token", "source_release_id", "created_at", "updated_at"),
        ),
        OwnedTable(
            "crimson_desert", "cd_builds", "user_id",
            ("id", "name", "description", "snapshot_json", "is_public",
             "share_token", "source_release_id", "created_at", "updated_at"),
        ),
        OwnedTable(
            "remnant_2", "r2_builds", "user_id",
            ("id", "name", "description", "share_token", "is_public",
             "primary_archetype_id", "secondary_archetype_id", "primary_skill_id",
             "secondary_skill_id", "amulet_id", "trait_points_json", "playstyle",
             "notes", "created_at", "updated_at"),
        ),
        OwnedTable(
            "wiki_builds", "sl_wiki_builds", "user_id",
            ("id", "game_id", "source_release_id", "name", "description",
             "state_json", "is_public", "share_token", "created_at", "updated_at"),
        ),
    ),
    "journeys": (
        OwnedTable(
            "journey_state", "web_journey_states", "user_id",
            ("id", "game_key", "source_type", "source_id", "current_goal",
             "next_action", "current_objective_type", "next_objective_type",
             "objective_queue_json", "completed_objectives_json", "private_notes",
             "created_at", "updated_at"),
        ),
        OwnedTable(
            "soulslike_runs", "sl_collection_sessions", "user_id",
            ("id", "build_id", "game", "session_token", "build_name", "game_mode",
             "death_count", "session_death_count", "last_death_boss",
             "last_attempted_boss", "last_attempted_boss_key", "is_archived",
             "is_paused", "is_public", "started_at", "ended_at"),
            order_by="started_at DESC, id DESC",
        ),
        OwnedTable(
            "remnant_2_runs", "r2_runs", "user_id",
            ("id", "build_id", "token", "name", "run_type", "is_active",
             "is_hardcore", "is_public", "death_count", "session_death_count",
             "bosses_killed", "items_found", "created_at", "completed_at"),
            order_by="created_at DESC, id DESC",
        ),
    ),
    "live-sessions": (
        OwnedTable(
            "soulslike_play_sessions", "sl_run_play_sessions", "user_id",
            ("id", "public_id", "run_id", "game_mode", "source", "status",
             "started_at", "ended_at", "death_count_start", "death_count_end",
             "bosses_defeated_start", "bosses_defeated_end", "tracking_health",
             "created_at", "updated_at"),
            order_by="updated_at DESC, id DESC",
        ),
    ),
    "characters": (
        OwnedTable(
            "ffxiv", "web_ffxiv_characters", "user_id",
            ("id", "lodestone_id", "character_name", "world", "datacenter",
             "avatar_url", "portrait_url", "title", "free_company", "fc_tag",
             "active_job", "mount_count", "minion_count", "jobs_json",
             "last_synced_at", "sync_status", "is_primary", "created_at",
             "updated_at"),
        ),
        OwnedTable(
            "helldivers_2", "web_hd2_characters", "owner_id",
            ("id", "name", "level", "title", "notes", "armor", "helmet",
             "cape", "primary", "secondary", "support", "throwable",
             "created_at", "updated_at"),
        ),
    ),
    "collections": (
        OwnedTable(
            "wiki_player_records", "sl_wiki_player_records", "user_id",
            ("id", "game_id", "stable_id", "journey_token", "record_state",
             "purpose", "personal_note", "is_current_objective", "is_up_next",
             "is_checklist", "connected_build_id", "created_at", "updated_at"),
        ),
    ),
    "objectives": (
        OwnedTable(
            "journey_objectives", "web_journey_states", "user_id",
            ("id", "game_key", "source_type", "source_id", "current_goal",
             "next_action", "current_objective_type", "next_objective_type",
             "objective_queue_json", "completed_objectives_json", "updated_at"),
        ),
        OwnedTable(
            "wiki_objectives", "sl_wiki_player_records", "user_id",
            ("id", "game_id", "stable_id", "journey_token", "record_state",
             "purpose", "personal_note", "is_current_objective", "is_up_next",
             "is_checklist", "connected_build_id", "created_at", "updated_at"),
        ),
    ),
    "inventories": (
        OwnedTable(
            "wiki_inventory", "sl_wiki_player_records", "user_id",
            ("id", "game_id", "stable_id", "journey_token", "record_state",
             "purpose", "personal_note", "is_checklist", "connected_build_id",
             "created_at", "updated_at"),
        ),
        OwnedTable(
            "helldivers_2_loadouts", "web_hd2_loadout_templates", "owner_id",
            ("id", "name", "armor", "helmet", "cape", "primary", "secondary",
             "support", "throwable", "created_at", "updated_at"),
        ),
    ),
    # Enshrouded's current realm status is public server state rather than an
    # owner-scoped account table.  The resource remains explicit so a future
    # private realm adapter cannot appear through generic table discovery.
    "realms": (),
    "ffxiv": (
        OwnedTable(
            "characters", "web_ffxiv_characters", "user_id",
            ("id", "lodestone_id", "character_name", "world", "datacenter",
             "avatar_url", "portrait_url", "title", "free_company", "fc_tag",
             "active_job", "mount_count", "minion_count", "mounts_json",
             "minions_json", "jobs_json", "achievements_json", "last_synced_at",
             "sync_status", "is_primary", "created_at", "updated_at"),
        ),
        OwnedTable(
            "clears", "web_ffxiv_clears", "user_id",
            ("id", "content_key", "cleared_at"),
        ),
        OwnedTable(
            "deep_dungeon_runs", "web_ffxiv_dd_runs", "user_id",
            ("id", "dungeon", "floor_start", "floor_end", "kos", "job",
             "party_size", "is_clear", "notes", "run_at"),
            order_by="run_at DESC, id DESC",
        ),
        OwnedTable(
            "field_operations", "web_ffxiv_field_ops", "user_id",
            ("id", "zone", "elemental_level", "logos_actions", "resistance_rank",
             "mettle", "ces_completed", "knowledge_level", "phantom_unlocked",
             "phantom_mastered", "forked_clears", "relic_stage", "armor_stage",
             "updated_at"),
        ),
        OwnedTable(
            "triad_cards", "web_ffxiv_triad_cards", "user_id",
            ("id", "card_id", "obtained_at", "notes"),
        ),
        OwnedTable(
            "triad_decks", "web_ffxiv_triad_decks", "user_id",
            ("id", "name", "card_ids", "created_at", "updated_at"),
        ),
    ),
}
