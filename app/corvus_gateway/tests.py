import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import Client, RequestFactory, SimpleTestCase

from app.lfg.lfg_api_auth import APIAuthError, APIPrincipal

from .auth import CORVUS_CALCULATE_SCOPE, CORVUS_READ_SCOPE
from . import catalog_lookup, views
from .views import (
    CATALOG_GAMES,
    _custom_catalog_rows,
    _filter_custom_rows,
    _public_record,
    game_categories,
    game_record,
    game_records,
    game_search,
    knowledge,
    manifest,
    err_domain,
    err_manifest,
)


class CorvusGatewaySecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        # Catalog behavior fixtures are authorized for installed preview hubs.
        # Hub-denial behavior is exercised separately with nonstaff principals.
        self.actor = SimpleNamespace(id=77, username="Ryven", display_name="Ryven",is_admin=True)
        self.principal = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE}),
            client_key="test",
            is_token=True,
        )

    def _use_static_catalog(self, rows):
        records = []
        entries = []
        for row in rows:
            public = _public_record("elden_ring", row)
            category, key = views._decode_record_id(public["record_id"])
            entries.append({
                "category": category,
                "key": key,
                "search": public["name"].casefold(),
                "name": public["name"].casefold(),
                "public": len(records),
            })
            records.append(public)

        catalog_lookup._by_key.cache_clear()
        self.addCleanup(catalog_lookup._by_key.cache_clear)
        self.enterContext(patch.object(catalog_lookup, "_index", return_value={"records": entries}))
        self.enterContext(patch.object(catalog_lookup, "_read", side_effect=lambda game, index: records[index]))
        self.enterContext(patch("app.corvus_gateway.public_builds.public_build_rows", return_value=()))

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_manifest_requires_exact_corvus_scope(self, resolve):
        resolve.return_value = self.principal
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 200)
        resolve.assert_called_once()
        self.assertEqual(
            resolve.call_args.kwargs["required_scope"], CORVUS_READ_SCOPE,
        )
        payload = json.loads(response.content)
        self.assertIn("game-record-detail", payload["resources"]["public"])
        self.assertIn("knowledge", payload["resources"]["public"])
        self.assertEqual(
            payload["resources"]["calculations"]["analysis_schema"],
            "questlog.build-analysis.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["boss_matchup_schema"],
            "questlog.boss-matchup.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["boss_matchup"]["url"],
            "/api/v1/corvus/boss-matchup/",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["boss_compare"]["url"],
            "/api/v1/corvus/boss-compare/",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["boss_compare_schema"],
            "questlog.boss-matchup-compare.v2",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["weapon_rankings"]["url"],
            "/api/v1/corvus/weapon-rankings/",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["weapon_rankings_schema"],
            "questlog.weapon-rankings.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["weapon_compare"]["maximum_weapons"],
            4,
        )
        self.assertEqual(
            payload["resources"]["calculations"]["weapon_compare_schema"],
            "questlog.weapon-compare.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["catalyst_rankings_schema"],
            "questlog.catalyst-rankings.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["build_audit"]["url"],
            "/api/v1/corvus/build-audit/",
        )
        self.assertTrue(
            payload["resources"]["calculations"]["build_audit"]
            ["deterministic_section_orchestration"]
        )
        self.assertEqual(
            payload["resources"]["calculations"]["build_audit_schema"],
            "questlog.build-audit.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["build_audit_compare_schema"],
            "questlog.build-audit-compare.v1",
        )
        self.assertEqual(
            payload["resources"]["calculations"]["spell_compare"]["maximum_spells"],
            4,
        )
        self.assertIn(
            "power_per_fp",
            payload["resources"]["calculations"]["spell_compare"]
            ["supported_objectives"],
        )
        self.assertIn(
            "power_per_slot",
            payload["resources"]["calculations"]["spell_compare"]
            ["supported_objectives"],
        )
        self.assertEqual(
            payload["resources"]["calculations"]["spell_compare_schema"],
            "questlog.spell-compare.v1",
        )
        self.assertFalse(payload["authority"]["non_persistent_calculation"])
        self.assertTrue(payload["games"][0]["categories_url"].endswith("/categories/"))

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_err_manifest_exposes_bounded_deep_domains(self, resolve):
        resolve.return_value = self.principal
        response = err_manifest(
            self.factory.get("/api/v1/corvus/err/manifest/"),
        )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        domains = {row["key"] for row in payload["domains"]}
        self.assertIn("weapons", domains)
        self.assertIn("weapon-catalog", domains)
        self.assertIn("armor-catalog", domains)
        self.assertIn("talisman-catalog", domains)
        self.assertIn("spell-catalog", domains)
        self.assertIn("crystal-tear-catalog", domains)
        self.assertIn("curios", domains)
        self.assertIn("enkindling-calculations", domains)
        self.assertFalse(payload["boundaries"]["arbitrary_tables"])
        self.assertEqual(
            payload["release_coverage"]["top_level_key_count"], 43,
        )
        self.assertEqual(
            payload["release"]["regulation_version"],
            catalog_lookup.RELEASES["err"]["version"],
        )
        self.assertEqual(len(payload["release"]["combat_promotion_receipt_sha256"]), 64)
        self.assertEqual(
            payload["release_coverage"]["unexposed_top_level_keys"], [],
        )

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_err_weapon_domain_searches_affinity_inside_decoded_rows(
        self, resolve,
    ):
        resolve.return_value = self.principal
        response = err_domain(
            self.factory.get(
                "/api/v1/corvus/err/weapons/?q=Frenzied&limit=1",
            ),
            "weapons",
        )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertGreater(payload["page"]["total"], 1)
        self.assertIn("Frenzied", payload["results"][0]["data"])

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_actor_override_is_rejected_before_authentication(self, resolve):
        request = self.factory.get(
            "/api/v1/corvus/manifest/",
            HTTP_X_QUESTLOG_ACTOR_USER="99",
        )
        response = manifest(request)
        self.assertEqual(response.status_code, 403)
        resolve.assert_not_called()

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_calculation_enabled_token_keeps_read_access(self, resolve):
        resolve.return_value = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE}),
            client_key="test",
            is_token=True,
        )
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            json.loads(response.content)["authority"]["non_persistent_calculation"]
        )

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_calculation_routes_use_bearer_auth_without_csrf_cookie(self, resolve):
        resolve.return_value = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE}),
            client_key="test",
            is_token=True,
        )
        response = Client(enforce_csrf_checks=True).post(
            "/api/v1/corvus/boss-matchup/",
            data=json.dumps({}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer test-token",
            secure=True,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.content)["error"]["code"], "unsupported_game",
        )
        resolve.assert_called_once()

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_non_get_method_is_rejected(self, resolve):
        response = manifest(self.factory.post("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response["Allow"], "GET, HEAD")
        resolve.assert_not_called()

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_session_principal_cannot_use_service_gateway(self, resolve):
        resolve.return_value = APIPrincipal(
            key="user:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE}),
            is_token=False,
        )
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 401)

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_broader_token_is_rejected(self, resolve):
        resolve.return_value = APIPrincipal(
            key="client:test:actor:77",
            actor=self.actor,
            scopes=frozenset({CORVUS_READ_SCOPE, "lfg:read"}),
            client_key="test",
            is_token=True,
        )
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 403)

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_auth_errors_are_structured(self, resolve):
        resolve.side_effect = APIAuthError("invalid_token", "invalid", 401)
        response = manifest(self.factory.get("/api/v1/corvus/manifest/"))
        self.assertEqual(response.status_code, 401)
        self.assertJSONEqual(
            response.content,
            {"error": {"code": "invalid_token", "message": "invalid"}},
        )

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_records_return_stable_ids_and_browser_links(self, resolve):
        resolve.return_value = self.principal
        self._use_static_catalog((
            {"type": "weapons", "id": 1, "name": "Claymore", "description": "A greatsword."},
            {"type": "goods", "route_key": "goods-42", "name": "Remembrance"},
        ))
        response = game_records(
            self.factory.get("/api/v1/corvus/games/elden-ring/records/?category=weapons"),
            "elden-ring",
        )
        self.assertEqual(response.status_code, 200)
        record = json.loads(response.content)["results"][0]
        self.assertEqual(record["category"], "weapons")
        self.assertEqual(record["name"], "Claymore")
        self.assertIn("questlog.casual-heroes.com", record["canonical_url"])
        self.assertIn("category=weapons", record["canonical_url"])
        self.assertEqual(
            record["browser_action"]["allowed_host"],
            "questlog.casual-heroes.com",
        )
        self.assertTrue(record["browser_action"]["requires_user_action"])

        detail = game_record(
            self.factory.get("/api/v1/corvus/games/elden-ring/records/detail/"),
            "elden-ring",
            record["record_id"],
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(json.loads(detail.content)["record"]["name"], "Claymore")

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_categories_and_search_cover_player_facing_records(self, resolve):
        resolve.return_value = self.principal
        self._use_static_catalog((
            {"type": "bosses", "key": "margit", "name": "Margit"},
            {"type": "weapons", "id": 1, "name": "Claymore"},
            {"type": "weapons", "id": 2, "name": "Longsword"},
        ))
        categories = game_categories(
            self.factory.get("/api/v1/corvus/games/elden-ring/categories/"),
            "elden-ring",
        )
        self.assertEqual(categories.status_code, 200)
        counts = {
            row["key"]: row["count"]
            for row in json.loads(categories.content)["categories"]
        }
        self.assertEqual(counts, {"bosses": 1, "weapons": 2})
        category_rows = json.loads(categories.content)["categories"]
        self.assertNotIn("q=", category_rows[0]["database_url"])

        search = game_search(
            self.factory.get("/api/v1/corvus/games/elden-ring/search/?q=margit"),
            "elden-ring",
        )
        self.assertEqual(search.status_code, 200)
        result = json.loads(search.content)["results"][0]
        self.assertEqual(result["name"], "Margit")
        self.assertTrue(result["canonical_url"].startswith("https://"))

    def test_source_activity_ids_disambiguate_repeated_display_names(self):
        first = _public_record("nrftw", {
            "type": "quest_chains.activity_chains",
            "activity_id": "100",
            "name": "Repeatable challenge",
        })
        second = _public_record("nrftw", {
            "type": "quest_chains.activity_chains",
            "activity_id": "200",
            "name": "Repeatable challenge",
        })
        self.assertNotEqual(first["record_id"], second["record_id"])

    def test_source_records_without_labels_keep_authoritative_identity(self):
        record = _public_record("nrftw", {
            "type": "items.upgrade_templates",
            "id": "210125241162334235",
            "levels": [],
        })
        self.assertEqual(
            record["name"],
            "Items Upgrade Templates 210125241162334235",
        )
        self.assertNotEqual(record["name"], "Unnamed record")

    def test_records_expose_normalized_location_evidence(self):
        record = _public_record("remnant_2", {
            "type": "weapons",
            "id": 1,
            "name": "Greatsword",
            "acquisition_summary": "The Lands Between treasure",
            "acquisitions": [{
                "source_type": "map_pickup",
                "map_layer": "lands_between",
                "map_x": 5025.7,
                "map_y": 6233.7,
            }],
            "map_url": "/soulslike/database/elden-ring/map/?marker=reference%3Ai1074",
        })
        evidence = record["location_evidence"]
        self.assertEqual(
            evidence["acquisitions"][0]["source_type"], "map_pickup",
        )
        self.assertEqual(evidence["acquisitions"][0]["map_x"], 5025.7)
        self.assertTrue(evidence["map_url"].startswith("https://"))

    def test_err_system_route_keys_link_to_direct_database_pages(self):
        record = _public_record("err", {
            "type": "enkindling", "route_key": "chaotic",
            "name": "Chaotic",
        })
        self.assertEqual(
            record["canonical_url"],
            "https://questlog.casual-heroes.com/soulslike/database/"
            "elden-ring-reforged/enkindling/chaotic/",
        )

    @patch("app.corvus_gateway.public_builds.public_build_rows", return_value=())
    @patch("app.corvus_gateway.views._er_err_boss_rows", return_value=())
    @patch("app.questlog_web.views_er_err_catalog.catalog_rows")
    def test_err_gateway_uses_full_site_catalog_categories(self, catalog, _bosses, _builds):
        def rows(_game, category):
            fixtures = {
                "weapons": ({"name": "Weapon", "route_key": "weapon"},),
                "armor": ({"name": "Armor", "route_key": "armor"},),
                "talismans": ({"name": "Talisman", "route_key": "talisman"},),
                "goods": ({
                    "name": "Spell", "route_key": "spell", "kind": "Sorcery",
                },),
                "tears": ({"name": "Tear", "route_key": "tear"},),
                "affinities": ({"name": "Frenzied", "route_key": "frenzied"},),
                "curios": ({"name": "Academy", "route_key": "academy"},),
                "fortunes": ({"name": "Heretic", "route_key": "heretic"},),
                "runeforging": ({"name": "Rune", "route_key": "rune"},),
                "enkindling": ({"name": "Chaotic", "route_key": "chaotic"},),
            }
            return fixtures.get(category, ())
        catalog.side_effect = rows

        categories = {row["type"] for row in _custom_catalog_rows("err")}

        self.assertTrue({
            "weapons", "armor", "talismans", "spells", "tears",
            "affinities", "curios", "fortunes", "runeforging", "enkindling",
        }.issubset(categories))

    def test_godfrey_icon_exposes_verified_err_acquisition_and_map(self):
        record = _public_record("err", {
            "type": "talismans",
            "key": "Godfrey Icon",
            "name": "Godfrey Icon",
        })
        evidence = record["location_evidence"]
        self.assertEqual(evidence["status"], "available")
        self.assertTrue(evidence["acquisitions"])
        self.assertTrue(evidence["locations"])
        self.assertIn("m60_39_50_00", json.dumps(evidence))
        self.assertIn("marker=", evidence["map_url"])

    def test_err_boss_record_exposes_exact_matchup_identity_and_page(self):
        record = _public_record("err", {
            "type": "bosses",
            "key": "Elden Beast (Elden Throne)",
            "name": "Elden Beast",
        })
        action = record["agent_actions"]["boss_matchup"]
        self.assertEqual(action["boss_key"], "Elden Beast (Elden Throne)")
        self.assertEqual(action["compare_url"], "/api/v1/corvus/boss-compare/")
        self.assertIn("Elden%20Beast%20%28Elden%20Throne%29", record["canonical_url"])

    @patch("app.corvus_gateway.views._ms2_weapon_map_evidence")
    def test_axatana_exposes_verified_map_merchant_evidence(self, evidence):
        evidence.return_value = {
            "axatana": {
                "acquisition_summary": (
                    "Weapon-location map sold by the generic map merchant "
                    "for 1,100 gold"
                ),
                "acquisitions": [{
                    "source_type": "weapon_map_merchant",
                    "price": 1100,
                    "currency": "gold",
                }],
            },
        }
        record = _public_record("mortal_shell_2", {
            "type": "weapons", "source_id": "axatana", "name": "Axatana",
        })
        self.assertEqual(record["location_evidence"]["status"], "available")
        self.assertEqual(
            record["location_evidence"]["acquisitions"][0]["price"], 1100,
        )
        self.assertEqual(
            record["canonical_url"],
            "https://questlog.casual-heroes.com/soulslike/mortal-shell-2/weapons/axatana/",
        )

    def test_structured_player_facing_fields_are_searchable(self):
        rows = ({
            "type": "placement",
            "name": "Placement",
            "locations": [{"player_facing_area_name": "Riverside Cavern"}],
        },)
        self.assertEqual(
            _filter_custom_rows(rows, "Riverside Cavern"), list(rows),
        )

    def test_missing_location_evidence_is_explicit(self):
        record = _public_record("crimson_desert", {
            "type": "weapons", "id": 10, "name": "Test weapon",
        })
        self.assertEqual(
            record["location_evidence"]["status"],
            "not_exposed_by_active_release",
        )

    @patch("app.corvus_gateway.views._catalog_page")
    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_knowledge_compares_exact_variants(self, resolve, catalog):
        resolve.return_value = self.principal

        def rows(game, query, limit, offset, *, category=""):
            return [_public_record(game, {
                "type": "talismans",
                "name": "Godfrey Icon",
                "effect": "ERR charged skills" if game == "err" else "Vanilla charged skills",
                "weight": 0 if game == "err" else 0.8,
            })]

        catalog.side_effect = rows
        response = knowledge(self.factory.get(
            "/api/v1/corvus/knowledge/"
            "?q=Godfrey%20Icon&games=elden_ring,err&category=talismans"
        ))
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertTrue(payload["comparison"]["available"])
        fields = {row["field"] for row in payload["comparison"]["differences"]}
        self.assertIn("effect", fields)
        self.assertIn("weight", fields)

    def test_ms2_weapon_relationships_expose_full_tarstone_evidence(self):
        record = _public_record("mortal_shell_2", {
            "type": "weapons",
            "source_id": "axatana",
            "name": "Axatana",
            "compatible_upgrades": [{
                "source_id": "Melee_CriticalFlow",
                "name": "Grudge Stone",
                "description": "Guaranteed critical hit",
                "category": "melee",
                "slot": "weapon",
                "max_level": 3,
                "levels": [{
                    "level": 3,
                    "effect": "Every 5 attacks",
                    "metrics": [{
                        "impact_key": "critical",
                        "impact_label": "Critical",
                    }],
                }],
            }],
        })
        relationships = record["relationships"]
        self.assertEqual(relationships["compatible_tarstone_count"], 1)
        self.assertEqual(
            relationships["compatible_tarstones"][0]["levels"][0]["effect"],
            "Every 5 attacks",
        )
        self.assertEqual(
            relationships["tarstones_by_impact"]["Critical"][0]["name"],
            "Grudge Stone",
        )

    def test_every_catalog_game_emits_a_guarded_questlog_browser_action(self):
        for game in CATALOG_GAMES:
            with self.subTest(game=game):
                record = _public_record(game, {
                    "type": "records", "id": 1, "name": "Example",
                })
                self.assertEqual(
                    record["browser_action"]["allowed_host"],
                    "questlog.casual-heroes.com",
                )
                self.assertTrue(record["canonical_url"].startswith("https://"))
