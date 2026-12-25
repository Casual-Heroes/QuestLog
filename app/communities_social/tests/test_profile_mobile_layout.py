from pathlib import Path

from django.template import Context, Engine, Template
from django.test import SimpleTestCase


APP_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = APP_ROOT / 'templates' / 'questlog_web'
WEB_TEMPLATE_ROOT = APP_ROOT.parent / 'questlog_web' / 'templates'


class ProfileMobileLayoutTests(SimpleTestCase):
    def test_public_links_render_the_fluxer_brand_alongside_discord(self):
        source = (TEMPLATE_ROOT / 'public_profile.html').read_text(
            encoding='utf-8'
        )
        links = source.split('<!-- Social links -->', 1)[1].split('{% endwith %}', 1)[0]
        html = Template('{% load static %}' + links + '{% endwith %}').render(
            Context({'profile_user': {
                'discord_username': 'discord-fixture',
                'fluxer_username': 'fluxer-fixture',
            }})
        )

        self.assertIn('fab fa-discord', html)
        self.assertIn('fluxer-favicon.png', html)
        self.assertIn('width="16" height="16"', html)
        self.assertIn('alt="Fluxer"', html)

    def test_public_profile_uses_the_shared_responsive_structure(self):
        source = (TEMPLATE_ROOT / 'public_profile.html').read_text(
            encoding='utf-8'
        )

        for class_name in (
            'ql-profile-page',
            'ql-profile-banner',
            'ql-profile-card',
            'ql-profile-identity-row',
            'ql-profile-actions',
            'ql-profile-stats',
            'ql-profile-tabs',
            'ql-profile-tags',
            'ql-profile-links',
        ):
            self.assertIn(class_name, source)
        self.assertEqual(source.count('live_id="profile-live-pill"'), 1)
        self.assertIn("querySelector('[data-live-label]').textContent", source)
        self.assertNotIn("querySelector('span:last-child')", source)

    def test_live_profile_status_has_a_separate_label_and_decorative_dot(self):
        engine = Engine(dirs=[str(TEMPLATE_ROOT.parent), str(WEB_TEMPLATE_ROOT)])
        template = engine.get_template('questlog_web/partials/profile_live_status.html')
        html = template.render(Context({
            'live_id': 'profile-live-pill',
            'person': {
                'is_live': True,
                'live_platform': 'youtube',
                'live_title': 'Farming & crafting',
                'live_url': 'https://www.youtube.com/watch?v=fixture',
            },
        }))
        self.assertEqual(html.count('id="profile-live-pill"'), 1)
        self.assertEqual(html.count('Live on YouTube'), 1)
        self.assertIn('aria-hidden="true"></span>', html)
        self.assertIn('<span data-live-label>Live on YouTube', html)
        self.assertIn('data-live-title> &middot; Farming &amp; crafting', html)
        self.assertIn('href="https://www.youtube.com/watch?v=fixture"', html)
        self.assertNotIn(' hidden', html)

        offline = template.render(Context({'live_id': 'profile-live-pill', 'person': {}}))
        self.assertIn(' hidden', offline)
        self.assertIn('data-live-label>Live', offline)
        self.assertNotIn('href=', offline)
        self.assertNotIn('data-live-title', offline)

    def test_owner_profile_uses_the_same_mobile_primitives(self):
        source = (TEMPLATE_ROOT / 'profile.html').read_text(encoding='utf-8')

        for class_name in (
            'ql-profile-page',
            'ql-profile-banner',
            'ql-profile-card',
            'ql-profile-identity-row',
            'ql-profile-stats',
            'ql-profile-tabs',
        ):
            self.assertIn(class_name, source)

    def test_mobile_styles_stack_actions_and_size_tabs(self):
        source = (
            TEMPLATE_ROOT / 'partials' / 'profile_mobile_styles.html'
        ).read_text(encoding='utf-8')

        self.assertIn('@media (max-width: 640px)', source)
        self.assertIn('grid-template-columns: minmax(0,1fr) minmax(0,1fr) 2.75rem', source)
        self.assertIn('grid-template-columns: repeat(2,minmax(0,1fr))', source)
        self.assertIn('min-width: 4.65rem', source)
        self.assertIn('overflow-x: auto', source)
