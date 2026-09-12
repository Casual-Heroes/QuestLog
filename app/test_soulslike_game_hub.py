from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve, reverse

from app.questlog_web.soulslike_games import (
    get_discovery_soulslike_games,
    get_soulslike_game,
    get_soulslike_community_games,
    get_soulslike_games,
)


class SoulslikeGameHubTests(SimpleTestCase):
    def test_short_wicked_preview_route_is_publicly_registered(self):
        match = resolve('/soulslike/nrftw/')
        self.assertEqual(match.url_name, 'questlog_web_soulslike_wicked')

        self.assertEqual(
            resolve('/soulslike/nrftw/items/').url_name,
            'questlog_web_nrftw_items',
        )
        self.assertEqual(
            resolve(
                '/soulslike/nrftw/items/claymore-3203039669243719294/'
            ).url_name,
            'questlog_web_nrftw_item_detail',
        )
        self.assertEqual(
            resolve('/soulslike/nrftw/weapons/').url_name,
            'questlog_web_nrftw_weapons',
        )
        self.assertEqual(
            resolve('/soulslike/nrftw/builder/').url_name,
            'questlog_web_nrftw_builder',
        )
        self.assertEqual(
            resolve('/api/soulslike/nrftw/builder/catalog/').url_name,
            'api_nrftw_builder_catalog',
        )
        self.assertEqual(
            resolve('/api/soulslike/nrftw/builds/').url_name,
            'api_nrftw_builds',
        )
        self.assertEqual(
            resolve('/api/soulslike/nrftw/builds/token/').url_name,
            'api_nrftw_build_detail',
        )
        self.assertEqual(
            resolve('/api/soulslike/nrftw/builds/7/delete/').url_name,
            'api_nrftw_build_delete',
        )

    def test_old_nrftw_builder_route_redirects_to_shared_builder(self):
        response = self.client.get('/soulslike/nrftw/builder/', secure=True)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            response['Location'], '/soulslike/builder/?game=nrftw',
        )

    def test_old_nrftw_catalog_routes_redirect_to_game_database(self):
        cases = (
            ('/soulslike/nrftw/items/?category=weapon', 'items&item_type=weapon'),
            ('/soulslike/nrftw/weapons/', 'weapons'),
            ('/soulslike/nrftw/armor/', 'armor'),
            ('/soulslike/nrftw/rings/', 'rings'),
            ('/soulslike/nrftw/quivers/', 'quivers'),
            ('/soulslike/nrftw/runes/', 'runes'),
            ('/soulslike/nrftw/gems/', 'gems'),
            ('/soulslike/nrftw/bosses/', 'bosses'),
            ('/soulslike/nrftw/world/regions/', 'world&domain=regions'),
        )
        for legacy_url, suffix in cases:
            with self.subTest(legacy_url=legacy_url):
                response = self.client.get(legacy_url, secure=True)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(
                    response['Location'],
                    f'/soulslike/database/?game=nrftw&category={suffix}',
                )

    def test_old_nrftw_detail_routes_redirect_to_database_owned_details(self):
        cases = (
            (
                '/soulslike/nrftw/items/claymore-3203039669243719294/',
                '/soulslike/database/no-rest-for-the-wicked/items/'
                'claymore-3203039669243719294/',
            ),
            (
                '/soulslike/nrftw/bosses/example-123/?level=20',
                '/soulslike/database/no-rest-for-the-wicked/bosses/'
                'example-123/?level=20',
            ),
        )
        for legacy_url, canonical_url in cases:
            with self.subTest(legacy_url=legacy_url):
                response = self.client.get(legacy_url, secure=True)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(response['Location'], canonical_url)

    def test_nrftw_database_detail_routes_are_registered(self):
        self.assertEqual(
            resolve(
                '/soulslike/database/no-rest-for-the-wicked/items/'
                'claymore-3203039669243719294/'
            ).url_name,
            'questlog_web_database_nrftw_item_detail',
        )
        self.assertEqual(
            resolve(
                '/soulslike/database/no-rest-for-the-wicked/bosses/'
                'example-123/'
            ).url_name,
            'questlog_web_database_nrftw_boss_detail',
        )

    def test_removed_nrftw_data_pages_are_not_routable(self):
        with self.assertRaises(Resolver404):
            resolve('/soulslike/nrftw/data/')
        self.assertEqual(
            self.client.get('/soulslike/nrftw/data/', secure=True).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                '/soulslike/database/?game=nrftw&category=data', secure=True,
            ).status_code,
            404,
        )
    def test_long_wicked_route_permanently_redirects_to_short_route(self):
        response = self.client.get('/soulslike/no-rest-for-the-wicked/', secure=True)

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], '/soulslike/nrftw/')

    def test_live_games_have_distinct_game_home_routes(self):
        self.assertEqual(
            resolve('/soulslike/elden-ring/').url_name,
            'questlog_web_soulslike_elden_ring',
        )
        self.assertEqual(
            resolve('/soulslike/err/').url_name,
            'questlog_web_soulslike_err',
        )
        self.assertEqual(reverse('questlog_web_soulslike_wicked'), '/soulslike/nrftw/')

    def test_registry_keeps_each_game_capability_profile_separate(self):
        profiles = {profile.key: profile for profile in get_soulslike_games()}

        self.assertEqual(
            set(profiles),
            {
                'elden_ring', 'err', 'no_rest_for_the_wicked',
                'mortal_shell_2', 'remnant_2',
            },
        )
        self.assertIn('Items', profiles['no_rest_for_the_wicked'].capabilities)
        self.assertIn('Weapons', profiles['no_rest_for_the_wicked'].capabilities)
        self.assertIn('Builder', profiles['no_rest_for_the_wicked'].capabilities)
        self.assertNotIn('Items', profiles['elden_ring'].capabilities)
        self.assertEqual(
            profiles['no_rest_for_the_wicked'].status,
            'Early Access data',
        )
        self.assertEqual(profiles['elden_ring'].status, 'Live')
        self.assertEqual(
            profiles['elden_ring'].route_name,
            'questlog_web_soulslike_elden_ring',
        )
        self.assertEqual(profiles['err'].route_name, 'questlog_web_soulslike_err')
        self.assertIn('Shells', profiles['mortal_shell_2'].capabilities)
        self.assertEqual(
            profiles['mortal_shell_2'].route_name,
            'questlog_web_soulslike_mortal_shell_2',
        )
        self.assertFalse(profiles['remnant_2'].is_available)
        self.assertEqual(profiles['remnant_2'].status, 'Data rebuild')

    def test_five_games_share_one_community_filter_order(self):
        self.assertEqual(
            [game['key'] for game in get_soulslike_community_games()],
            ['elden_ring', 'err', 'nrftw', 'mortal_shell_2', 'remnant_2'],
        )
        self.assertEqual(
            resolve('/soulslike/r2/').url_name,
            'questlog_web_soulslike_r2',
        )

    def test_unknown_game_profile_does_not_fall_back_to_another_game(self):
        self.assertIsNone(get_soulslike_game('unknown_game'))

    def test_new_templates_compile(self):
        self.assertIsNotNone(get_template('questlog_web/soulslike_hub.html'))
        self.assertIsNotNone(get_template('questlog_web/soulslike_game_home.html'))
        self.assertIsNotNone(get_template('questlog_web/soulslike_wicked.html'))
        self.assertIsNotNone(
            get_template('questlog_web/soulslike_mortal_shell_2.html')
        )
        self.assertIsNotNone(get_template('questlog_web/nrftw_items.html'))
        self.assertIsNotNone(get_template('questlog_web/nrftw_item_detail.html'))
        self.assertIsNotNone(get_template('questlog_web/nrftw_weapons.html'))
        self.assertIsNotNone(
            get_template('questlog_web/partials/nrftw_builder_panel.html')
        )
        self.assertIsNotNone(
            get_template('questlog_web/partials/nrftw_database_chrome.html')
        )
        self.assertIsNotNone(
            get_template('questlog_web/partials/nrftw_release_notice.html')
        )
        notice_source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/partials'
            / 'nrftw_release_notice.html'
        ).read_text(encoding='utf-8')
        self.assertIn('Version 1.0 has moved to', notice_source)
        self.assertIn('March 2027', notice_source)
        self.assertIsNotNone(
            get_template('questlog_web/partials/soulslike_community_stats.html')
        )
        self.assertIsNotNone(get_template('questlog_web/sl_my_builds.html'))
        self.assertIsNotNone(
            get_template('questlog_web/partials/sl_workshop_build_card.html')
        )
        self.assertIsNotNone(get_template('questlog_web/r2_hub.html'))
        self.assertIsNotNone(get_template('questlog_web/soulslike_builds_browse.html'))
        self.assertIsNotNone(get_template('questlog_web/sl_community_runs.html'))
        self.assertIsNotNone(
            get_template('questlog_web/partials/sl_community_game_filters.html')
        )

    def test_hub_keeps_primary_tools_visible_without_anchor_navigation(self):
        template_path = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_hub.html'
        )
        source = template_path.read_text(encoding='utf-8')

        self.assertNotIn('href="#choose-game"', source)
        self.assertIn('Journey Record', source)
        self.assertNotIn("{% url 'sl_checklist_landing' %}", source)
        self.assertIn('Build Planner', source)
        self.assertIn('Community Journeys', source)
        self.assertIn('EldenTracker', source)
        self.assertIn('Your Soulslike journey, remembered.', source)
        self.assertIn('Resume Journey', source)
        self.assertIn('Build Workshop', source)
        self.assertLess(
            source.index('game-destinations-title'),
            source.index('soulslike_community_stats.html'),
        )

    def test_build_workshop_groups_builds_by_play_evidence(self):
        root = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        source = (root / 'sl_my_builds.html').read_text(encoding='utf-8')
        card = (
            root / 'partials' / 'sl_workshop_build_card.html'
        ).read_text(encoding='utf-8')
        view_source = (
            Path(__file__).parent
            / 'questlog_web'
            / 'views_pages.py'
        ).read_text(encoding='utf-8')

        for label in ('Build Workshop', 'In Use', 'Drafts', 'Proven in Play'):
            self.assertIn(label, source)
        self.assertIn('Theorycrafted-no journey evidence yet.', card)
        self.assertIn('Start Journey', card)
        self.assertIn('Shared with QuestLog', card)
        self.assertIn('FROM sl_builds_v2', view_source)
        self.assertIn('FROM ms2_builds', view_source)
        self.assertIn("journeys_by_id.get((key, build_id))", view_source)
        self.assertIn("'in_use_builds': in_use_builds", view_source)

    def test_live_game_pages_use_established_tool_names_and_filtered_stats(self):
        from app.questlog_web.views_pages import _SOULSLIKE_LIVE_GAME_PAGES

        expected_names = {
            'Build Planner',
            'Death Tracker',
            'Journey Collection',
            'EldenTracker',
        }
        for game_key in ('elden_ring', 'err'):
            with self.subTest(game=game_key):
                features = _SOULSLIKE_LIVE_GAME_PAGES[game_key]['features']
                self.assertEqual({feature[0] for feature in features}, expected_names)
                tracker_copy = next(
                    feature[1] for feature in features if feature[0] == 'EldenTracker'
                )
                self.assertIn('live save-tracked item collections', tracker_copy)
                dashboard_items = _SOULSLIKE_LIVE_GAME_PAGES[game_key]['dashboard_items']
                self.assertTrue(any(item[1] == 'EldenTracker' for item in dashboard_items))

        template_path = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_game_home.html'
        )
        source = template_path.read_text(encoding='utf-8')
        self.assertIn('soulslike_community_stats.html', source)
        self.assertIn('show_stats_filter=False', source)

    def test_builder_initializes_from_plain_game_query_parameter(self):
        template_path = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_builder.html'
        )
        source = template_path.read_text(encoding='utf-8')

        self.assertIn("requestedGame === 'err' || requestedGame === 'nrftw'", source)
        self.assertIn("const initialGameLabel = BUILD.game === 'err'", source)
        self.assertIn('data-game="nrftw"', source)
        self.assertIn('partials/nrftw_builder_panel.html', source)
        self.assertIn("static 'questlog_web/nrftw_builder_20260811_20.js'", source)
        self.assertIn('id="weapon-rank-boss"', source)
        self.assertIn('role="combobox"', source)
        self.assertIn('aria-autocomplete="list"', source)
        self.assertIn('id="weapon-rank-boss-options" role="listbox"', source)
        self.assertIn('function renderBossTargetOptions(', source)
        self.assertIn('data-builder-action="select-boss-target"', source)
        self.assertIn('function loadBossTargets(', source)
        self.assertIn("'/api/soulslike/boss-matchup/'", source)
        self.assertIn('function bossAdjustedWeaponAr(', source)
        self.assertIn('Open full boss breakdown', source)
        self.assertIn('color-scheme: dark', source)
        self.assertIn('class="sl-panel hidden" id="picker-panel"', source)
        self.assertIn('id="picker-tabs" aria-hidden="true"', source)
        self.assertIn('d.data_product !== requestedGame', source)
        self.assertIn("if (['weapon', 'armor', 'talisman'].includes(category)) closePicker()", source)
        self.assertIn("fetch(`/api/soulslike/bosses/?game=${requestedGame}`", source)
        self.assertNotIn(
            'fetch(`/api/soulslike/bosses/?game=elden_ring&mode=${mode}`',
            source,
        )

        database_source = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_database.html'
        ).read_text(encoding='utf-8')
        self.assertIn(
            "bosses: `/api/soulslike/bosses/?game=${game === 'err' ? 'err' : 'elden_ring'}`",
            database_source,
        )

        schema_command = (
            Path(__file__).parent
            / 'management' / 'commands' / 'ensure_soulslike_builds_v2.py'
        ).read_text(encoding='utf-8')
        self.assertIn('CREATE TABLE IF NOT EXISTS sl_builds_v2', schema_command)
        self.assertIn('CREATE TABLE IF NOT EXISTS sl_build_revisions', schema_command)
        self.assertIn('archived_at', schema_command)
        self.assertIn('uq_sl_builds_v2_owner_name', schema_command)

    def test_nrftw_builder_uses_the_shared_black_gold_layout(self):
        template_root = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        panel_source = (
            template_root / 'partials' / 'nrftw_builder_panel.html'
        ).read_text(encoding='utf-8')
        script_source = (
            Path(__file__).parent
            / 'questlog_web'
            / 'static'
            / 'questlog_web'
            / 'nrftw_builder_20260811_20.js'
        ).read_text(encoding='utf-8')

        self.assertNotIn('lg:grid-cols-3', panel_source)
        self.assertIn('id="nrftw-col-equipment"', panel_source)
        self.assertIn('<strong>Build the loadout</strong>', panel_source)
        self.assertIn('<strong>Shape the character</strong>', panel_source)
        self.assertIn('<strong>Review the build</strong>', panel_source)
        self.assertGreaterEqual(panel_source.count('class="sl-panel'), 8)
        self.assertIn('Armament', panel_source)
        self.assertIn('Armament Calculations', panel_source)
        self.assertNotIn('Defense and Status', panel_source)
        self.assertIn('id="nrftw-warning-list"', panel_source)
        self.assertIn('12 combat + 4 utility', panel_source)
        self.assertIn('id="nrftw-equipment-picker"', panel_source)
        self.assertIn('role="dialog"', panel_source)
        self.assertIn('id="nrftw-picker-close"', panel_source)
        self.assertIn('My Builds', panel_source)
        self.assertIn('data-nrftw-section="armor"', panel_source)
        self.assertIn('data-nrftw-section="rings"', panel_source)
        self.assertIn('id="nrftw-character-level"', panel_source)
        self.assertIn('id="nrftw-attribute-inputs"', panel_source)
        self.assertIn('id="nrftw-character-points-available"', panel_source)
        self.assertIn('id="nrftw-character-level" type="number" min="1" max="30" value="30"', panel_source)
        self.assertNotIn('rose-', panel_source)
        self.assertIn("slot.className = `sl-equip-slot", script_source)
        self.assertIn("item.className = `sl-item-row", script_source)
        self.assertIn('function openEquipmentPicker()', script_source)
        self.assertIn("document.body.classList.add('nrftw-picker-open')", script_source)
        self.assertIn("if (!['runes', 'utility', 'echoes'].includes(pickerType)) closeEquipmentPicker()", script_source)
        self.assertIn('nrftwBuilderCollectionItems', script_source)
        self.assertIn("'fas fa-khanda'", script_source)
        self.assertIn("'fas fa-wand-magic-sparkles'", script_source)
        self.assertIn("image.replaceWith(slotIcon(kind))", script_source)
        self.assertIn("copy.className = 'nrftw-picker-copy'", script_source)
        self.assertIn("name.className = 'nrftw-picker-name'", script_source)
        self.assertIn("meta.className = 'nrftw-picker-meta'", script_source)
        self.assertIn('copy.append(name, meta)', script_source)
        self.assertIn("['health', 'Health']", script_source)
        self.assertIn("'2':'Stamina cost'", script_source)
        self.assertIn("'3':'Focus gain'", script_source)
        self.assertIn('character:state.character', script_source)
        self.assertIn("armor:'armor'", script_source)
        self.assertIn("rings:'rings'", script_source)
        self.assertIn("setPickerType(pickerBySection[sectionMode] || 'weapons')", script_source)
        self.assertIn("byId('nrftw-calculation-title').textContent = 'Armor Details'", script_source)
        self.assertIn('function renderArmorSummary()', script_source)
        self.assertIn('appendCraftingDetails(card, item)', script_source)
        self.assertIn('playerLabel(weapon.weapon_class', script_source)
        self.assertIn('async function enrichRuneDescriptions()', script_source)
        self.assertIn('manifest?.datasets?.nrftw_modifiers?.url', script_source)
        self.assertIn('level:30', script_source)
        self.assertIn("title.textContent = 'Crafting'", script_source)
        self.assertIn('weapon?.default_runes || []', script_source)
        self.assertNotIn("'fas fa-sword'", script_source)
        self.assertNotIn("'fas fa-sparkles'", script_source)

        builder_source = (template_root / 'soulslike_builder.html').read_text(
            encoding='utf-8'
        )
        self.assertIn('.nrftw-picker-copy {', builder_source)
        self.assertIn('.nrftw-picker-name {', builder_source)
        self.assertIn('.nrftw-picker-meta {', builder_source)
        self.assertIn('#nrftw-col-equipment {', builder_source)
        self.assertIn('#nrftw-armament-panel:not(.hidden) {', builder_source)
        self.assertIn("nrftw_builder_20260811_20.js' %}?v=20260903-1", builder_source)
        self.assertIn(
            "payload.build_id = window.nrftwBuilderBuildId?.()",
            builder_source,
        )
        self.assertIn(
            "if (BUILD.game === 'nrftw') return window.nrftwBuilderCollectionItems",
            builder_source,
        )
        self.assertNotIn(
            'NRFTW journey tracking will be added',
            builder_source,
        )

    def test_completion_tracker_includes_wicked_roadmap_entry(self):
        template_path = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'sl_checklist_landing.html'
        )
        source = template_path.read_text(encoding='utf-8')

        self.assertIn('No Rest for the Wicked', source)
        self.assertIn('Early Access</span>', source)
        self.assertIn('Active Early Access game data', source)
        self.assertIn("{% url 'questlog_web_soulslike_wicked' %}", source)

    def test_discover_routes_wicked_to_soulslike_tools(self):
        template_path = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'partials'
            / 'member_home.html'
        )
        source = template_path.read_text(encoding='utf-8')

        self.assertIn("'no rest for the wicked', 'nrftw'", source)
        self.assertIn("'/soulslike/nrftw/'", source)
        self.assertIn("'/soulslike/builder/?game=nrftw'", source)

    def test_new_ui_copy_uses_no_em_dashes(self):
        template_root = (
            Path(__file__).parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        paths = (
            template_root / 'soulslike_hub.html',
            template_root / 'soulslike_game_home.html',
            template_root / 'soulslike_wicked.html',
            template_root / 'nrftw_items.html',
            template_root / 'nrftw_item_detail.html',
            template_root / 'nrftw_weapons.html',
            template_root / 'partials' / 'nrftw_builder_panel.html',
            template_root / 'partials' / 'nrftw_database_chrome.html',
            template_root / 'partials' / 'soulslike_community_stats.html',
        )
        for path in paths:
            with self.subTest(path=path.name):
                self.assertNotIn('\u2014', path.read_text(encoding='utf-8'))

    def test_discovery_matching_is_owned_by_the_shared_registry(self):
        elden_ring = get_discovery_soulslike_games(1245620, 'Elden Ring')
        self.assertEqual(
            {profile.key for profile in elden_ring},
            {'elden_ring', 'err'},
        )
        wicked = get_discovery_soulslike_games(1371980, 'Anything')
        self.assertEqual(
            [profile.key for profile in wicked],
            ['no_rest_for_the_wicked'],
        )
        self.assertEqual(get_discovery_soulslike_games('invalid', 'Unknown'), ())
