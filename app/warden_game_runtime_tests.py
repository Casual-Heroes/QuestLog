import unittest

from app.warden.contracts import WardenContractError
from app.warden.game_data import GameDataSnapshot, GameDataState, GameKey
from app.warden.runtime import build_boss_matchup_job


def _snapshot(game_key, digest="a" * 64, snapshot_id="snapshot-current"):
    return GameDataSnapshot(
        snapshot_id=snapshot_id, game_key=game_key, release_version="test-release",
        schema_version="test-schema", manifest_digest="b" * 64,
        payload_digest=digest, artifact_reference="game-data:test",
        imported_by="human:test", imported_at=100,
        state=GameDataState.APPROVED, approved_by="human:test", approved_at=101,
    )


class WardenGameRuntimeTests(unittest.TestCase):
    def test_boss_job_is_bound_to_exact_game_and_release(self):
        snapshot = _snapshot(GameKey.ELDEN_RING)
        job = build_boss_matchup_job(
            user_id=7, message="Why is my damage low against this boss?",
            client_request_id="boss-1", game_key=GameKey.ELDEN_RING,
            boss_key="fire-giant", selected_snapshot=snapshot,
            available_snapshots=(snapshot,), now=1_000,
            matchup={
                "release_payload_digest": "a" * 64,
                "boss": {"name": "Fire Giant"},
                "damage_rows": [{"label": "Fire", "negation": 50}],
                "status_rows": [], "rankings": [], "equipped": [],
                "calculator_stats": {"strength": 40}, "journey_cycle": 0,
                "combat_profile_complete": True, "combat_profile_note": "",
            },
        )
        self.assertEqual(job["boundary"].subject_namespace, "game:elden-ring")
        self.assertEqual(
            job["payload"]["game_preflight"]["payload_digest"], "a" * 64
        )
        self.assertEqual(job["payload"]["agent_id"], "game-intelligence")

    def test_elden_ring_job_rejects_reforged_snapshot(self):
        reforged = _snapshot(GameKey.ELDEN_RING_REFORGED)
        with self.assertRaisesRegex(WardenContractError, "no approved"):
            build_boss_matchup_job(
                user_id=7, message="Review this Fire Giant matchup",
                client_request_id="boss-2", game_key=GameKey.ELDEN_RING,
                boss_key="fire-giant", selected_snapshot=reforged,
                available_snapshots=(reforged,), now=1_000,
                matchup={"release_payload_digest": "a" * 64},
            )

    def test_job_rejects_calculator_from_different_release(self):
        snapshot = _snapshot(GameKey.ELDEN_RING)
        with self.assertRaisesRegex(WardenContractError, "calculation artifact"):
            build_boss_matchup_job(
                user_id=7, message="Review this Fire Giant matchup",
                client_request_id="boss-3", game_key=GameKey.ELDEN_RING,
                boss_key="fire-giant", selected_snapshot=snapshot,
                available_snapshots=(snapshot,), now=1_000,
                matchup={"release_payload_digest": "c" * 64},
            )


if __name__ == "__main__":
    unittest.main()
