import json
from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import URLPattern, URLResolver, get_resolver

from scripts.build_route_contract import route_rows


CORE_ROUTE_NAMES = {
    'questlog_web_lfg_browse',
    'questlog_web_lfg_calendar',
    'questlog_web_lfg_create',
    'questlog_web_lfg_my_groups',
    'questlog_web_lfg_detail',
    'questlog_web_lfg_detail_token',
    'questlog_web_lfg_join',
    'questlog_web_lfg_leave',
    'questlog_web_lfg_edit',
    'questlog_web_lfg_update_member',
    'questlog_web_lfg_delete',
    'questlog_web_lfg_kick',
    'questlog_web_lfg_set_co_leader',
    'questlog_web_api_lfg',
    'questlog_web_api_lfg_detail',
    'questlog_web_api_lfg_status',
    'questlog_web_api_lfg_repost_feed',
    'questlog_web_api_lfg_broadcast',
    'questlog_web_api_lfg_community_guilds',
    'questlog_web_api_lfg_group_wall',
    'questlog_web_api_lfg_group_post_action',
    'questlog_web_api_lfg_schema',
    'questlog_web_api_v1_lfg',
    'questlog_web_api_v1_lfg_detail',
    'questlog_web_api_v1_lfg_join',
    'questlog_web_api_v1_lfg_leave',
    'questlog_web_api_v1_lfg_member',
    'questlog_web_api_v1_lfg_status',
    'questlog_web_api_v1_lfg_delivery_result',
    'questlog_web_api_internal_broadcast_lfg',
    'questlog_web_api_calendar_lfg_events',
    'questlog_web_api_admin_lfg_games',
    'questlog_web_api_admin_lfg_game_detail',
}


class LfgAppOwnershipTests(SimpleTestCase):
    def test_lfg_route_contract_is_unchanged(self):
        expected = json.loads(
            Path(__file__).with_name('route_contract.json').read_text(
                encoding='utf-8'
            )
        )
        expected_keys = {(row['route'], row['name']) for row in expected}
        actual = [
            row for row in route_rows('*')
            if (row['route'], row['name']) in expected_keys
        ]
        self.assertEqual(actual, expected)

    def test_core_lfg_callbacks_are_owned_by_lfg_app(self):
        callbacks = {}

        def collect(patterns):
            for pattern in patterns:
                if isinstance(pattern, URLResolver):
                    collect(pattern.url_patterns)
                elif (
                    isinstance(pattern, URLPattern)
                    and pattern.name in CORE_ROUTE_NAMES
                ):
                    callbacks[pattern.name] = pattern.callback

        collect(get_resolver().url_patterns)
        self.assertEqual(set(callbacks), CORE_ROUTE_NAMES)
        self.assertTrue(
            all(callback.__module__.startswith('app.lfg.') for callback in callbacks.values())
        )

    def test_owned_templates_are_complete_and_loadable(self):
        root = Path('app/lfg/templates')
        templates = sorted(root.rglob('*.html'))
        self.assertEqual(len(templates), 7)
        for path in templates:
            with self.subTest(template=path.name):
                get_template(path.relative_to(root).as_posix())

    def test_legacy_tree_has_no_moved_lfg_templates(self):
        legacy = Path('app/questlog_web/templates/questlog_web')
        moved = {
            'lfg_browse.html',
            'lfg_calendar.html',
            'lfg_create.html',
            'lfg_detail.html',
            'lfg_my_groups.html',
            'play_together_request.html',
        }
        self.assertFalse(any((legacy / name).exists() for name in moved))
        self.assertFalse((legacy / 'partials/play_together_nav.html').exists())

    def test_legacy_service_imports_alias_owned_modules(self):
        from app.lfg import lfg_delivery, lfg_schema, lfg_service
        from app.questlog_web import lfg_delivery as legacy_delivery
        from app.questlog_web import lfg_schema as legacy_schema
        from app.questlog_web import lfg_service as legacy_service

        self.assertIs(legacy_delivery, lfg_delivery)
        self.assertIs(legacy_schema, lfg_schema)
        self.assertIs(legacy_service, lfg_service)

    def test_model_exports_preserve_table_identity(self):
        from app.lfg import models as owned
        from app.questlog_web import models as legacy

        for name in (
            'WebLFGGameConfig',
            'WebLFGGroup',
            'WebLFGMember',
            'WebPlayTogetherRequest',
        ):
            with self.subTest(model=name):
                self.assertIs(getattr(owned, name), getattr(legacy, name))
