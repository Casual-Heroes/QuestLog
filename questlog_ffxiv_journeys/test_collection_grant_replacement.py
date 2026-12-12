"""Regression for saved FFXIV collections disappearing after replacing a Tracker grant."""
import json
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import create_engine, insert

from . import companion_tracking as tracking, milestones, triad


class CollectionGrantReplacementTests(SimpleTestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.connection = engine.connect()
        self.addCleanup(self.connection.close)
        self.row = {
            "id": "journey", "grant_id": "current", "character_commitment": "character",
            "state": json.dumps({"status": "tracking", "context": {}, "generation": "generation",
                                 "lease_until": 200}),
        }

    def test_cards_and_rolls_remain_available_for_the_same_character(self):
        tracking.positives.create(self.connection)
        for domain, record, journey, character, grant, stamp in (
            ("triple_triad_cards", 1, "journey", "character", "old", 90),
            ("triple_triad_cards", 1, "journey", "character", "current", 100),
            ("triple_triad_cards", 2, "journey", "character", "old", 90),
            ("orchestrion_rolls", 3, "journey", "character", "old", 90),
            ("triple_triad_cards", 4, "journey", "different", "current", 100),
            ("orchestrion_rolls", 5, "other", "character", "old", 100),
        ):
            self.connection.execute(insert(tracking.positives).values(
                domain=domain, record_id=record, journey_id=journey, character_commitment=character,
                grant_id=grant, observed_at=stamp,
            ))
        self.assertEqual(list(tracking.registration_observations(self.connection, self.row)), [
            ("triple_triad_cards", 1, 100), ("triple_triad_cards", 2, 90), ("orchestrion_rolls", 3, 90),
        ])
        with patch.object(tracking, "cards", return_value=dict.fromkeys(range(1, 6))):
            self.assertEqual(triad.registered_ids(self.connection, self.row), {1, 2})

    def test_prior_grant_relics_are_historical_without_restoring_seasonal_rows(self):
        milestones.records.create(self.connection)
        relics, seasonal = "relic_milestones", "seasonal_events"
        for domain, record, character, grant in (
            (relics, 1, "character", "old"), (relics, 2, "character", "current"),
            (relics, 3, "different", "current"), (seasonal, 4, "character", "old"),
        ):
            self.connection.execute(insert(milestones.records).values(
                domain=domain, record_id=record, journey_id="journey", character_commitment=character,
                grant_id=grant, observed_at=100, generation="generation",
            ))
        catalog = {relics: dict.fromkeys((1, 2, 3)), seasonal: {4: {}}}
        with (patch.object(milestones, "contract", return_value=(catalog, {})),
              patch.object(milestones, "producer_rows", return_value=catalog)):
            projected = milestones.project(self.connection, self.row, 101)
        self.assertEqual([(row["record_id"], row["freshness"]) for row in projected[relics]],
                         [(1, "historical"), (2, "fresh")])
        self.assertEqual(projected[seasonal], [])
