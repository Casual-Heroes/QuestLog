import ast
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.template.loader import get_template
from django.test import SimpleTestCase


class FluxerDashboardShellTests(SimpleTestCase):
    def test_extracted_modules_only_use_existing_relative_imports(self):
        package_root = Path(settings.BASE_DIR) / "app" / "fluxer_guild"
        for filename in ("views.py", "webhooks.py"):
            source = (package_root / filename).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(package_root / filename))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or node.level != 1:
                    continue
                module_name = node.module or ""
                with self.subTest(file=filename, module=module_name):
                    self.assertTrue(
                        (package_root / f"{module_name}.py").is_file()
                        or (package_root / module_name / "__init__.py").is_file(),
                        f"{filename} imports missing app.fluxer_guild.{module_name}",
                    )

    def test_fluxer_profile_uses_stored_server_level(self):
        from app.questlog_web.views_bot_dashboard import _fluxer_profile_progress

        row = ("Ryven", 16702.0, 31, 1287, 7, 0)
        xp, level, label = _fluxer_profile_progress(row, False, None)

        self.assertEqual(xp, 16702)
        self.assertEqual(level, 31)
        self.assertEqual(label, "Server XP")

    def test_fluxer_dashboard_templates_compile(self):
        templates = (
            "questlog_web/bot_dashboard.html",
            "questlog_web/fluxer_base_guild.html",
            "questlog_web/fluxer_dashboard_shell.html",
            "questlog_web/fluxer_member_base.html",
            "questlog_web/fluxer_member_shell.html",
            "questlog_web/fluxer_guild_featured_creators.html",
            "questlog_web/fluxer_guild_found_games.html",
            "questlog_web/fluxer_guild_leaderboards.html",
            "questlog_web/fluxer_guild_flair.html",
            "questlog_web/fluxer_guild_dashboard.html",
            "questlog_web/fluxer_guild_settings.html",
            "questlog_web/partials/fluxer_dashboard_home_sidebar.html",
            "questlog_web/partials/fluxer_guild_sidebar.html",
            "questlog_web/partials/fluxer_member_sidebar.html",
        )

        for template_name in templates:
            with self.subTest(template=template_name):
                get_template(template_name)

    def test_fluxer_shell_uses_shared_questlog_layout(self):
        template_root = (
            Path(settings.BASE_DIR)
            / "app"
            / "fluxer_guild"
            / "templates"
            / "questlog_web"
        )
        shell = (template_root / "fluxer_dashboard_shell.html").read_text(encoding="utf-8")
        guild_base = (template_root / "fluxer_base_guild.html").read_text(encoding="utf-8")
        member_base = (template_root / "fluxer_member_base.html").read_text(encoding="utf-8")
        member_shell = (template_root / "fluxer_member_shell.html").read_text(encoding="utf-8")
        landing = (template_root / "bot_dashboard.html").read_text(encoding="utf-8")

        self.assertIn('{% extends "questlog_web/base_web.html" %}', shell)
        self.assertIn('{% extends "questlog_web/fluxer_dashboard_shell.html" %}', guild_base)
        self.assertIn('{% extends "questlog_web/fluxer_member_shell.html" %}', member_base)
        self.assertIn('{% extends "questlog_web/base_web.html" %}', member_shell)
        self.assertIn('{% extends "questlog_web/fluxer_dashboard_shell.html" %}', landing)

    def test_legacy_fluxer_shell_markup_is_purged(self):
        template_root = (
            Path(settings.BASE_DIR)
            / "app"
            / "fluxer_guild"
            / "templates"
            / "questlog_web"
        )
        member_base = (template_root / "fluxer_member_base.html").read_text(encoding="utf-8")
        member_sidebar = (template_root / "partials" / "fluxer_member_sidebar.html").read_text(
            encoding="utf-8"
        )
        shared_pages = (
            "fluxer_guild_featured_creators.html",
            "fluxer_guild_found_games.html",
            "fluxer_guild_leaderboards.html",
        )

        self.assertNotIn('{% extends "base.html" %}', member_base)
        for legacy_marker in ("toggleServerDropdown", "toggleSubmenu", "sub-nav-item", 'id="guild-sidebar"'):
            self.assertNotIn(legacy_marker, member_sidebar)
        for filename in shared_pages:
            source = (template_root / filename).read_text(encoding="utf-8")
            self.assertTrue(source.startswith("{% extends fluxer_shell_template|default:"))

    def test_fluxer_sidebar_keeps_all_existing_feature_destinations(self):
        sidebar = (
            Path(settings.BASE_DIR)
            / "app"
            / "fluxer_guild"
            / "templates"
            / "questlog_web"
            / "partials"
            / "fluxer_guild_sidebar.html"
        ).read_text(encoding="utf-8")
        route_names = (
            "fluxer_guild_xp",
            "fluxer_guild_welcome",
            "fluxer_guild_moderation",
            "fluxer_guild_lfg",
            "fluxer_guild_lfg_attendance",
            "fluxer_guild_lfg_calendar",
            "fluxer_guild_lfg_browse_admin",
            "fluxer_guild_found_games",
            "fluxer_guild_rss_articles",
            "fluxer_guild_leaderboards",
            "fluxer_guild_member_profile_page",
            "fluxer_guild_featured_creators",
            "fluxer_guild_spotlight",
            "fluxer_guild_verification",
            "fluxer_guild_reaction_roles",
            "fluxer_guild_trackers",
            "fluxer_guild_audit",
            "fluxer_guild_templates",
            "fluxer_guild_discovery",
            "fluxer_guild_raffles",
            "fluxer_guild_roles",
            "fluxer_guild_messages",
            "fluxer_guild_live_alerts",
            "fluxer_guild_flair",
            "fluxer_guild_bridge",
            "fluxer_guild_settings_page",
        )

        for route_name in route_names:
            with self.subTest(route=route_name):
                self.assertIn("{% url '" + route_name + "' guild_id %}", sidebar)

        self.assertIn("{% for g in web_user.owned_fluxer_guilds %}", sidebar)
        self.assertNotIn("{% for g in all_guilds %}", sidebar)

    def test_flair_editor_uses_safe_responsive_rows(self):
        template = (
            Path(settings.BASE_DIR)
            / "app"
            / "fluxer_guild"
            / "templates"
            / "questlog_web"
            / "fluxer_guild_flair.html"
        ).read_text(encoding="utf-8")

        self.assertIn("flair-summary-grid", template)
        self.assertIn("flair-status-filter", template)
        self.assertIn("flairs-error", template)
        self.assertIn("document.createElement('div')", template)
        self.assertIn("row.append(statusCell, nameCell", template)
        self.assertIn("emoji.textContent = String(flair.emoji)", template)
        self.assertIn("nameInput.value = String(flair.flair_name || '')", template)
        self.assertNotIn("tr.innerHTML = DOMPurify.sanitize", template)
        self.assertNotIn("<tbody id=\"normal-flairs-body\"", template)

    def test_fluxer_sidebars_render_with_canonical_routes(self):
        home_html = get_template(
            "questlog_web/partials/fluxer_dashboard_home_sidebar.html"
        ).render({"guilds": []})
        guild_html = get_template(
            "questlog_web/partials/fluxer_guild_sidebar.html"
        ).render(
            {
                "guild_id": "123",
                "guild_name": "Test Guild",
                "all_guilds": [],
                "active_section": "overview",
                "is_network_approved": False,
            }
        )

        self.assertIn('/dashboard/fluxer/', home_html)
        self.assertIn('/dashboard/fluxer/123/', guild_html)
        self.assertIn('aria-current="page"', guild_html)

    def test_shared_feature_renders_in_both_new_shells(self):
        template = get_template("questlog_web/fluxer_guild_featured_creators.html")
        web_user = SimpleNamespace(
            id=1,
            username="tester",
            owned_fluxer_guilds=[],
            member_fluxer_guilds=[],
        )
        context = {
            "guild_id": "123",
            "guild_name": "Test Guild",
            "web_user": web_user,
            "active_page": "featured_creators",
            "active_section": "featured_creators",
            "is_network": False,
            "is_network_approved": False,
        }

        member_html = template.render({
            **context,
            "fluxer_shell_template": "questlog_web/fluxer_member_base.html",
        })
        dashboard_html = template.render({
            **context,
            "fluxer_shell_template": "questlog_web/fluxer_base_guild.html",
        })

        self.assertIn('aria-label="Fluxer member navigation"', member_html)
        self.assertNotIn('aria-label="Fluxer server management"', member_html)
        self.assertIn('aria-label="Fluxer server management"', dashboard_html)
        self.assertNotIn('aria-label="Fluxer member navigation"', dashboard_html)

    def test_flair_store_can_render_without_switching_navigation_shells(self):
        template = get_template("questlog_web/fluxer_guild_member_flairs.html")
        web_user = SimpleNamespace(
            id=1,
            username="tester",
            owned_fluxer_guilds=[],
            member_fluxer_guilds=[],
        )
        context = {
            "guild_id": "123",
            "guild_name": "Test Guild",
            "web_user": web_user,
            "guild_flairs": [],
            "owned_flair_ids": set(),
            "equipped_flair_id": None,
            "hero_points": 0,
            "is_owner": True,
            "is_network_approved": False,
        }

        member_html = template.render({
            **context,
            "active_page": "flairs",
            "fluxer_shell_template": "questlog_web/fluxer_member_base.html",
        })
        dashboard_html = template.render({
            **context,
            "active_section": "flair_store",
            "fluxer_shell_template": "questlog_web/fluxer_base_guild.html",
        })

        self.assertIn('aria-label="Fluxer member navigation"', member_html)
        self.assertNotIn('aria-label="Fluxer server management"', member_html)
        self.assertIn('aria-label="Fluxer server management"', dashboard_html)
        self.assertNotIn('aria-label="Fluxer member navigation"', dashboard_html)

        management_sidebar = get_template(
            "questlog_web/partials/fluxer_guild_sidebar.html"
        ).render({
            **context,
            "active_section": "flair_store",
        })
        self.assertIn('/fluxer/123/flairs/', management_sidebar)
        self.assertNotIn('shell=dashboard', management_sidebar)

    def test_shared_features_have_stale_worker_fallback_shells(self):
        web_user = SimpleNamespace(
            id=1,
            username="tester",
            owned_fluxer_guilds=[],
            member_fluxer_guilds=[],
        )
        context = {
            "guild_id": "123",
            "guild_name": "Test Guild",
            "web_user": web_user,
            "is_network": False,
            "is_network_approved": False,
        }

        featured_html = get_template(
            "questlog_web/fluxer_guild_featured_creators.html"
        ).render(context)
        found_games_html = get_template(
            "questlog_web/fluxer_guild_found_games.html"
        ).render({**context, "games": [], "search_configs": []})
        leaderboards_html = get_template(
            "questlog_web/fluxer_guild_leaderboards.html"
        ).render({
            **context,
            "xp_leaders": [],
            "msg_leaders": [],
            "voice_leaders": [],
        })

        self.assertIn('aria-label="Fluxer member navigation"', featured_html)
        self.assertIn('aria-label="Fluxer server management"', found_games_html)
        self.assertIn('aria-label="Fluxer member navigation"', leaderboards_html)

    def test_found_games_uses_compact_responsive_cards(self):
        template_root = (
            Path(settings.BASE_DIR)
            / "app"
            / "fluxer_guild"
            / "templates"
            / "questlog_web"
        )
        source = (template_root / "fluxer_guild_found_games.html").read_text(
            encoding="utf-8"
        )

        self.assertIn("repeat(auto-fill, minmax(10rem, 12rem))", source)
        self.assertIn('class="fluxer-found-games-grid grid gap-4"', source)
        self.assertIn('loading="lazy" decoding="async"', source)
