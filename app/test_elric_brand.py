"""Public product wording stays separate from stable integration identifiers."""
from pathlib import Path
import re

from django.template.loader import get_template
from django.test import SimpleTestCase


class ElricDisplayTests(SimpleTestCase):
    def test_name_on_site(self):
        old_name = re.compile(r"\b(?:Alfador|ALFADOR)\b")
        root = Path(__file__).resolve().parent
        for directory in [root / "templates", *root.glob("*/templates")]:
            for path in directory.rglob("*.html"):
                with self.subTest(path=path.name):
                    self.assertIsNone(old_name.search(path.read_text(encoding="utf8")))
        for section in ("questlog_web/static/alfador_ai", "creator_os/static/creator_os"):
            for path in (root / section).glob("*.js"):
                with self.subTest(path=path.name):
                    self.assertIsNone(old_name.search(path.read_text(encoding="utf8")))

    def test_disclosures_and_settings(self):
        for page, phrases in (
            ("privacy.html", ("Elric", "OpenAI", "Cartesia", "ElevenLabs", "United States")),
            ("terms.html", ("Steam Web API", "Valve", "nonwaivable rights")),
            ("alfador_ai/personal_access.html", ("Steam library with Elric", "steam_library")),
        ):
            source = get_template(page).template.source
            for phrase in phrases:
                self.assertIn(phrase, source)


class LandingVisibilityTests(SimpleTestCase):
    def test_only_public_build_for_correct_owner_and_game(self):
        from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
        from app.questlog_web.landing_context import _public_er_build_query

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as db:
            for name in ("sl_er_builds", "sl_err_builds"):
                builds = Table(
                    name, MetaData(), Column("id", Integer), Column("user_id", Integer),
                    Column("is_public", Integer), Column("name", String),
                    Column("total_level", Integer), Column("share_token", String),
                )
                builds.create(db)
                for identity, public in ((1, 1), (2, 0)):
                    db.execute(builds.insert().values(
                        id=identity, user_id=3, is_public=public, name=name, total_level=7,
                    ))
            for mode, expected in (("vanilla", "sl_er_builds"), ("err", "sl_err_builds")):
                query = _public_er_build_query(mode)
                self.assertEqual(db.execute(query, dict(build_id=1, user_id=3)).one(), (expected, 7, None))
                for identity, owner in ((2, 3), (1, 4), (3, 3)):
                    self.assertIsNone(db.execute(query, dict(build_id=identity, user_id=owner)).first())
