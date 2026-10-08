import json
from types import SimpleNamespace

from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.views_stream_arena_site import (
    api_stream_arena_loadout,
    stream_arena_loadout,
)

from app.questlog_web.labs import (
    LABS_FEATURES,
    labs_catalog_for,
    labs_feature_allowed,
    labs_feature_required,
    labs_user_allowed,
)
from app.questlog_web.navigation import build_primary_navigation


def _user(**overrides):
    values = {
        'id': 10,
        'username': 'member',
        'is_vip': False,
        'is_mod': False,
        'is_admin': False,
        'is_banned': False,
        'is_disabled': False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class LabsPolicyTests(SimpleTestCase):
    def test_base_policy_allows_only_approved_roles(self):
        self.assertFalse(labs_user_allowed(_user()))
        self.assertTrue(labs_user_allowed(_user(is_vip=True)))
        self.assertTrue(labs_user_allowed(_user(is_mod=True)))
        self.assertTrue(labs_user_allowed(_user(is_admin=True)))
        self.assertFalse(labs_user_allowed(_user(is_admin=True, is_banned=True)))

    def test_unknown_feature_fails_closed(self):
        self.assertFalse(labs_feature_allowed(_user(is_admin=True), 'unknown'))

    @override_settings(QUESTLOG_LABS_FEATURE_GRANTS={'stream_arena': ('allowed',)})
    def test_optional_feature_grant_narrows_base_eligibility(self):
        self.assertTrue(labs_feature_allowed(
            _user(username='allowed', is_vip=True), 'stream_arena',
        ))
        self.assertFalse(labs_feature_allowed(
            _user(username='different', is_vip=True), 'stream_arena',
        ))
        self.assertFalse(labs_feature_allowed(
            _user(username='allowed'), 'stream_arena',
        ))

    def test_catalog_contains_the_approved_controlled_experiments(self):
        self.assertEqual(
            set(LABS_FEATURES),
            {'creator_os', 'learning_os', 'stream_arena'},
        )
        self.assertEqual(len(labs_catalog_for(_user(is_vip=True))), 3)
        self.assertEqual(labs_catalog_for(_user()), [])

    def test_page_and_api_decorators_deny_an_ordinary_member(self):
        request = RequestFactory().get('/labs-only/')
        request.web_user = _user()
        request._messages = []

        api_view = labs_feature_required('stream_arena', api=True)(
            lambda _request: None
        )
        response = api_view(request)
        self.assertEqual(response.status_code, 403)

    def test_navigation_exposes_one_labs_entry_only_when_eligible(self):
        member = build_primary_navigation(_user())
        vip = build_primary_navigation(_user(is_vip=True))
        self.assertNotIn('labs', {item['key'] for item in member['conditional']})
        self.assertEqual(
            [item['key'] for item in vip['conditional']].count('labs'), 1,
        )

    def test_direct_stream_arena_page_and_api_fail_closed(self):
        page_request = RequestFactory().get('/stream-arena/loadout/')
        page_request.web_user = _user()
        page_request.session = {}
        page_request._messages = FallbackStorage(page_request)
        page_gate = stream_arena_loadout.__wrapped__.__wrapped__
        page = page_gate(page_request)

        api_request = RequestFactory().post(
            '/api/stream-arena/loadout/', data='{}',
            content_type='application/json',
        )
        api_request.web_user = _user()
        api_gate = api_stream_arena_loadout.__wrapped__.__wrapped__
        api = api_gate(api_request)
        self.assertEqual(page.status_code, 302)
        self.assertEqual(page['Location'], '/my-questlog/')
        self.assertEqual(api.status_code, 403)
        self.assertEqual(
            json.loads(api.content)['error'],
            'QuestLog Labs access required.',
        )
