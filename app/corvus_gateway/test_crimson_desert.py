import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.lfg.lfg_api_auth import APIPrincipal

from .auth import CORVUS_CALCULATE_SCOPE, CORVUS_READ_SCOPE
from .crimson_desert import (
    analyze_crimson_desert_build,
    analyze_crimson_desert_item,
    compare_crimson_desert_items,
    crimson_desert_domain,
    crimson_desert_manifest,
)
from .views import (
    _public_record,
    crimson_desert_build_analysis,
    crimson_desert_domain as crimson_desert_domain_view,
    crimson_desert_item_analysis,
    crimson_desert_manifest as crimson_desert_manifest_view,
)


class CrimsonDesertCorvusContractTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.factory = RequestFactory()
        cls.actor = SimpleNamespace(
            id=77, username="Ryven", display_name="Ryven",
        )
        cls.read_principal = APIPrincipal(
            key="client:test:actor:77",
            actor=cls.actor,
            scopes=frozenset({CORVUS_READ_SCOPE}),
            client_key="test",
            is_token=True,
        )
        cls.calculate_principal = APIPrincipal(
            key="client:test:actor:77",
            actor=cls.actor,
            scopes=frozenset({CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE}),
            client_key="test",
            is_token=True,
        )

    def test_manifest_exposes_full_release_stable_contract(self):
        payload = crimson_desert_manifest()
        self.assertEqual(payload["release"]["build"], "1.0.0.3479")
        self.assertTrue(payload["release"]["catalog_ready"])
        domains = {row["key"]: row for row in payload["domains"]}
        for domain in (
            "weapons", "armor", "accessories", "companions", "mounts",
            "items", "stores", "refinement", "sockets", "stats",
            "passive-skills", "loot", "world-rewards",
        ):
            self.assertIn(domain, domains)
        self.assertEqual(domains["weapons"]["record_count"], 661)
        self.assertNotIn('locations',domains)
        self.assertEqual(next(r['record_count'] for r in crimson_desert_manifest(include_source=True)['domains'] if r['key']=='locations'),22246)
        self.assertTrue(
            payload["coverage"]["dlc_contract"]["stable_api_paths"],
        )
        self.assertFalse(payload["boundaries"]["boss_matchups"])

    def test_item_analysis_returns_exact_enhancement_damage_component(self):
        payload = analyze_crimson_desert_item(
            item_id="15100", enhancement_level=0,
        )
        self.assertEqual(payload["status"], "complete")
        self.assertEqual(payload["selected_tier"]["name"], "Enhance +0")
        attack = next(
            row for row in payload["verified_values"] if row["key"] == "DDD"
        )
        self.assertEqual(attack["value"], 16)
        self.assertIn("not damage after defense", payload["interpretation"]["DDD"])

    def test_item_analysis_preserves_verified_acquisition_and_exact_link(self):
        payload = analyze_crimson_desert_item(
            item_id="8501", enhancement_level=10,
        )
        self.assertEqual(payload["item"]["acquisition"]["status"], "authored_conditional")
        self.assertTrue(payload["item"]["acquisition"]["methods"])
        self.assertEqual(
            payload["item"]["database_url"],
            "https://questlog.casual-heroes.com/soulslike/database/"
            "crimson-desert/accessories/8501/",
        )

    def test_missing_world_location_is_not_guessed(self):
        payload = analyze_crimson_desert_item(
            item_id="15100", enhancement_level=0,
        )
        acquisition = payload["item"]["acquisition"]
        self.assertIsNone(acquisition["world_location"])
        self.assertEqual(
            acquisition["world_location_status"], "conditional_or_reported_evidence_is_not_confirmed_pickup",
        )
        locations = crimson_desert_domain("locations")
        self.assertEqual(locations['page']['total'],22246)
        self.assertIn('not confirmed pickups',locations['evidence_policy'])

    def test_non_equipment_item_can_be_resolved_without_fake_stats(self):
        payload = analyze_crimson_desert_item(
            item_id="2200", enhancement_level=0,
        )
        self.assertEqual(payload["item"]["name"], "Stub Arrow")
        self.assertEqual(payload["item"]["category"], "items")
        self.assertEqual(payload["status"], "insufficient_data")
        self.assertEqual(payload["verified_values"], ())

    def test_snapshot_analysis_hydrates_player_facing_equipment(self):
        payload = analyze_crimson_desert_build({
            "name": "Earthsplitter",
            "slots": {"main_hand": {"id": "15100", "tier": 1}},
        })
        equipped = payload["hydrated_equipment"]["main_hand"]
        self.assertEqual(equipped["item"]["name"], "Earthsplitter")
        self.assertEqual(equipped["selected_tier"]["name"], "Enhance +0")
        self.assertEqual(payload['calculated']['verified_component_sums'],{})
        self.assertTrue(payload['calculated']['selected_item_components']['DDD'])
        self.assertEqual(payload['calculated']['loadout_aggregation_status'],'not_revalidated_for_3479')

    def test_item_compare_does_not_invent_universal_winner(self):
        payload = compare_crimson_desert_items([
            {"item_id": "15100", "enhancement_level": 0},
            {"item_id": "1000082", "enhancement_level": 0},
        ])
        self.assertIsNone(payload["overall_winner"])
        self.assertTrue(payload["verified_stat_matrix"])

    def test_generic_catalog_link_targets_exact_item_detail(self):
        record = _public_record("crimson_desert", {
            "type": "weapons", "id": "15100", "name": "Earthsplitter",
        })
        self.assertEqual(
            record["database_url"],
            "https://questlog.casual-heroes.com/soulslike/database/"
            "crimson-desert/weapons/15100/",
        )

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_authenticated_manifest_and_domain_are_exposed(self, resolve):
        resolve.return_value = self.read_principal
        response = crimson_desert_manifest_view(
            self.factory.get("/api/v1/corvus/crimson-desert/manifest/"),
        )
        self.assertEqual(response.status_code, 200)
        response = crimson_desert_domain_view(
            self.factory.get(
                "/api/v1/corvus/crimson-desert/weapons/?q=Earthsplitter",
            ),
            "weapons",
        )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload["results"][0]["name"], "Earthsplitter")

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_archive_requires_admin_and_explicit_discovery(self,resolve):
        resolve.return_value=self.read_principal
        response=crimson_desert_domain_view(self.factory.get('/?q=2111117'),'raw-equipment')
        self.assertEqual(response.status_code,403)
        response=crimson_desert_manifest_view(self.factory.get('/?include_source=1'))
        self.assertEqual(response.status_code,403)
        self.actor.is_admin=True
        try:
            response=crimson_desert_domain_view(self.factory.get('/?q=2111117'),'raw-equipment')
            self.assertEqual(response.status_code,200)
            self.assertEqual(json.loads(response.content)['page']['total'],1)
            response=crimson_desert_manifest_view(self.factory.get('/?include_source=1'))
            self.assertIn('raw-equipment',{r['key'] for r in json.loads(response.content)['domains']})
        finally:self.actor.is_admin=False

    @patch("app.corvus_gateway.auth.resolve_api_principal")
    def test_item_and_snapshot_calculations_are_non_persistent(self, resolve):
        resolve.return_value = self.calculate_principal
        response = crimson_desert_item_analysis(self.factory.post(
            "/api/v1/corvus/crimson-desert/item-analysis/",
            data=json.dumps({"item_id": "15100", "enhancement_level": 0}),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        response = crimson_desert_build_analysis(self.factory.post(
            "/api/v1/corvus/crimson-desert/build-analysis/",
            data=json.dumps({
                "build_snapshot": {
                    "name": "Test",
                    "slots": {"main_hand": {"id": "15100", "tier": 1}},
                },
            }),
            content_type="application/json",
        ))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(json.loads(response.content)["build"]["persistent"])
