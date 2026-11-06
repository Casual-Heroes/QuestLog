import json
import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.http import HttpResponse
from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.questlog_web.hub_access import (
    ACCESS_PUBLIC,
    ACCESS_VIP_STAFF,
    CACHE_KEY,
    HubAccessMiddleware,
    HUB_ACCESS_CATALOG,
    PAGE_INHERIT,
    _default_policy,
    _failure_policy,
    _normalized_policy,
    access_catalog_for_admin,
    effective_access_mode,
    hub_user_allowed,
    load_hub_access_policy,
    policy_revision,
    resolve_request_hub_access_targets,
    resolve_hub_access_target,
    save_hub_access_policy,
)


class HubAccessPolicyTests(SimpleTestCase):
    def test_vins_is_an_admin_control_restricted_by_default(self):
        policy = _normalized_policy({'hubs': {'soulslike': {
            'mode': ACCESS_PUBLIC, 'pages': {'elden_ring_reforged': PAGE_INHERIT},
        }}})
        self.assertEqual(effective_access_mode('soulslike', 'elden_ring_vins', policy=policy), ACCESS_VIP_STAFF)
        soulslike = next(h for h in access_catalog_for_admin(policy=policy) if h['key'] == 'soulslike')
        vins = next(p for p in soulslike['pages'] if p['key'] == 'elden_ring_vins')
        self.assertEqual(vins['mode'], ACCESS_VIP_STAFF)
        self.assertFalse(vins['is_landing'])
        self.assertEqual(effective_access_mode('soulslike', 'elden_ring_reforged', policy=policy), ACCESS_PUBLIC)
        policy['hubs']['soulslike']['pages']['elden_ring_vins'] = ACCESS_PUBLIC
        self.assertEqual(effective_access_mode('soulslike', 'elden_ring_vins', policy=policy), ACCESS_PUBLIC)

    def test_vins_routes_and_game_selectors_share_the_lock(self):
        for path in ('/soulslike/elden-ring-vins/',
                     '/soulslike/database/elden-ring-vins/weapons/example/',
                     '/api/soulslike/vins/icons/100/'):
            self.assertEqual(resolve_hub_access_target(path), ('soulslike', 'elden_ring_vins'))
        for alias in ('erv', 'vins', 'elden-ring-vins', 'elden_ring_vins'):
            request = RequestFactory().get('/soulslike/database/', {'game': alias})
            self.assertIn(('soulslike', 'elden_ring_vins'), resolve_request_hub_access_targets(request))

    @patch('app.questlog_web.hub_access.cache.get')
    def test_old_cached_policy_does_not_open_new_vins_page(self, cached):
        old_policy = _default_policy()
        del old_policy['hubs']['soulslike']['pages']['elden_ring_vins']
        cached.return_value = old_policy
        self.assertEqual(effective_access_mode('soulslike', 'elden_ring_vins'), ACCESS_VIP_STAFF)

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    @patch('app.questlog_web.hub_access.load_hub_access_policy', side_effect=lambda: _default_policy())
    def test_anonymous_vins_hub_and_json_are_blocked(self, policy, user):
        middleware = HubAccessMiddleware(lambda request: HttpResponse())
        response = middleware.process_view(RequestFactory().get('/soulslike/elden-ring-vins/'), lambda request: None, (), {})
        self.assertEqual(response.status_code, 302)
        response = middleware.process_view(RequestFactory().get('/api/soulslike/vins/icons/100/'), lambda request: None, (), {})
        self.assertEqual(response.status_code, 401)

    def test_newly_registered_hub_is_listed_and_restricted_by_default(self):
        definition = {
            'name': 'Future Hub',
            'prefixes': ('/future-hub/',),
            'pages': {
                'home': {
                    'name': 'Hub home',
                    'prefixes': ('/future-hub/',),
                    'exact': True,
                },
            },
        }
        with patch.dict(HUB_ACCESS_CATALOG, {'future_hub': definition}):
            policy = _default_policy()
            self.assertEqual(
                policy['hubs']['future_hub']['mode'], ACCESS_VIP_STAFF,
            )
            self.assertEqual(
                policy['hubs']['future_hub']['pages']['home'], PAGE_INHERIT,
            )
            admin_catalog = access_catalog_for_admin(policy=policy)
            self.assertIn(
                ('future_hub', ACCESS_VIP_STAFF),
                {(hub['key'], hub['mode']) for hub in admin_catalog},
            )

    def test_helldivers_defaults_restricted_while_existing_hubs_stay_public(self):
        policy = _default_policy()
        self.assertEqual(policy['hubs']['helldivers_2']['mode'], ACCESS_VIP_STAFF)
        self.assertEqual(
            policy['hubs']['helldivers_2']['pages']['home'], ACCESS_PUBLIC,
        )
        self.assertEqual(policy['hubs']['soulslike']['mode'], ACCESS_PUBLIC)
        self.assertEqual(policy['hubs']['ffxiv']['mode'], ACCESS_PUBLIC)
        self.assertEqual(policy['hubs']['survival']['mode'], ACCESS_PUBLIC)

    def test_page_override_wins_and_inherit_uses_hub_mode(self):
        policy = _default_policy()
        policy['hubs']['helldivers_2']['pages']['armory'] = ACCESS_PUBLIC
        self.assertEqual(
            effective_access_mode('helldivers_2', 'armory', policy=policy),
            ACCESS_PUBLIC,
        )

    def test_admin_catalog_marks_landing_pages_always_public(self):
        policy = _default_policy()
        policy['hubs']['helldivers_2']['mode'] = ACCESS_VIP_STAFF
        policy['hubs']['helldivers_2']['pages']['home'] = PAGE_INHERIT
        helldivers = next(
            hub for hub in access_catalog_for_admin(policy=policy)
            if hub['key'] == 'helldivers_2'
        )
        home = next(page for page in helldivers['pages'] if page['key'] == 'home')
        self.assertTrue(home['is_landing'])
        self.assertEqual(home['effective_mode'], ACCESS_PUBLIC)
        self.assertEqual(
            effective_access_mode('helldivers_2', 'command', policy=policy),
            ACCESS_VIP_STAFF,
        )

    def test_explicit_inherit_survives_normalization(self):
        policy = _normalized_policy({
            'hubs': {
                'helldivers_2': {
                    'mode': ACCESS_VIP_STAFF,
                    'pages': {'home': PAGE_INHERIT},
                },
            },
        })
        self.assertEqual(
            policy['hubs']['helldivers_2']['pages']['home'], PAGE_INHERIT,
        )

    def test_invalid_saved_keys_and_modes_are_ignored(self):
        policy = _normalized_policy({
            'hubs': {
                'helldivers_2': {
                    'mode': 'anyone_who_guesses_the_url',
                    'pages': {'armory': 'invalid', 'unknown': ACCESS_PUBLIC},
                },
                'unknown': {'mode': ACCESS_PUBLIC},
            },
        })
        self.assertEqual(policy, _default_policy())

    @patch('app.questlog_web.hub_access.cache.set', side_effect=PermissionError)
    @patch('app.questlog_web.hub_access.get_db_session', side_effect=RuntimeError)
    @patch('app.questlog_web.hub_access.cache.get', side_effect=PermissionError)
    @patch('app.questlog_web.hub_access.logger')
    def test_cache_and_database_failure_deny_functional_hubs_safely(
        self, _logger, _cache_get, _db, _cache_set,
    ):
        policy = load_hub_access_policy()
        self.assertEqual(policy, _failure_policy())
        for hub in ('soulslike', 'ffxiv', 'survival', 'helldivers_2'):
            self.assertEqual(policy['hubs'][hub]['mode'], ACCESS_VIP_STAFF)
        self.assertEqual(
            policy['hubs']['helldivers_2']['pages']['home'], ACCESS_PUBLIC,
        )

    @patch('app.questlog_web.hub_access.cache.set')
    @patch('app.questlog_web.hub_access.cache.get', return_value=None)
    @patch('app.questlog_web.hub_access.logger')
    def test_malformed_stored_policy_fails_closed(
        self, _logger, _cache_get, _cache_set,
    ):
        row = SimpleNamespace(value=json.dumps({
            'hubs': {'soulslike': {'mode': 'broken', 'pages': {}}},
        }))
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = row
        manager = MagicMock()
        manager.__enter__.return_value = db
        with patch(
            'app.questlog_web.hub_access.get_db_session',
            return_value=manager,
        ):
            policy = load_hub_access_policy()
        self.assertEqual(policy, _failure_policy())

    def test_vip_mod_and_admin_are_allowed_but_regular_members_are_not(self):
        base = {'is_banned': False, 'is_disabled': False}
        self.assertTrue(hub_user_allowed(SimpleNamespace(**base, is_vip=True), ACCESS_VIP_STAFF))
        self.assertTrue(hub_user_allowed(SimpleNamespace(**base, is_mod=True), ACCESS_VIP_STAFF))
        self.assertTrue(hub_user_allowed(SimpleNamespace(**base, is_admin=True), ACCESS_VIP_STAFF))
        self.assertFalse(hub_user_allowed(SimpleNamespace(**base), ACCESS_VIP_STAFF))
        self.assertFalse(hub_user_allowed(SimpleNamespace(**{
            **base, 'is_vip': True, 'is_banned': True,
        }), ACCESS_VIP_STAFF))

    def test_longest_page_prefix_wins(self):
        self.assertEqual(
            resolve_hub_access_target('/helldivers-2/armory/'),
            ('helldivers_2', 'armory'),
        )
        self.assertEqual(
            resolve_hub_access_target('/soulslike/mortal-shell-2/weapons/'),
            ('soulslike', 'mortal_shell_2'),
        )
        self.assertEqual(
            resolve_hub_access_target('/api/soulslike/builds/browse/'),
            ('soulslike', 'builds'),
        )
        self.assertEqual(
            resolve_hub_access_target('/api/ffxiv/triad/cards/'),
            ('ffxiv', 'triple_triad'),
        )
        self.assertEqual(
            resolve_hub_access_target('/hosted-games/'),
            ('survival', 'hosted_games'),
        )
        self.assertEqual(
            resolve_hub_access_target('/ffxiv/apply/'),
            ('ffxiv', 'application'),
        )
        self.assertEqual(
            resolve_hub_access_target('/helldivers-2/future-page/'),
            ('helldivers_2', None),
        )
        self.assertIsNone(resolve_hub_access_target('/game-hubs/'))

    def test_product_api_and_media_prefixes_follow_their_page_policy(self):
        self.assertEqual(
            resolve_hub_access_target('/api/survival/enshrouded/search/'),
            ('survival', 'enshrouded'),
        )
        self.assertEqual(
            resolve_hub_access_target('/api/survival/enshrouded/items/coal/'),
            ('survival', 'enshrouded'),
        )
        for path in (
            '/api/soulslike/data/nrftw-media/rev/items/1.png',
            '/api/soulslike/data/nrftw-entity-media/rev/wolf.png',
            '/api/soulslike/data/nrftw-world-media/rev/areas/1.png',
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    resolve_hub_access_target(path),
                    ('soulslike', 'no_rest_for_the_wicked'),
                )
        self.assertEqual(
            resolve_hub_access_target('/api/soulslike/data/manifest/'),
            ('soulslike', 'database'),
        )

    def test_query_selected_game_adds_its_policy_target(self):
        request = RequestFactory().get(
            '/soulslike/builder/?game=remnant_2',
        )
        self.assertEqual(
            resolve_request_hub_access_targets(request),
            (('soulslike', 'builds'), ('soulslike', 'remnant_2')),
        )

    def test_generic_nrftw_dataset_adds_the_nrftw_policy_target(self):
        request = RequestFactory().get(
            '/api/soulslike/data/nrftw_items/active-revision/',
        )
        self.assertEqual(
            resolve_request_hub_access_targets(request),
            (
                ('soulslike', 'database'),
                ('soulslike', 'no_rest_for_the_wicked'),
            ),
        )

    def test_policy_and_audit_share_one_commit(self):
        policy = _default_policy()
        row = SimpleNamespace(
            value=json.dumps(policy), updated_at=0,
        )
        db = MagicMock()
        db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = row
        manager = MagicMock()
        manager.__enter__.return_value = db
        request = SimpleNamespace(
            web_user=SimpleNamespace(id=7, username='Admin'),
            META={},
        )
        with patch(
            'app.questlog_web.hub_access.get_db_session',
            return_value=manager,
        ), patch('app.questlog_web.hub_access.cache.set'):
            save_hub_access_policy(
                policy,
                expected_revision=policy_revision(policy),
                audit_request=request,
                audit_details={'target': 'soulslike'},
            )
        self.assertEqual(db.commit.call_count, 1)
        self.assertEqual(db.add.call_count, 1)


class HubAccessMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = HubAccessMiddleware(lambda request: HttpResponse('ok'))
        cache.set(CACHE_KEY, _default_policy(), 60)

    def tearDown(self):
        cache.delete(CACHE_KEY)

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_guest_is_redirected_to_login_with_local_return_path(self, _get_user):
        request = self.factory.get('/helldivers-2/armory/')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('questlog_web_login'), response['Location'])
        self.assertIn('next=%2Fhelldivers-2%2Farmory%2F', response['Location'])

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_guest_can_open_helldivers_landing_with_locked_tools(self, _get_user):
        request = self.factory.get('/helldivers-2/')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertIsNone(response)
        self.assertTrue(request.hub_landing_access['has_locked_tools'])
        self.assertIn(
            '/helldivers-2/armory/',
            request.hub_landing_access['locked_prefixes'],
        )

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_every_hub_landing_remains_public_when_hub_is_restricted(self, _get_user):
        policy = _default_policy()
        for hub in policy['hubs'].values():
            hub['mode'] = ACCESS_VIP_STAFF
            for page_key in hub['pages']:
                hub['pages'][page_key] = PAGE_INHERIT
        cache.set(CACHE_KEY, policy, 60)
        for path in ('/soulslike/', '/survival/', '/ffxiv/', '/helldivers-2/'):
            request = self.factory.get(path)
            response = self.middleware.process_view(
                request, lambda request: None, (), {},
            )
            self.assertIsNone(response, path)
            self.assertTrue(
                request.hub_landing_access['has_locked_tools'], path,
            )

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_guest_cannot_open_planetary_database(self, _get_user):
        request = self.factory.get('/helldivers-2/planets/')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertEqual(response.status_code, 302)
        self.assertIn(
            'next=%2Fhelldivers-2%2Fplanets%2F', response['Location'],
        )

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_guest_api_request_gets_json_401(self, _get_user):
        request = self.factory.get('/api/helldivers-2/command/')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(json.loads(response.content)['code'], 'hub_access_required')

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_restricted_query_selected_game_cannot_use_public_builder(self, _get_user):
        policy = _default_policy()
        policy['hubs']['soulslike']['pages']['builds'] = ACCESS_PUBLIC
        policy['hubs']['soulslike']['pages']['remnant_2'] = ACCESS_VIP_STAFF
        cache.set(CACHE_KEY, policy, 60)
        request = self.factory.get('/soulslike/builder/?game=remnant_2')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertEqual(response.status_code, 302)

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_default_builder_game_cannot_bypass_elden_ring_policy(self, _get_user):
        policy = _default_policy()
        policy['hubs']['soulslike']['pages']['builds'] = ACCESS_PUBLIC
        policy['hubs']['soulslike']['pages']['elden_ring'] = ACCESS_VIP_STAFF
        cache.set(CACHE_KEY, policy, 60)
        request = self.factory.get('/soulslike/builder/')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertEqual(response.status_code, 302)

    @patch('app.questlog_web.helpers.get_web_user')
    def test_moderator_can_enter_restricted_hub(self, get_user):
        get_user.return_value = SimpleNamespace(
            is_vip=False, is_mod=True, is_admin=False,
            is_banned=False, is_disabled=False,
        )
        request = self.factory.get('/helldivers-2/armory/')
        response = self.middleware.process_view(request, lambda request: None, (), {})
        self.assertIsNone(response)
        self.assertIs(request.web_user, get_user.return_value)


