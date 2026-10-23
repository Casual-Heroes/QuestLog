from django.test import SimpleTestCase

from app.ffxiv import models as ffxiv_models
from app.questlog_web import models as legacy_models


FFXIV_MODEL_NAMES = (
    "WebFfxivAchievementReward",
    "WebFfxivApplication",
    "WebFfxivCharacter",
    "WebFfxivClear",
    "WebFfxivDeepDungeonPB",
    "WebFfxivDeepDungeonRun",
    "WebFfxivFieldOps",
    "WebFfxivGuide",
    "WebFfxivGuideComment",
    "WebFfxivGuideCommentLike",
    "WebFfxivGuideLike",
    "WebFfxivHuntReport",
    "WebFfxivHuntSub",
    "WebFfxivItemName",
    "WebFfxivTriadCard",
    "WebFfxivTriadDeck",
)

FFXIV_TABLES = {
    "web_ffxiv_achievement_rewards",
    "web_ffxiv_applications",
    "web_ffxiv_characters",
    "web_ffxiv_clears",
    "web_ffxiv_dd_pb",
    "web_ffxiv_dd_runs",
    "web_ffxiv_field_ops",
    "web_ffxiv_guide_comment_likes",
    "web_ffxiv_guide_comments",
    "web_ffxiv_guide_likes",
    "web_ffxiv_guides",
    "web_ffxiv_hunt_reports",
    "web_ffxiv_hunt_subs",
    "web_ffxiv_item_names",
    "web_ffxiv_triad_cards",
    "web_ffxiv_triad_decks",
}


class FfxivModelOwnershipTests(SimpleTestCase):
    def test_legacy_imports_are_identity_preserving_compatibility_exports(self):
        for name in FFXIV_MODEL_NAMES:
            with self.subTest(model=name):
                owned = getattr(ffxiv_models, name)
                self.assertIs(getattr(legacy_models, name), owned)
                self.assertEqual(owned.__module__, "app.ffxiv.models")

    def test_existing_database_table_names_are_preserved(self):
        self.assertEqual(
            {
                getattr(ffxiv_models, name).__tablename__
                for name in FFXIV_MODEL_NAMES
            },
            FFXIV_TABLES,
        )
