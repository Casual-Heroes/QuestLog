from pathlib import Path

from django.template.loader import render_to_string
from django.test import RequestFactory
from django.test import SimpleTestCase

from app.questlog_web.database_navigation import database_category_groups


class SoulslikeDatabaseNavigationTests(SimpleTestCase):
    def test_groups_preserve_every_category_once(self):
        categories = tuple(
            {'key': key, 'label': key.replace('_', ' ').title(), 'href': f'/{key}/'}
            for key in (
                'overview', 'map', 'weapons', 'armor', 'quests', 'bosses',
                'enkindling', 'fortunes', 'patches', 'custom_catalog',
            )
        )

        groups = database_category_groups(categories, 'enkindling')
        grouped_rows = [row for group in groups for row in group['categories']]

        self.assertEqual(
            [row['key'] for row in grouped_rows],
            [
                'overview', 'map', 'weapons', 'armor', 'quests', 'bosses',
                'enkindling', 'fortunes', 'custom_catalog', 'patches',
            ],
        )
        self.assertEqual(len(grouped_rows), len(categories))
        self.assertEqual(
            next(group for group in groups if group['active'])['label'],
            'Game Systems',
        )
        self.assertEqual(
            next(group for group in groups if group['active'])['active_label'],
            'Enkindling',
        )

    def test_shared_template_has_grouped_desktop_and_mobile_navigation(self):
        database_source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/soulslike_database.html'
        ).read_text(encoding='utf-8')
        navigation_source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/partials/'
            'grouped_database_navigation.html'
        ).read_text(encoding='utf-8')

        self.assertIn('grouped_database_navigation.html', database_source)
        self.assertIn('aria-label="Breadcrumb"', database_source)
        self.assertIn('href="{{ database_base_url }}"', database_source)
        self.assertIn('row.key == database_category', database_source)
        self.assertIn("database_category == 'overview'", database_source)
        self.assertIn('{{ row.label }}', database_source)
        self.assertIn('database_category_groups', navigation_source)
        self.assertIn('id="database-category-select"', navigation_source)
        self.assertIn('class="ql-wiki-nav-group', navigation_source)
        self.assertIn(
            "if (target) window.location.assign(target.href)", navigation_source
        )
        self.assertNotIn(
            'gdb-category-nav flex flex-wrap gap-2 pb-2', database_source
        )

    def test_singular_wiki_categories_use_the_same_groups(self):
        categories = tuple(
            {'key': key, 'label': key.title(), 'href': f'/{key}/'}
            for key in (
                'overview', 'weapon', 'accessories', 'vocation', 'companions',
                'mounts', 'quest', 'npc', 'boss',
            )
        )

        groups = database_category_groups(categories, 'quest')

        self.assertEqual(
            next(group for group in groups if group['active'])['label'],
            'World & Progress',
        )
        self.assertFalse(any(group['key'] == 'catalog' for group in groups))

    def test_standalone_wiki_navigation_renders_without_database_game(self):
        categories = (
            {'key': 'overview', 'label': 'Overview', 'href': '/wiki/'},
            {'key': 'weapons', 'label': 'Weapons', 'href': '/wiki/weapons/'},
        )
        request = RequestFactory().get('/wiki/')

        html = render_to_string(
            'questlog_web/partials/grouped_database_navigation.html',
            {
                'database_categories': categories,
                'database_category_groups': database_category_groups(
                    categories, 'overview'
                ),
                'database_category': 'overview',
                'database_navigation_theme': 'enshrouded',
            },
            request=request,
        )

        self.assertIn('data-theme="enshrouded"', html)
        self.assertIn('href="/wiki/weapons/"', html)

    def test_map_url_helper_exists_before_inline_page_scripts(self):
        template = (Path(__file__).resolve().parent / "templates/base.html").read_text()
        self.assertLess(
            template.index("window.questlogLocalUrl ="),
            template.index("{% block content %}"),
        )
