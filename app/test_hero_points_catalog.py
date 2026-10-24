from django.test import SimpleTestCase

from app.questlog_web.hero_points_catalog import hero_point_earning_guide


class HeroPointEarningGuideTests(SimpleTestCase):
    def test_guide_documents_current_reward_values(self):
        guide = hero_point_earning_guide()
        actions = {
            action["key"]: action
            for group in guide["groups"]
            for action in group["actions"]
        }

        self.assertEqual(guide["xp_threshold"], 50)
        self.assertEqual(guide["hp_per_threshold"], 10)
        self.assertEqual(guide["hp_per_level"], 5)
        self.assertEqual(actions["daily_visit"]["xp"], 2)
        self.assertEqual(actions["share"]["xp"], 3)
        self.assertEqual(actions["steam_achievement"]["xp"], 1)
        self.assertEqual(actions["sl_run_complete"]["xp"], 100)
        self.assertEqual(actions["ffxiv_ultimate_clear"]["xp"], 250)

    def test_direct_hero_point_rewards_match_policy(self):
        guide = hero_point_earning_guide()

        self.assertEqual(guide["stream_arena"], {
            "participation": 3,
            "mvp_bonus": 1,
            "encounter_max": 4,
            "daily_max": 20,
        })
        self.assertEqual(
            guide["level_milestones"][-1],
            {"threshold": 99, "hero_points": 1500},
        )
        self.assertEqual(
            guide["legacy_milestones"][-1],
            {"threshold": 25000, "hero_points": 15000},
        )

    def test_stale_shop_claims_are_not_documented(self):
        guide = hero_point_earning_guide()
        labels = {
            action["label"]
            for group in guide["groups"]
            for action in group["actions"]
        }

        self.assertNotIn("Connect Steam", labels)
        self.assertNotIn("Leave a Comment", labels)
