import json
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]
from unittest.mock import MagicMock, patch

from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.dragons_dogma_2.management.commands.ensure_game_wiki import DDL
from app.dragons_dogma_2.catalog import (
    RELEASE_ID, _clean_public_content, _public_text,
    _dd2_enemy_page, builder_catalog, normalize_build_state,
    dd2_maister_skill_guide, dd2_skill_is_compatible, dd2_skill_is_maister,
    dd2_skill_is_public, present_dd2_entity,
)
from app.dragons_dogma_2.player import apply_player_record_action
from app.dragons_dogma_2.game_wiki import stable_route_key
from app.questlog_web.soulslike_games import public_game_label
from app.dragons_dogma_2.views import (
    _dd2_acquisition_summary,
    _dd2_filtered_entity_page,
    _dd2_item_acquisition_routes,
    _dd2_filter_groups, _dd2_filter_matches, _dd2_icon_candidates,
    _dd2_legacy_location_page, _dd2_location_page, _dd2_quest_matches_type,
    _dd2_enrich_detail_relationships, _player_relation_sections,
    _dd2_enrich_shop,
    _dd2_npc_page_has_public_facts,
    _dd2_schedule_location, _dd2_schedule_location_indexes,
    _dd2_boss_for_enemy, _dd2_monster_only_rows,
    _dd2_select_boss_variant, _dd2_enrich_matchup_links,
    _dd2_collapse_named_encounters, _dd2_merge_enemy_pages,
    _dd2_collapse_public_catalog_entries,
    _dd2_enemy_category, _dd2_enemy_has_public_facts,
    _dd2_embed_names, _dd2_skill_acquisition_lines,
    _dd2_universal_embed_match, _dd2_vocation_embed_sections,
    api_dd2_record_embed,
    _decorate_entities,
    _dd2_present_enhancement_steps,
    game_wiki_entity_detail, game_wiki_entity_index,
    game_wiki_home, game_wiki_player_action,
    game_wiki_spoiler_preference,
)
from app.questlog_web.views_soulslike import (
    _dd2_session_boss_rows, _session_boss_rows,
)


