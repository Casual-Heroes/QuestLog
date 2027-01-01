import json
from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase

from scripts.build_route_contract import route_rows


class CommunitiesSocialOwnershipTests(SimpleTestCase):
    def test_route_contract_is_unchanged(self):
        expected = json.loads(
            Path('app/refactor_contracts/route_contract.json').read_text(
                encoding='utf-8'
            )
        )
        expected_keys = {(row['route'], row['name']) for row in expected}
        actual = [
            row for row in route_rows('*')
            if (row['route'], row['name']) in expected_keys
        ]
        self.assertEqual(actual, expected)

    def test_owned_templates_are_complete_and_loadable(self):
        root = Path('app/communities_social/templates')
        templates = sorted(root.rglob('*.html'))
        self.assertEqual(len(templates), 32)
        self.assertIn(root / 'questlog_web/partials/profile_live_status.html', templates)
        self.assertIn(root / 'questlog_web/partials/feed_happening_now.html', templates)
        self.assertIn(root / 'questlog_web/partials/community_hub_style.html', templates)
        for path in templates:
            with self.subTest(template=path.name):
                get_template(path.relative_to(root).as_posix())

    def test_legacy_tree_has_no_moved_social_templates(self):
        legacy = Path('app/questlog_web/templates/questlog_web')
        moved = {
            'communities.html',
            'community_detail.html',
            'community_guidelines.html',
            'community_register.html',
            'creator_public_profile.html',
            'creator_register.html',
            'creators.html',
            'feed.html',
            'gamers.html',
            'messages.html',
            'messages_thread.html',
            'network.html',
            'post_detail.html',
            'profile.html',
            'profile_edit.html',
            'public_profile.html',
            'synapse_profile.html',
        }
        self.assertFalse(any((legacy / name).exists() for name in moved))

    def test_legacy_view_modules_alias_the_owned_implementations(self):
        from app.communities_social import views_dm, views_profile, views_social
        from app.questlog_web import views_dm as legacy_dm
        from app.questlog_web import views_profile as legacy_profile
        from app.questlog_web import views_social as legacy_social

        self.assertIs(legacy_dm, views_dm)
        self.assertIs(legacy_profile, views_profile)
        self.assertIs(legacy_social, views_social)

    def test_creator_directory_owns_the_full_profile_page(self):
        from django.urls import resolve
        from app.communities_social.views_pages import creator_profile

        match = resolve('/creators/Ryven/')
        self.assertIs(match.func, creator_profile)
        self.assertEqual(match.url_name, 'questlog_web_creator_profile')

    def test_creator_studio_is_owned_by_the_social_app(self):
        from django.urls import resolve
        from app.communities_social.views_pages import creator_studio

        match = resolve('/creator/studio/')
        self.assertIs(match.func, creator_studio)
        self.assertEqual(match.url_name, 'questlog_web_creator_studio')
