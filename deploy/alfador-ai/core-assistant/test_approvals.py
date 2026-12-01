import sqlite3
import unittest

from alphador_core.assistant_modules.approvals import (
    FollowUp, claim_ready_notice, confirm_review,
)


def fixture(identity):
    return {
        "schema": "questlog.ffxiv-assistant-handoff.v1", "game": "ffxiv", "scope": "full_game",
        "title": "FFXIV quest-reader review", "acceptance_case": "Dawntrail", "artifact": "report.md",
        "sender": "Windows", "target": "Mythic", "requested_action": "Review the pinned reader.",
        "status": "ready", "blocker": "Layout verification", "steps": [], "required_evidence": [],
        "review": {"id": identity, "revision": 2},
        "events": [{"type": "review_ready", "id": identity + ":ready"}],
    }


class ApprovalsTests(unittest.TestCase):
    def test_notice_claim_is_deduplicated_per_subject(self):
        with sqlite3.connect(":memory:") as db:
            card = fixture("first")
            self.assertIsNone(claim_ready_notice(db, "owner", {**card, "status": "pending_review"}))
            self.assertIn("Mythic", claim_ready_notice(db, "owner", card))
            self.assertIsNone(claim_ready_notice(db, "owner", card))
            self.assertIsNotNone(claim_ready_notice(db, "another-owner", card))

    def test_two_live_reviews_require_selection(self):
        cards = [fixture("first"), fixture("second")]
        self.assertEqual(confirm_review(cards)["state"], "choose")
        self.assertEqual(confirm_review(cards, "stale-id")["state"], "unavailable")
        self.assertEqual(confirm_review(cards, "second")["review"]["review"]["id"], "second")

    def test_playback_starts_window_and_speaking_pauses_timeout(self):
        window = FollowUp()
        self.assertFalse(window.active(0))
        window.playback_started("tip")
        self.assertTrue(window.active(100))
        self.assertTrue(window.speech_started(101))
        window.playback_ended("older-tip", 102)
        window.playback_ended("tip", 103)
        self.assertTrue(window.active(250))
        window.speech_ended(250)
        self.assertTrue(window.active(341.999))
        self.assertFalse(window.active(342))
        self.assertFalse(window.speech_started(343))

    def test_speaking_followup_resets_and_disconnect_closes(self):
        window = FollowUp()
        window.playback_started("tip")
        window.playback_ended("tip", 10)
        self.assertTrue(window.speech_started(101))
        window.speech_ended(115)
        self.assertTrue(window.active(206.99))
        window.close()
        self.assertFalse(window.active(116))
