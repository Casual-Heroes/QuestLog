from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.profile_activity import _item
from app.communities_social.views_profile import _public_current_game


class ProfileActivityTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        social_root = Path(__file__).resolve().parents[1]
        shared_root = social_root.parent / "questlog_web"
        cls.helper = (shared_root / "profile_activity.py").read_text(encoding="utf-8")
        cls.partial = (
            social_root / "templates" / "questlog_web" / "partials" / "profile_activity.html"
        ).read_text(encoding="utf-8")
        cls.public_profile = (
            social_root / "templates" / "questlog_web" / "public_profile.html"
        ).read_text(encoding="utf-8")
        cls.owner_profile = (
            social_root / "templates" / "questlog_web" / "profile.html"
        ).read_text(encoding="utf-8")

    def test_public_queries_require_publication_and_visibility(self):
        self.assertIn('WebPost.is_hidden == False', self.helper)
        self.assertIn('WebLFGGroup.allow_network_discovery == True', self.helper)
        self.assertIn('article_filters.extend([', self.helper)
        self.assertIn('WebArticle.is_published == True', self.helper)
        self.assertIn('WebArticle.is_hidden == False', self.helper)
        self.assertIn('public_clause = "" if include_private else "AND is_public=1"', self.helper)
        self.assertIn('guide_clause = "" if include_private else "AND is_published=1 AND is_hidden=0"', self.helper)

    def test_join_messages_and_deleted_social_content_are_excluded(self):
        self.assertIn('WebPost.is_deleted == False', self.helper)
        self.assertIn('WebPost.post_type != "member_joined"', self.helper)
        self.assertIn('WebComment.is_deleted == False', self.helper)

    def test_public_and_owner_profiles_have_contribution_views(self):
        self.assertIn("pubTab('activity')", self.public_profile)
        self.assertIn('id="pub-panel-activity"', self.public_profile)
        self.assertIn('data-profile-tab="content"', self.owner_profile)
        self.assertIn('data-profile-panel="content"', self.owner_profile)
        self.assertIn('manage_mode=True', self.owner_profile)

    def test_activity_filters_cover_each_contribution_family(self):
        for kind in ("posts", "comments", "groups", "builds,runs", "guides", "likes"):
            self.assertIn(f'data-activity-kind="{kind}"', self.partial)

    def test_activity_copy_contains_no_em_dash(self):
        self.assertNotIn("\N{EM DASH}", self.partial)

    def test_item_normalization_strips_markup_and_limits_excerpt(self):
        entry = _item(
            kind="posts",
            label="Post",
            title="Update",
            timestamp=1,
            url="/post/example/",
            excerpt="<b>" + ("x" * 250) + "</b>",
        )
        self.assertNotIn("<b>", entry["excerpt"])
        self.assertLessEqual(len(entry["excerpt"]), 180)
        self.assertEqual(entry["kind"], "posts")

    def test_playing_status_hides_legacy_empty_placeholders(self):
        for value in (None, '', '  ', 'None', 'null', 'UNDEFINED'):
            with self.subTest(value=value):
                self.assertIsNone(_public_current_game(
                    value, steam_id='76561198000000000', appid=1245620,
                ))
        self.assertIsNone(_public_current_game(
            'Elden Ring', steam_id=None, appid=1245620,
        ))
        self.assertIsNone(_public_current_game(
            'Elden Ring', steam_id='76561198000000000', appid=None,
        ))
        self.assertEqual(
            _public_current_game(
                ' Elden Ring ',
                steam_id='76561198000000000',
                appid=1245620,
            ),
            'Elden Ring',
        )
