from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse

from app.context_processors import subscription_info
from app.questlog_web.views_auth import (
    _capture_discord_dashboard_session,
    _restore_discord_dashboard_session,
)


WARDEN_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = WARDEN_ROOT.parent

DISCORD_DASHBOARD_TEMPLATES = (
    'dashboard.html',
    'guild_dashboard.html',
    'xp.html',
    'welcome.html',
    'levelup.html',
    'moderation.html',
    'moderation_settings.html',
    'roles.html',
    'reaction_roles.html',
    'verification.html',
    'raffles.html',
    'raffle_browser.html',
    'audit.html',
    'templates.html',
    'messages.html',
    'settings.html',
    'rss_feeds.html',
    'rss_articles.html',
    'lfg.html',
    'lfg_browser.html',
    'attendance.html',
    'lfg_calendar.html',
    'trackers.html',
    'leaderboards.html',
    'member_profile.html',
    'flair_management.html',
    'featured_creators.html',
    'guild_bridge.html',
    'spotlight.html',
    'live_alerts.html',
    'member_portal.html',
)


class DiscordLFGDashboardMigrationTests(SimpleTestCase):
    def setUp(self):
        self.template = (
            WARDEN_ROOT / 'templates' / 'questlog' / 'lfg.html'
        ).read_text(encoding='utf-8')
        self.sidebar = (
            WARDEN_ROOT / 'templates' / 'questlog' / 'partials' / 'guild_sidebar.html'
        ).read_text(encoding='utf-8')
        self.views = (APP_ROOT / 'views.py').read_text(encoding='utf-8')

    def test_canonical_discord_lfg_route_is_available(self):
        path = reverse(
            'ql_discord_guild_lfg',
            kwargs={'guild_id': '248806476150210571'},
        )
        self.assertEqual(
            path,
            '/dashboard/discord/248806476150210571/lfg/',
        )
        self.assertEqual(resolve(path).url_name, 'ql_discord_guild_lfg')

    def test_legacy_and_current_urls_render_the_same_view_without_redirect_code(self):
        legacy_path = reverse(
            'guild_lfg',
            kwargs={'guild_id': '248806476150210571'},
        )
        current_path = reverse(
            'ql_discord_guild_lfg',
            kwargs={'guild_id': '248806476150210571'},
        )
        self.assertIs(
            resolve(current_path).func.__wrapped__,
            resolve(legacy_path).func,
        )
        self.assertEqual(
            resolve(current_path).func.__module__,
            'app.warden.views',
        )
        self.assertNotIn(
            "request.resolver_match.url_name == 'guild_lfg'",
            self.views,
        )

    def test_lfg_uses_the_discord_dashboard_shell(self):
        self.assertIn(
            '{% extends "questlog/discord_dashboard_shell.html" %}',
            self.template,
        )
        self.assertIn('{% block web_content %}', self.template)
        self.assertTrue(
            (WARDEN_ROOT / 'templates' / 'questlog' / 'lfg.html').exists()
        )
        self.assertFalse(
            (
                APP_ROOT / 'questlog_web' / 'templates' / 'questlog_web'
                / 'discord_base_guild.html'
            ).exists()
        )
        self.assertIn(
            "{% url 'ql_discord_guild_lfg' guild.id %}",
            self.sidebar,
        )

    def test_discord_resources_are_loaded_only_when_needed(self):
        self.assertIn('async function loadGuildResources()', self.template)
        self.assertIn('/api/guild/${guildId}/channels/', self.template)
        self.assertIn('/api/guild/${guildId}/roles/', self.template)
        self.assertNotIn('{% for channel in channels %}', self.template)
        self.assertNotIn('{% for role in roles %}', self.template)

    def test_every_discord_dashboard_template_uses_discord_navigation_shell(self):
        template_root = WARDEN_ROOT / 'templates' / 'questlog'
        for name in DISCORD_DASHBOARD_TEMPLATES:
            with self.subTest(template=name):
                source = (template_root / name).read_text(encoding='utf-8')
                self.assertIn(
                    '{% extends "questlog/discord_dashboard_shell.html" %}',
                    source,
                )
                self.assertIn('{% block web_content %}', source)
                self.assertNotIn('questlog/base_guild.html', source)
                self.assertNotIn(
                    'questlog/partials/guild_sidebar.html',
                    source,
                )
                self.assertNotIn(
                    'questlog_web/partials/discord_dashboard_nav.html',
                    source,
                )

        discovery = (
            APP_ROOT / 'discovery_library/templates/questlog/discovery.html'
        ).read_text(encoding='utf-8')
        self.assertIn(
            '{% extends "questlog/discord_dashboard_shell.html" %}',
            discovery,
        )
        self.assertIn('{% block web_content %}', discovery)

    def test_discord_shell_uses_management_navigation_not_consumer_sidebar(self):
        shell = (
            WARDEN_ROOT / 'templates' / 'questlog'
            / 'discord_dashboard_shell.html'
        ).read_text(encoding='utf-8')
        self.assertIn('questlog_web/base_web.html', shell)
        self.assertIn('questlog/partials/discord_dashboard_sidebar.html', shell)
        self.assertIn('questlog/partials/discord_dashboard_home_sidebar.html', shell)
        self.assertNotIn('questlog_web/partials/web_sidebar.html', shell)

        sidebar = (
            WARDEN_ROOT / 'templates' / 'questlog' / 'partials'
            / 'discord_dashboard_sidebar.html'
        ).read_text(encoding='utf-8')
        for route_name in (
            'ql_discord_guild_dashboard', 'ql_discord_guild_xp',
            'ql_discord_guild_welcome', 'ql_discord_guild_levelup',
            'ql_discord_guild_moderation',
            'ql_discord_guild_moderation_settings',
            'ql_discord_guild_roles', 'ql_discord_guild_reaction_roles',
            'ql_discord_guild_verification', 'ql_discord_guild_raffles',
            'ql_discord_guild_raffle_browser', 'ql_discord_guild_audit',
            'ql_discord_guild_templates', 'ql_discord_guild_messages',
            'ql_discord_guild_settings', 'ql_discord_guild_rss_feeds',
            'ql_discord_guild_rss_articles', 'ql_discord_guild_lfg',
            'ql_discord_guild_lfg_browser',
            'ql_discord_guild_attendance',
            'ql_discord_guild_lfg_calendar',
            'ql_discord_guild_trackers', 'ql_discord_guild_discovery',
            'ql_discord_guild_leaderboards', 'ql_discord_guild_profile',
            'ql_discord_guild_flair_management',
            'ql_discord_guild_featured_creators',
            'ql_discord_guild_bridge', 'ql_discord_guild_spotlight',
            'ql_discord_guild_live_alerts',
        ):
            with self.subTest(route=route_name):
                self.assertIn(route_name, sidebar)

    def test_discord_identity_context_is_limited_to_discord_dashboard_routes(self):
        context_processors = (APP_ROOT / 'context_processors.py').read_text(
            encoding='utf-8'
        )
        self.assertIn(
            "request.path.startswith('/dashboard/discord/')",
            context_processors,
        )

    def test_dashboard_context_uses_canonical_questlog_origin(self):
        request = RequestFactory().get('/dashboard/discord/123/')
        request.session = {}
        with patch('app.context_processors._get_emoji_map_json', return_value='{}'), patch(
            'app.questlog_web.helpers.get_web_user', return_value=None,
        ):
            context = subscription_info(request)
        self.assertTrue(context['is_discord_dashboard'])
        self.assertEqual(
            context['questlog_origin'],
            'https://questlog.casual-heroes.com',
        )
        self.assertEqual(settings.SESSION_COOKIE_DOMAIN, '.casual-heroes.com')

    def test_dashboard_return_links_target_main_questlog_host(self):
        canonical = '{{ questlog_origin }}/my-questlog/'
        for relative_path in (
            'templates/questlog/dashboard.html',
            'templates/questlog/partials/discord_dashboard_sidebar.html',
            'templates/questlog/partials/discord_dashboard_home_sidebar.html',
        ):
            with self.subTest(template=relative_path):
                source = (WARDEN_ROOT / relative_path).read_text(encoding='utf-8')
                self.assertIn(canonical, source)
        base_web = (
            APP_ROOT / 'questlog_web' / 'templates' / 'questlog_web'
            / 'base_web.html'
        ).read_text(encoding='utf-8')
        self.assertIn('{% if is_discord_dashboard %}', base_web)
        self.assertIn(canonical, base_web)
        self.assertIn('QuestLog connected', base_web)

    def test_admin_bot_network_lists_only_current_discord_installations(self):
        admin_views = (
            APP_ROOT / 'admin_operations' / 'views_admin.py'
        ).read_text(encoding='utf-8')
        admin_template = (
            APP_ROOT / 'admin_operations' / 'templates' / 'questlog_web'
            / 'admin.html'
        ).read_text(encoding='utf-8')

        self.assertIn(
            'AND bot_present = 1 AND left_at IS NULL',
            admin_views,
        )
        self.assertIn('COALESCE(member_count, 0)', admin_views)
        self.assertNotIn(
            '(SELECT COUNT(*) FROM guild_members gm WHERE gm.guild_id = g.guild_id)',
            admin_views,
        )
        self.assertIn("f'/dashboard/discord/{r[0]}/'", admin_views)
        self.assertIn('Installed on Discord', admin_template)
        self.assertIn('current installation', admin_template)

        app_views = (APP_ROOT / 'views.py').read_text(encoding='utf-8')
        dashboard_views = (
            APP_ROOT / 'fluxer_guild' / 'views.py'
        ).read_text(encoding='utf-8')
        self.assertGreaterEqual(
            app_views.count('WHERE bot_present = 1 AND left_at IS NULL'),
            1,
        )
        self.assertIn(
            'owner_id = :uid AND bot_present = 1 AND left_at IS NULL',
            dashboard_views,
        )

    def test_questlog_auth_rotation_preserves_discord_dashboard_identity(self):
        class Session(dict):
            modified = False

        session = Session({
            'discord_user': {'id': '7'},
            'discord_admin_guilds': [{'id': '123'}],
            'discord_all_guilds': [{'id': '123'}],
            'unrelated': 'do-not-restore',
        })
        request = SimpleNamespace(session=session)
        captured = _capture_discord_dashboard_session(request)
        session.clear()
        _restore_discord_dashboard_session(request, captured)
        self.assertEqual(session['discord_user']['id'], '7')
        self.assertIn('discord_admin_guilds', session)
        self.assertNotIn('unrelated', session)
        self.assertTrue(session.modified)

    def test_discord_dashboard_login_does_not_create_shadow_questlog_user(self):
        self.assertIn('_restore_linked_questlog_identity(', self.views)
        self.assertNotIn('username=f"discord_{discord_user', self.views)
        self.assertIn(
            "if not request.session.get('discord_user'):",
            (
                APP_ROOT / 'fluxer_guild' / 'views.py'
            ).read_text(encoding='utf-8'),
        )
