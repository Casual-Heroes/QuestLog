"""Guest planning shares the existing device vault, never account/Tracker authority."""
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase,RequestFactory,override_settings
from django.core.cache import cache
from app.questlog_web.hub_access import CACHE_KEY,_default_policy
from . import workspace as w


@override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class GuestTests(SimpleTestCase):
    def setUp(self):
        self.policy=_default_policy()
        self.policy['hubs']['ffxiv']['pages']['journeys']='public'
        cache.set(CACHE_KEY,self.policy,60)
        self.addCleanup(cache.clear)
        self.enterContext(patch('app.questlog_web.helpers.get_web_user',return_value=None))
        self.database=self.enterContext(patch.object(w,'get_db_session',side_effect=AssertionError('No guest database access')))

    def test_public_guest_index_has_local_vault_and_no_login_redirect(self):
        response=w.page(RequestFactory().get(w.ROOT))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Your FFXIV Journey.')
        self.assertContains(response,'device_journey_vault.js')
        self.assertContains(response,'Save on This Device')
        self.assertContains(response,'not uploaded automatically')
        self.database.assert_not_called()

    def test_guest_cannot_post_to_account_create(self):
        request=RequestFactory().post(w.ROOT,{'build_name':'Not an account record'})
        request._dont_enforce_csrf_checks=True
        self.assertEqual(w.page(request).status_code,401)
        self.database.assert_not_called()

    def test_guest_does_not_receive_a_private_account_record(self):
        with (patch.object(w, 'get_db_session'),
              patch.object(w.sharing, 'canonical_row', return_value={
                  'user_id': 1, 'is_public': False, 'build_name': 'Private Fixture',
              }),
              patch.object(w.sharing, 'render_view') as render):
            response = w.page(RequestFactory().get(w.ROOT + 'a' * 22 + '/'), token='a' * 22)
        self.assertEqual(response.status_code, 404)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertNotContains(response, 'Private Fixture', status_code=404)
        render.assert_not_called()

    def test_guest_snapshot_still_requires_login(self):
        self.assertEqual(w.snapshot(RequestFactory().get(w.API+'a'*22+'/state/'),'a'*22).status_code,401)
        self.database.assert_not_called()

    def test_development_restriction_is_not_bypassed_by_guest_mode(self):
        cache.set(CACHE_KEY,_default_policy(),60)
        self.assertEqual(w.page(RequestFactory().get(w.ROOT)).status_code,403)
        self.database.assert_not_called()
