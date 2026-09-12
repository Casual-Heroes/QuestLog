from pathlib import Path
from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.creator_os import (
    DDL, MARKER_TYPES, PROJECT_FORMATS, creator_os_environment_enabled,
    creator_os_user_allowed,
)
from app.questlog_web.views_creator_os import api_v1_creator_os_marker_create


class CreatorOSIsolationTests(SimpleTestCase):
    def setUp(self):
        self.admin = SimpleNamespace(id=1, username='owner', is_admin=True)
        self.tester = SimpleNamespace(id=7, username='tester', is_admin=False)

    @override_settings(IS_NON_PRODUCTION=False, CREATOR_OS_ENABLED=True, CREATOR_OS_ALLOWLIST=('tester',))
    def test_production_cannot_enable_creator_os_even_with_flag_and_allowlist(self):
        self.assertFalse(creator_os_environment_enabled())
        self.assertFalse(creator_os_user_allowed(self.admin))
        self.assertFalse(creator_os_user_allowed(self.tester))

    @override_settings(IS_NON_PRODUCTION=True, CREATOR_OS_ENABLED=True, CREATOR_OS_ALLOWLIST=())
    def test_tst_admin_is_allowed(self):
        self.assertTrue(creator_os_user_allowed(self.admin))
        self.assertFalse(creator_os_user_allowed(self.tester))

    @override_settings(IS_NON_PRODUCTION=True, CREATOR_OS_ENABLED=True, CREATOR_OS_ALLOWLIST=('tester',))
    def test_tst_allowlisted_creator_is_allowed(self):
        self.assertTrue(creator_os_user_allowed(self.tester))

    @override_settings(IS_NON_PRODUCTION=True, CREATOR_OS_ENABLED=True)
    def test_external_marker_endpoint_does_not_accept_browser_session_auth(self):
        request = RequestFactory().post(
            '/api/v1/creator-os/markers/', data='{}', content_type='application/json'
        )
        request.web_user = self.admin
        response = api_v1_creator_os_marker_create(request)
        self.assertEqual(response.status_code, 401)


class CreatorOSFoundationTests(SimpleTestCase):
    def test_schema_keeps_creator_workflow_separate_from_game_evidence(self):
        schema = '\n'.join(DDL)
        for table in ('creator_streams', 'creator_markers', 'creator_inbox_items',
                      'creator_projects', 'creator_project_sources', 'creator_publications'):
            self.assertIn(table, schema)
        self.assertIn('run_id BIGINT NULL', schema)
        self.assertIn('play_session_id BIGINT NULL', schema)
        self.assertIn('external_event_id', schema)
        self.assertIn('occurred_at_ms', schema)
        self.assertIn('received_at_ms', schema)

    def test_first_release_supports_creator_intent_and_multiple_outputs(self):
        self.assertIn('boss_clear', MARKER_TYPES)
        self.assertIn('build_explanation', MARKER_TYPES)
        self.assertIn('guide', PROJECT_FORMATS)
        self.assertIn('short', PROJECT_FORMATS)

    def test_dashboard_is_csp_safe_and_names_real_journey_workflow(self):
        template = (Path(__file__).parent / 'questlog_web/templates/questlog_web/creator_os_dashboard.html').read_text()
        self.assertNotIn('onclick=', template)
        self.assertIn('Choose a QuestLog journey', template)
        self.assertIn('gameplay session', template)
        self.assertIn('Creator Inbox', template)
        self.assertIn('Creator compass', template)
