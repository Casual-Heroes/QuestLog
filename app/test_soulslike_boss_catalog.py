import json
from pathlib import Path

from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.soulslike_boss_catalog import (
    boss_profile_key_candidates,
    canonical_boss_key,
    find_supplemental_boss,
    supplemental_bosses,
)
from app.questlog_web.soulslike_database_release import (
    _SOULSLIKE_BOSS_COMBAT_PATH,
    _SOULSLIKE_BOSS_REGULATION_VERSIONS,
    _VANILLA_BUILDER_REGULATION_PATH,
    _boss_detail_payload,
    api_sl_boss_matchup,
    _public_boss_key,
    _soulslike_boss_combat,
    _soulslike_database_patch_history,
)


class SupplementalBossCatalogTests(SimpleTestCase):

    def test_cemetery_shade_encounters_use_distinct_canonical_keys(self):
        self.assertEqual(
            canonical_boss_key('Cemetery Shade (Liurnia of the Lakes)'),
            'Cemetery Shade (Black Knife Catacombs)',
        )
        self.assertEqual(
            canonical_boss_key('Cemetery Shade (Weeping Peninsula)'),
            'Cemetery Shade (Tombsward Catacombs)',
        )
        self.assertEqual(
            canonical_boss_key('Cemetery Shade (Caelid)'),
            'Cemetery Shade (Caelid Catacombs)',
        )
        self.assertEqual(len({
            canonical_boss_key('Cemetery Shade (Weeping Peninsula)'),
            canonical_boss_key('Cemetery Shade (Liurnia of the Lakes)'),
            canonical_boss_key('Cemetery Shade (Caelid)'),
        }), 3)

    def test_corrected_catalog_keys_retain_legacy_combat_profiles(self):
        self.assertEqual(
            boss_profile_key_candidates(
                'Cemetery Shade (Black Knife Catacombs)'
            ),
            (
                'Cemetery Shade (Black Knife Catacombs)',
                'Cemetery Shade (Liurnia of the Lakes)',
            ),
        )
        self.assertEqual(
            boss_profile_key_candidates(
                "Roundtable Knight Vyke (Lord Contender's Evergaol)"
            )[-1],
            'Roundtable Knight Vyke (Mountaintops of the Giants)',
        )

    def test_vanilla_astel_is_not_rewritten_to_the_err_replacement(self):
        key = 'Astel, Stars of Darkness (Yelough Anix Tunnel)'
        self.assertEqual(canonical_boss_key(key), key)

    def test_err_patch_history_attributes_developer_updates(self):
        history = _soulslike_database_patch_history('err')
        details = {
            detail
            for group in history['groups']
            for detail in group['details']
        }

        self.assertEqual(history['current'], '2.3.6.3')
        self.assertEqual(history['compared_with'], '2.3.5.3')
        self.assertTrue(any('Gilded Note' in row for row in details))
        self.assertTrue(any('Astel NPC rows' in row for row in details))
        self.assertIn('Reforged developers', history['attribution'])
        previous = history['previous_releases'][0]
        previous_details = {
            detail
            for group in previous['groups']
            for detail in group['details']
        }
        self.assertEqual(previous['version'], '2.3.5.3')
        self.assertTrue(any('Madness effects' in row for row in previous_details))
        prior = history['previous_releases'][1]
        prior_details = {
            detail for group in prior['groups'] for detail in group['details']
        }
        self.assertEqual(prior['version'], '2.3.5.2')
        self.assertTrue(any('Backhand Blades' in row for row in prior_details))
        older = history['previous_releases'][2]
        older_details = {
            detail for group in older['groups'] for detail in group['details']
        }
        self.assertEqual(older['version'], '2.3.5.0')
        self.assertTrue(any('Primal Lightning Storm' in row for row in older_details))
        self.assertTrue(any('Golden Larval Tears' in row for row in older_details))

    def test_gaping_jaw_uses_the_2352_regulation_profile(self):
        boss = find_supplemental_boss(
            'elden_ring', 'err', 'Gaping Jaw (Yelough Anix Tunnel)',
        )
        self.assertIsNotNone(boss)
        profile = _soulslike_boss_combat()['games']['err']['bosses'][boss['key']]
        self.assertEqual(profile['npc_param_id'], 75100052)
        self.assertEqual(profile['base_npc_hp'], 7982)
        self.assertEqual(profile['area_scaling']['area_scaled_hp'], 38313)
        self.assertEqual(profile['stance'], 150)

    def test_matchup_api_accepts_posted_form_payloads(self):
        request = RequestFactory().post(
            '/api/soulslike/boss-matchup/',
            {'game': 'unsupported', 'boss': 'Fire Giant'},
        )
        request.META['REMOTE_ADDR'] = '127.0.0.1'

        response = api_sl_boss_matchup(request)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.content), {'error': 'Unsupported game'},
        )

    def test_fire_giant_matchup_calculates_from_post_body(self):
        request = RequestFactory().post(
            '/api/soulslike/boss-matchup/',
            {
                'game': 'err',
                'boss': 'Fire Giant (Mountaintops of the Giants)',
                'scope': 'melee',
                'affinity': 'Standard',
                'upgrade_scope': 'equal',
                'reference_upgrade': '17',
                'reference_max_upgrade': '25',
                'strength': '34',
                'dexterity': '14',
                'intelligence': '20',
                'faith': '21',
                'arcane': '30',
            },
        )
        request.META['REMOTE_ADDR'] = '127.0.0.2'

        response = api_sl_boss_matchup(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['boss_key'], request.POST['boss'])
        self.assertEqual(payload['weapon_scope'], 'melee')
        self.assertNotIn(
            'Hand Ballista', {row['name'] for row in payload['rankings']},
        )

    def test_matchup_pages_send_large_calculations_in_post_bodies(self):
        template_root = (
            Path(__file__).parent / 'questlog_web/templates/questlog_web'
        )
        boss_detail = (template_root / 'soulslike_boss_detail.html').read_text()
        builder = (template_root / 'soulslike_builder.html').read_text()

        for source in (boss_detail, builder):
            self.assertIn("method:'POST'", source)
            self.assertIn(
                "'Content-Type':'application/x-www-form-urlencoded;charset=UTF-8'",
                source,
            )
            self.assertIn("body:query.toString()", source)

    def test_saved_build_matchup_defaults_temporary_effects_off(self):
        template_root = (
            Path(__file__).parent / 'questlog_web/templates/questlog_web'
        )
        boss_detail = (template_root / 'soulslike_boss_detail.html').read_text()

        self.assertIn(
            "let physickActive = requested.get('physick_active') === '1'",
            boss_detail,
        )
        self.assertIn(
            "else requested.delete('physick_active')",
            boss_detail,
        )
        self.assertIn(
            "if (activeEffects.size) buildQuery.set('active_effects'",
            boss_detail,
        )
        self.assertIn('Ready to calculate when activated', boss_detail)
        self.assertNotIn(
            'no Tear effects are currently calculated', boss_detail,
        )

    def test_dual_name_boss_url_reaches_its_verified_profile(self):
        boss_key = (
            'Hoarah Loux / Godfrey (Leyndell, Ashen Capital)'
        )
        match = resolve(f'/soulslike/database/bosses/{boss_key}/')

        self.assertEqual(
            match.url_name, 'questlog_web_soulslike_boss_detail'
        )
        self.assertEqual(match.kwargs['boss_key'], boss_key)
        self.assertEqual(_public_boss_key(match.kwargs['boss_key']), boss_key)
        self.assertIn(
            boss_key,
            _soulslike_boss_combat()['games']['elden_ring']['bosses'],
        )

    def test_boss_key_still_rejects_arbitrary_path_syntax(self):
        self.assertEqual(_public_boss_key('../private'), '')
        self.assertEqual(_public_boss_key('Boss\\private'), '')

    def test_every_er_and_err_boss_key_is_publicly_routable(self):
        games = _soulslike_boss_combat()['games']

        for game in ('elden_ring', 'err'):
            for boss_key in games[game]['bosses']:
                with self.subTest(game=game, boss=boss_key):
                    self.assertEqual(_public_boss_key(boss_key), boss_key)
                    match = resolve(
                        f'/soulslike/database/bosses/{boss_key}/'
                    )
                    self.assertEqual(
                        match.url_name,
                        'questlog_web_soulslike_boss_detail',
                    )
                    self.assertEqual(match.kwargs['boss_key'], boss_key)

    def test_elden_ring_boss_release_matches_checked_in_exports(self):
        with _VANILLA_BUILDER_REGULATION_PATH.open(encoding='utf-8') as source:
            builder_release = json.load(source)['regulation_version']
        boss_data = _soulslike_boss_combat()['games']['elden_ring']
        boss_release = boss_data['regulation_version']
        self.assertEqual(
            _SOULSLIKE_BOSS_REGULATION_VERSIONS['elden_ring'],
            builder_release,
        )
        self.assertEqual(builder_release, boss_release)
        self.assertEqual(
            boss_data['verification']['status'],
            'carried_forward_no_game_data_changes',
        )

    def test_elden_ring_export_profiles_are_not_hidden_by_release_guard(self):
        from app.questlog_web.soulslike_database_release import (
            _boss_combat_profiles,
        )

        with _SOULSLIKE_BOSS_COMBAT_PATH.open(encoding='utf-8') as source:
            profiles = json.load(source)['games']['elden_ring']['bosses']
        boss_key, profile = next(iter(profiles.items()))
        bosses, coverage = _boss_combat_profiles('elden_ring', 'vanilla', [{
            'key': boss_key,
            'name': profile.get('name') or boss_key,
            'location': '',
            'region': '',
            'tier': '',
        }])

        self.assertTrue(bosses[0]['combat_verified'])
        self.assertEqual(coverage['coverage'], 1)
        self.assertEqual(coverage['regulation_version'], '1.17.1')

    def test_err_boss_export_is_audited_for_active_release(self):
        data = _soulslike_boss_combat()['games']['err']

        self.assertEqual(data['regulation_version'], '2.3.6.3')
        self.assertEqual(
            data['verification']['status'],
            'carried_forward_after_exact_source_row_audit',
        )

    def test_vyke_player_style_source_is_preserved(self):
        profile = _soulslike_boss_combat()['games']['err']['bosses'][
            'Roundtable Knight Vyke (Mountaintops of the Giants)'
        ]

        self.assertEqual(profile['location'], "Lord Contender's Evergaol")
        self.assertEqual(profile['player_style_source']['chara_init_id'], 23040)
        self.assertEqual(
            profile['source_archive_sha256'],
            'cbce1c0832bcb00ff64451849950cc6ecae2075c884df860ef770438ed268942',
        )
        self.assertTrue(profile['damage_negation_verified'])
        self.assertAlmostEqual(
            profile['damage_negation']['fire'], 36.2022, places=4,
        )
        self.assertFalse(profile['flat_defense_verified'])
        self.assertTrue(profile['status_resistance_verified'])
        self.assertEqual(
            {
                key: value['base_threshold']
                for key, value in profile['status_resistance'].items()
            },
            {
                'poison': 387,
                'scarlet_rot': 387,
                'bleed': 494,
                'frost': 494,
                'sleep': 262,
                'madness': 262,
                'death_blight': 314,
            },
        )
        self.assertEqual(
            profile['player_style_source']['armor'],
            [
                'Fingerprint Helm',
                'Fingerprint Armor',
                'Fingerprint Gauntlets',
                'Fingerprint Greaves',
            ],
        )
        self.assertFalse(
            __import__(
                'app.questlog_web.soulslike_database_release',
                fromlist=['_boss_combat_profile_complete'],
            )._boss_combat_profile_complete(profile)
        )

    def test_vyke_matchup_uses_verified_absorption_but_stays_partial(self):
        payload = _boss_detail_payload(
            'err',
            'Roundtable Knight Vyke (Mountaintops of the Giants)',
            {
                'vigor': 40, 'mind': 20, 'endurance': 25,
                'strength': 30, 'dexterity': 30,
                'intelligence': 20, 'faith': 20, 'arcane': 20,
            },
        )

        self.assertFalse(payload['combat_profile_complete'])
        self.assertTrue(payload['damage_negation_verified'])
        self.assertTrue(payload['status_resistance_verified'])
        self.assertEqual(
            {row['key']: row['threshold'] for row in payload['status_rows']},
            {
                'poison': 387,
                'scarlet_rot': 387,
                'bleed': 494,
                'frost': 494,
                'sleep': 262,
                'madness': 262,
                'death_blight': 314,
            },
        )
        damage = {row['key']: row for row in payload['damage_rows']}
        self.assertAlmostEqual(damage['fire']['negation'], 36.2022, places=4)
        self.assertAlmostEqual(damage['lightning']['negation'], 26.6559, places=4)

    def test_fire_giant_melee_scope_excludes_hand_ballista(self):
        payload = _boss_detail_payload(
            'err',
            'Fire Giant (Mountaintops of the Giants)',
            {
                'vigor': 43, 'mind': 20, 'endurance': 30,
                'strength': 34, 'dexterity': 14,
                'intelligence': 20, 'faith': 21, 'arcane': 30,
            },
            weapon_scope='melee',
            affinity_scope='Standard',
            upgrade_scope='equal',
            reference_upgrade=17,
            reference_max_upgrade=25,
            include_unusable=True,
        )

        self.assertTrue(payload['rankings'])
        self.assertNotIn(
            'Hand Ballista',
            {row['name'] for row in payload['rankings']},
        )
        self.assertTrue(all(
            row['weapon_role'] == 'melee' for row in payload['rankings']
        ))

    def test_fire_giant_shield_scope_only_returns_shields(self):
        payload = _boss_detail_payload(
            'err',
            'Fire Giant (Mountaintops of the Giants)',
            {
                'vigor': 43, 'mind': 20, 'endurance': 30,
                'strength': 34, 'dexterity': 14,
                'intelligence': 20, 'faith': 21, 'arcane': 30,
            },
            weapon_scope='shields',
            affinity_scope='Standard',
            upgrade_scope='equal',
            reference_upgrade=17,
            reference_max_upgrade=25,
            include_unusable=True,
        )

        self.assertTrue(payload['rankings'])
        self.assertTrue(all(
            row['weapon_role'] == 'shields' for row in payload['rankings']
        ))

    def test_vyke_page_hides_internal_incomplete_profile_notices(self):
        payload = _boss_detail_payload(
            'err',
            'Roundtable Knight Vyke (Mountaintops of the Giants)',
            {
                'vigor': 40, 'mind': 20, 'endurance': 25,
                'strength': 30, 'dexterity': 30,
                'intelligence': 20, 'faith': 20, 'arcane': 20,
            },
        )

        content = get_template(
            'questlog_web/soulslike_boss_detail.html'
        ).render(payload)

        for internal_notice in (
            'Verified character loadout',
            'Verified armor and talisman absorption',
            'Status buildup is unavailable',
        ):
            self.assertNotIn(internal_notice, content)
        self.assertIn('What can proc', content)
        self.assertIn('1st proc: 387 buildup', content)

    def test_full_player_style_release_covers_static_dynamic_and_components(self):
        profiles = _soulslike_boss_combat()['games']['err']['bosses']
        player_styles = {
            key: value for key, value in profiles.items()
            if value.get('scope') == 'player_style_source_profile'
        }

        self.assertEqual(len(player_styles), 21)
        self.assertEqual(
            sum(row['profile_type'] == 'static_player_style'
                for row in player_styles.values()),
            13,
        )
        self.assertEqual(
            sum(row['profile_type'] == 'static_player_style_review_required'
                for row in player_styles.values()),
            3,
        )
        self.assertEqual(
            sum(row.get('status_resistance_verified') is True
                for row in player_styles.values()),
            13,
        )
        verified_static = [
            row for row in player_styles.values()
            if row.get('profile_type') == 'static_player_style'
        ]
        self.assertTrue(all(
            len(row.get('status_resistance') or {}) == 7
            and all(
                status['base_threshold'] > 0
                for status in row['status_resistance'].values()
            )
            for row in verified_static
        ))
        self.assertTrue(
            player_styles["Mimic Tear (Night's Sacred Ground)"]
            ['player_style_source']['dynamic_copy']
        )
        self.assertEqual(
            len(player_styles["Fia's Champions (Deeproot Depths)"]
                ['player_style_components']),
            5,
        )
        self.assertTrue(all(
            component.get('status_resistance_verified') is True
            for component in player_styles[
                "Fia's Champions (Deeproot Depths)"
            ]['player_style_components']
        ))
        components = [
            component
            for row in player_styles.values()
            for component in row.get('player_style_components') or []
        ]
        self.assertEqual(len(components), 22)
        self.assertTrue(all(
            len(component.get('status_resistance') or {}) == 7
            and all(
                status['base_threshold'] > 0
                for status in component['status_resistance'].values()
            )
            for component in components
        ))
        self.assertEqual(
            len(player_styles['Needle Knight Leda & Allies (Enir-Ilim)']
                ['player_style_components']),
            7,
        )
        self.assertEqual(
            len(player_styles[
                'Sir Gideon Ofnir, the All-Knowing '
                '(Leyndell, Ashen Capital)'
            ]['player_style_components']),
            10,
        )
        for key in (
            'Azash, Pride of the Redmanes (Redmane Castle)',
            'Dryleaf Dane (Scadu Altus)',
            "Thief-Taker Acacio (Malefactor's Evergaol)",
        ):
            self.assertFalse(player_styles[key]['damage_negation_verified'])

    def test_err_catalog_contains_caelid_alabaster_lord(self):
        bosses = supplemental_bosses('elden_ring', 'err')

        self.assertIn({
            'key': 'Alabaster Lord (East of the Church of the Plague)',
            'name': 'Alabaster Lord',
            'location': 'East of the Church of the Plague',
            'region': 'Caelid',
            'tier': 'great_enemy',
        }, bosses)

    def test_err_catalog_keeps_war_dead_leonine_separate(self):
        bosses = supplemental_bosses('elden_ring', 'err')

        self.assertIn({
            'key': 'Leonine Misbegotten (War-Dead Catacombs)',
            'name': 'Leonine Misbegotten',
            'location': 'War-Dead Catacombs',
            'region': 'Caelid',
            'tier': 'great_enemy',
        }, bosses)
        self.assertNotIn(
            'Leonine Misbegotten (Castle Morne)',
            {boss['key'] for boss in bosses},
        )

    def test_legacy_err_game_name_is_normalized(self):
        boss = find_supplemental_boss(
            'err',
            'vanilla',
            'Alabaster Lord (East of the Church of the Plague)',
        )

        self.assertIsNotNone(boss)
        self.assertEqual(boss['region'], 'Caelid')

    def test_vanilla_catalog_is_unchanged(self):
        self.assertEqual(supplemental_bosses('elden_ring', 'vanilla'), [])

    def test_callers_cannot_mutate_the_shared_catalog(self):
        bosses = supplemental_bosses('elden_ring', 'err')
        bosses[0]['name'] = 'Changed'

        fresh = supplemental_bosses('elden_ring', 'err')
        self.assertEqual(fresh[0]['name'], 'Alabaster Lord')
