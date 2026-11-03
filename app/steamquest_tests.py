import inspect
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.questlog_web import views_pages
from app.questlog_web.management.commands import sync_steam_tags


class SteamQuestRegressionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_interaction_endpoint_accepts_only_known_events(self):
        view = inspect.unwrap(views_pages.api_steamquest_interaction)
        request = self.factory.post(
            '/api/steamquest/interaction/',
            data=json.dumps({'event': 'result_accepted', 'context': 'playing'}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(id=17)
        with patch('app.pageview_middleware.record_product_interaction') as record:
            response = view(request)
        self.assertEqual(response.status_code, 200)
        record.assert_called_once_with(
            'result_accepted', user_id=17, context='playing', source='steamquest'
        )

        bad_request = self.factory.post(
            '/api/steamquest/interaction/',
            data=json.dumps({'event': 'arbitrary_event', 'context': 'playing'}),
            content_type='application/json',
        )
        bad_request.web_user = request.web_user
        self.assertEqual(view(bad_request).status_code, 400)

    def test_game_detail_exposes_local_and_remote_multiplayer(self):
        view = inspect.unwrap(views_pages.api_steamquest_game_detail)
        request = self.factory.get('/api/steamquest/game/42/')
        request.web_user = None
        app_details = Mock()
        app_details.json.return_value = {
            '42': {
                'data': {
                    'name': 'Shared Screen Game',
                    'categories': [{'id': 39}, {'id': 44}],
                }
            }
        }
        reviews = Mock()
        reviews.json.return_value = {'query_summary': {}}
        with patch('django.core.cache.cache.get', return_value=None), \
                patch('django.core.cache.cache.set'), \
                patch('requests.get', side_effect=[app_details, reviews]):
            response = view(request, 42)
        payload = json.loads(response.content)
        self.assertTrue(payload['has_multiplayer'])
        self.assertTrue(payload['has_co_op'])
        self.assertTrue(payload['has_local_multiplayer'])
        self.assertTrue(payload['has_remote_play'])

    def test_routes_and_compact_product_name_are_present(self):
        self.assertEqual(
            reverse('questlog_web_steamquest'),
            '/steamquest/',
        )
        self.assertEqual(
            reverse('api_steamquest_interaction'),
            '/api/steamquest/interaction/',
        )
        with open(
            'app/discovery_library/templates/questlog_web/steamquest.html',
            encoding='utf-8',
        ) as template_file:
            template = template_file.read()
        self.assertIn('What should I play?', template)
        self.assertIn("saveSteamQuestPick('playing')", template)
        self.assertIn("saveSteamQuestPick('backlog')", template)
        with open(
            'app/questlog_web/templates/questlog_web/base_web.html',
            encoding='utf-8',
        ) as base_file:
            base_template = base_file.read()
        self.assertIn('id="ql-global-wiki-search"', base_template)
        self.assertNotIn('id="ql-global-game-search"', base_template)
        self.assertIn('current context, global wiki search', base_template)
        self.assertIn('width: 100vw;', base_template)
        self.assertIn('Pick a Steam Game', base_template)
        self.assertIn('View My Games', base_template)
        self.assertNotIn('>What Should I Play?</a>', base_template)
        self.assertNotIn('aria-label="QuestLog shortcuts"', base_template)
        with open(
            'app/questlog_web/templates/questlog_web/partials/member_home.html',
            encoding='utf-8',
        ) as home_file:
            member_home = home_file.read()
        self.assertIn("data-library-url=\"{% url 'api_steamquest_library' %}\"", member_home)
        self.assertIn('My Games', member_home)

    def test_tag_command_reads_current_steam_contract(self):
        user = SimpleNamespace(steam_id='76561198000000000')
        db = Mock()
        db.query.return_value.filter.return_value.all.return_value = [user]
        db.execute.return_value = []
        session = Mock()
        session.__enter__ = Mock(return_value=db)
        session.__exit__ = Mock(return_value=False)
        command = sync_steam_tags.Command()
        with patch.object(sync_steam_tags, 'get_db_session', return_value=session), \
                patch(
                    'app.questlog_web.steam_auth.get_steam_owned_games',
                    return_value=[{'app_id': 42, 'name': 'Shared Screen Game'}],
                ), \
                patch.object(
                    sync_steam_tags, 'fetch_tags_from_steamspy', return_value=(42, None)
                ):
            command.handle(
                app_id=0, limit=0, workers=1, force=False,
            )
        db.query.assert_called_once()
