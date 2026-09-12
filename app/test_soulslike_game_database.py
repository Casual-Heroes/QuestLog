import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from django.http import Http404

from app.questlog_web.views_pages import (
    _boss_combat_profile,
    _boss_detail_payload,
    _boss_matchup_rows,
    _boss_combat_profiles,
    _err_builder_regulation,
    _equal_investment_upgrade,
    _regulation_weapon_ar,
    api_sl_boss_matchup,
    api_sl_boss_registry,
    api_sl_affinities,
    api_sl_err_fortunes,
    api_sl_weapon_rankings,
    api_sl_database_weapon_to_journey,
    soulslike_boss_detail,
    soulslike_database,
    soulslike_weapon_detail,
)
from app.questlog_web.soulslike_boss_catalog import (
    humanize_boss_tier,
    player_facing_boss,
)


class SoulslikeGameDatabaseTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_weapon_ar_uses_exact_reinforcement_and_curve_contract(self):
        regulation = {
            'aec': {'1': {'0': {'str': True}}},
            'curves': {'0': [0.0] * 20 + [0.5]},
            'reinforce': {
                '7': {
                    'max_level': 1,
                    'levels': [
                        {'attack': {'0': 1.0}, 'scaling': {'str': 1.0}},
                        {'attack': {'0': 2.0}, 'scaling': {'str': 1.5}},
                    ],
                },
            },
        }
        variant = {
            'aec_id': 1,
            'reinforce_type_id': 7,
            'max_upgrade': 1,
            'attack': {'0': 100},
            'scaling': {'str': 0.5},
            'requirements': {'str': 10},
        }
        result = _regulation_weapon_ar(
            regulation, variant, {'strength': 20}, 'elden_ring'
        )
        self.assertEqual(result['ar'], 275)
        self.assertEqual(result['breakdown'], {'0': 275})
        self.assertTrue(result['requirements_met'])

    def test_unmet_requirement_uses_game_specific_sheet_penalty(self):
        regulation = {
            'aec': {'1': {'0': {'str': True}}},
            'curves': {'0': [0.0] * 150},
            'reinforce': {'7': {'attack': {'0': 1.0}, 'scaling': {}}},
        }
        variant = {
            'aec_id': 1,
            'reinforce_type_id': 7,
            'attack': {'0': 100},
            'scaling': {'str': 1.0},
            'requirements': {'str': 20},
        }
        vanilla = _regulation_weapon_ar(
            regulation, variant, {'strength': 10}, 'elden_ring'
        )
        reforged = _regulation_weapon_ar(
            regulation, variant, {'strength': 10}, 'err'
        )
        self.assertEqual(vanilla['ar'], 60)
        self.assertEqual(reforged['ar'], 50)
        self.assertFalse(reforged['requirements_met'])

    def test_equal_investment_maps_ordinary_and_special_upgrade_tracks(self):
        self.assertEqual(_equal_investment_upgrade(20, 25, 25), 20)
        self.assertEqual(_equal_investment_upgrade(20, 25, 10), 8)
        self.assertEqual(_equal_investment_upgrade(8, 10, 25), 20)
        self.assertEqual(_equal_investment_upgrade(10, 10, 25), 25)

    def test_weapon_rankings_support_equal_investment_and_one_affinity(self):
        response = api_sl_weapon_rankings(self.factory.get(
            '/api/soulslike/weapons/rankings/', {
                'game': 'err', 'strength': 34, 'dexterity': 20,
                'intelligence': 20, 'faith': 20, 'arcane': 27,
                'upgrade_scope': 'equal', 'reference_upgrade': 20,
                'reference_max_upgrade': 25, 'affinity': 'Sacred',
            },
        ))
        body = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['upgrade_scope'], 'equal')
        self.assertEqual(body['reference_upgrade'], 20)
        self.assertTrue(body['rankings'])
        self.assertTrue(all(
            row['affinity'] == 'Sacred' for row in body['rankings']
        ))
        self.assertTrue(all(
            row['upgrade_level'] == _equal_investment_upgrade(
                20, 25, row['max_upgrade'],
            ) for row in body['rankings']
        ))

    def test_equal_investment_requires_an_equipped_upgrade_track(self):
        response = api_sl_weapon_rankings(self.factory.get(
            '/api/soulslike/weapons/rankings/', {
                'game': 'elden_ring', 'upgrade_scope': 'equal',
            },
        ))
        self.assertEqual(response.status_code, 400)
        self.assertIn('equipped weapon', json.loads(response.content)['error'])

    def test_ranking_endpoint_rejects_unknown_game(self):
        response = api_sl_weapon_rankings(
            self.factory.get('/api/soulslike/weapons/rankings/', {'game': 'x'})
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json.loads(response.content)['error'], 'Unsupported game')

    def test_ranking_endpoint_is_versioned_and_private_cached(self):
        response = api_sl_weapon_rankings(self.factory.get(
            '/api/soulslike/weapons/rankings/',
            {'game': 'err', 'strength': 34, 'dexterity': 14},
        ))
        body = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['regulation_version'], '2.3.3.2')
        self.assertGreater(len(body['rankings']), 500)
        self.assertEqual(body['upgrade_scope'], 'maximum')
        self.assertEqual(response['Cache-Control'], 'private, max-age=60')
        first_unmet = next(
            (index for index, item in enumerate(body['rankings'])
             if not item['requirements_met']),
            len(body['rankings']),
        )
        self.assertTrue(all(
            item['requirements_met'] for item in body['rankings'][:first_unmet]
        ))

    def test_weapon_rankings_can_lock_one_affinity_and_show_its_ar_split(self):
        response = api_sl_weapon_rankings(self.factory.get(
            '/api/soulslike/weapons/rankings/', {
                'game': 'err', 'strength': 34, 'dexterity': 14,
                'intelligence': 20, 'faith': 21, 'arcane': 27,
                'affinity': 'Fell',
            },
        ))
        body = json.loads(response.content)
        self.assertEqual(body['affinity_scope'], 'Fell')
        self.assertEqual(body['regulation_version'], '2.3.3.2')
        self.assertTrue(body['rankings'])
        self.assertTrue(all(
            row['affinity'] == 'Fell' for row in body['rankings']
        ))
        greatsword = next(
            row for row in body['rankings'] if row['name'] == 'Greatsword'
        )
        self.assertEqual(
            greatsword['ar'], sum(greatsword['breakdown'].values())
        )
        self.assertEqual(
            greatsword['difference_from_standard'],
            greatsword['ar'] - greatsword['standard_ar'],
        )

    def test_affinity_index_is_versioned_per_game(self):
        vanilla = json.loads(api_sl_affinities(self.factory.get(
            '/api/soulslike/affinities/', {'game': 'elden_ring'},
        )).content)
        reforged = json.loads(api_sl_affinities(self.factory.get(
            '/api/soulslike/affinities/', {'game': 'err'},
        )).content)
        self.assertEqual(vanilla['regulation_version'], '1.17')
        self.assertEqual(reforged['regulation_version'], '2.3.3.2')
        self.assertIn('Heavy', {row['name'] for row in vanilla['affinities']})
        self.assertNotIn(
            'Fell', {row['name'] for row in vanilla['affinities']}
        )
        self.assertIn('Fell', {row['name'] for row in reforged['affinities']})

    def test_database_defaults_to_a_server_rendered_overview(self):
        request = self.factory.get('/soulslike/database/', {'game': 'err'})
        request.web_user = False
        request.session = {}
        response = soulslike_database(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Elden Ring Reforged Database')
        self.assertContains(response, 'What are you trying to improve?')
        self.assertContains(response, '>529<', html=False)
        self.assertContains(response, 'Find')
        self.assertContains(response, 'Compare')
        self.assertContains(response, 'QuestLog ties every published dataset')
        self.assertNotContains(
            response,
            "Data is read from each game&#x27;s own files",
        )
        self.assertNotContains(response, 'Reading Elden Ring Reforged data')

    def test_err_fortunes_are_visible_in_database_navigation(self):
        request = self.factory.get('/soulslike/database/', {'game': 'err'})
        request.web_user = False
        request.session = {}
        response = soulslike_database(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '>Fortunes<', html=False)
        self.assertContains(
            response,
            '/soulslike/database/elden-ring-reforged/?category=fortunes',
        )
        self.assertContains(
            response,
            'class="flex flex-wrap gap-2 pb-2"',
            html=False,
        )

    @patch('app.questlog_web.views_pages.get_db_session')
    def test_err_fortunes_separate_major_and_minor_slot_rules(self, session):
        db = MagicMock()
        session.return_value.__enter__.return_value = db
        db.execute.return_value.fetchall.return_value = [
            (1, 'Bold', 'basic', '', '["x1.05 Max HP"]',
             '["x0.94 Max FP"]', '', '', None),
            (2, 'Heretic', 'common', '', '["x1.05 Status Buildup"]',
             '["-3 Vigor"]', '', '', 'In status: +30 Stamina Regen'),
        ]
        body = json.loads(api_sl_err_fortunes(
            self.factory.get('/api/soulslike/err/fortunes/')
        ).content)
        fortunes = {row['name']: row for row in body['fortunes']}
        self.assertFalse(fortunes['Bold']['available_as_minor'])
        self.assertTrue(fortunes['Heretic']['available_as_minor'])
        self.assertEqual(fortunes['Heretic']['minor_drawbacks'], [])
        self.assertIn(
            'do not carry over', body['fortune_slot_rules']['minor']
        )

        request = self.factory.get(
            '/soulslike/database/elden-ring-reforged/',
            {'category': 'fortunes'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(
            request, game_slug='elden-ring-reforged'
        )
        self.assertContains(response, 'Equipped as Major')
        self.assertContains(response, 'Equipped as Minor')
        self.assertContains(response, 'No drawbacks')
        self.assertContains(response, 'cannot be equipped as Minor')

    def test_vanilla_database_exposes_affinities_and_weapon_controls(self):
        overview = self.factory.get(
            '/soulslike/database/elden-ring/', {'category': 'overview'}
        )
        overview.web_user = False
        overview.session = {}
        overview_response = soulslike_database(
            overview, game_slug='elden-ring'
        )
        self.assertContains(overview_response, '>Affinities<', html=False)
        self.assertContains(
            overview_response,
            '/soulslike/database/elden-ring/?category=affinities',
        )

        weapons = self.factory.get(
            '/soulslike/database/elden-ring/', {'category': 'weapons'}
        )
        weapons.web_user = False
        weapons.session = {}
        weapon_response = soulslike_database(weapons, game_slug='elden-ring')
        self.assertContains(weapon_response, 'Affinity calculator')
        self.assertContains(weapon_response, 'Combined AR')
        self.assertContains(weapon_response, 'Damage profile')
        self.assertContains(weapon_response, 'Single damage type')
        self.assertContains(weapon_response, 'Split damage')
        self.assertNotContains(weapon_response, 'Damage split')
        self.assertContains(weapon_response, 'Change vs Standard')

    def test_database_accent_is_bound_to_game_across_categories(self):
        themes = {
            'elden-ring': ('elden_ring', '245,158,11'),
            'elden-ring-reforged': ('err', '139,92,246'),
            'no-rest-for-the-wicked': ('nrftw', '244,63,94'),
            'mortal-shell-2': ('mortal_shell_2', '239,68,68'),
            'remnant-2': ('remnant_2', '185,28,28'),
        }
        for slug, (game, accent_rgb) in themes.items():
            with self.subTest(game=game):
                request = self.factory.get(
                    f'/soulslike/database/{slug}/',
                    {'category': 'affinities'},
                )
                request.web_user = False
                request.session = {}
                response = soulslike_database(request, game_slug=slug)
                self.assertContains(response, f'data-game="{game}"')
                self.assertContains(
                    response,
                    f'.gdb-shell[data-game="{game}"] '
                    f'{{ --gdb-accent-rgb:{accent_rgb};',
                    html=False,
                )
                self.assertContains(
                    response,
                    'border-color:var(--gdb-accent); '
                    'background:rgba(var(--gdb-accent-rgb),.12);',
                    html=False,
                )

        for category in ('overview', 'weapons', 'affinities', 'bosses'):
            with self.subTest(category=category):
                request = self.factory.get(
                    '/soulslike/database/elden-ring/',
                    {'category': category},
                )
                request.web_user = False
                request.session = {}
                response = soulslike_database(
                    request, game_slug='elden-ring'
                )
                self.assertContains(response, 'data-game="elden_ring"')
                self.assertNotContains(
                    response,
                    '.gdb-tab[aria-current="page"] '
                    '{ border-color:#22d3ee;',
                    html=False,
                )

    def test_canonical_nrftw_database_slug_ignores_conflicting_query_game(self):
        request = self.factory.get(
            '/soulslike/database/no-rest-for-the-wicked/',
            {'game': 'elden_ring'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(
            request, game_slug='no-rest-for-the-wicked'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No Rest for the Wicked Database')
        self.assertContains(response, '/soulslike/database/?game=nrftw')

    def test_err_patch_changes_are_source_backed(self):
        request = self.factory.get(
            '/soulslike/database/elden-ring-reforged/',
            {'category': 'patches'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(
            request, game_slug='elden-ring-reforged'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '2.3.3.2 compared with 2.3.2.2')
        self.assertContains(response, 'Lazuli Glintstone Sword')
        self.assertContains(response, 'Three new inventory-item definitions')
        self.assertContains(response, 'Twenty gameplay-effect definitions')
        for internal_term in ('SpEffect', 'FMG', 'AEC', 'Rows 900460'):
            self.assertNotContains(response, internal_term)

    def test_vanilla_patch_notes_explain_calculator_change_without_row_jargon(self):
        request = self.factory.get(
            '/soulslike/database/elden-ring/',
            {'category': 'patches'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(request, game_slug='elden-ring')
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'updated rules for converting character attributes into physical '
            'and magic attack power',
        )
        self.assertContains(
            response,
            'Both supplied copies of the Elden Ring 1.17 game data were checked',
        )
        self.assertNotContains(response, 'AEC row 20010800')
        self.assertNotContains(response, 'raw 1.17 archive')

    def test_ms2_patch_page_does_not_invent_a_comparison(self):
        request = self.factory.get(
            '/soulslike/database/mortal-shell-2/',
            {'category': 'patches'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(request, game_slug='mortal-shell-2')
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'A second game version is needed for patch notes.',
        )
        self.assertNotContains(response, '/soulslike/mortal-shell-2/data/')
        self.assertNotContains(response, 'Database Status')

    def test_database_catalogs_include_accessible_pagination(self):
        request = self.factory.get(
            '/soulslike/database/elden-ring/',
            {'category': 'weapons', 'page': '2', 'per_page': '25'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(request, game_slug='elden-ring')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="database-pagination"')
        self.assertContains(response, 'id="database-page-size"')
        self.assertContains(response, 'aria-label="Database result pages"')
        self.assertContains(response, 'data-page=')
        self.assertNotContains(response, 'Showing the first')
        self.assertNotContains(response, 'const cap = 150')

    def test_database_quick_and_detailed_views_have_distinct_player_data(self):
        request = self.factory.get(
            '/soulslike/database/elden-ring-reforged/',
            {'category': 'weapons', 'view': 'detailed'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(
            request, game_slug='elden-ring-reforged'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Quick view')
        self.assertContains(response, 'Detailed stats')
        self.assertContains(response, 'Core values for fast comparison.')
        self.assertContains(response, 'Complete player-facing stats')
        self.assertContains(response, "initialQuery.get('view') === 'detailed'")
        self.assertContains(response, "query.set('view', 'detailed')")
        self.assertContains(response, 'Valid affinities')
        self.assertContains(response, 'Reforged change')
        self.assertContains(response, 'All damage lanes')
        self.assertContains(response, 'Exact modifiers')
        self.assertNotContains(response, '>Simple</button>')
        self.assertNotContains(response, '>Full</button>')

    def test_database_switcher_includes_every_supported_game(self):
        request = self.factory.get(
            '/soulslike/database/', {'game': 'remnant_2'}
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(request)
        self.assertEqual(response.status_code, 200)
        for label in (
            'Elden Ring', 'Elden Ring Reforged',
            'No Rest for the Wicked', 'Mortal Shell II', 'Remnant 2',
        ):
            self.assertContains(response, label)
        self.assertContains(response, 'id="database-game-switcher"')
        self.assertContains(response, "addEventListener('change'")
        self.assertContains(response, 'requestSubmit()')
        self.assertNotContains(response, '>Open</button>')
        self.assertContains(response, 'Awaiting authoritative scan')

    @patch(
        'app.questlog_web.views_nrftw.nrftw_database_overview_data',
        return_value={
            'nrftw_release_summary': {'items': 1},
            'nrftw_category_counts': [],
            'nrftw_featured_items': [],
        },
    )
    def test_nrftw_database_keeps_core_categories_inside_shared_database(
        self, _overview_data,
    ):
        request = self.factory.get('/soulslike/database/', {'game': 'nrftw'})
        request.web_user = False
        request.session = {}
        response = soulslike_database(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No Rest for the Wicked Database')
        self.assertContains(
            response,
            '/soulslike/database/?game=nrftw&amp;category=weapons',
        )
        self.assertContains(
            response,
            '/soulslike/database/?game=nrftw&amp;category=bosses',
        )
        self.assertNotContains(response, '/soulslike/nrftw/weapons/')
        self.assertNotContains(response, '/soulslike/nrftw/world/')
        self.assertContains(
            response,
            '/soulslike/database/?game=nrftw&amp;category=world',
        )
        self.assertContains(response, 'Browse by type')
        self.assertContains(response, 'A look across the item types.')
        self.assertNotContains(response, 'category=data')
        self.assertNotContains(response, 'Data Sources')

    def test_nrftw_catalog_pages_keep_their_design_inside_game_database(self):
        request = self.factory.get(
            '/soulslike/database/', {'game': 'nrftw', 'category': 'weapons'}
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'weapons from the active game-data release')
        self.assertContains(response, 'Damage +30')
        self.assertContains(response, 'name="game" value="nrftw"')
        self.assertContains(response, 'name="category" value="weapons"')
        self.assertNotContains(response, '/soulslike/nrftw/weapons/')
        self.assertContains(response, 'No Rest for the Wicked Database')
        self.assertContains(
            response,
            'No Rest for the Wicked database categories',
        )
        self.assertContains(response, 'id="database-game-switcher"')
        self.assertContains(response, 'id="database-game-select"')
        self.assertContains(response, 'Elden Ring Reforged')
        self.assertContains(response, 'Mortal Shell II')
        self.assertContains(response, 'Remnant 2')
        self.assertContains(response, "addEventListener('change'")
        self.assertNotContains(response, '>Open</button>')
        self.assertNotContains(response, 'NRFTW Database</a>')

    def test_err_database_includes_reforged_specific_systems(self):
        request = self.factory.get(
            '/soulslike/database/elden-ring-reforged/'
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(
            request, game_slug='elden-ring-reforged'
        )
        self.assertEqual(response.status_code, 200)
        for label in (
            'Affinities', 'Enkindling', 'Fortunes', 'Curios', 'Runeforging',
        ):
            self.assertContains(response, label)

    def test_boss_database_explains_combat_values(self):
        request = self.factory.get(
            '/soulslike/database/', {'game': 'err', 'category': 'bosses'}
        )
        request.web_user = False
        request.session = {}
        response = soulslike_database(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'HP / stance')
        self.assertContains(response, 'Lower damage reduction')
        self.assertContains(response, 'Lower base buildup thresholds')
        self.assertContains(response, 'Detailed stats unavailable')
        self.assertNotContains(response, 'NpcParam')

    @patch('app.questlog_web.views_pages._soulslike_boss_combat')
    def test_boss_combat_profiles_require_exact_regulation_version(self, loader):
        loader.return_value = {'games': {'err': {
            'regulation_version': '2.3.3.2',
            'source': 'ERR regulation export',
            'bosses': {
                'morgott': {
                    'name': 'Morgott, the Omen King',
                    'hp': 12345,
                    'stance': 80,
                    'damage_negation': {'fire': 20},
                    'status_resistance': {'bleed': 316},
                },
            },
        }}}
        bosses, metadata = _boss_combat_profiles('elden_ring', 'err', [{
            'key': 'morgott', 'name': 'Morgott, the Omen King',
            'region': 'Altus Plateau', 'location': 'Leyndell', 'tier': 'Legend',
        }])
        self.assertTrue(bosses[0]['combat_verified'])
        self.assertEqual(bosses[0]['combat']['hp'], 12345)
        self.assertEqual(metadata['status'], 'verified')
        self.assertEqual(metadata['coverage'], 1)

        loader.return_value['games']['err']['regulation_version'] = '2.2.9.5'
        bosses, metadata = _boss_combat_profiles(
            'elden_ring', 'err', [{'key': 'morgott', 'name': 'Morgott, the Omen King'}]
        )
        self.assertFalse(bosses[0]['combat_verified'])
        self.assertIsNone(bosses[0]['combat'])
        self.assertEqual(metadata['status'], 'version_mismatch')

    def test_current_err_morgott_profile_is_version_pinned_npcparam_data(self):
        bosses, metadata = _boss_combat_profiles('elden_ring', 'err', [{
            'key': 'Morgott, the Omen King (Leyndell, Royal Capital)',
            'name': 'Morgott, the Omen King',
        }])
        combat = bosses[0]['combat']
        self.assertEqual(metadata['regulation_version'], '2.3.3.2')
        self.assertEqual(combat['npc_param_id'], 21300534)
        self.assertEqual(combat['hp_kind'], 'npc_base')
        self.assertEqual(combat['hp'], 5981)
        self.assertEqual(combat['stance'], 105.0)
        self.assertFalse(combat['status_resistance']['madness']['immune'])
        self.assertEqual(
            combat['status_resistance']['madness']['base_threshold'], 810,
        )

    def test_senessax_uses_the_corrected_stable_npc_identity_in_both_games(self):
        legacy_key = (
            'Aging Untethered Ancient Dragon (Shadow of the Erdtree)'
        )
        vanilla = _boss_combat_profile('elden_ring', 'vanilla', legacy_key)
        reforged = _boss_combat_profile('elden_ring', 'err', legacy_key)
        self.assertEqual(vanilla['name'], 'Ancient Dragon Senessax')
        self.assertEqual(reforged['name'], 'Ancient Dragon Senessax')
        self.assertEqual(vanilla['npc_param_id'], 53701185)
        self.assertEqual(reforged['npc_param_id'], 53701185)
        self.assertEqual(vanilla['hp'], 3128)
        self.assertEqual(reforged['hp'], 6552)
        self.assertEqual(reforged['damage_negation']['pierce'], -15.0)

    def test_boss_labels_hide_internal_tokens_and_preserve_stable_keys(self):
        legacy_key = (
            'Aging Untethered Ancient Dragon (Shadow of the Erdtree)'
        )
        boss = player_facing_boss({
            'key': legacy_key,
            'name': 'Aging Untethered Ancient Dragon',
            'location': 'Shadow of the Erdtree',
            'region': 'Shadow of the Erdtree',
            'tier': 'NAME_GREAT_ENEMY',
        })
        self.assertEqual(boss['key'], legacy_key)
        self.assertEqual(boss['name'], 'Ancient Dragon Senessax')
        self.assertEqual(boss['location'], 'Jagged Peak')
        self.assertEqual(boss['tier'], 'legend')
        self.assertEqual(boss['tier_label'], 'Legend')
        self.assertEqual(humanize_boss_tier('NAME_GREAT_ENEMY'), 'Great Enemy')
        self.assertEqual(humanize_boss_tier('enemy'), 'Boss encounter')

    def test_every_er_and_err_boss_has_a_version_pinned_combat_profile(self):
        for game, expected in (('elden_ring', 236), ('err', 251)):
            path = (
                'app/questlog_web/data/soulslike_boss_combat_v1.json'
            )
            with open(path, encoding='utf-8') as source:
                game_data = json.load(source)['games'][game]
            self.assertEqual(len(game_data['bosses']), expected)
            self.assertEqual(game_data['coverage']['profiles'], expected)
            self.assertEqual(game_data['coverage']['unresolved'], 0)
            self.assertEqual(game_data['unresolved'], [])

    def test_boss_matchup_applies_elemental_negation_to_verified_sheet_ar(self):
        combat = {
            'damage_negation': {
                'physical': 50,
                'magic': 0,
                'fire': -20,
                'lightning': 25,
                'holy': 40,
            },
        }
        rows, equipped = _boss_matchup_rows(
            'err', combat,
            {
                'vigor': 45, 'mind': 20, 'endurance': 30,
                'strength': 34, 'dexterity': 14,
                'intelligence': 20, 'faith': 21, 'arcane': 27,
            },
            ['Flamelost Greatblades'],
        )
        self.assertGreater(len(rows), 250)
        self.assertTrue(all(row['negation_adjusted_ar'] >= 0 for row in rows))
        self.assertEqual(equipped[0]['name'], 'Flamelost Greatblades')
        claymore = next(row for row in rows if row['name'] == 'Claymore')
        self.assertGreater(claymore['affinities_tested'], 1)
        self.assertEqual(
            claymore['affinity_options'][0]['affinity'],
            claymore['affinity'],
        )
        fire = next(
            part for part in equipped[0]['breakdown']
            if part['type'] == 'fire'
        )
        self.assertEqual(
            fire['after_negation'], int(fire['sheet_ar'] * 1.2)
        )

    def test_negative_damage_cut_is_presented_as_a_weakness_multiplier(self):
        payload = _boss_detail_payload(
            'err', 'Royal Revenant (Kingsrealm Ruins)',
            {
                'vigor': 10, 'mind': 10, 'endurance': 10,
                'strength': 10, 'dexterity': 10, 'intelligence': 10,
                'faith': 10, 'arcane': 10,
            },
            include_affinity_details=False,
        )
        lightning = next(
            row for row in payload['damage_rows']
            if row['key'] == 'lightning'
        )
        standard = next(
            row for row in payload['damage_rows']
            if row['key'] == 'physical'
        )
        self.assertEqual(lightning['negation'], -15)
        self.assertEqual(lightning['response_label'], '15% weakness')
        self.assertEqual(lightning['multiplier_label'], '1.15×')
        self.assertEqual(standard['label'], 'Standard physical')
        self.assertEqual(standard['response_label'], 'Neutral')
        self.assertEqual(standard['multiplier_label'], '1.00×')
        self.assertTrue(payload['worst_damage_tied'])
        self.assertEqual(
            payload['worst_damage_label'],
            'Fire + Holy + Standard physical',
        )

    def test_hand_ballista_uses_exact_err_base_and_reinforcement_contract(self):
        regulation = _err_builder_regulation()
        variant = regulation['weapons']['Hand Ballista']['Standard']
        self.assertEqual(variant['attack']['0'], 162)
        self.assertEqual(variant['reinforce_type_id'], 13100)
        self.assertEqual(variant['max_upgrade'], 25)
        self.assertEqual(variant['weapon_role'], 'ranged')

        result = _regulation_weapon_ar(
            regulation,
            variant,
            {
                'vigor': 42, 'mind': 20, 'endurance': 30,
                'strength': 34, 'dexterity': 20,
                'intelligence': 20, 'faith': 20, 'arcane': 27,
            },
            'err',
        )
        self.assertEqual(result['ar'], 810)
        self.assertEqual(result['breakdown'], {'0': 810})

    def test_boss_matchup_keeps_ranged_weapons_out_of_melee_results(self):
        combat = _boss_combat_profile(
            'elden_ring', 'err', 'Magma Wyrm (Gael Tunnel)',
        )
        stats = {
            'vigor': 42, 'mind': 20, 'endurance': 30,
            'strength': 34, 'dexterity': 20,
            'intelligence': 20, 'faith': 20, 'arcane': 27,
        }
        melee, _equipped = _boss_matchup_rows(
            'err', combat, stats, weapon_scope='melee',
        )
        ranged, _equipped = _boss_matchup_rows(
            'err', combat, stats, weapon_scope='ranged',
        )
        self.assertNotIn('Hand Ballista', {row['name'] for row in melee})
        self.assertIn('Hand Ballista', {row['name'] for row in ranged})
        self.assertTrue(all(row['weapon_role'] == 'melee' for row in melee))
        self.assertTrue(all(row['weapon_role'] == 'ranged' for row in ranged))

    def test_boss_matchup_exposes_every_affinity_and_can_lock_one(self):
        combat = _boss_combat_profile(
            'elden_ring', 'err', 'Magma Wyrm (Gael Tunnel)',
        )
        stats = {
            'vigor': 38, 'mind': 24, 'endurance': 25,
            'strength': 16, 'dexterity': 18,
            'intelligence': 12, 'faith': 35, 'arcane': 30,
        }
        best_rows, _equipped = _boss_matchup_rows(
            'err', combat, stats, weapon_scope='melee',
        )
        claymore = next(
            row for row in best_rows if row['name'] == 'Claymore'
        )
        options = {row['affinity']: row for row in claymore['affinity_options']}
        self.assertEqual(len(options), claymore['affinities_tested'])
        self.assertIn('Sacred', options)
        self.assertIn('Standard', options)
        self.assertIn('Fire', options)
        self.assertTrue(options[claymore['affinity']]['is_best'])
        self.assertTrue(options['Standard']['breakdown'])

        standard_rows, _equipped = _boss_matchup_rows(
            'err', combat, stats, weapon_scope='melee',
            affinity_scope='Standard',
        )
        self.assertTrue(standard_rows)
        self.assertTrue(all(
            row['affinity'] == 'Standard' for row in standard_rows
        ))
        standard_claymore = next(
            row for row in standard_rows if row['name'] == 'Claymore'
        )
        self.assertEqual(standard_claymore['best_affinity'], 'Sacred')
        self.assertFalse(standard_claymore['is_best_affinity'])

    def test_zero_negation_retains_full_unrounded_sheet_ar(self):
        combat = _boss_combat_profile(
            'elden_ring', 'err', 'Magma Wyrm (Gael Tunnel)',
        )
        rows, _equipped = _boss_matchup_rows(
            'err', combat,
            {
                'vigor': 38, 'mind': 24, 'endurance': 25,
                'strength': 16, 'dexterity': 18,
                'intelligence': 12, 'faith': 35, 'arcane': 30,
            },
        )
        claymore = next(row for row in rows if row['name'] == 'Claymore')
        self.assertEqual(claymore['affinity'], 'Sacred')
        self.assertEqual(claymore['negation_adjusted_ar'], claymore['sheet_ar'])
        self.assertEqual(claymore['retained_percent'], 100.0)

    def test_boss_detail_explains_verified_matchup_scope(self):
        key = 'Morgott, the Omen King (Leyndell, Royal Capital)'
        request = self.factory.get(
            '/soulslike/database/bosses/morgott/',
            {'game': 'err', 'strength': 34, 'faith': 21, 'arcane': 27},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_boss_detail(request, key)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Morgott, the Omen King')
        self.assertContains(response, 'Where damage gets through')
        self.assertContains(response, 'What can proc')
        self.assertContains(response, 'Best melee weapons for these attributes')
        self.assertContains(response, 'Compare in Build Planner')
        self.assertContains(response, 'boss=Morgott')
        self.assertContains(response, 'It is not expected hit damage')
        self.assertContains(response, 'Verified for game version 2.3.3.2')
        self.assertNotContains(response, 'NpcParam')
        self.assertContains(response, 'Weapon role')
        self.assertContains(response, 'Affinity')
        self.assertContains(response, 'Compare paths')
        self.assertContains(response, 'affinity paths')
        self.assertContains(response, 'Damage after negation')
        self.assertNotContains(response, 'Hand Ballista')
        self.assertContains(response, 'id="database-game-select"')
        self.assertContains(response, 'No Rest for the Wicked')
        self.assertNotContains(response, '>Open</button>')

    def test_boss_matchup_api_is_versioned_and_private_cached(self):
        response = api_sl_boss_matchup(self.factory.get(
            '/api/soulslike/boss-matchup/',
            {
                'game': 'err',
                'boss': 'Morgott, the Omen King (Leyndell, Royal Capital)',
                'strength': 34, 'dexterity': 14,
                'intelligence': 20, 'faith': 21, 'arcane': 27,
                'equipped': 'Flamelost Greatblades',
            },
        ))
        body = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['regulation_version'], '2.3.3.2')
        self.assertEqual(body['equipped'][0]['name'], 'Flamelost Greatblades')
        self.assertEqual(len(body['rankings']), 12)
        self.assertEqual(response['Cache-Control'], 'private, max-age=60')
        self.assertIn('before flat defence', body['score_scope'])

        ranged_response = api_sl_boss_matchup(self.factory.get(
            '/api/soulslike/boss-matchup/',
            {
                'game': 'err',
                'boss': 'Magma Wyrm (Gael Tunnel)',
                'strength': 34, 'dexterity': 20,
                'intelligence': 20, 'faith': 20, 'arcane': 27,
                'scope': 'ranged',
            },
        ))
        ranged_body = json.loads(ranged_response.content)
        self.assertEqual(ranged_response.status_code, 200)
        self.assertEqual(ranged_body['weapon_scope'], 'ranged')
        self.assertIn(
            'Hand Ballista', {row['name'] for row in ranged_body['rankings']},
        )

        standard_response = api_sl_boss_matchup(self.factory.get(
            '/api/soulslike/boss-matchup/',
            {
                'game': 'err',
                'boss': 'Magma Wyrm (Gael Tunnel)',
                'strength': 16, 'dexterity': 18,
                'intelligence': 12, 'faith': 35, 'arcane': 30,
                'scope': 'melee', 'affinity': 'Standard',
            },
        ))
        standard_body = json.loads(standard_response.content)
        self.assertEqual(standard_response.status_code, 200)
        self.assertEqual(standard_body['affinity_scope'], 'Standard')
        self.assertIn('Sacred', standard_body['affinity_choices'])
        magma_reads = {
            row['key']: row['rating']
            for row in standard_body['damage_rows']
        }
        self.assertEqual(magma_reads['holy'], 'Neutral · best lane (tied)')
        self.assertEqual(magma_reads['physical'], 'Neutral · best lane (tied)')
        self.assertEqual(magma_reads['magic'], 'Lightly absorbed')
        self.assertEqual(magma_reads['lightning'], 'Lightly absorbed')
        self.assertEqual(magma_reads['fire'], 'Reduced')
        self.assertTrue(all(
            row['affinity'] == 'Standard'
            for row in standard_body['rankings']
        ))

        invalid_response = api_sl_boss_matchup(self.factory.get(
            '/api/soulslike/boss-matchup/',
            {
                'game': 'err',
                'boss': 'Magma Wyrm (Gael Tunnel)',
                'scope': 'melee', 'affinity': 'Definitely Not Real',
            },
        ))
        self.assertEqual(invalid_response.status_code, 400)

        builder_response = api_sl_boss_matchup(self.factory.get(
            '/api/soulslike/boss-matchup/',
            {
                'game': 'err',
                'boss': 'Morgott, the Omen King (Leyndell, Royal Capital)',
                'strength': 34, 'dexterity': 14,
                'intelligence': 20, 'faith': 21, 'arcane': 27,
                'limit': 1000,
            },
        ))
        builder_body = json.loads(builder_response.content)
        self.assertEqual(builder_response.status_code, 200)
        self.assertGreater(len(builder_body['rankings']), 250)

    def test_boss_matchup_can_use_equal_upgrade_progress(self):
        response = api_sl_boss_matchup(self.factory.get(
            '/api/soulslike/boss-matchup/', {
                'game': 'err',
                'boss': 'Magma Wyrm (Gael Tunnel)',
                'strength': 34, 'dexterity': 20,
                'intelligence': 20, 'faith': 20, 'arcane': 27,
                'scope': 'melee', 'affinity': 'Sacred',
                'upgrade_scope': 'equal', 'reference_upgrade': 20,
                'reference_max_upgrade': 25,
            },
        ))
        body = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['upgrade_scope'], 'equal')
        self.assertTrue(body['rankings'])
        self.assertTrue(all(
            row['upgrade_level'] == _equal_investment_upgrade(
                20, 25, row['max_upgrade'],
            ) for row in body['rankings']
        ))
        self.assertIn('equal upgrade progress', body['score_scope'])

    @patch('app.questlog_web.views_pages.get_db_session')
    def test_err_boss_registry_has_a_distinct_public_data_identity(self, db_session):
        db_session.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = []
        response = api_sl_boss_registry(self.factory.get(
            '/api/soulslike/bosses/', {'game': 'err'},
        ))
        body = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body['game'], 'err')
        self.assertEqual(body['data_product'], 'err')
        self.assertEqual(body['mode'], 'err')
        self.assertEqual(body['combat_data']['regulation_version'], '2.3.3.2')

    @patch('app.questlog_web.views_pages.get_db_session')
    def test_boss_registry_presents_senessax_with_human_labels(self, db_session):
        legacy_key = (
            'Aging Untethered Ancient Dragon (Shadow of the Erdtree)'
        )
        db_session.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = [
            (
                legacy_key, 'Aging Untethered Ancient Dragon',
                'Shadow of the Erdtree', 'Shadow of the Erdtree',
                'great_enemy', 226,
            ),
        ]
        response = api_sl_boss_registry(self.factory.get(
            '/api/soulslike/bosses/', {'game': 'err'},
        ))
        body = json.loads(response.content)
        senessax = next(
            boss for boss in body['bosses'] if boss['key'] == legacy_key
        )
        self.assertEqual(senessax['name'], 'Ancient Dragon Senessax')
        self.assertEqual(senessax['location'], 'Jagged Peak')
        self.assertEqual(senessax['region'], 'Shadow of the Erdtree')
        self.assertEqual(senessax['tier_label'], 'Legend')
        self.assertTrue(senessax['combat_verified'])
        self.assertEqual(senessax['combat']['npc_param_id'], 53701185)

    def test_weapon_detail_uses_current_regulation_and_explicit_stats(self):
        request = self.factory.get(
            '/soulslike/database/weapons/Staff%20of%20the%20Guilty/',
            {'game': 'err', 'strength': 34, 'intelligence': 20,
             'faith': 21, 'arcane': 27},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_weapon_detail(request, 'Staff of the Guilty')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Verified regulation 2.3.3.2')
        self.assertContains(response, 'Weapon calculation')
        self.assertContains(response, 'Built-in Standard path · cannot be infused')
        self.assertContains(response, 'Conditional effects excluded')
        self.assertContains(response, 'id="database-game-select"')
        self.assertContains(response, 'Mortal Shell II')
        self.assertNotContains(response, '>Open</button>')

    def test_flamelost_greatblades_is_presented_as_fixed_not_frenzied(self):
        request = self.factory.get(
            '/soulslike/database/weapons/Flamelost%20Greatblades/',
            {'game': 'err', 'strength': 34, 'dexterity': 14,
             'intelligence': 20, 'faith': 20, 'arcane': 27},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_weapon_detail(request, 'Flamelost Greatblades')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Weapon calculation')
        self.assertContains(response, 'Built-in path · cannot be changed')
        self.assertContains(response, '>Standard</strong>')
        self.assertNotContains(response, '>Fixed weapon</strong>')
        self.assertNotContains(response, 'Regulation path: Standard')
        self.assertNotContains(response, '>Frenzied<')

    def test_infusible_weapon_still_presents_affinity_comparison(self):
        request = self.factory.get(
            '/soulslike/database/weapons/Greatsword/', {'game': 'err'},
        )
        request.web_user = False
        request.session = {}
        response = soulslike_weapon_detail(request, 'Greatsword')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Affinity comparison')
        self.assertContains(response, '>Frenzied<')

    def test_weapon_detail_rejects_unknown_weapon(self):
        request = self.factory.get(
            '/soulslike/database/weapons/Not%20A%20Weapon/',
            {'game': 'err'},
        )
        request.web_user = False
        request.session = {}
        with self.assertRaises(Http404):
            soulslike_weapon_detail(request, 'Not A Weapon')

    def test_journey_write_requires_authentication(self):
        request = self.factory.post(
            '/api/soulslike/database/builds/example/weapons/to-journey/',
            data=json.dumps({'weapon_name': 'Longsword'}),
            content_type='application/json',
            HTTP_ACCEPT='application/json',
        )
        request.session = {}
        response = api_sl_database_weapon_to_journey(request, 'example')
        self.assertEqual(response.status_code, 401)

    def test_journey_write_rejects_unknown_game_before_database_access(self):
        request = self.factory.post(
            '/api/soulslike/database/builds/example/weapons/to-journey/?game=x',
            data=json.dumps({'weapon_name': 'Longsword'}),
            content_type='application/json',
            HTTP_ACCEPT='application/json',
        )
        request.session = {'web_user_id': 7}
        request.user = SimpleNamespace(pk=7)
        user = SimpleNamespace(id=7, email_verified=True)
        with patch('app.questlog_web.helpers.get_web_user', return_value=user):
            response = api_sl_database_weapon_to_journey(request, 'example')
        self.assertEqual(response.status_code, 400)
