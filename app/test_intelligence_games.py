from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from app.ffxiv.templatetags.ffxiv_nav import build_ffxiv_nav
from app.questlog_web import soulslike_intelligence as intelligence
from app.questlog_web import views_soulslike

ROOT = Path(__file__).parent


class IntelligenceGameSupportTests(SimpleTestCase):
    def test_every_supported_game_opens_compare_and_others_do_not(self):
        for scope, (label, game, mode) in intelligence.INTELLIGENCE_GAMES.items():
            with self.subTest(scope=scope):
                row = {'game': game, 'game_mode': mode, 'ended_at': None}
                self.assertEqual(intelligence.intelligence_scope(game, mode), scope)
                self.assertEqual(intelligence._game_label(row), label)
                db = MagicMock()
                result = db.execute.return_value.mappings.return_value
                result.first.return_value = row
                result.all.return_value = []
                anchor, _ = intelligence.comparable_owned_runs(db, 1, 'token')
                self.assertEqual(anchor['game'], game)
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = {
            'game': 'ffxiv', 'game_mode': 'online', 'ended_at': None,
        }
        self.assertEqual(intelligence.comparable_owned_runs(db, 1, 't'), (None, []))
        self.assertIsNone(intelligence._load_run(db, 1, 't'))

    def test_wiki_builds_are_not_shown_as_empty_elden_ring_builds(self):
        build = intelligence._present_build_snapshot(
            None, {'vocation': 'thief'}, version=2, captured_at=100,
            game='dragons_dogma_2', fallback_name='Full Dark Arisen Playthrough',
        )
        self.assertEqual(build['name'], 'Full Dark Arisen Playthrough')
        self.assertEqual(build['rh1_name'], '')
        self.assertEqual(build['detail'], {})

    def test_requested_game_understands_old_and_new_links(self):
        for query, scope in (
            ({'game': 'dragons_dogma_2'}, 'dragons_dogma_2'),
            ({'game': 'elden_ring', 'game_mode': 'err'}, 'err'),
            ({'game_mode': 'vanilla'}, 'elden_ring'), ({'game': 'nope'}, ''), ({}, ''),
        ):
            request = RequestFactory().get('/', query)
            self.assertEqual(
                views_soulslike._requested_intelligence_scope(request), scope,
            )

    def test_boss_walls_page_renders_for_dragons_dogma(self):
        wall = {
            'identity': 'a', 'name': 'Cyclops', 'location': 'Vermund',
            'recorded_deaths': 1, 'observed_attempts': 1, 'revision_evidence': [],
            'severity_label': 'Learning the fight', 'confidence_label': 'Early signal',
        }
        analysis = {
            'run_name': 'Arisen', 'game': 'dragons_dogma_2', 'game_mode': 'vanilla',
            'conclusion': {'title': 'Learning', 'body': ''}, 'walls': [wall],
            'conquered': [], 'definitions': {},
        }
        request = RequestFactory().get('/')
        request.web_user = SimpleNamespace(id=1)
        request.session = {'web_user_id': 1}
        with patch.object(views_soulslike, 'get_db_session'), patch.object(
            views_soulslike, 'load_owned_boss_wall_analysis', return_value=analysis,
        ), patch.object(
            views_soulslike, '_linked_run_build_action', return_value=None,
        ), patch.object(views_soulslike, 'render') as render:
            views_soulslike.sl_boss_wall_intelligence.__wrapped__.__wrapped__(
                request, 'token',
            )
        context = render.call_args.args[2]
        self.assertEqual(context['intelligence_game_label'], "Dragon's Dogma 2")
        html = render_to_string('questlog_web/partials/sl_intelligence_nav.html', context)
        self.assertIn('/soulslike/intelligence/boss-walls/token/" class="is-current"', html)
        self.assertIn('/soulslike/intelligence/compare/token/', html)

    def test_journey_cards_link_to_boss_walls(self):
        card = (
            ROOT / 'questlog_web/templates/questlog_web/partials/sl_personal_run_card.html'
        ).read_text(encoding='utf-8')
        self.assertIn('/soulslike/intelligence/boss-walls/{{ run.token }}/', card)

    def test_missing_pages_use_the_questlog_page(self):
        html = render_to_string('404.html')
        self.assertIn('Nothing at this address', html)
        self.assertIn('href="/soulslike/runs/"', html)


class FFXIVNavigationTests(SimpleTestCase):
    def current(self, path):
        nav = build_ffxiv_nav(path)
        return (
            [tab['label'] for tab in nav['tabs'] if tab['is_current']],
            [tool['label'] for tool in nav['group_tools'] if tool['is_current']],
        )

    def test_pages_keep_their_place_in_the_navigation(self):
        for path, expected in (
            ('/ffxiv/', (['Overview'], [])),
            ('/ffxiv/tools/', (['All Tools'], [])),
            ('/ffxiv/tools/journeys/abc/', (['Journey'], [])),
            ('/ffxiv/collections/mounts/4/', (['Collections'], [])),
            ('/ffxiv/tools/resets/', (['Checklist'], [])),
            ('/ffxiv/tools/relics/', (['All Tools'], ['Relics'])),
            ('/ffxiv/collections/beastmaster_bestiary/', (['All Tools'], ['Bestiary'])),
            ('/ffxiv/quests/12/', (['All Tools'], ['Quests'])),
            ('/ffxiv/tools/job-guides/pld/', (['All Tools'], ['Job Guides'])),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.current(path), expected)
