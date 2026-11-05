import copy
import inspect
import json

from django.http import Http404
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.crimson_desert import quests, views, wiki_data
from app.crimson_desert.player_entities import entity_rows, entity_detail
from app.corvus_gateway.crimson_desert import crimson_desert_domain, crimson_desert_manifest
from app.corvus_gateway.views import _public_record


@override_settings(TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': ['app/crimson_desert/templates', 'app/questlog_web/templates'],
    'OPTIONS': {'loaders': [
        ('django.template.loaders.locmem.Loader', {'questlog_web/base_web.html': '{% block web_content %}{% endblock %}'}),
        'django.template.loaders.filesystem.Loader']}}])
class ReviewedQuestTests(SimpleTestCase):
    def render(self, row, category='quests'):
        return render_to_string('questlog_web/crimson_desert_quest_detail.html', {
            'item': row, 'database_category': category, 'database_section': {'label': category.title()}})

    def test_verified_artifacts_and_complete_reviewed_counts(self):
        receipt = json.loads((quests.ROOT / 'installation.json').read_text())
        self.assertEqual(receipt['artifacts_verified'], 9)
        self.assertFalse(receipt['consumer_code_executed'])
        self.assertEqual(receipt['baseline_manifest_sha256'], wiki_data.MANIFEST_SHA256)
        self.assertEqual(len(entity_rows('quests')), 91)
        self.assertEqual(len(entity_rows('activities')), 96)
        self.assertEqual(sum(r['objective_count'] for r in entity_rows('quests')), 1148)
        self.assertEqual(sum(r['objective_count'] for r in entity_rows('activities')), 1464)

    def test_hernand_detail_contains_objectives_branches_rewards_and_breadcrumbs(self):
        row = entity_detail('quests', '10011000')
        self.assertEqual(row['name'], 'Hernand in Chaos')
        self.assertEqual(row['group_name'], 'Golden Greed')
        self.assertEqual(row['objective_count'], 35)
        html = self.render(row)
        for text in ('SoulsLike Hub', 'Golden Greed', 'Objectives', 'Optional', 'Authored objective rewards',
                     'Linked next objectives', 'not a mandatory linear walkthrough', 'not added together',
                     '/soulslike/database/crimson-desert/quests/'):
            self.assertIn(text, html)
        for objective in row['objectives']:
            self.assertIn('id="'+objective['anchor']+'"', html)
        for forbidden in ('Source and acquisition evidence', 'base:missioninfo:', 'base:questinfo:',
                          'Quest giver</h2>', 'Start location</h2>', 'Walkthrough</h2>', 'Use in builder'):
            self.assertNotIn(forbidden, html)

    def test_every_detail_route_and_objective_anchor_resolves(self):
        for category in ('quests', 'activities'):
            for row in entity_rows(category):
                request = RequestFactory().get('/'); request.web_user = None
                response = inspect.unwrap(views.crimson_desert_item_detail)(request, category, row['id'])
                self.assertEqual(response.status_code, 200)
                anchors = {o['anchor'] for o in row['objectives']}
                for objective in row['objectives']:
                    if objective['parent_objective']:
                        self.assertIn(objective['parent_objective']['anchor'], anchors)
                    for link in objective['next_objectives']:
                        self.assertIn(link['anchor'], anchors)

    def test_search_matches_group_titles_and_activities_are_separate(self):
        self.assertTrue(entity_rows('quests', query='Golden Greed'))
        quests_ids = {r['quest_identity'] for r in entity_rows('quests')}
        activity_ids = {r['quest_identity'] for r in entity_rows('activities')}
        self.assertFalse(quests_ids & activity_ids)
        row = entity_rows('activities')[0]
        self.assertIsNone(entity_detail('quests', row['id']))
        request = RequestFactory().get('/'); request.web_user = None
        with self.assertRaises(Http404):
            inspect.unwrap(views.crimson_desert_item_detail)(request, 'quests', row['id'])
        request = RequestFactory().get('/', {'q': 'Golden Greed', 'package': 'all'}); request.web_user = None
        response = inspect.unwrap(views.crimson_desert_database)(request, 'quests')
        html = response.content.decode()
        self.assertIn('Hernand in Chaos', html)
        self.assertIn('35 objectives', html)
        self.assertIn('/crimson-desert/activities/', html)
        self.assertNotIn('Compare gear, review enhancement', html)

    def test_base_and_dlc_versions_are_not_merged_or_inferred(self):
        rows = entity_rows('quests', package='dlc/dlc_01')
        self.assertTrue(rows)
        self.assertTrue(all(r['id'].startswith('dlc_01-') for r in rows))
        mixed = next(row for row in rows if any(obj['id'].startswith('base:') for obj in row['objectives']))
        self.assertTrue(mixed['id'].startswith('dlc_01-'))
        self.assertIn('DLC-authored version', self.render(mixed))
        self.assertNotIn('DLC-only', self.render(mixed))

    def test_full_activity_graph_survives_generic_api_serialization(self):
        row = max(entity_rows('activities'), key=lambda r: r['objective_count'])
        self.assertGreater(row['objective_count'], 100)
        result = _public_record('crimson_desert', {**row, 'type': 'activities'})
        self.assertEqual(len(result['data']['objectives']), row['objective_count'])
        self.assertEqual(result['canonical_url'], row['database_url'])
        self.assertEqual(result['data']['journey_target'], row['journey_target'])
        self.assertFalse(crimson_desert_manifest()['player_quests']['player_completion_inferred'])

    def test_api_manifest_domains_and_pagination_follow_reviewed_feeds(self):
        manifest = crimson_desert_manifest()
        domains = {row['key']: row for row in manifest['domains']}
        self.assertEqual(domains['quests']['record_count'], 91)
        self.assertEqual(domains['activities']['record_count'], 96)
        response = crimson_desert_domain('quests', query='Hernand in Chaos', limit=1)
        self.assertEqual(response['quest_revision'], 'player-quests-r2')
        self.assertEqual(response['results'][0]['objective_count'], 35)
        self.assertEqual(len(response['results'][0]['objectives']), 35)

    def test_rewards_match_non_cheat_authored_evidence_without_aggregation(self):
        allowed = set()
        with (quests.ROOT / 'review/reward-evidence.jsonl').open() as stream:
            for line in stream:
                evidence = json.loads(line)
                if not evidence['excluded_cheat_or_blocked'] and not evidence['result_flags'].get('_isCheat'):
                    allowed.add((evidence['quest_id'], evidence['objective_id'], json.dumps(evidence['reward'], sort_keys=True)))
        for category in ('quests', 'activities'):
            for row in entity_rows(category):
                for objective in row['objectives']:
                    for reward in objective['rewards']:
                        self.assertIn((row['quest_identity'], objective['id'], json.dumps(reward, sort_keys=True)), allowed)
        self.assertEqual(sum(any(o['rewards'] for o in r['objectives']) for r in entity_rows('quests')), 75)

    def test_graph_validation_rejects_foreign_references_duplicates_and_parent_cycles(self):
        source = json.loads((quests.ROOT / 'site/quests.jsonl').read_text().splitlines()[0])
        for mode in ('foreign', 'duplicate', 'cycle'):
            row = copy.deepcopy(source)
            if mode == 'foreign':
                row['objectives'][0]['next_objectives'].append({'id': 'base:missioninfo:99999999'})
            elif mode == 'duplicate':
                row['objectives'][1]['id'] = row['objectives'][0]['id']
            else:
                row['objectives'][0]['parent_objective_id'] = row['objectives'][1]['id']
                row['objectives'][1]['parent_objective_id'] = row['objectives'][0]['id']
            with self.assertRaises(ValueError):
                quests.validate_rows([row])

    def test_literal_quest_objective_and_reward_text_is_escaped(self):
        row = copy.deepcopy(entity_detail('quests', '10011000'))
        row['name'] = '<script>alert(1)</script>'
        row['objectives'][0]['name'] = '<img src=x onerror=alert(1)>'
        html = self.render(row)
        self.assertNotIn('<script>alert(1)', html)
        self.assertNotIn('<img src=x', html)
        self.assertIn('&lt;script&gt;', html)

    def test_placeholder_quest_is_absent_from_list_detail_and_api(self):
        self.assertIsNone(entity_detail('quests', '1000373'))
        self.assertFalse(any(r['quest_identity'] == 'base:questinfo:1000373' for r in entity_rows('quests')))
        self.assertFalse(any(r['id'] == '1000373' for r in crimson_desert_domain('quests', limit=100)['results']))
        request = RequestFactory().get('/'); request.web_user = None
        with self.assertRaises(Http404):
            inspect.unwrap(views.crimson_desert_item_detail)(request, 'quests', '1000373')
        self.assertFalse(any(ref['category'] == 'quests' and ref['id'] == '1000373'
            for category in ('missions', 'stages', 'bosses') for row in entity_rows(category) for ref in row['relationships']))

    def test_reader_guard_protects_older_r1_feed_without_mutating_it(self):
        root = wiki_data.ROOT.parent / '3479-r11-player-quests-r1'
        for category, feed in quests.FEEDS.items():
            originals = [json.loads(line) for line in (root / feed).read_text().splitlines()]
            unchanged = copy.deepcopy(originals)
            guarded = [entry for row in originals if (entry := quests.player_entry(row)) is not None]
            self.assertEqual(len(guarded), 91 if category == 'quests' else 96)
            self.assertEqual(sum(row['objective_count'] for row in guarded), 1148 if category == 'quests' else 1464)
            self.assertEqual(originals, unchanged)
            quests.validate_rows(guarded)

    def test_punctuation_and_developer_names_are_not_player_titles(self):
        for name in ('???', '.', '…', '  ', '<b>???</b>', '&#63;&#63;', '？？？', 'TBD',
                     '[Unknown]', 'Quest_Epilogue_Abyss', 'Mission_Internal', 'LOC_0001'):
            self.assertFalse(quests.meaningful_name(name), name)
        for name in ('Hernand in Chaos', "What's Next?", '불꽃', 'A Memory Beyond Ashes'):
            self.assertTrue(quests.meaningful_name(name), name)
        for category in ('quests', 'activities'):
            for row in entity_rows(category):
                self.assertTrue(quests.meaningful_name(row['name']))
                self.assertTrue(all(quests.meaningful_name(obj['name']) for obj in row['objectives']))

    def test_filter_prunes_removed_objective_links_without_rewiring(self):
        source = json.loads((quests.ROOT / 'site/quests.jsonl').read_text().splitlines()[0])
        source = copy.deepcopy(source)
        removed = source['objectives'][0]['id']
        source['objectives'][0]['name'] = '.'
        source['initial_objective_id'] = removed
        source['objectives'][1]['parent_objective_id'] = removed
        source['objectives'][1]['next_objectives'].append({'id': removed, 'conditional': True, 'has_authored_delay': False})
        filtered = quests.player_entry(source)
        self.assertIsNone(filtered['initial_objective_id'])
        self.assertEqual(filtered['objective_count'], len(source['objectives'])-1)
        self.assertFalse(any(obj['id'] == removed or obj['parent_objective_id'] == removed
            or any(link['id'] == removed for link in obj['next_objectives']) for obj in filtered['objectives']))
        quests.validate_rows([filtered])

    def test_false_count_flag_is_honored_and_empty_counts_are_not_displayed(self):
        empty = next(r for r in entity_rows('quests') if not r['show_objective_count'])
        html = self.render(empty)
        self.assertNotIn('0 objectives', html)
        self.assertIn('Objectives', html)
        self.assertIn('No reviewed objectives', html)
        nonempty = copy.deepcopy(entity_detail('quests', '10011000'))
        nonempty['show_objective_count'] = False
        html = self.render(nonempty)
        self.assertNotIn('35 objectives', html)
        self.assertIn(nonempty['objectives'][0]['anchor'], html)
        request = RequestFactory().get('/', {'q': empty['name'], 'package': empty['package']}); request.web_user = None
        response = inspect.unwrap(views.crimson_desert_database)(request, 'quests')
        self.assertNotIn('0 objectives', response.content.decode())
