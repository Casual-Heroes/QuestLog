from django.test import SimpleTestCase

from app.fluxer_guild import models as fluxer_models
from app.questlog_web import models as legacy_models


FLUXER_MODEL_NAMES = (
    "WebFluxerWebhookConfig",
    "WebFluxerGuildChannel",
    "WebFluxerGuildRole",
    "WebFluxerRoleUpdate",
    "WebFluxerGuildAction",
    "WebFluxerGuildSettings",
    "WebFluxerLevelRole",
    "WebFluxerXpBoostEvent",
    "WebFluxerStreamerSub",
    "WebFluxerLfgGame",
    "WebFluxerLfgGroup",
    "WebFluxerLfgMember",
    "WebFluxerWelcomeConfig",
    "WebFluxerReactionRole",
    "WebFluxerRaffle",
    "WebFluxerRaffleEntry",
    "WebFluxerModWarning",
    "WebFluxerVerificationConfig",
    "WebFluxerRssFeed",
    "WebFluxerRssArticle",
    "WebFluxerLfgAttendance",
    "WebFluxerLfgMemberStats",
    "WebFluxerLfgConfig",
    "WebFluxerGuildFlair",
    "WebFluxerMemberFlair",
    "WebFluxerGameSearchConfig",
    "WebFluxerFoundGame",
    "WebFluxerGuildTemplate",
    "WebFluxerAnnouncedGame",
)


class FluxerModelOwnershipTests(SimpleTestCase):
    def test_legacy_imports_are_identity_preserving_compatibility_exports(self):
        for name in FLUXER_MODEL_NAMES:
            with self.subTest(model=name):
                owned = getattr(fluxer_models, name)
                self.assertIs(getattr(legacy_models, name), owned)
                self.assertEqual(owned.__module__, "app.fluxer_guild.models")

    def test_all_fluxer_tables_remain_unique_and_named_for_fluxer(self):
        tables = {
            getattr(fluxer_models, name).__tablename__
            for name in FLUXER_MODEL_NAMES
        }
        self.assertEqual(len(tables), len(FLUXER_MODEL_NAMES))
        self.assertTrue(all("fluxer" in table_name for table_name in tables))