class DD2RetentionContractTests(SimpleTestCase):
    @patch(
        "app.dragons_dogma_2.views._dd2_monster_only_rows",
        side_effect=lambda rows, _index=None: rows,
    )
    @patch(
        "app.dragons_dogma_2.views._dd2_boss_identity_index",
        return_value={},
    )
    @patch("app.dragons_dogma_2.views.search_entities")
    def test_universal_embed_search_prefers_boss_and_finds_other_categories(
        self, search, _boss_index, _monster_rows,
    ):
        search.return_value = ({"id": 1}, [
            {"entity_type": "enemy", "label": "Cyclops", "payload": {}},
            {"entity_type": "boss", "label": "Cyclops", "payload": {}},
        ])
        selected, _suggestions, exact = _dd2_universal_embed_match("Cyclops")
        self.assertEqual(selected, {
            "category": "boss", "name": "Cyclops", "match_rank": 0,
        })
        self.assertEqual({row["category"] for row in exact}, {"enemy", "boss"})

        search.return_value = ({"id": 1}, [{
            "entity_type": "weapon", "label": "Trusty Sword", "payload": {},
        }])
        selected, _suggestions, exact = _dd2_universal_embed_match("Trusty Sword")
        self.assertEqual(selected["category"], "weapons")
        self.assertEqual(exact[0]["name"], "Trusty Sword")

        search.return_value = ({"id": 1}, [{
            "entity_type": "augment", "label": "Advertence",
            "payload": {"catalog_variant": "ex"},
        }])
        selected, _suggestions, _exact = _dd2_universal_embed_match("Advertence")
        self.assertEqual(selected["category"], "skills")

        search.return_value = ({"id": 1}, [
            {"entity_type": "boss", "label": "Golem", "payload": {}},
            {"entity_type": "enemy", "label": "Goblin", "payload": {}},
        ])
        selected, suggestions, exact = _dd2_universal_embed_match("Gobline")
        self.assertIsNone(selected)
        self.assertFalse(exact)
        self.assertEqual(suggestions[0]["name"], "Goblin")

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_skill_listing_marks_only_maister_skills(self, active_rows):
        def skill(stable_id, label):
            return {
                "stable_id": stable_id,
                "route_key": stable_id.rsplit(":", 1)[-1].zfill(24),
                "entity_type": "skill", "canonical_label": label,
                "safe_label": label, "spoiler_hidden": False,
                "icon_stable_id": None,
                "payload": {
                    "catalog_variant": "base",
                    "vocation_refs": [{"entity_id": "dd2:vocation:2"}],
                },
            }

        active_rows.return_value = ({"id": 1}, [
            skill("dd2:skill:heavenly", "Heavenly Shot"),
            skill("dd2:skill:barrage", "Barrage Shot"),
        ])

        page = _dd2_filtered_entity_page(
            RequestFactory().get("/skill/", {"vocation": "2"}),
            "skill", limit=48, reveal=True,
        )

        flags = {
            row["label"]: row["is_maister_skill"] for row in page["rows"]
        }
        self.assertEqual(flags, {
            "Barrage Shot": False,
            "Heavenly Shot": True,
        })

        template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_database_index.html"
        ).read_text(encoding="utf-8")
        self.assertIn("entity.is_maister_skill", template)
        self.assertIn("Maister skill", template)

    def test_all_base_game_maister_skills_have_complete_guides(self):
        expected = {
            "Riotous Fury": ("Fighter", "Lennart", "Soldier's Code"),
            "Heavenly Shot": ("Archer", "Taliesin", "Hunter's Secret"),
            "Blades of the Pyre": ("Thief", "Flaude", "Legend's Opus"),
            "Formless Feint": ("Thief", "Srail", "Pilferer's Handbook"),
            "Arc of Might": ("Warrior", "Beren", "Champion's Fable"),
            "Celestial Paean": ("Mage", "Eini", "Enchanter's Almanac"),
            "Meteoron": ("Sorcerer", "Trysha", "Conjurer's Jottings"),
            "Maelstrom": ("Sorcerer", "Myrddin", "Myrddin's Chronicle"),
            "Dragon's Delusion": ("Trickster", "Luz", "Theurgist's Rite"),
            "Wild Furie": ("Mystic Spearhand", "Sigurd", "Paladin's Enigmata"),
            "Martyr's Bolt": ("Magick Archer", "Cliodhna", "Spellbow's Paradox"),
            "Rearmament": ("Warfarer", "Lamond", "Grandmaster's Path"),
        }

        for skill, (vocation, npc, tome) in expected.items():
            with self.subTest(skill=skill):
                guide = dd2_maister_skill_guide({}, skill)
                self.assertTrue(dd2_skill_is_maister({}, skill))
                self.assertEqual(guide["vocation"], vocation)
                self.assertEqual(guide["npc"], npc)
                self.assertEqual(guide["tome"], tome)
                self.assertTrue(guide["location"])
                self.assertTrue(guide["steps"])

    def test_maister_skill_acquisition_names_npc_steps_and_tome(self):
        entity = {
            "entity_type": "skill", "label": "Heavenly Shot",
            "payload": {"catalog_variant": "base"},
        }

        self.assertEqual(_dd2_skill_acquisition_lines(entity, []), [
            "Maister skill — Archer",
            "Maister: Taliesin · Arborist's Home, Sacred Arbor",
            "What to do: Complete Gift of the Bow and A Trial of Archery, "
            "rest for at least one day, then speak to Taliesin again. If he "
            "withholds the tome, raise his affinity and return.",
            "Learn it: Receive Hunter's Secret and use the tome to learn "
            "Heavenly Shot.",
        ])

    def test_skill_acquisition_explains_relic_and_rank_unlocks(self):
        archer = [{
            "relation_type": "belongs_to_vocation",
            "entity_type": "vocation",
            "label": "Archer",
        }]
        cataract = {
            "entity_type": "skill", "label": "Cataract Shot",
            "payload": {
                "catalog_variant": "ex", "unlock_rank": 0,
                "unlock_cost_dcp": 0,
            },
        }
        tempest = {
            "entity_type": "skill", "label": "Tempest Shot",
            "payload": {
                "catalog_variant": "base", "unlock_rank": 7,
                "unlock_cost_dcp": 2000,
            },
        }

        self.assertEqual(_dd2_skill_acquisition_lines(cataract, archer), [
            "In Dark Arisen, find it as a rolled skill on a relic weapon for Archer.",
        ])
        self.assertEqual(_dd2_skill_acquisition_lines(tempest, archer), [
            "Reach Archer vocation rank 7, then spend 2,000 Dcp at a "
            "Vocation Guild or eligible inn.",
        ])

    def test_dark_arisen_augment_acquisition_uses_treatise_routes(self):
        advertence = {
            "entity_type": "augment", "label": "Advertence",
            "payload": {
                "catalog_variant": "ex", "unlock_rank": 99999,
                "unlock_cost_dcp": 0,
            },
        }
        generosity = {
            "entity_type": "augment", "label": "Generosity",
            "payload": {
                "catalog_variant": "ex", "unlock_rank": 99999,
                "unlock_cost_dcp": 0,
            },
        }

        self.assertEqual(_dd2_skill_acquisition_lines(advertence, []), [
            "Use Treatise on Advertence, found in the locked Beorcan Stronghold "
            "hoard after collecting both Twinned Keys.",
        ])
        self.assertEqual(_dd2_skill_acquisition_lines(generosity, []), [
            "Use Treatise on Generosity. Its exact location is not yet verified.",
        ])

    @patch("app.dragons_dogma_2.views._dd2_embed_icon_url", return_value="")
    @patch("app.dragons_dogma_2.views._dd2_enrich_detail_relationships")
    @patch("app.dragons_dogma_2.views._dd2_record_embed_match")
    def test_fluxer_skill_payload_includes_how_to_obtain(
        self, match, _enrich, _icon,
    ):
        entity = {
            "stable_id": "dd2:skill:cataract", "route_key": "a" * 24,
            "entity_type": "skill", "label": "Cataract Shot",
            "description": "An advanced form of Tempest Shot.",
            "payload": {
                "catalog_variant": "ex", "skill_family": "custom",
                "unlock_rank": 0, "unlock_cost_dcp": 0,
            },
            "combat": {}, "nonzero_defenses": {},
        }
        relations = [{
            "relation_type": "belongs_to_vocation",
            "entity_type": "vocation", "label": "Archer",
        }]
        match.return_value = (
            entity, ["Cataract Shot"], (entity, relations, {}),
        )
        request = RequestFactory().get(
            "/api/soulslike/dragons-dogma-2/embed/skills/",
            {"q": "Cataract Shot"}, HTTP_HOST="testserver",
        )

        response = api_dd2_record_embed(request, "skills")
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["acquisition"], [
            "In Dark Arisen, find it as a rolled skill on a relic weapon for Archer.",
        ])

    def test_fluxer_vocation_sections_include_skills_augments_and_weapon(self):
        def relation(
            entity_type, label, family="", rank=None, cost=None, variant="base",
        ):
            return {
                "relation_type": (
                    "starts_with" if entity_type == "weapon"
                    else "inverse_belongs_to_vocation"
                ),
                "entity_type": entity_type,
                "label": label,
                "payload": {
                    "skill_family": family,
                    "unlock_rank": rank,
                    "unlock_cost_dcp": cost,
                    "catalog_variant": variant,
                },
            }

        sections = _dd2_vocation_embed_sections([
            relation("skill", "Barrage Shot", "custom", 1, 0),
            relation("skill", "Heavenly Shot", "custom", 9999, 99999999),
            relation("skill", "Cataract Shot", "custom", 0, 0, "ex"),
            relation("skill", "Falcon Arrow", "custom", 0, 2500, "ex"),
            relation("skill", "Cloudburst Shot", "custom", 99999, 1, "ex"),
            relation("skill", "Leaping Punt", "core", 1, 150),
            relation("augment", "Ambuscade", "augment", 2, 300),
            relation("augment", "Advertence", "augment", 99999, 0, "ex"),
            relation("weapon", "Fluted Bow"),
        ])

        self.assertEqual(
            sections["weapon_skills"], ["Barrage Shot — Rank 1 · No Dcp"],
        )
        self.assertEqual(sections["maister_skills"], [
            "Heavenly Shot — Maister Taliesin at Arborist's Home, Sacred Arbor · "
            "Complete Gift of the Bow and A Trial of Archery, rest for at least "
            "one day, then speak to Taliesin again. If he withholds the tome, "
            "raise his affinity and return. · Use Hunter's Secret",
        ])
        self.assertEqual(sections["dark_arisen_skills"], [
            "Cataract Shot — Find as a rolled skill on a Dark Arisen relic weapon",
            "Cloudburst Shot — Finish the Dark Arisen story · defeat the Maister spirit",
            "Falcon Arrow — Offering Flame at the Norgan Obelisk · 2,500 Dcp",
        ])
        self.assertEqual(
            sections["core_skills"], ["Leaping Punt — Rank 1 · 150 Dcp"],
        )
        self.assertEqual(sections["augments"], [
            "Ambuscade — Rank 2 · 300 Dcp",
            "Advertence — Dark Arisen · Use Treatise on Advertence, found in "
            "the locked Beorcan Stronghold hoard after collecting both Twinned Keys.",
        ])
        self.assertEqual(sections["starting_equipment"], ["Fluted Bow (Weapon)"])

    def test_fluxer_location_names_are_deduplicated_and_counted(self):
        self.assertEqual(_dd2_embed_names([
            {"label": "Goblin", "placement_count": 4},
            {"label": "Goblin", "placement_count": 2},
            {"label": "Cyclops", "placement_count": 1},
        ]), ["Goblin (4 placements)", "Cyclops (1 placement)"])

        self.assertEqual(_dd2_embed_names([
            {"label": "Abel", "placement_count": 1},
            {"label": "Aizam", "placement_count": 1},
            {"label": "Aurelio", "placement_count": 1},
        ], limit=2, include_counts=False, summarize_more=True), [
            "Abel", "Aizam", "+ 1 more on QuestLog",
        ])

    @patch("app.dragons_dogma_2.views._dd2_embed_icon_url", return_value="")
    @patch("app.dragons_dogma_2.views._dd2_item_acquisition_routes", return_value=[])
    @patch("app.dragons_dogma_2.views._dd2_enrich_detail_relationships")
    @patch("app.dragons_dogma_2.views._dd2_record_embed_match")
    def test_fluxer_quest_payload_excludes_outcomes_and_rewards(
        self, match, _enrich, _acquisition, _icon,
    ):
        entity = {
            "stable_id": "dd2:quest:1", "route_key": "a" * 24,
            "entity_type": "quest", "label": "A Test Quest",
            "description": "The quest begins.", "payload": {},
            "combat": {}, "nonzero_defenses": {},
            "quest_guide": {
                "summary": "The quest begins.",
                "objectives": [{"title": "Speak to the guard.", "detail": ""}],
                "completion_notes": ["The culprit was the guard."],
            },
            "quest_rewards": [{"reward_summary": "9,999 gold"}],
        }
        match.return_value = (entity, ["A Test Quest"], (entity, [], {}))
        request = RequestFactory().get(
            "/api/soulslike/dragons-dogma-2/embed/quests/",
            {"q": "Test Quest"}, HTTP_HOST="testserver",
        )

        response = api_dd2_record_embed(request, "quests")
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["objectives"], ["Speak to the guard."])
        self.assertNotIn("completion_notes", payload)
        self.assertNotIn("quest_rewards", payload)
        self.assertNotIn("culprit", response.content.decode().casefold())

    def test_dd2_journey_uses_one_authority_boss_family_per_name(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.all.return_value = [{
            "canonical_label": "Cyclops",
            "payload_json": json.dumps({
                "content_catalogs": ["base"],
                "locations": {"player_facing_areas": [{
                    "name": "Headwater Cavern",
                }]},
            }),
        }, {
            "canonical_label": "Cyclops",
            "payload_json": json.dumps({
                "content_catalogs": ["base"],
                "locations": {"player_facing_areas": [{
                    "name": "Mt. Alles Tunnel",
                }]},
            }),
        }, {
            "canonical_label": "Medusa",
            "payload_json": json.dumps({
                "content_catalogs": ["base"],
                "locations": {"player_facing_areas": [{
                    "name": "Caliginous Depths",
                }]},
            }),
        }]

        rows = _dd2_session_boss_rows(db)

        self.assertEqual([row[1] for row in rows], ["Cyclops", "Medusa"])
        self.assertEqual(rows[0][2], "Multiple locations (2)")
        self.assertEqual(rows[1][2], "Caliginous Depths")
        self.assertTrue(rows[0][0].startswith("dd2:boss-family:"))
        self.assertEqual(
            _session_boss_rows(db, "dragons_dogma_2", "vanilla"), rows,
        )

    def test_dd2_journey_browser_never_falls_through_to_elden_ring_bosses(self):
        template = (
            APP_ROOT
            / "questlog_web/templates/questlog_web/sl_run_detail.html"
        ).read_text(encoding="utf-8")

        self.assertIn("if (GAME === 'dragons_dogma_2')", template)
        self.assertIn("session/'+TOKEN+'/seed-bosses/", template)
        self.assertIn("Dragon's Dogma 2", template)

    def test_dd2_journey_opens_with_all_bosses_and_shows_catalog_counts(self):
        template = (
            APP_ROOT
            / "questlog_web/templates/questlog_web/sl_run_detail.html"
        ).read_text(encoding="utf-8")

        self.assertIn(
            "if (GAME === 'dragons_dogma_2') tabRegions.unshift('__all__')",
            template,
        )
        self.assertIn("var label = r === '__all__' ? 'All bosses' : r", template)
        self.assertIn("label += ' ('+count+')'", template)

    def test_boss_variants_filter_to_the_exact_boss_profile(self):
        def boss(route, variant_id, hp, defense, location):
            return {
                "stable_id": f"dd2:boss:{route}",
                "entity_type": "boss",
                "canonical_label": "Cyclops",
                "safe_label": "Cyclops",
                "route_key": route,
                "spoiler_hidden": 0,
                "payload": {
                    "source_entity_id": variant_id,
                    "combat_modes": [{
                        "mode": "normal",
                        "vitality": {"hp": hp},
                        "combat_stats": {
                            "defense": defense,
                            "magick_defense": defense,
                        },
                    }],
                    "locations": {"player_facing_areas": [
                        {"name": location},
                    ]},
                },
            }

        rows = [
            boss("cyclops-one", "dd2:enemy_variant:cyclops_00", 40000, 57, "Headwater Cavern"),
            boss("cyclops-two", "dd2:enemy_variant:cyclops_01", 120000, 500, "Mt. Alles Tunnel"),
            boss("ogre-one", "dd2:enemy_variant:ogre_00", 30000, 70, "Riverside Cavern")
            | {"canonical_label": "Ogre", "safe_label": "Ogre"},
        ]

        selected, fight = _dd2_select_boss_variant(
            rows[0], rows, "cyclops-two",
        )

        self.assertEqual(selected["route_key"], "cyclops-two")
        self.assertEqual(fight["hp"], 120000)
        self.assertEqual(fight["physical_defense"], 500)
        self.assertEqual(fight["magick_defense"], 500)
        self.assertEqual(len(fight["variant_options"]), 2)
        self.assertEqual(fight["health_min"], 40000)
        self.assertEqual(fight["health_max"], 120000)
        self.assertEqual(fight["calculation_entity_route"], "cyclops-two")
        self.assertEqual(fight["selected_variant_token"], "")
        self.assertTrue(fight["exact_variant_selected"])
        self.assertEqual(fight["variant_location_rows"], [{
            "label": "Variant 1", "locations": ["Headwater Cavern"],
            "selected": False,
        }, {
            "label": "Variant 2", "locations": ["Mt. Alles Tunnel"],
            "selected": True,
        }])
        self.assertEqual(fight["mapped_location_count"], 2)
        self.assertEqual(fight["unmapped_variant_count"], 0)

    def test_non_boss_family_profiles_are_not_boss_variants(self):
        boss = {
            "stable_id": "dd2:boss:barbatos", "entity_type": "boss",
            "canonical_label": "Barbatos", "safe_label": "Barbatos",
            "route_key": "barbatos-boss", "spoiler_hidden": 0,
            "payload": {
                "source_entity_id": "dd2:enemy_variant:ch227002_00",
                "combat_modes": [{
                    "mode": "normal", "vitality": {"hp": 150000},
                    "combat_stats": {"defense": 1000, "magick_defense": 1000},
                }],
                "locations": {"player_facing_areas": [
                    {"name": "Mordria Temple"},
                ]},
            },
        }

        _selected, fight = _dd2_select_boss_variant(
            boss, [boss], "dd2:enemy_variant:ch227002_20",
        )

        self.assertEqual(len(fight["variant_options"]), 1)
        self.assertEqual(fight["hp"], 150000)
        self.assertEqual(fight["locations"], ["Mordria Temple"])

    def test_boss_variants_exclude_internal_profiles_and_keep_sibling_drops(self):
        def boss(route, hp, encounter_model="spawned_world_encounter", drops=None):
            return {
                "stable_id": f"dd2:boss:{route}", "entity_type": "boss",
                "canonical_label": "Medusa", "safe_label": "Medusa",
                "route_key": route, "spoiler_hidden": 0,
                "payload": {
                    "source_entity_id": f"dd2:enemy_variant:{route}",
                    "combat_modes": [{
                        "mode": "normal", "vitality": {"hp": hp},
                        "combat_stats": {"defense": 100, "magick_defense": 100},
                    }],
                    "locations": {"encounter_model": encounter_model},
                    "acquisition": {"drops": drops or []},
                },
            }

        rows = [
            boss("selected", 30000),
            boss("other", 45000, drops=[{
                "item_name": "Medusa Head",
                "drop": {"quantity": 1, "rate": 100},
            }]),
            boss("internal", 1, "internal_status_holder_variant"),
        ]

        _selected, fight = _dd2_select_boss_variant(
            rows[0], rows, "selected",
        )

        self.assertEqual(len(fight["variant_options"]), 2)
        self.assertEqual(len(fight["related_variant_drops"]), 1)
        self.assertEqual(
            fight["related_variant_drops"][0]["name"], "Medusa Head",
        )
        self.assertEqual(
            fight["related_variant_drops"][0]["variant_label"], "Variant 2",
        )

    def test_audited_boss_without_drop_table_keeps_quest_reward_context(self):
        page = _dd2_enemy_page({
            "combat_modes": [{
                "mode": "normal", "vitality": {"hp": 150000},
                "combat_stats": {"defense": 1000},
            }],
            "matchup_readiness": {"drop_coverage_audited": True},
            "acquisition": {
                "coverage_complete": True,
                "drop_table_status": (
                    "verified_no_direct_enemy_drop_table_record"
                ),
                "drops": [],
            },
        })

        self.assertTrue(page["drop_scope_audited"])
        self.assertIn(
            "no direct corpse-drop table",
            page["drop_availability"]["display"],
        )

    def test_boss_identities_are_excluded_from_monsters(self):
        boss = {
            "stable_id": "dd2:boss:barbatos", "entity_type": "boss",
            "canonical_label": "Barbatos", "route_key": "boss-route",
            "payload": {"source_entity_id": "dd2:enemy_variant:barbatos_00"},
        }
        boss_index = (
            {"dd2:enemy_variant:barbatos_00": boss},
            {"barbatos": boss},
        )
        exact_variant = {
            "stable_id": "dd2:enemy_variant:barbatos_00",
            "entity_type": "enemy", "canonical_label": "Barbatos",
        }
        named_variant = {
            "stable_id": "dd2:enemy_variant:barbatos_20",
            "entity_type": "enemy", "canonical_label": "Barbatos",
        }
        goblin = {
            "stable_id": "dd2:enemy_variant:goblin_00",
            "entity_type": "enemy", "canonical_label": "Goblin",
            "payload": {"combat_modes": [{
                "mode": "normal", "vitality": {"hp": 900},
            }]},
        }

        self.assertIs(_dd2_boss_for_enemy(exact_variant, boss_index), boss)
        self.assertIs(_dd2_boss_for_enemy(named_variant, boss_index), boss)
        self.assertEqual(
            _dd2_monster_only_rows(
                [exact_variant, named_variant, goblin], boss_index,
            ),
            [goblin],
        )

    def test_runtime_variants_collapse_to_one_player_facing_creature(self):
        sparse = {
            "stable_id": "dd2:enemy_variant:goblin_20",
            "canonical_label": "Goblin", "payload": {},
        }
        located = {
            "stable_id": "dd2:enemy_variant:goblin_00",
            "canonical_label": "Goblin", "payload": {
                "locations": {"player_facing_areas": [
                    {"name": "Headwater Cavern"},
                ]},
            },
        }

        collapsed = _dd2_collapse_named_encounters([sparse, located])

        self.assertEqual(collapsed, [located])

    def test_enemy_catalog_separates_humanoids_wildlife_and_monsters(self):
        self.assertEqual(_dd2_enemy_category({
            "character_code": "ch230004",
            "prefab_path": "AppSystem/ch/ch230/Prefab/ch230004_01.pfb",
        }), "humanoid")
        self.assertEqual(_dd2_enemy_category({
            "prefab_path": "AppSystem/ch/ch299/Prefab/ch299011_A_00.pfb",
        }), "wildlife")
        self.assertEqual(_dd2_enemy_category({
            "prefab_path": "AppSystem/ch/ch226/Prefab/ch226000_00.pfb",
        }), "undead")
        self.assertEqual(_dd2_enemy_category({
            "prefab_path": "AppSystem/ch/ch250/Prefab/ch250000_00.pfb",
            "encounter_classification": {"class": "large_monster"},
        }), "large_monster")

    def test_enemy_family_filter_does_not_call_beorcan_a_monster(self):
        payload = {
            "prefab_path": "AppSystem/ch/ch230/Prefab/ch230004_01.pfb",
            "encounter_classification": {"class": "unresolved"},
        }
        self.assertTrue(_dd2_filter_matches(
            "enemy", payload, {"enemy_family": "humanoid"},
        ))
        self.assertFalse(_dd2_filter_matches(
            "enemy", payload, {"enemy_family": "creature"},
        ))

    def test_fact_empty_enemy_extraction_is_not_published_as_a_matchup(self):
        beorcan = {
            "stable_id": "dd2:enemy_variant:ch230004_01",
            "entity_type": "enemy", "canonical_label": "Beorcan",
            "payload": {
                "matchup_readiness": {
                    "hp": False, "defenses": False, "locations": False,
                    "status_buildup_thresholds": False,
                    "element_masks": False, "drops": False,
                },
            },
        }
        self.assertFalse(_dd2_enemy_has_public_facts(beorcan["payload"]))
        self.assertEqual(_dd2_monster_only_rows([beorcan], ({}, {})), [])

    def test_enemy_with_a_verified_location_remains_public(self):
        enemy = {
            "stable_id": "dd2:enemy_variant:skeleton",
            "entity_type": "enemy", "canonical_label": "Skeleton",
            "payload": {"locations": {"player_facing_areas": [
                {"name": "Headwater Cavern"},
            ]}},
        }
        self.assertTrue(_dd2_enemy_has_public_facts(enemy["payload"]))
        self.assertEqual(
            _dd2_monster_only_rows([enemy], ({}, {})), [enemy],
        )

    def test_enemy_projection_distinguishes_missing_from_neutral_combat_data(self):
        skeleton = _dd2_enemy_page({
            "matchup_readiness": {
                "hp": False, "defenses": False, "element_masks": False,
                "locations": True, "drops": True,
            },
            "locations": {"player_facing_areas": [
                {"name": "Headwater Cavern"},
            ]},
        })
        goblin = _dd2_enemy_page({
            "matchup_readiness": {
                "hp": True, "defenses": True, "element_masks": True,
            },
            "combat_modes": [{
                "mode": "normal",
                "vitality": {"hp": 900},
                "combat_stats": {"defense": 50, "magick_defense": 40},
                "weaknesses": {"weaknesses": {"elements": []},
                               "resistances": {"elements": []}},
            }],
        })

        self.assertFalse(skeleton["hp_data_available"])
        self.assertFalse(skeleton["defense_data_available"])
        self.assertFalse(skeleton["elemental_data_available"])
        self.assertTrue(goblin["hp_data_available"])
        self.assertTrue(goblin["defense_data_available"])
        self.assertTrue(goblin["elemental_data_available"])

    def test_enemy_table_does_not_present_missing_data_as_unknown_or_neutral(self):
        template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_database_index.html"
        ).read_text(encoding="utf-8")

        self.assertNotIn("default:'Unknown'", template)
        self.assertNotIn("default:'N/A'", template)
        self.assertIn("entity.enemy_page.elemental_data_available", template)
        self.assertIn("Elemental matchup not available", template)

    def test_enemy_body_regions_require_real_public_names(self):
        page = _dd2_enemy_page({"combat_modes": [{
            "mode": "normal",
            "vitality": {"regions": [
                {"region_index": 0, "max_hp": 150000},
                {"region_index": 1, "region_name": "Head", "max_hp": 185000},
                {"region_index": 2, "body_part_name": "<REF internal>", "max_hp": 185000},
            ]},
        }]})

        self.assertEqual(page["regions"], [{"label": "Head", "hp": 185000}])

    def test_enemy_variants_share_known_habitats_and_elemental_traits(self):
        merged = _dd2_merge_enemy_pages(
            {
                "hp": 1200, "physical_defense": 80,
                "weaknesses": [], "resistances": [], "locations": [],
                "statuses": [{"name": "Burning", "threshold": 500}],
            },
            [{
                "hp": 9000, "physical_defense": 400,
                "weaknesses": ["Lightning"], "resistances": ["Fire"],
                "locations": ["Headwater Cavern"],
                "statuses": [{"name": "Burning", "threshold": 300}],
                "elemental_matchups": [
                    {"name": "Lightning", "result": "weak"},
                    {"name": "Fire", "result": "resists"},
                ],
            }],
        )

        self.assertEqual(merged["hp"], 1200)
        self.assertEqual(merged["physical_defense"], 80)
        self.assertEqual(merged["locations"], ["Headwater Cavern"])
        self.assertEqual(merged["weaknesses"], ["Lightning"])
        self.assertEqual(merged["resistances"], ["Fire"])
        self.assertEqual(
            merged["easiest_status"], {"name": "Burning", "threshold": 300},
        )

    def test_matchup_uses_full_boss_match_layout(self):
        template = (APP_ROOT / "dragons_dogma_2" / "templates" /
                    "questlog_web" / "dd2_matchup.html").read_text()

        self.assertIn('id="ddm-title"', template)
        self.assertIn("Fight summary", template)
        self.assertIn("How hard each status is to inflict", template)
        self.assertIn("Effects triggered by a condition", template)
        self.assertIn("Weaknesses and resistances", template)
        self.assertIn("Where to find it and what you earn", template)
        self.assertIn("exact spawn point", template)
        self.assertIn("Locations by variant", template)
        self.assertIn("do not contain a spawn point for this exact encounter", template)
        self.assertIn("Open location guide", template)
        self.assertIn("Encounter-related quest rewards", template)
        self.assertIn("Elemental damage and ailments are separate", template)
        self.assertIn("Drops from other versions of this boss", template)
        self.assertIn("Related quests and scripted objectives", template)
        self.assertIn("Open reward details", template)
        self.assertIn("Test damage after defense", template)
        self.assertIn("align-items:start", template)
        self.assertIn("fight.combat_modes", template)
        self.assertIn('id="ddm-variant"', template)
        self.assertIn("variant.form.requestSubmit()", template)
        self.assertNotIn(">Show variant</button>", template)
        self.assertIn("{{ enemy_category_label }}", template)
        self.assertIn("Enemies", template)
        self.assertNotIn("Monster matchup", template)
        self.assertNotIn('value="hard">Hard mode', template)

    @patch("app.dragons_dogma_2.views._resolved_icon_keys", return_value={})
    def test_boss_listing_name_opens_canonical_boss_page(self, _resolved_icons):
        row = {
            "stable_id": "dd2:boss:dragon", "entity_type": "boss",
            "canonical_label": "Dragon", "label": "Dragon",
            "route_key": "2ba0a56452872d9fdb462661",
        }

        decorated = _decorate_entities([row])[0]

        self.assertEqual(
            decorated["url"],
            "/soulslike/database/dragons-dogma-2/boss/"
            "2ba0a56452872d9fdb462661/",
        )

    @patch("app.dragons_dogma_2.views._render_dd2_matchup_page")
    @patch("app.dragons_dogma_2.views.entity_detail")
    def test_boss_detail_renders_matchup_at_canonical_url(
        self, detail, render_matchup,
    ):
        detail.return_value = ({"id": 1}, {
            "stable_id": "dd2:boss:blemmyae", "entity_type": "boss",
            "label": "Blemmyae", "route_key": "38d2a9e78c6a08ec3dfd49ea",
        }, [])
        render_matchup.return_value = HttpResponse("matchup")
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/boss/"
            "38d2a9e78c6a08ec3dfd49ea/?build=42",
        )
        request.web_user = False
        request.session = {}

        response = game_wiki_entity_detail(
            request, "dragons-dogma-2", "boss",
            "38d2a9e78c6a08ec3dfd49ea",
        )

        self.assertEqual(response.status_code, 200)
        render_matchup.assert_called_once()
        self.assertEqual(render_matchup.call_args.args[3], "boss")
        self.assertEqual(request.GET["build"], "42")

    def test_application_triggered_status_is_not_shown_as_one_buildup(self):
        page = _dd2_enemy_page({"combat_modes": [{
            "mode": "normal",
            "status_buildup": {"status_matchup_inputs": [{
                "status_name": "Electric",
                "buildup_endurance": [{"enabled": True, "threshold": 1}],
            }]},
        }]})

        self.assertEqual(page["statuses"][0]["threshold"], 1)
        self.assertEqual(
            page["statuses"][0]["trigger_label"],
            "Triggers on application",
        )
        self.assertTrue(page["statuses"][0]["triggers_on_application"])

    @patch("app.dragons_dogma_2.views._dd2_retention_context", return_value={})
    @patch("app.dragons_dogma_2.views.active_release", return_value=None)
    @patch("app.dragons_dogma_2.views.render")
    def test_dd2_home_uses_only_public_location_sections(
        self, render_view, _active_release, _retention,
    ):
        render_view.return_value = HttpResponse("ok")
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/",
        )
        request.web_user = False
        request.session = {}

        response = game_wiki_home(request, "dragons-dogma-2")

        self.assertEqual(response.status_code, 200)
        context = render_view.call_args.args[2]
        self.assertEqual(context["hub_stats"][-1]["label"], "Locations")
        self.assertEqual(
            context["hub_stats"][-1]["url"],
            "/soulslike/database/dragons-dogma-2/location/",
        )
        self.assertNotIn("map_marker", {
            section["key"] for section in context["wiki_sections"]
        })
        self.assertNotIn("loading_tip", {
            section["key"] for section in context["wiki_sections"]
        })
        self.assertIn("Tutorials", {
            card["title"] for card in context["hub_focus"]
        })
        self.assertNotIn("Tutorials and tips", {
            card["title"] for card in context["hub_focus"]
        })

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_item_acquisition_routes_are_player_facing_and_deduplicated(
        self, active_rows,
    ):
        active_rows.return_value = ({"id": 1}, [])
        sources = [
            {
                "relation_type": "acquired_from", "is_concealed": False,
                "payload": {
                    "kind": "gimmick_drop",
                    "player_facing_areas": [{"name": "Vernworth"}],
                },
                "relation_payload": {"quantity": 1},
            },
            {
                "relation_type": "acquired_from", "is_concealed": False,
                "payload": {
                    "kind": "gimmick_drop",
                    "player_facing_areas": [{"name": "Vernworth"}],
                },
                "relation_payload": {"quantity": 1},
            },
            {
                "relation_type": "acquired_from", "is_concealed": False,
                "payload": {"kind": "unknown_internal_route"},
                "relation_payload": {},
            },
        ]

        routes = _dd2_item_acquisition_routes(
            {"entity_type": "item"}, sources,
        )

        self.assertEqual(routes, [{
            "method": "world_find", "method_label": "World find",
            "details": ["Found in Vernworth"], "more_count": 0,
        }])

    def test_internal_spatial_routes_return_players_to_locations(self):
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/placement/example/",
        )
        request.web_user = False
        request.session = {}
        expected = "/soulslike/database/dragons-dogma-2/location/"

        for entity_type in ("area", "map_marker", "placement"):
            index_response = game_wiki_entity_index(
                request, "dragons-dogma-2", entity_type,
            )
            detail_response = game_wiki_entity_detail(
                request, "dragons-dogma-2", entity_type, "example",
            )
            self.assertEqual(index_response.status_code, 302)
            self.assertEqual(index_response.url, expected)
            self.assertEqual(detail_response.status_code, 302)
            self.assertEqual(detail_response.url, expected)

    def test_loading_tip_index_returns_players_to_tutorials(self):
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/loading_tip/",
        )
        request.web_user = False
        request.session = {}

        response = game_wiki_entity_index(
            request, "dragons-dogma-2", "loading_tip",
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            "/soulslike/database/dragons-dogma-2/tutorial/",
        )

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_tutorial_index_has_no_quest_spoiler_control(self, active_rows):
        active_rows.return_value = ({"id": 1}, [])
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/tutorial/",
        )

        page = _dd2_filtered_entity_page(
            request, "tutorial", limit=48, reveal=False,
        )

        self.assertFalse(page["show_spoiler_control"])

    def test_tutorials_are_information_only(self):
        sections = _player_relation_sections({
            "entity_type": "tutorial",
        }, [{
            "stable_id": "dd2:quest:10010",
            "route_key": "a" * 24,
            "relation_type": "triggered_during_quest",
            "entity_type": "quest",
            "label": "In Dragon's Wake",
        }])
        template = (APP_ROOT / "dragons_dogma_2" / "templates" /
                    "questlog_web" / "dd2_wiki_detail.html").read_text()

        self.assertEqual(sections, [])
        self.assertNotIn("Appears when its in-game condition", template)
        self.assertNotIn("Appears when requested by the game", template)
        self.assertIn("entity.entity_type != 'tutorial'", template)

    def test_tutorials_cannot_be_saved_as_journey_records(self):
        request = RequestFactory().post(
            "/soulslike/database/dragons-dogma-2/tutorial/example/save/",
            {"action": "save", "record_state": "saved"},
        )
        request.web_user = MagicMock(id=42)

        with self.assertRaises(Http404):
            game_wiki_player_action.__wrapped__.__wrapped__.__wrapped__(
                request, "dragons-dogma-2", "tutorial", "example",
            )

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_quest_order_uses_displayed_story_step_not_quest_id(self, active_rows):
        def quest(stable_id, label, quest_id, predecessors=()):
            return {
                "stable_id": stable_id, "entity_type": "quest",
                "canonical_label": label, "safe_label": label,
                "route_key": stable_id.rsplit(":", 1)[-1].zfill(24),
                "spoiler_hidden": False,
                "payload": {
                    "quest_id": quest_id,
                    "predecessor_refs": list(predecessors),
                    "log_entries": [],
                },
            }

        main_one = "dd2:quest:main-one"
        main_two = "dd2:quest:main-two"
        active_rows.return_value = ({"id": 1}, [
            quest(main_one, "Main One", 10050),
            quest(main_two, "Main Two", 10010, [main_one]),
            quest("dd2:quest:main-three", "Main Three", 10090, [main_two]),
            quest("dd2:quest:expansion-one", "Expansion One", 40001),
            quest("dd2:quest:side-one", "Side One", 20001),
        ])
        request = RequestFactory().get(
            "/soulslike/database/dragons-dogma-2/quest/?sort=quest_order",
        )

        page = _dd2_filtered_entity_page(
            request, "quest", limit=48, reveal=True,
        )

        self.assertEqual([row["label"] for row in page["rows"]], [
            "Main One", "Main Two", "Main Three", "Expansion One", "Side One",
        ])
        self.assertEqual(
            [row.get("quest_order_index") for row in page["rows"][:4]],
            [1, 2, 3, 1],
        )

    def test_internal_dd2_labels_are_presented_for_players(self):
        self.assertEqual(
            public_game_label("dragons_dogma_2"), "Dragon's Dogma 2",
        )
        self.assertEqual(public_game_label("Another_Game"), "Another_Game")
        steps = _dd2_present_enhancement_steps([{
            "cost": {"amount": 15, "currency": "wyrmslife_crystal"},
        }])
        self.assertEqual(
            steps[0]["cost"]["currency_label"], "Wyrmslife Crystal",
        )

    def test_npc_schedule_ai_area_falls_back_to_named_location(self):
        harve = {
            "stable_id": "dd2:local_area:408",
            "canonical_label": "Harve Village",
        }
        indexes = {
            "local_areas": {"AIArea_0030": harve},
            "ai_areas": {},
        }

        location = _dd2_schedule_location({
            "local_area_symbol": "Situation_EditEvent_3_0003",
            "ai_area_symbol": "AIArea_0030",
        }, indexes)

        self.assertEqual(location, harve)

    def test_warfarer_inherits_non_maister_skills_only(self):
        fighter_skill = {
            "name": {"en": "Burst Strike"}, "skill_family": "custom",
            "vocation_refs": [{"entity_id": "dd2:vocation:1"}],
        }
        fighter_maister = {
            "name": {"en": "Riotous Fury"}, "skill_family": "custom",
            "vocation_refs": [{"entity_id": "dd2:vocation:1"}],
        }
        rearmament = {
            "name": {"en": "Rearmament"}, "skill_family": "custom",
            "vocation_refs": [{"entity_id": "dd2:vocation:10"}],
        }

        self.assertTrue(dd2_skill_is_compatible(fighter_skill, 10))
        self.assertFalse(dd2_skill_is_compatible(fighter_maister, 10))
        self.assertTrue(dd2_skill_is_compatible(rearmament, 10))
        self.assertTrue(dd2_skill_is_compatible(fighter_maister, 1))
        self.assertTrue(_dd2_filter_matches(
            "skill", fighter_skill, {"vocation": "10"}, "Burst Strike",
        ))
        self.assertFalse(_dd2_filter_matches(
            "skill", fighter_maister, {"vocation": "10"}, "Riotous Fury",
        ))
        self.assertFalse(dd2_skill_is_public({
            "name": {"en": "True Precision"},
        }))

    def test_builder_deduplicates_and_marks_warfarer_skill_pool(self):
        def skill(stable_id, name, job_id, rank=1):
            return {
                "stable_id": stable_id, "route_key": stable_id,
                "entity_type": "skill", "canonical_label": name,
                "safe_label": name, "spoiler_hidden": 0,
                "payload": {
                    "name": {"en": name}, "skill_family": "custom",
                    "unlock_rank": rank,
                    "vocation_refs": [{
                        "entity_id": f"dd2:vocation:{job_id}",
                    }],
                },
            }

        rows = [
            skill("burst-one", "Burst Strike", 1),
            skill("burst-two", "Burst Strike", 1, 2),
            skill("riotous", "Riotous Fury", 1, 9),
            skill("rearmament", "Rearmament", 10, 9),
            skill("rejected", "True Precision", 1),
        ]
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=({
                "release_id": RELEASE_ID, "steam_build_id": 25290080,
            }, rows),
        ):
            catalog = builder_catalog(reveal=True)

        self.assertEqual(
            [row["name"] for row in catalog["skills"]],
            ["Burst Strike", "Rearmament", "Riotous Fury"],
        )
        by_name = {row["name"]: row for row in catalog["skills"]}
        self.assertEqual(len(by_name["Burst Strike"]["catalog_ids"]), 2)
        self.assertTrue(by_name["Burst Strike"]["warfarer_compatible"])
        self.assertTrue(by_name["Rearmament"]["warfarer_compatible"])
        self.assertFalse(by_name["Riotous Fury"]["warfarer_compatible"])
        catalog["vocations"] = [{
            "id": "dd2:vocation:10", "pawn_eligible": False,
        }]
        with patch(
            "app.dragons_dogma_2.catalog.builder_catalog",
            return_value=catalog,
        ):
            state = normalize_build_state({
                "vocation_id": "dd2:vocation:10",
                "skills": ["burst-two", "rearmament"],
            })
            with self.assertRaisesRegex(ValueError, "incompatible"):
                normalize_build_state({
                    "vocation_id": "dd2:vocation:10",
                    "skills": ["riotous"],
                })
        self.assertEqual(state["skills"], ["burst-one", "rearmament"])

    def test_builder_boss_labels_explain_additional_locations(self):
        row = {
            "stable_id": "dd2:boss:cyclops-one",
            "route_key": "cyclops-one",
            "entity_type": "boss",
            "canonical_label": "Cyclops",
            "safe_label": "Cyclops",
            "spoiler_hidden": 0,
            "payload": {
                "combat_modes": [{
                    "mode": "normal",
                    "vitality": {"hp": 40000},
                    "combat_stats": {
                        "defense": 57,
                        "magick_defense": 57,
                    },
                }],
                "locations": {"player_facing_areas": [
                    {"name": "Headwater Cavern"},
                    {"name": "Mt. Alles Tunnel"},
                    {"name": "Rubbish Heap"},
                ]},
            },
        }
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=({
                "release_id": RELEASE_ID, "steam_build_id": 25290080,
            }, [row]),
        ):
            catalog = builder_catalog(reveal=True)

        self.assertIn(
            "Headwater Cavern + 2 other locations",
            catalog["bosses"][0]["variants"][0]["label"],
        )

    def test_builder_excludes_unconfirmed_runtime_equipment_stubs(self):
        def row(stable_id, entity_type, name, payload):
            return {
                "stable_id": stable_id, "route_key": stable_id,
                "entity_type": entity_type, "canonical_label": name,
                "safe_label": name, "spoiler_hidden": 0,
                "payload": payload,
            }

        rows = [
            row("dd2:vocation:1", "vocation", "Fighter", {}),
            row("dd2:vocation:10", "vocation", "Warfarer", {}),
            row("confirmed", "weapon", "Broadsword", {
                "content_scope": "base_catalog", "vocation_mask": 2,
                "combat": {"physical_attack": 100}, "weight_kg": 1.6,
            }),
            row("stub", "weapon", "Future Sword", {
                "content_scope": "preloaded_end_catalog_unconfirmed",
                "vocation_mask": 2, "combat": {"physical_attack": 999},
            }),
        ]
        with patch(
            "app.dragons_dogma_2.catalog._active_entity_rows",
            return_value=({
                "release_id": RELEASE_ID, "steam_build_id": 25290080,
            }, rows),
        ):
            catalog = builder_catalog(reveal=True)

        self.assertEqual(
            [weapon["name"] for weapon in catalog["weapons"]],
            ["Broadsword"],
        )
        self.assertEqual(
            catalog["weapons"][0]["requirement_label"],
            "Fighter, Warfarer",
        )

    def test_npc_page_requires_a_player_facing_fact(self):
        self.assertFalse(_dd2_npc_page_has_public_facts({
            "description": "", "npc_schedules": [], "npc_shops": [],
        }, []))
        self.assertTrue(_dd2_npc_page_has_public_facts({
            "description": "", "npc_schedules": [{
                "time": "05:00–20:00", "location": "Harve Village",
            }], "npc_shops": [],
        }, []))
        self.assertTrue(_dd2_npc_page_has_public_facts({
            "description": "", "npc_schedules": [], "npc_shops": [],
        }, [{"title": "Involved in quests", "rows": [{"label": "A Quest"}]}]))

    @patch(
        "app.dragons_dogma_2.views._dd2_npc_relation_fact_ids",
        return_value=set(),
    )
    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_npc_index_omits_name_only_records(
        self, active_rows, _relation_fact_ids,
    ):
        abel = {
            "stable_id": "dd2:npc:abel", "route_key": "abel",
            "entity_type": "npc", "canonical_label": "Abel",
            "safe_label": "Abel", "spoiler_hidden": 0,
            "payload": {},
        }
        name_only = {
            "stable_id": "dd2:npc:name-only", "route_key": "name-only",
            "entity_type": "npc", "canonical_label": "Name Only",
            "safe_label": "Name Only", "spoiler_hidden": 0,
            "payload": {},
        }
        schedule = {
            "stable_id": "dd2:npc_schedule:abel", "entity_type": "npc_schedule",
            "canonical_label": "Abel schedule", "payload": {
                "npc_ref": abel["stable_id"],
                "schedule": {
                    "start_hour": 5, "end_hour": 20,
                    "local_area_symbol": "Harve",
                },
            },
        }
        harve = {
            "stable_id": "dd2:location:harve", "entity_type": "location",
            "canonical_label": "Harve Village",
            "payload": {"name": {"key": "Harve"}},
        }
        active_rows.side_effect = [
            ({"id": 1}, [abel, name_only]),
            ({"id": 1}, [schedule, harve]),
        ]

        page = _dd2_filtered_entity_page(
            RequestFactory().get("/npc/"), "npc", limit=48, reveal=True,
        )

        self.assertEqual(page["result_count"], 1)
        self.assertEqual(page["rows"][0]["label"], "Abel")
        self.assertEqual(page["rows"][0]["listing_schedules"], [{
            "time": "05:00–20:00", "location": "Harve Village",
        }])

    def test_merchant_stock_explains_unlocks_and_restocking(self):
        merchant = present_dd2_entity({
            "entity_type": "merchant", "canonical_label": "Awaran",
            "payload": {"merchant": {"inventory": [{
                "item_label": "Stalwart Sword", "initial_stock": 9,
                "restock_quantity": 9, "restock_days": 1,
                "unlimited_stock": False, "quest_id": 11040,
                "quest_ref": "dd2:quest:11040", "quest_label": None,
            }, {
                "item_label": "Gimble Gyre", "initial_stock": 9,
                "restock_quantity": 9, "restock_days": 2,
                "unlimited_stock": False, "quest_id": 30170,
                "quest_ref": "dd2:quest:30170",
                "quest_label": {"en": "Put a Spring in Thy Step"},
            }] }},
        })["merchant"]["inventory"]

        self.assertEqual(merchant[0]["availability_label"], "Maximum 9")
        self.assertEqual(
            merchant[0]["restock_label"],
            "Up to 9 return after 1 in-game day",
        )
        self.assertEqual(
            merchant[0]["requirement_label"], "Enter the Unmoored World",
        )
        self.assertEqual(
            merchant[1]["restock_label"],
            "Up to 9 return after 2 in-game days",
        )
        self.assertEqual(
            merchant[1]["requirement_label"],
            "Complete Put a Spring in Thy Step",
        )

    def test_shop_inventory_links_items_locations_npcs_and_prices(self):
        shop = present_dd2_entity({
            "stable_id": "dd2:merchant:4", "entity_type": "merchant",
            "route_key": "a" * 24, "canonical_label": "Bjorn",
            "payload": {
                "name_guid": "armory-guid",
                "npc_refs": ["dd2:npc:1"],
                "merchant": {
                    "affinity_price_rates": {"normal": 100, "like": 95, "love": 90},
                    "inventory": [{
                        "item_ref": "dd2:item:4004", "item_label": "Sword",
                        "initial_stock": 9, "restock_quantity": 9,
                        "restock_days": 1, "unlimited_stock": False,
                    }],
                },
            },
        }, reveal=True)
        references = {
            "dd2:item:4004": {
                "stable_id": "dd2:item:4004", "entity_type": "weapon",
                "route_key": "b" * 24, "canonical_label": "Cutlass",
                "payload": {"buy_price": 1500},
            },
            "dd2:npc:1": {
                "stable_id": "dd2:npc:1", "entity_type": "npc",
                "route_key": "c" * 24, "canonical_label": "Bjorn",
                "payload": {},
            },
            "dd2:location:1": {
                "stable_id": "dd2:location:1", "entity_type": "location",
                "route_key": "d" * 24, "canonical_label": "Bjorn's Armory",
                "payload": {"name": {"guid": "armory-guid"}},
            },
        }

        enriched = _dd2_enrich_shop(shop, references)
        stock = enriched["merchant"]["inventory"][0]

        self.assertEqual(enriched["shop_label"], "Bjorn's Armory")
        self.assertEqual(enriched["operators"][0]["label"], "Bjorn")
        self.assertEqual(enriched["discount_label"], "High affinity: 5% off · Maximum affinity: 10% off")
        self.assertEqual(stock["item_label"], "Cutlass")
        self.assertEqual(stock["price_label"], "1,500 G")
        self.assertIn("/weapon/", stock["item_url"])
        self.assertEqual(stock["restock_label"], "Up to 9 return after 1 in-game day")

    @patch("app.dragons_dogma_2.views.active_release", return_value={"id": 1})
    @patch("app.dragons_dogma_2.views._dd2_detail_reference_rows")
    def test_location_lists_shop_operated_by_an_npc_scheduled_there(
        self, reference_rows, _active_release,
    ):
        location = {
            "stable_id": "dd2:location:town", "entity_type": "location",
            "route_key": "a" * 24, "canonical_label": "Town",
            "label": "Town", "payload": {
                "name": {"key": "Town_Symbol", "guid": "town-guid"},
            },
        }
        reference_rows.return_value = (location, {
            "stable_id": "dd2:npc:shopkeeper", "entity_type": "npc",
            "route_key": "b" * 24, "canonical_label": "Shopkeeper",
            "payload": {},
        }, {
            "stable_id": "dd2:npc_schedule:1", "entity_type": "npc_schedule",
            "route_key": "c" * 24, "canonical_label": "Schedule",
            "payload": {
                "npc_ref": "dd2:npc:shopkeeper",
                "schedule": {"local_area_symbol": "Town_Symbol"},
            },
        }, {
            "stable_id": "dd2:merchant:1", "entity_type": "merchant",
            "route_key": "d" * 24, "canonical_label": "Shopkeeper",
            "payload": {
                "name_guid": "different-guid",
                "npc_refs": ["dd2:npc:shopkeeper"],
                "merchant": {"inventory": [{
                    "item_ref": "dd2:item:1", "initial_stock": 2,
                    "restock_quantity": 2, "restock_days": 1,
                    "unlimited_stock": False,
                }]},
            },
        }, {
            "stable_id": "dd2:item:1", "entity_type": "item",
            "route_key": "e" * 24, "canonical_label": "Potion",
            "payload": {"buy_price": 500},
        })

        _dd2_enrich_detail_relationships(location, [])

        self.assertEqual(len(location["location_shops"]), 1)
        stock = location["location_shops"][0]["merchant"]["inventory"][0]
        self.assertEqual(stock["item_label"], "Potion")
        self.assertEqual(stock["price_label"], "500 G")

    def test_hiding_spoilers_clears_individual_reveals(self):
        request = RequestFactory().post(
            "/soulslike/database/dragons-dogma-2/spoilers/",
            {"reveal": "false", "next": "/soulslike/database/dragons-dogma-2/enemy/"},
        )
        request.session = {
            "soulslike_spoilers_revealed": True,
            "soulslike_spoiler_entries": ["a" * 24, "b" * 24],
        }

        response = game_wiki_spoiler_preference(
            request, "dragons-dogma-2",
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(request.session["soulslike_spoilers_revealed"])
        self.assertEqual(request.session["soulslike_spoiler_entries"], [])

    def test_internal_localization_names_never_reach_public_pages(self):
        self.assertEqual(_public_text("<REF job03_skill_01_lv2>"), "")
        self.assertEqual(
            _public_text("<COLOR FF0000>#Rejected#</COLOR> job02_skill_detail_05_TU_00"),
            "",
        )
        self.assertEqual(
            _public_text("<ICON JOB_ARCHER> Obelisk of Benediction"),
            "Obelisk of Benediction",
        )
        self.assertEqual(_public_text("Map_Marker"), "")
        self.assertEqual(_public_text("Area"), "")
        self.assertEqual(_public_text("Placement"), "")
        self.assertEqual(_public_text("?"), "")
        self.assertEqual(_public_text("? schedule"), "")
        self.assertEqual(_public_text("\uff1f"), "")
        self.assertEqual(
            _clean_public_content({
                "name": {"en": "<REF job03_skill_01_lv2>"},
                "description": {"en": "A player-facing description."},
            }),
            {
                "name": {"en": ""},
                "description": {"en": "A player-facing description."},
            },
        )
        entity = present_dd2_entity({
            "entity_type": "skill",
            "canonical_label": "<REF job03_skill_01_lv2>",
            "label": "<REF job03_skill_01_lv2>",
            "payload": {"description": {"en": "<REF job03_detail>"}},
        })
        self.assertFalse(entity["is_public_displayable"])
        self.assertEqual(entity["label"], "Skill record")
        self.assertEqual(entity["description"], "")

        unresolved_npc = present_dd2_entity({
            "entity_type": "npc",
            "canonical_label": "",
            "label": "?",
            "payload": {},
        }, reveal=False)
        unresolved_schedule = present_dd2_entity({
            "entity_type": "npc_schedule",
            "canonical_label": "? schedule",
            "label": "? schedule",
            "payload": {},
        }, reveal=True)
        self.assertFalse(unresolved_npc["is_public_displayable"])
        self.assertFalse(unresolved_schedule["is_public_displayable"])

    def test_database_filters_cover_every_primary_category(self):
        for entity_type in (
            "item", "weapon", "armor", "ring", "vocation", "skill",
            "quest", "npc", "enemy", "boss", "location", "merchant",
        ):
            self.assertTrue(_dd2_filter_groups(entity_type), entity_type)
        for entity_type in ("item", "weapon", "armor", "ring", "quest"):
            self.assertNotIn(
                "details",
                {group["key"] for group in _dd2_filter_groups(entity_type)},
            )
        acquisition_filters = _dd2_filter_groups("acquisition_source")
        self.assertEqual(acquisition_filters[0]["key"], "method")
        self.assertEqual(
            {row["value"] for row in acquisition_filters[0]["options"]},
            {"shop", "enemy_drop", "world_find", "quest_reward", "crafting"},
        )

    def test_boss_filters_use_verified_encounter_roles(self):
        self.assertTrue(_dd2_filter_matches(
            "boss", {"boss": {"role": "story_boss"}}, {"tier": "story"},
        ))
        self.assertTrue(_dd2_filter_matches(
            "boss", {"boss": {"role": "expansion_field_boss"}},
            {"tier": "expansion"},
        ))
        self.assertFalse(_dd2_filter_matches(
            "boss", {"boss": {"role": "field_boss"}}, {"tier": "story"},
        ))

    def test_acquisition_routes_use_player_facing_names(self):
        self.assertEqual(
            _dd2_acquisition_summary({
                "kind": "shop", "data": {"shop_id": 52},
            }, {"data": {"restock_days": 2}}, {"52": "Aella"}),
            ("shop", "Merchant", "Sold by Aella · Restocks every 2 days"),
        )
        self.assertEqual(
            _dd2_acquisition_summary({
                "kind": "enemy_drop_default",
                "identity": {"display_name": "Goat"},
            }, {"data": {"rate": 10, "quantity": 1}}, {}),
            ("enemy_drop", "Enemy drop", "Dropped by Goat · 10% chance"),
        )
        self.assertEqual(
            _dd2_acquisition_summary({
                "kind": "gimmick_drop_default",
                "player_facing_areas": [{"name": "Headwater Cavern"}],
            }, {"data": {}}, {}),
            ("world_find", "World find", "Found in Headwater Cavern"),
        )

    def test_equipment_and_skill_filters_use_real_catalog_fields(self):
        skill_filters = {
            group["key"]: group for group in _dd2_filter_groups("skill")
        }
        self.assertIn(
            {"value": "10", "label": "Warfarer"},
            skill_filters["vocation"]["options"],
        )
        self.assertTrue(_dd2_filter_matches(
            "skill",
            {"vocation_refs": [{"entity_id": "dd2:vocation:10"}]},
            {"vocation": "10"},
        ))
        self.assertTrue(_dd2_filter_matches(
            "weapon", {"kind": "weapon", "vocation_mask": 2},
            {"subtype": "vocation:1"},
        ))
        self.assertFalse(_dd2_filter_matches(
            "weapon", {"kind": "weapon", "vocation_mask": 4},
            {"subtype": "vocation:1"},
        ))
        self.assertTrue(_dd2_filter_matches(
            "armor", {"equipment_slot_id": 2}, {"slot": "2"},
        ))
        self.assertTrue(_dd2_filter_matches(
            "skill", {
                "skill_family": "core",
                "vocation_refs": [{"entity_id": "dd2:vocation:6"}],
            }, {"family": "core", "vocation": "6"},
        ))

    def test_builder_uses_player_chosen_enhancements_not_catalog_levels(self):
        template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_builder_shared.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn("Item level", template)
        self.assertNotIn("Levels 1–9", template)
        self.assertIn("Enhance equipped weapons and armor", template)
        self.assertIn("dataset.enhanceItem", template)
        self.assertIn("data-enhancement-preview", template)

    @patch("app.dragons_dogma_2.catalog._active_entity_rows")
    def test_builder_removes_exact_duplicate_equipment_choices(self, active_rows):
        active_rows.return_value = ({
            "steam_build_id": 25290080, "release_id": RELEASE_ID,
        }, [{
            "stable_id": f"dd2:item:{item_id}", "route_key": str(item_id),
            "canonical_label": "Same Armor", "spoiler_hidden": 0,
            "entity_type": "armor", "payload": {
                "game_item_id": item_id, "kind": "armor",
                "equipment_slot_id": 3, "vocation_mask": 2,
                "icon": {"sprite_id": "same"},
                "defenses": {"physical_defense": 20},
            },
        } for item_id in (100, 101)])
        self.assertEqual(len(builder_catalog(reveal=True)["armor"]), 1)

    def test_public_equipment_lists_collapse_same_name_internal_variants(self):
        rows = [{
            "stable_id": f"dd2:item:{item_id}",
            "label": "Blades of Rye", "description": "Twinblade.",
            "icon_stable_id": "dd2:icon:item:13011",
            "combat": {"physical_attack": attack},
            "payload": {
                "vocation_mask": mask,
                "combat": {"physical_attack": attack},
                "acquisition_edge_ids": acquisition_ids,
            },
        } for item_id, attack, mask, acquisition_ids in (
            (9708, 710, 128, ["acq:1"]),
            (9728, 900, 256, ["acq:2"]),
        )]

        collapsed = _dd2_collapse_public_catalog_entries(rows, "weapon")

        self.assertEqual(len(collapsed), 1)
        self.assertEqual(collapsed[0]["stable_id"], "dd2:item:9728")
        self.assertEqual(collapsed[0]["catalog_variant_count"], 2)
        self.assertEqual(collapsed[0]["payload"]["vocation_mask"], 384)
        self.assertEqual(
            collapsed[0]["payload"]["acquisition_edge_ids"],
            ["acq:1", "acq:2"],
        )

    def test_public_skill_lists_merge_shared_vocations_by_name(self):
        rows = [{
            "stable_id": f"dd2:skill:{vocation}",
            "label": "Levin", "description": "Calls lightning.",
            "payload": {
                "unlock_rank": 1, "unlock_cost_dcp": 150,
                "vocation_refs": [{
                    "entity_id": f"dd2:vocation:{vocation}",
                    "relation": "belongs_to_vocation",
                }],
            },
        } for vocation in (3, 6)]

        collapsed = _dd2_collapse_public_catalog_entries(rows, "skill")

        self.assertEqual(len(collapsed), 1)
        self.assertEqual(
            {
                row["entity_id"]
                for row in collapsed[0]["payload"]["vocation_refs"]
            },
            {"dd2:vocation:3", "dd2:vocation:6"},
        )

    def test_public_catalog_does_not_merge_different_names(self):
        rows = [
            {"stable_id": "one", "label": "Ring of Triumph", "payload": {}},
            {"stable_id": "two", "label": "Ring of Vehemence", "payload": {}},
        ]
        self.assertEqual(
            _dd2_collapse_public_catalog_entries(rows, "ring"), rows,
        )

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_weapon_listing_counts_one_card_per_player_facing_name(
        self, active_rows,
    ):
        active_rows.return_value = ({
            "steam_build_id": 25290080, "release_id": RELEASE_ID,
        }, [{
            "stable_id": f"dd2:item:{item_id}",
            "route_key": str(item_id), "entity_type": "weapon",
            "canonical_label": "Anointed Edge", "safe_label": "",
            "icon_stable_id": None, "spoiler_hidden": 0,
            "payload": {
                "kind": "weapon", "vocation_mask": 128,
                "combat": {"physical_attack": attack},
            },
        } for item_id, attack in ((9724, 710), (9725, 790))])
        request = RequestFactory().get("/weapon/", {
            "subtype": "vocation:7", "sort": "name_asc",
        })

        page = _dd2_filtered_entity_page(
            request, "weapon", limit=48, reveal=True,
        )

        self.assertEqual(page["result_count"], 1)
        self.assertEqual(len(page["rows"]), 1)
        self.assertEqual(page["rows"][0]["stable_id"], "dd2:item:9725")

    def test_quest_filters_use_authority_families_and_vocation_titles(self):
        self.assertTrue(_dd2_quest_matches_type(
            {"quest_id": 10080, "title": {"en": "Seat of the Sovran"}},
            "main",
        ))
        self.assertTrue(_dd2_quest_matches_type(
            {"quest_id": 20240, "title": {"en": "Vocation Frustration"}},
            "vocation",
        ))
        self.assertTrue(_dd2_quest_matches_type(
            {"quest_id": 50010, "title": {"en": "Hammer and Tongs"}},
            "expansion_side",
        ))
        self.assertTrue(_dd2_filter_matches(
            "quest", {"predecessor_refs": []}, {"progress": "starting"},
        ))
        self.assertTrue(_dd2_filter_matches(
            "quest", {"predecessor_refs": ["dd2:quest:10080"]},
            {"progress": "follow_up"},
        ))

    def test_new_equipment_icons_fall_back_to_authority_base_icons(self):
        self.assertEqual(
            _dd2_icon_candidates("dd2:icon:item:icon_12064"),
            ["dd2:icon:item:icon_12064", "dd2:icon:item:icon_2064"],
        )

    def test_quest_outcome_settings_do_not_hide_names_or_npcs(self):
        npc = present_dd2_entity({
            "entity_type": "npc", "canonical_label": "Secret NPC",
            "label": "Secret NPC", "payload": {"description": "Secret"},
        }, reveal=False)
        quest = present_dd2_entity({
            "entity_type": "quest", "canonical_label": "Secret Quest",
            "label": "Safe Quest", "is_concealed": True,
            "payload": {"spoiler": {"hidden": True}},
        }, reveal=False)
        self.assertEqual(npc["label"], "Secret NPC")
        self.assertEqual(npc["description"], "Secret")
        self.assertEqual(quest["label"], "Safe Quest")

    def test_reusable_player_record_schema_is_journey_scoped(self):
        schema = "\n".join(DDL)
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_wiki_player_records", schema)
        self.assertIn("journey_token VARCHAR(100)", schema)
        self.assertIn("uq_sl_wiki_player_record", schema)
        self.assertIn("is_current_objective", schema)
        self.assertIn("connected_build_id", schema)

    def test_record_progress_route_uses_shared_wiki_namespace(self):
        path = reverse("questlog_web_wiki_player_action", kwargs={
            "game_slug": "dragons-dogma-2",
            "entity_type": "item",
            "route_key": "0123456789abcdef01234567",
        })
        self.assertEqual(
            path,
            "/soulslike/database/dragons-dogma-2/item/"
            "0123456789abcdef01234567/progress/",
        )

    def test_objective_action_requires_an_owned_journey_selection(self):
        with self.assertRaisesRegex(ValueError, "Choose a Journey"):
            apply_player_record_action(
                object(), user_id=7, game_id="dragons_dogma_2",
                stable_id="dd2:item:1", label="Useful item",
                payload={"action": "current"},
            )

    def test_cross_owner_journey_token_is_rejected(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = None
        with self.assertRaisesRegex(ValueError, "Journey you own"):
            apply_player_record_action(
                db, user_id=7, game_id="dragons_dogma_2",
                stable_id="dd2:item:1", label="Useful item",
                payload={
                    "action": "current", "journey_token": "other-owner-token",
                },
            )
        params = db.execute.call_args.args[1]
        self.assertEqual(params["user_id"], 7)
        self.assertEqual(params["game_id"], "dragons_dogma_2")

    def test_build_state_supports_arisen_pawn_and_party_roles(self):
        catalog = {
            "release_id": RELEASE_ID,
            "vocations": [
                {"id": "dd2:vocation:1", "pawn_eligible": True},
                {"id": "dd2:vocation:7", "pawn_eligible": False},
            ],
            "weapons": [], "armor": [], "rings": [], "skills": [],
            "augments": [], "enhancements": [],
            "pawn_inclinations": [{"id": "dd2:pawn_inclination:1"}],
            "pawn_specializations": [],
        }
        with patch("app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog):
            state = normalize_build_state({
                "planner_role": "main_pawn",
                "vocation_id": "dd2:vocation:1",
                "pawn_inclination_id": "dd2:pawn_inclination:1",
            })
            self.assertEqual(state["planner_role"], "main_pawn")
            party = normalize_build_state({
                "planning_scope": "full_party",
                "active_member": "hired_pawn_1",
                "members": {
                    "arisen": {"vocation_id": "dd2:vocation:7"},
                    "main_pawn": {
                        "vocation_id": "dd2:vocation:1",
                        "pawn_inclination_id": "dd2:pawn_inclination:1",
                    },
                    "hired_pawn_1": {
                        "vocation_id": "dd2:vocation:1",
                        "pawn_inclination_id": "dd2:pawn_inclination:1",
                    },
                },
            })
            self.assertEqual(party["schema_version"], 3)
            self.assertEqual(party["planning_scope"], "full_party")
            self.assertEqual(party["active_member"], "hired_pawn_1")
            self.assertEqual(
                party["members"]["hired_pawn_1"]["planner_role"],
                "main_pawn",
            )
            blank = normalize_build_state({
                "planning_scope": "arisen",
                "active_member": "arisen",
                "members": {"arisen": {}},
            })
            self.assertEqual(blank["members"], {})
            self.assertEqual(blank["active_member"], "arisen")
            with self.assertRaisesRegex(ValueError, "available to Pawns"):
                normalize_build_state({
                    "planning_scope": "full_party",
                    "members": {
                        "hired_pawn_1": {
                            "vocation_id": "dd2:vocation:7",
                            "pawn_inclination_id": "dd2:pawn_inclination:1",
                        },
                    },
                })
            with self.assertRaisesRegex(ValueError, "growth vocation available to Pawns"):
                normalize_build_state({
                    "planner_role": "main_pawn",
                    "vocation_id": "dd2:vocation:1",
                    "leveling_vocation_id": 7,
                    "pawn_inclination_id": "dd2:pawn_inclination:1",
                })
            with self.assertRaisesRegex(ValueError, "unavailable to Pawns"):
                normalize_build_state({
                    "planner_role": "main_pawn",
                    "vocation_id": "dd2:vocation:1",
                    "level": 2,
                    "leveling_path": [7],
                    "pawn_inclination_id": "dd2:pawn_inclination:1",
                })
            with self.assertRaisesRegex(ValueError, "Arisen"):
                normalize_build_state({
                    "planner_role": "spectator",
                    "vocation_id": "dd2:vocation:1",
                })

    def test_build_state_separates_character_level_and_vocation_ranks(self):
        catalog = {
            "release_id": RELEASE_ID,
            "vocations": [
                {"id": "dd2:vocation:1", "name": "Fighter", "pawn_eligible": True},
                {"id": "dd2:vocation:2", "name": "Archer", "pawn_eligible": True},
                {"id": "dd2:vocation:7", "name": "Mystic Spearhand", "pawn_eligible": False},
            ],
            "weapons": [], "armor": [], "rings": [], "enhancements": [],
            "pawn_inclinations": [], "pawn_specializations": [],
            "skills": [{
                "id": "dd2:skill:spear", "name": "Dragoun's Stabbe",
                "skill_family": "custom", "unlock_rank": 4,
                "vocation_refs": [{"entity_id": "dd2:vocation:7"}],
            }],
            "augments": [{
                "id": "dd2:augment:mettle", "name": "Mettle",
                "unlock_rank": 2,
                "vocation_refs": [{"entity_id": "dd2:vocation:1"}],
            }],
        }
        with patch("app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog):
            state = normalize_build_state({
                "vocation_id": "dd2:vocation:7", "level": 150,
                "vocation_ranks": {
                    "dd2:vocation:1": 2,
                    "dd2:vocation:2": 5,
                    "dd2:vocation:7": 4,
                },
                "skills": ["dd2:skill:spear"],
                "augments": ["dd2:augment:mettle"],
            })
            self.assertEqual(state["level"], 150)
            self.assertEqual(state["vocation_ranks"]["dd2:vocation:2"], 5)
            self.assertEqual(state["skills"], ["dd2:skill:spear"])
            self.assertEqual(state["augments"], ["dd2:augment:mettle"])
            with self.assertRaisesRegex(ValueError, "locked by its vocation rank"):
                normalize_build_state({
                    "vocation_id": "dd2:vocation:7", "level": 999,
                    "vocation_ranks": {"dd2:vocation:7": 3},
                    "skills": ["dd2:skill:spear"],
                })
            with self.assertRaisesRegex(ValueError, "locked by its vocation rank"):
                normalize_build_state({
                    "vocation_id": "dd2:vocation:7",
                    "vocation_ranks": {
                        "dd2:vocation:1": 1,
                        "dd2:vocation:7": 9,
                    },
                    "augments": ["dd2:augment:mettle"],
                })
            with self.assertRaisesRegex(ValueError, "between 0 and 9"):
                normalize_build_state({
                    "vocation_id": "dd2:vocation:7",
                    "vocation_ranks": {"dd2:vocation:7": 10},
                })

    def test_legacy_build_infers_only_ranks_proven_by_selected_abilities(self):
        catalog = {
            "release_id": RELEASE_ID,
            "vocations": [{
                "id": "dd2:vocation:1", "name": "Fighter", "pawn_eligible": True,
            }],
            "weapons": [], "armor": [], "rings": [], "enhancements": [],
            "pawn_inclinations": [], "pawn_specializations": [],
            "skills": [{
                "id": "dd2:skill:burst", "name": "Burst Strike",
                "skill_family": "custom", "unlock_rank": 4,
                "vocation_refs": [{"entity_id": "dd2:vocation:1"}],
            }],
            "augments": [],
        }
        with patch("app.dragons_dogma_2.catalog.builder_catalog", return_value=catalog):
            state = normalize_build_state({
                "vocation_id": "dd2:vocation:1",
                "skills": ["dd2:skill:burst"],
            })
        self.assertEqual(state["vocation_ranks"], {"dd2:vocation:1": 4})

    def test_pages_expose_resume_and_record_continuation_actions(self):
        root = APP_ROOT / "dragons_dogma_2/templates/questlog_web"
        home = (root / "dd2_database_overview.html").read_text(encoding="utf-8")
        detail = (root / "dd2_wiki_detail.html").read_text(encoding="utf-8")
        search = (root / "dd2_database_search.html").read_text(encoding="utf-8")
        index = (root / "dd2_database_index.html").read_text(encoding="utf-8")
        builder = (root / "dd2_builder_shared.html").read_text(encoding="utf-8")
        spoiler_control = (
            root / "partials/dd2_spoiler_control.html"
        ).read_text(encoding="utf-8")
        shop_inventory = (
            root / "partials/dd2_shop_inventory.html"
        ).read_text(encoding="utf-8")
        journey = (
            APP_ROOT
            / "questlog_web/templates/questlog_web/sl_run_detail.html"
        ).read_text(encoding="utf-8")
        self.assertIn("Resume Journey", home)
        self.assertIn("Continue your Journey", home)
        self.assertIn("save what matters to your Journey", home)
        self.assertIn("contextual_activity.html", home)
        self.assertIn("Dragon's Dogma 2 Database", home)
        self.assertIn("Make Current Objective", detail)
        self.assertIn("Add to Up Next", detail)
        self.assertIn("What do you want to remember?", detail)
        self.assertIn("Community posts", detail)
        self.assertIn("data-quest-spoilers", detail)
        self.assertIn("wiki_quest_spoiler_summary.html", detail)
        self.assertNotIn("<details open", detail)
        self.assertIn("Vocation overview", detail)
        self.assertIn("Starting equipment", detail)
        self.assertIn("Core skills", detail)
        self.assertIn("Weapon skills", detail)
        self.assertIn("Passive bonuses", detail)
        self.assertIn("if not vocation_page", detail)
        self.assertIn(
            'partials/grouped_database_navigation.html', search,
        )
        for source in (index, search):
            self.assertIn("Reveal and open", source)
            self.assertIn('name="action" value="reveal_one"', source)
            self.assertIn("entity.reveal_url", source)
            self.assertIn("entity.icon_fallback_class", source)
        self.assertIn("entity.icon_fallback_class", detail)
        self.assertIn("Main Pawn", builder)
        self.assertIn("planner_role", builder)
        self.assertIn("ddb-journey", builder)
        self.assertIn("journey_token", builder)
        self.assertIn("builder_journey_connection.html", builder)
        self.assertIn("ddb-save-private", builder)
        self.assertIn("ddb-save-public", builder)
        self.assertIn("Build &amp; saves", builder)
        self.assertIn('id="ddb-my-builds-list"', builder)
        self.assertIn('id="ddb-description"', builder)
        self.assertIn("Character level", builder)
        self.assertIn("Vocation ranks", builder)
        self.assertIn("data-vocation-rank", builder)
        self.assertIn("vocation_ranks", builder)
        self.assertIn("Weapon skills", builder)
        self.assertIn("RC is not used", builder)
        self.assertNotIn("Your saved builds", builder)
        self.assertIn('id="dd2-builder-shell"', builder)
        self.assertIn("lg:grid-cols-3", builder)
        self.assertIn("lg:order-1", builder)
        self.assertIn("lg:order-2", builder)
        self.assertIn("lg:order-3", builder)
        self.assertIn('class="hidden" for="ddb-loadout-vocation"', builder)
        self.assertNotIn("Build Summary", builder)
        self.assertIn("data-dd2-slot-detail", builder)
        self.assertIn("requirement_label", builder)
        self.assertIn("Enhanced to Rank", builder)
        self.assertIn("What do the smithing styles do?", builder)
        self.assertIn("Every selected rank now shows exactly what it adds", builder)
        self.assertIn("data-enhancement-rank-detail", builder)
        self.assertIn("This rank adds", builder)
        self.assertIn("Knockdown Power", builder)
        self.assertIn("Active damage source", builder)
        self.assertIn("active_weapon_slot", builder)
        self.assertIn("ddb-loadout-vocation", builder)
        self.assertIn("ddb-gear-kind", builder)
        self.assertIn("ddb-gear-level", builder)
        self.assertIn("ddb-skill-family", builder)
        self.assertIn("ddb-skill-rank", builder)
        self.assertIn("ddb-augment-rank", builder)
        self.assertIn('id="ddb-skill-picker"', builder)
        self.assertIn('id="ddb-augment-picker"', builder)
        self.assertIn("Choose up to eight skills available to this vocation", builder)
        self.assertIn("Choose up to six passive bonuses", builder)
        self.assertIn("Choose a vocation first", builder)
        self.assertIn('id="ddb-build-analysis-launcher"', builder)
        self.assertIn('id="ddb-open-weapon-analysis"', builder)
        self.assertIn('id="ddb-weapon-analysis"', builder)
        self.assertIn('id="ddb-rank-investment"', builder)
        self.assertIn("Only weapons this vocation can wield", builder)
        self.assertIn("Equip to ${slot.value", builder)
        self.assertIn('id="ddb-boss-analysis"', builder)
        self.assertIn('id="ddb-open-boss-analysis"', builder)
        self.assertIn('id="ddb-close-boss-analysis"', builder)
        self.assertIn("ddb-boss-search", builder)
        self.assertIn("renderBossOptions", builder)
        self.assertNotIn('<div class="sl-panel-title">More tools</div>', builder)
        self.assertNotIn("Browse bosses<span", builder)
        self.assertIn("url.searchParams.delete('state')", builder)
        self.assertIn("Copy unlisted build link", builder)
        self.assertIn("QuestLog handles the hidden stat-growth calculation", builder)
        self.assertIn("standardized estimate from character level and active vocation", builder)
        self.assertIn("leveling_vocation_id:Number((vocation||'0').split(':').pop())", builder)
        self.assertIn("Estimated from level and active vocation", builder)
        self.assertIn("window.dd2ClampLevel=value=>Math.max(1,Math.min(999", builder)
        self.assertIn("level.addEventListener('input'", builder)
        self.assertIn("level.value=String(window.dd2ClampLevel(value.level))", builder)
        self.assertNotIn("Vocations used while gaining character levels", builder)
        self.assertNotIn("Character level when you switched", builder)
        self.assertNotIn("ddb-growth-history", builder)
        self.assertNotIn("state.leveling_path=path", builder)
        self.assertIn('id="ddb-plan-scope"', builder)
        self.assertIn("Arisen + Pawn", builder)
        self.assertIn("Hired Pawn 1", builder)
        self.assertIn("Hired Pawn 2", builder)
        self.assertIn("planning_scope:scope.value", builder)
        self.assertIn("payload.state=partyState()", builder)
        self.assertIn("hasExplicitBuild", builder)
        self.assertIn("url.searchParams.has('build')", builder)
        self.assertIn("url.searchParams.has('view')", builder)
        self.assertIn("url.searchParams.has('state')", builder)
        self.assertIn("localStorage.removeItem(`questlog:dd2:build:", builder)
        self.assertLess(
            builder.index("hasExplicitBuild"),
            builder.index("let buildId=initial?.id"),
        )
        self.assertIn("Boss matchup", detail)
        self.assertIn("Compare your build", detail)
        self.assertIn("Where damage gets through", detail)
        self.assertIn("What can proc", detail)
        self.assertIn("Known locations", detail)
        self.assertIn("Possible drops", detail)
        self.assertIn("section.rows|slice:':8'", detail)
        self.assertIn("Show {{ section.rows|length|add:'-8' }} more", detail)
        self.assertIn("Battle information is still being mapped", detail)
        self.assertIn("View fight details", index)
        self.assertIn("Explore location", index)
        self.assertIn("Open this location on the map", detail)
        self.assertIn("About this place", detail)
        self.assertIn("Enemies found here", detail)
        self.assertIn("Loot found here", detail)
        self.assertIn("World map", detail)
        self.assertIn("location_page.shops", detail)
        self.assertIn("entity.npc_shops", detail)
        self.assertIn("Base price", shop_inventory)
        self.assertIn("stock.item_url", shop_inventory)
        self.assertIn("stock.restock_label", shop_inventory)
        self.assertFalse((root / "dd2_equipment_compare.html").exists())
        self.assertIn("new URL(location.href).searchParams.get('tool')", builder)
        self.assertIn("requestedTool==='compare_weapons'?'compare':'closed'", builder)
        self.assertIn("Show quest outcomes", spoiler_control)
        self.assertIn("Hide quest outcomes", spoiler_control)
        self.assertIn("gdb-spoiler-reveal", spoiler_control)
        self.assertIn("Every quest page starts protected", spoiler_control)
        self.assertIn("Outcomes and rewards remain hidden", spoiler_control)
        self.assertIn("dd2_plan_records", journey)
        self.assertIn("Saved objectives and upgrades", journey)

        builder = (APP_ROOT / "dragons_dogma_2" / "templates" /
                   "questlog_web" / "dd2_builder_shared.html").read_text()
        self.assertIn("Prepare for a boss", builder)
        self.assertIn("ddb-integrated-boss-controls", builder)
        self.assertIn("Recorded locations", builder)
        self.assertIn("damage after defense", builder)
        self.assertIn("actualEquippedScore", builder)
        self.assertNotIn("Prepare for a monster", builder)

    @patch("app.dragons_dogma_2.views._decorate_entities")
    @patch("app.dragons_dogma_2.views.active_release", return_value={"id": 1})
    @patch("app.dragons_dogma_2.views._dd2_location_authority_rows")
    def test_location_page_uses_map_habitats_and_drops(
        self, authority_rows, _active_release, decorate_entities,
    ):
        authority_rows.return_value = ({"id": 1}, (
            {
                "stable_id": "dd2:marker:1", "entity_type": "map_marker",
                "canonical_label": "Cavern entrance", "safe_label": "Cavern entrance",
                "route_key": "a" * 24, "spoiler_hidden": False,
                "payload": {
                    "location_refs": ["dd2:local_area:12"],
                    "position": {"x": 10.25, "y": 20, "z": -30.5},
                },
            },
            {
                "stable_id": "dd2:enemy:1", "entity_type": "enemy",
                "canonical_label": "Goblin", "safe_label": "Goblin",
                "route_key": "b" * 24, "spoiler_hidden": True,
                "payload": {
                    "locations": {"player_facing_areas": [{"name": "Test Cavern"}]},
                    "acquisition": {"drops": [{
                        "item_name": "Goblin Horn",
                        "drop": {"rate": 25, "quantity": 1},
                    }]},
                },
            },
            {
                "stable_id": "dd2:enemy_family:goblin",
                "entity_type": "enemy", "canonical_label": "Goblin",
                "safe_label": "Goblin", "route_key": "c" * 24,
                "spoiler_hidden": False,
                "payload": {"locations": [{
                    "name": "Test Cavern",
                    "variant_entity_ids": ["dd2:enemy:1"],
                }]},
            },
        ))
        decorate_entities.side_effect = lambda rows, _adapter: [
            row.update({"url": f"/{row['route_key']}/"}) or row for row in rows
        ]
        entity = {
            "stable_id": "dd2:local_area:12", "entity_type": "location",
            "label": "Test Cavern", "payload": {"is_dungeon": True},
        }

        protected = _dd2_legacy_location_page(entity, reveal_spoilers=False)
        revealed = _dd2_legacy_location_page(entity, reveal_spoilers=True)

        self.assertFalse(protected["encounters_protected"])
        self.assertEqual(protected["monsters"][0]["label"], "Goblin")
        self.assertEqual(revealed["location_type"], "Dungeon")
        self.assertEqual(revealed["markers"][0]["coordinates"], "X 10.2, Y 20.0, Z -30.5")
        self.assertEqual(revealed["monsters"][0]["label"], "Goblin")
        self.assertEqual(revealed["loot"][0]["name"], "Goblin Horn")

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_matchup_links_locations_and_related_quest_rewards(self, active_rows):
        active_rows.return_value = ({"id": 1}, [{
            "stable_id": "dd2:local_area:274", "entity_type": "location",
            "canonical_label": "Runne's Apothecary", "route_key": "a" * 24,
        }, {
            "stable_id": "dd2:quest:40070", "entity_type": "quest",
            "canonical_label": "Where There's a Will, There's a Way",
            "route_key": "b" * 24,
            "payload": {
                "log_entries": [{
                    "key": "Mes_qu040070_log_task_010",
                    "en": "Defeat Willan Barbatos, the demon with the heart.",
                }],
                "reward_refs": ["dd2:quest_reward:1721774008"],
            },
        }, {
            "stable_id": "dd2:quest_reward:1721774008",
            "entity_type": "quest_reward", "canonical_label": "Quest rewards",
            "route_key": "c" * 24,
            "payload": {"quest_reward": {
                "experience": {"integer_value": 220000},
                "gold": {"integer_value": 35000},
                "rift_crystals": {"integer_value": 3000},
                "items": [{
                    "item_ref": "dd2:item:777", "quantity": 2,
                }],
            }},
        }, {
            "stable_id": "dd2:item:777", "entity_type": "item",
            "canonical_label": "Wyrmslife Crystal", "route_key": "d" * 24,
        }])
        fight = {"locations": ["Runne's Apothecary"]}

        _dd2_enrich_matchup_links(
            {"label": "Barbatos"}, fight, "boss",
        )

        self.assertIn("/location/", fight["location_details"][0]["url"])
        self.assertEqual(fight["quest_rewards"], [{
            "quest": "Where There's a Will, There's a Way",
            "quest_url": (
                "/soulslike/database/dragons-dogma-2/quest/"
                f"{'b' * 24}/"
            ),
            "reward_url": (
                "/soulslike/database/dragons-dogma-2/quest_reward/"
                f"{'c' * 24}/"
            ),
            "summary": (
                "220,000 XP · 35,000 gold · 3,000 RC · "
                "2× Wyrmslife Crystal"
            ),
        }])
        self.assertEqual(fight["related_quests"], [{
            "quest": "Where There's a Will, There's a Way",
            "quest_url": (
                "/soulslike/database/dragons-dogma-2/quest/"
                f"{'b' * 24}/"
            ),
            "context": "Defeat Willan Barbatos, the demon with the heart.",
            "has_formal_rewards": True,
        }])

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_matchup_links_recognize_felled_quest_language(self, active_rows):
        active_rows.return_value = ({"id": 1}, [{
            "stable_id": "dd2:quest:50042", "entity_type": "quest",
            "canonical_label": "Into Rancor", "route_key": "e" * 24,
            "payload": {"log_entries": [{
                "key": "Mes_qu050042_log_030",
                "en": "You felled Satanachia.",
            }]},
        }])
        fight = {"locations": []}

        _dd2_enrich_matchup_links({"label": "Satanachia"}, fight, "boss")

        self.assertEqual(
            fight["related_quests"][0]["context"],
            "You felled Satanachia.",
        )

    @patch("app.dragons_dogma_2.views._active_entity_rows")
    def test_short_boss_name_does_not_claim_longer_boss_rewards(self, active_rows):
        active_rows.return_value = ({"id": 1}, [{
            "stable_id": "dd2:boss:barbatos", "entity_type": "boss",
            "canonical_label": "Barbatos", "route_key": "f" * 24,
        }, {
            "stable_id": "dd2:boss:willan", "entity_type": "boss",
            "canonical_label": "Willan Barbatos", "route_key": "1" * 24,
        }, {
            "stable_id": "dd2:quest:40070", "entity_type": "quest",
            "canonical_label": "Where There's a Will, There's a Way",
            "route_key": "2" * 24,
            "payload": {"log_entries": [{
                "en": "Defeat Willan Barbatos, the demon with the heart.",
            }]},
        }])
        fight = {"locations": []}

        _dd2_enrich_matchup_links({"label": "Barbatos"}, fight, "boss")

        self.assertEqual(fight["related_quests"], [])

    @patch("app.dragons_dogma_2.views._decorate_entities")
    @patch("app.dragons_dogma_2.views.active_release", return_value={"id": 1})
    @patch("app.dragons_dogma_2.views._dd2_location_authority_rows")
    def test_location_page_uses_only_authority_map_relationships(
        self, authority_rows, _active_release, decorate_entities,
    ):
        authority_rows.return_value = ({"id": 1}, ({
            "stable_id": "dd2:map_marker:450", "entity_type": "map_marker",
            "canonical_label": "Abandoned Dwelling",
            "safe_label": "Abandoned Dwelling", "route_key": "a" * 24,
            "spoiler_hidden": False,
            "payload": {
                "location_refs": ["dd2:local_area:719"],
                "position": {"x": 336.59216, "y": 239.97522, "z": -2673.5159},
            },
        }, {
            "stable_id": "dd2:map_marker:68", "entity_type": "map_marker",
            "canonical_label": "Riftstone of Potential",
            "safe_label": "Riftstone of Potential", "route_key": "b" * 24,
            "spoiler_hidden": False,
            "payload": {
                "location_refs": [],
                "position": {"x": 340, "y": 240, "z": -2684},
            },
        }, {
            "stable_id": "dd2:local_area:68", "entity_type": "location",
            "canonical_label": "Riftstone of Potential",
            "safe_label": "Riftstone of Potential", "route_key": "c" * 24,
            "spoiler_hidden": False,
            "payload": {"name": {"guid": "riftstone-guid"}},
        }))
        decorate_entities.side_effect = lambda rows, _adapter: rows

        page = _dd2_legacy_location_page({
            "stable_id": "dd2:local_area:719", "entity_type": "location",
            "label": "Abandoned Dwelling", "payload": {"is_dungeon": False},
        }, reveal_spoilers=True)

        self.assertIn("recorded on the world map", page["description"])
        self.assertEqual(page["nearby"][0]["name"], "Riftstone of Potential")
        self.assertIn("/location/", page["nearby"][0]["url"])
        self.assertEqual(page["loot"], [])
        self.assertEqual(page["travel_notes"], [])
        self.assertEqual(page["discoveries"], [])
        self.assertNotIn("sources", page)

    @patch("app.dragons_dogma_2.views._decorate_entities")
    @patch("app.dragons_dogma_2.views.active_release", return_value={"id": 1})
    @patch("app.dragons_dogma_2.views._dd2_location_authority_rows")
    def test_location_page_does_not_infer_unrelated_region_content(
        self, authority_rows, _active_release, decorate_entities,
    ):
        authority_rows.return_value = ({"id": 1}, ({
            "stable_id": "dd2:marker:camp", "entity_type": "map_marker",
            "canonical_label": "Volcanic Island Camp",
            "safe_label": "Volcanic Island Camp", "route_key": "a" * 24,
            "spoiler_hidden": False,
            "payload": {
                "location_refs": [],
                "position": {"x": -290.5, "y": 11.5, "z": 1094.0},
            },
        }, {
            "stable_id": "dd2:enemy:warg", "entity_type": "enemy",
            "canonical_label": "Warg", "safe_label": "Warg",
            "route_key": "b" * 24, "spoiler_hidden": False,
            "payload": {"locations": {"player_facing_areas": []}},
        }))
        decorate_entities.side_effect = lambda rows, _adapter: [
            row.update({"url": f"/{row['route_key']}/"}) or row for row in rows
        ]

        page = _dd2_legacy_location_page({
            "stable_id": "dd2:ui_area:184", "entity_type": "location",
            "label": "Agamen Volcanic Island",
            "payload": {"entity_type": "region", "is_dungeon": False},
        })

        self.assertEqual(page["location_type"], "Region")
        self.assertEqual(page["markers"], [])
        self.assertEqual(page["monsters"], [])
        self.assertEqual(page["bosses"], [])
        self.assertEqual(page["loot"], [])
        self.assertEqual(page["discoveries"], [])
        self.assertFalse(page["encounters_protected"])

    def test_location_templates_do_not_publish_external_guide_sources(self):
        root = APP_ROOT / "dragons_dogma_2"
        implementation = (
            root / "views.py"
        ).read_text(encoding="utf-8")
        template = (
            root / "templates/questlog_web/dd2_wiki_detail.html"
        ).read_text(encoding="utf-8")

        for value in (
            "_DD2_LOCATION_RESEARCH", "allthings.how", "game8.co",
            "mapmaster.io", "dragonsdogma.fandom.com", "Guide sources",
        ):
            self.assertNotIn(value, implementation + template)

    def test_quest_log_is_presented_as_numbered_objectives(self):
        entity = present_dd2_entity({
            "entity_type": "quest",
            "payload": {"log_entries": [
                {"key": "Mes_qu_log_summary", "en": "Escape the gaol."},
                {"key": "Mes_qu_log_task_002_detail", "en": "Leave safely."},
                {"key": "Mes_qu_log_task_001", "en": "Find the door."},
                {"key": "Mes_qu_log_task_002", "en": "Escape."},
                {"key": "Mes_qu_log_task_001_detail", "en": "Follow the hall."},
                {"key": "Mes_qu_log_report_001_detail", "en": "You escaped."},
            ]},
        }, reveal=True)
        self.assertEqual(entity["description"], "Escape the gaol.")
        self.assertEqual(entity["quest_guide"]["objectives"], [
            {"title": "Find the door.", "detail": "Follow the hall."},
            {"title": "Escape.", "detail": "Leave safely."},
        ])
        self.assertEqual(
            entity["quest_guide"]["completion_notes"], ["You escaped."],
        )

    def test_dd2_public_templates_hide_internal_release_language(self):
        root = APP_ROOT / "dragons_dogma_2/templates/questlog_web"
        sources = "\n".join((root / name).read_text(encoding="utf-8") for name in (
            "dd2_database_overview.html", "dd2_database_index.html",
            "dd2_database_search.html", "dd2_wiki_detail.html",
            "dd2_builder_shared.html", "dd2_matchup.html",
        )).lower()
        for phrase in (
            "build-pinned", "stable relations", "base_catalog",
            "base_or_merged_runtime", "content attribution", "validated catalog",
            "verified ordinary-hit", "atomic enhancement",
        ):
            self.assertNotIn(phrase, sources)

    def test_database_breadcrumb_returns_to_dd2_game_hub(self):
        template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_database_overview.html"
        ).read_text(encoding="utf-8")
        self.assertIn(
            '<a href="{{ game_home_url }}" class="hover:text-white">'
            "Dragon's Dogma 2</a>",
            template,
        )
        self.assertNotIn(
            '<a href="{{ database_home_url }}" class="hover:text-white">'
            "Dragon's Dogma 2</a>",
            template,
        )

    def test_reward_relationships_use_quest_and_item_names(self):
        references = [
            {
                "stable_id": "dd2:quest:7", "entity_type": "quest",
                "canonical_label": "A Human Quest", "route_key": "quest",
                "payload": {},
            }, {
                "stable_id": "dd2:item:9", "entity_type": "item",
                "canonical_label": "Useful Salve", "route_key": "item",
                "payload": {},
            },
        ]
        reward = {
            "stable_id": "dd2:reward:1", "entity_type": "quest_reward",
            "label": "Quest reward 137037363", "route_key": "reward",
            "payload": {
                "quest_refs": ["dd2:quest:7"],
                "quest_reward": {
                    "gold": {"integer_value": 500},
                    "items": [{"item_ref": "dd2:item:9", "quantity": 2}],
                },
            },
        }
        item = {"entity_type": "item"}
        with patch(
            "app.dragons_dogma_2.views.active_release",
            return_value={"id": 1},
        ), patch(
            "app.dragons_dogma_2.views._dd2_detail_reference_rows",
            return_value=tuple(references),
        ), patch(
            "app.dragons_dogma_2.views._entity_url",
            return_value="/item/",
        ):
            _dd2_enrich_detail_relationships(item, [reward])

        self.assertEqual(reward["label"], "Rewards for A Human Quest")
        self.assertEqual(reward["reward_summary"], "500 gold · 2× Useful Salve")
        sections = _player_relation_sections(item, [{
            **reward, "relation_type": "inverse_includes_item",
        }])
        self.assertEqual(sections[0]["title"], "Quest rewards")

    def test_filters_apply_immediately_and_armor_uses_real_categories(self):
        template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_database_index.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn(">Apply filters<", template)
        self.assertNotIn("onchange=", template)
        self.assertIn("data-dd2-auto-submit", template)
        self.assertIn("Warfarer skill access", template)
        self.assertIn("control.form?.requestSubmit()", template)
        armor_filters = {row["key"] for row in _dd2_filter_groups("armor")}
        self.assertEqual(armor_filters, {"slot", "vocation"})
        self.assertIn("does not provide a verified light, medium, or heavy", template)

        builder_template = (
            APP_ROOT
            / "dragons_dogma_2/templates/questlog_web/dd2_builder_shared.html"
        ).read_text(encoding="utf-8")
        self.assertIn("row.warfarer_compatible", builder_template)

    def test_npc_schedule_uses_symbols_and_omits_unresolved_places(self):
        stardrop = {
            "stable_id": "dd2:local_area:160", "entity_type": "location",
            "canonical_label": "The Stardrop Inn",
            "payload": {"name": {"key": "Situation_TWN01_01_0002"}},
        }
        cavern = {
            "stable_id": "dd2:area:189", "entity_type": "area",
            "canonical_label": "Headwater Cavern",
            "payload": {"message_key": "AIArea_0189"},
        }
        indexes = _dd2_schedule_location_indexes([stardrop, cavern])

        self.assertIs(
            _dd2_schedule_location({
                "local_area_id": 0,
                "local_area_symbol": "Situation_TWN01_01_0002",
                "ai_area_symbol": "AIArea_0189",
            }, indexes),
            stardrop,
        )
        self.assertIs(
            _dd2_schedule_location({
                "local_area_symbol": "None",
                "ai_area_symbol": "AIArea_0189",
            }, indexes),
            cavern,
        )
        self.assertIsNone(_dd2_schedule_location({
            "local_area_symbol": "Situation_UNKNOWN",
            "ai_area_symbol": "AIArea_UNKNOWN",
        }, indexes))

    def test_enemy_locations_include_quest_and_dynamic_routes(self):
        page = _dd2_enemy_page({"combat_modes": [{
            "mode": "normal", "combat_stats": {"defense": 10},
        }], "locations": {
            "quest_locations": [{"name": "Niflhel Depth"}],
            "dynamic_encounter": {
                "player_facing_route": "Rancor Vortexes",
            },
        }})

        self.assertEqual(
            page["locations"], ["Niflhel Depth", "Rancor Vortexes"],
        )

    def test_matchup_separates_reactions_from_buildup_ranking(self):
        page = _dd2_enemy_page({"combat_modes": [{
            "mode": "normal",
            "status_buildup": {"status_matchup_inputs": [{
                "status_name": "Electric",
                "buildup_endurance": [{"enabled": True, "threshold": 1}],
            }, {
                "status_name": "Blind",
                "buildup_endurance": [{"enabled": True, "threshold": 100}],
            }]},
        }]})
        self.assertEqual(page["easiest_status"]["name"], "Blindness")
        self.assertEqual(page["status_reactions"][0]["name"], "Shocked")
        self.assertIn("not a comparable buildup", page["status_reactions"][0]["mechanic_note"])

    def test_design_covers_all_requested_deliverables(self):
        document = (
            APP_ROOT
            / "dragons_dogma_2/docs/dd2_retention_hub_design.md"
        ).read_text(encoding="utf-8")
        for heading in (
            "Information architecture", "Core player flows",
            "Cross-game capability model", "Shared and DD2-specific data",
            "Page wireframes", "Component and rendering contracts",
            "Search and relationship behavior",
            "Journey, build, Pawn and community integration",
            "Performance and caching", "Implementation sequence",
            "Acceptance tests",
        ):
            self.assertIn(heading, document)