class HelldiversHubShellTests(SimpleTestCase):
    def test_public_route_renders_normal_hub_without_login_redirect(self):
        response = self.client.get(
            reverse('questlog_web_helldivers_2'),
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Spread Managed Democracy')
        self.assertContains(response, 'Command Center')
        self.assertContains(
            response,
            '/communities/13th-heavy-infantry-division/',
        )

    def test_route_and_navigation_entry_exist(self):
        self.assertEqual(reverse('questlog_web_helldivers_2'), '/helldivers-2/')
        self.assertEqual(
            reverse('questlog_web_helldivers_2_command'),
            '/helldivers-2/command/',
        )
        self.assertEqual(
            reverse('questlog_web_helldivers_2_planets'),
            '/helldivers-2/planets/',
        )
        with open('app/questlog_web/navigation.py', encoding='utf-8') as source:
            navigation = source.read()
        self.assertIn('"Helldivers 2"', navigation)
        self.assertIn('"questlog_web_helldivers_2"', navigation)

    def test_public_placeholder_preserves_creator_credit_and_brand_icon(self):
        get_template('helldivers_2/hub.html')
        get_template('helldivers_2/preview.html')
        get_template('questlog_web/hub_access_required.html')
        with open(
            'app/helldivers_2/templates/helldivers_2/preview.html',
            encoding='utf-8',
        ) as source:
            template = source.read()
        self.assertIn('Original Helldivers Hub created by', template)
        self.assertIn('Drecq', template)
        self.assertIn("questlog_web_public_profile' 'Drecq'", template)
        self.assertIn(
            "questlog_web_community_detail_slug' '13th-heavy-infantry-division'",
            template,
        )
        self.assertIn(
            "questlog_web_community_detail_slug' 'casual-heroes'",
            template,
        )
        self.assertNotIn('questlog.com/casual-heroes.com', template)
        self.assertIn('Integrated with <a', template)
        self.assertIn('>Casual Heroes</a>', template)
        self.assertIn("helldivers_2/img/HD2.png", template)
        self.assertIn('Work in Progress', template)
        self.assertIn('will open soon', template)

    def test_public_and_authorized_hubs_publish_hd2_link_preview_metadata(self):
        expected = (
            'Helldivers 2: Super Earth Operations Hub | QuestLog',
            'Build Helldiver loadouts, browse the armory',
            '690fd4893_generated_image.png',
            'https://questlog.casual-heroes.com/helldivers-2/',
        )
        for name in ('preview.html', 'hub.html'):
            with open(
                f'app/helldivers_2/templates/helldivers_2/{name}',
                encoding='utf-8',
            ) as source:
                template = source.read()
            for value in expected:
                self.assertIn(value, template)

    def test_hub_view_always_renders_normal_landing(self):
        from app.helldivers_2.views import helldivers_2_hub

        request = SimpleNamespace(web_user=None)
        with patch('app.helldivers_2.views.render') as render_view:
            helldivers_2_hub.__wrapped__(request)
        self.assertEqual(
            render_view.call_args.args[1],
            'helldivers_2/hub.html',
        )

    def test_authorized_shell_retains_supplied_sections(self):
        with open(
            'app/helldivers_2/templates/helldivers_2/hub.html',
            encoding='utf-8',
        ) as source:
            template = source.read()
        for title in (
            'Command Center', 'Character Builder', 'Armory',
            'Super Destroyer', 'War Records', 'Planetary Database',
        ):
            self.assertIn(title, template)
        self.assertIn("questlog_web_helldivers_2_command", template)
        self.assertIn("questlog_web_helldivers_2_planets", template)
        get_template('helldivers_2/command_center.html')
        get_template('helldivers_2/planets.html')

    def test_every_helldivers_attribution_links_both_communities(self):
        for template_name in (
            'preview.html',
            'hub.html',
            'command_center.html',
            'planets.html',
        ):
            with open(
                f'app/helldivers_2/templates/helldivers_2/{template_name}',
                encoding='utf-8',
            ) as source:
                template = source.read()
            self.assertIn(
                "questlog_web_community_detail_slug' '13th-heavy-infantry-division'",
                template,
            )
            self.assertIn(
                "questlog_web_community_detail_slug' 'casual-heroes'",
                template,
            )

    def test_helldivers_selected_navigation_is_readable_without_tailwind_rebuild(self):
        for template_name in (
            'command_center.html',
            'planets.html',
        ):
            with open(
                f'app/helldivers_2/templates/helldivers_2/{template_name}',
                encoding='utf-8',
            ) as source:
                template = source.read()
            self.assertIn('.hd2-selected', template)
            self.assertIn('color:#08090b !important', template)
        with open(
            'app/helldivers_2/templates/helldivers_2/planets.html',
            encoding='utf-8',
        ) as source:
            planets_template = source.read()
        self.assertIn('No Major Order is active.', planets_template)

    def test_game_hub_navigation_order_and_hd2_icon(self):
        with open('app/questlog_web/navigation.py', encoding='utf-8') as source:
            navigation = source.read()
        ordered_labels = (
            'Soulslike Hub', 'Survival Hub',
            'Final Fantasy XIV', 'Helldivers 2',
        )
        positions = [navigation.index(label) for label in ordered_labels]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('helldivers_2/img/HD2.png', navigation)

        from app.questlog_web.landing_context import (
            build_landing_game_capabilities,
        )
        helldivers = build_landing_game_capabilities()['helldivers_2']
        self.assertEqual(
            helldivers['cover_url'],
            '/api/library/cover-fallback/?name=Helldivers%202&sid=553850',
        )
        self.assertEqual(
            helldivers['copy'],
            'Follow Major Orders, active campaigns, and Super Earth dispatches '
            'from one operations hub.',
        )
        self.assertNotIn('art_fit', helldivers)

    def test_admin_has_master_and_page_override_control(self):
        with open(
            'app/admin_operations/templates/questlog_web/admin.html',
            encoding='utf-8',
        ) as source:
            template = source.read()
        self.assertIn('Game Hub Access', template)
        self.assertIn("['inherit', 'Inherit hub']", template)
        self.assertIn('VIP + Mod + Admin', template)

    def test_hub_access_admin_api_rejects_anonymous_requests(self):
        response = self.client.get(
            reverse('questlog_web_api_admin_hub_access'),
            secure=True,
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(response.status_code, 401)

    def test_hub_access_admin_api_rejects_non_object_json(self):
        from app.questlog_web.views_admin import api_admin_hub_access

        request = RequestFactory().post(
            '/api/admin/hub-access/',
            data='[]',
            content_type='application/json',
        )
        response = inspect.unwrap(api_admin_hub_access)(request)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.content)['error'],
            'JSON body must be an object.',
        )
