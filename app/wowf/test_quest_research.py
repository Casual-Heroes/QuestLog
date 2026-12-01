import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from app.alfador_ai.protocol import Denied
from . import quest_research as q


class WowForeverQuestResearchTests(unittest.TestCase):
    def args(self, **changes):
        return {"game": "wow_forever", "client_version": "1.60.1", "client_build": 70959,
            "interface": 16001, "locale": "enUS", "ui_map_id": 1426,
            "quest_ids": [170, 182, 183, 233], "player_level": 4} | changes

    def test_pilot_records_are_bounded_and_build_ambiguity_is_explicit(self):
        result = q.lookup(self.args())
        self.assertEqual([r["quest_id"] for r in result["results"]], [170, 182, 183, 233])
        self.assertEqual([r["name"] for r in result["results"]], ["A New Threat", "The Troll Cave", "The Boar Hunter", "Coldridge Valley Mail Delivery"])
        self.assertTrue(all(r["status"] == "ambiguous" for r in result["results"]))
        self.assertTrue(all(r["zone"]["ui_map_id"] == 1426 for r in result["results"]))
        self.assertTrue(all(r["reward_xp"]["effective_amount"] is None for r in result["results"]))
        self.assertFalse(result["leveling_advice_ready"])
        self.assertNotIn("details", json.dumps(result))

    def test_unknown_other_game_zone_build_and_unbounded_inputs_fail_closed(self):
        self.assertEqual(q.lookup(self.args(quest_ids=[999999]))["results"][0]["status"], "unknown")
        for changes in ({"game": "wow_classic"}, {"client_build": 70755}, {"ui_map_id": 1429},
                {"quest_ids": list(range(1, 52))}, {"quest_ids": [True]}, {"url": "https://attacker.invalid"},
                {"player_level": 0}, {"locale": "frFR"}):
            with self.subTest(changes=changes), self.assertRaises(Denied):
                q.lookup(self.args(**changes))

    def test_execute_rechecks_actor_and_release_before_delivery(self):
        now = 1800000000
        release = {"game": "wow_forever", "version": "synthetic"}
        row = {"game": "wow_forever", "mode": "public", "status": "active", "owner_id": 7,
            "absolute_expires_at": now + 60, "last_activity_at": now, "release_json": json.dumps(release)}
        with patch.object(q.time, "time", return_value=now), \
                patch("app.alfador_ai.research_adapters.user") as user, \
                patch("app.alfador_ai.research_adapters.release", side_effect=[release, release]) as source:
            q.execute(None, 7, row, q.OPERATION, self.args())
        self.assertEqual(user.call_count, 2)
        self.assertEqual(source.call_count, 2)
        with patch.object(q.time, "time", return_value=now), \
                patch("app.alfador_ai.research_adapters.user"), \
                patch("app.alfador_ai.research_adapters.release", side_effect=[release, {"changed": True}]):
            with self.assertRaises(Denied) as caught:
                q.execute(None, 7, row, q.OPERATION, self.args())
        self.assertEqual(caught.exception.code, "release_changed")
        with patch.object(q.time, "time", return_value=now), \
                patch("app.alfador_ai.research_adapters.user"), \
                patch("app.alfador_ai.research_adapters.release", return_value={"changed": True}), \
                patch.object(q, "lookup") as resolver:
            with self.assertRaises(Denied) as caught:
                q.execute(None, 7, row, q.OPERATION, self.args())
        self.assertEqual(caught.exception.code, "release_changed")
        resolver.assert_not_called()

    def test_runtime_source_pin_rejects_same_release_altered_bytes(self):
        document = json.loads(q.SOURCE.read_text())
        document["records"][2]["reward_xp_source_amount"] = 999999
        with tempfile.TemporaryDirectory() as directory:
            changed = Path(directory) / q.SOURCE.name
            changed.write_text(json.dumps(document))
            with patch.object(q, "SOURCE", changed), self.assertRaises(Denied) as caught:
                q.lookup(self.args(quest_ids=[183]))
        self.assertEqual(caught.exception.code, "release_changed")

    def test_no_observation_character_or_write_inputs_exist(self):
        properties = q.argument_schema()["properties"]
        for forbidden in ("character", "guid", "capture", "observation", "url", "path", "query", "token", "write"):
            self.assertNotIn(forbidden, properties)

    def test_published_contract_and_fixtures_match_source(self):
        root = Path(__file__).resolve().parents[2] / "deploy/game-data-api"
        contract = json.loads((root / "server-a-wowf-quest-contract.v1.json").read_text())
        fixtures = json.loads((root / "server-a-wowf-quest-fixtures.v1.json").read_text())
        self.assertEqual(contract["request"], q.argument_schema())
        self.assertFalse(contract["capability"]["advertised_live"])
        self.assertFalse(contract["audit"]["implemented"])
        self.assertEqual(contract["source_release"]["sha256"], q._load()[1])
        self.assertEqual(fixtures["positive"][0]["quest_ids"], [170, 182, 183, 233])

    def test_closed_result_and_openapi_schemas_accept_only_typed_variants(self):
        from jsonschema import Draft202012Validator
        from . import contracts
        schema = contracts.result_schema()
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        positive = q.lookup(self.args(quest_ids=[183]))
        unknown = q.lookup(self.args(quest_ids=[999999]))
        validator.validate(positive)
        validator.validate(unknown)
        unsupported = deepcopy(unknown)
        unsupported["results"][0].update(status="unsupported", reason="outside_requested_zone")
        validator.validate(unsupported)
        for malformed in (
                {**positive, "extra": True},
                {**positive, "results": [{**positive["results"][0], "name": "x" * 192}]},
                {**positive, "results": [{**positive["results"][0], "reward_xp": {"source_amount": 250}}]},
                {**unknown, "results": [{**unknown["results"][0], "provenance": {}}]},
        ):
            with self.subTest(malformed=malformed), self.assertRaises(Denied) as caught:
                contracts.validate_result(malformed)
            self.assertEqual(caught.exception.code, "source_contract_violation")
        openapi = contracts.openapi_document()
        self.assertEqual(openapi["x-status"], "source_candidate_registration_disabled")
        self.assertFalse(openapi["x-questlog-discovery-candidate"]["advertised_live"])
        for component in openapi["components"]["schemas"].values():
            Draft202012Validator.check_schema(component)
        published = json.loads((Path(__file__).resolve().parents[2] / "deploy/game-data-api/server-a-wowf-contracts.v2.json").read_text())
        self.assertEqual(published, {"schema": "questlog.wowf.contract-packet.v2", **contracts.schema_documents()})


if __name__ == "__main__":
    unittest.main()
