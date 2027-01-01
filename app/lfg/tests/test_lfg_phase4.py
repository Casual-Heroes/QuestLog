from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from requests import HTTPError

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.lfg_delivery import (
    _bot_is_installed,
    request_community_webhook,
    validate_community_webhook_url,
)
from app.questlog_web.lfg_service import (
    LFGError,
    LFGMutation,
    _group_experience_payload,
    archive_stale_groups,
    group_archive_window_days,
    group_experience,
    repost_group_to_feed,
    transition_group,
    update_group,
)
from app.questlog_web.views_discovery import (
    _lfg_attention_reasons,
    _community_event_has_ended,
    _discord_api_error,
    _discord_event_payload,
    _sync_native_discord_event,
    api_lfg_status,
)
from app.questlog_web.api_v1_lfg import (
    _delivery_ack_is_acceptable,
    api_v1_lfg_detail,
)


class LFGPhase4ContractTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = Path(__file__).resolve().parents[2]
        legacy_root = app_root / 'questlog_web'
        lfg_root = app_root / 'lfg'
        cls.discovery = (
            app_root / 'discovery_library' / 'views_discovery.py'
        ).read_text(encoding='utf-8')
        cls.pages = (legacy_root / 'views_pages.py').read_text(encoding='utf-8')
        cls.urls = (legacy_root / 'urls.py').read_text(encoding='utf-8')
        cls.delivery = (lfg_root / 'lfg_delivery.py').read_text(encoding='utf-8')
        cls.service = (lfg_root / 'lfg_service.py').read_text(encoding='utf-8')
        cls.api_v1 = (lfg_root / 'api_v1_lfg.py').read_text(encoding='utf-8')
        cls.api_auth = (lfg_root / 'lfg_api_auth.py').read_text(encoding='utf-8')
        cls.schema = (lfg_root / 'lfg_portability_schema.py').read_text(encoding='utf-8')
        cls.bot_dashboard = (
            app_root / 'fluxer_guild' / 'views.py'
        ).read_text(encoding='utf-8')
        cls.phase_review = (
            app_root / 'docs' / 'questlog_phase4_lfg_review.md'
        ).read_text(encoding='utf-8')
        cls.community = (
            app_root / 'communities_social' / 'templates' / 'questlog_web' / 'community_detail.html'
        ).read_text(encoding='utf-8')
        cls.communities = (
            app_root / 'communities_social' / 'templates' / 'questlog_web' / 'communities.html'
        ).read_text(encoding='utf-8')
        cls.create = (
            lfg_root / 'templates' / 'questlog_web' / 'lfg_create.html'
        ).read_text(encoding='utf-8')
        cls.detail = (
            lfg_root / 'templates' / 'questlog_web' / 'lfg_detail.html'
        ).read_text(encoding='utf-8')

    def test_webhook_validation_is_platform_and_endpoint_specific(self):
        discord = 'https://discord.com/api/webhooks/123456/token-value'
        fluxer = 'https://fluxer.app/api/webhooks/123456/token-value'
        self.assertEqual(validate_community_webhook_url(discord, 'discord'), discord)
        self.assertEqual(validate_community_webhook_url(fluxer, 'fluxer'), fluxer)
        self.assertIsNone(validate_community_webhook_url(discord, 'fluxer'))
        self.assertIsNone(validate_community_webhook_url('http://discord.com/api/webhooks/1/x'))
        self.assertIsNone(validate_community_webhook_url('https://evil.discord.com/api/webhooks/1/x'))
        self.assertIsNone(validate_community_webhook_url('https://discord.com/channels/1/2'))
        self.assertIsNone(validate_community_webhook_url('https://user:pass@discord.com/api/webhooks/1/x'))

    def test_hosted_fluxer_webhook_uses_exact_https_host_and_path(self):
        for prefix in ('api', 'api/v1'):
            url = f'https://fluxer.com/{prefix}/webhooks/123456/fixture-token'
            self.assertEqual(validate_community_webhook_url(url, 'fluxer'), url)
            self.assertIsNone(validate_community_webhook_url(url, 'discord'))
        for url in (
            'https://fluxer.com.example.test/api/v1/webhooks/1/fixture',
            'https://fluxer.com:8443/api/v1/webhooks/1/fixture',
            'https://fluxer.com/help/webhooks/1/fixture',
            'https://fluxer.com/api/webhooks/1/fixture/messages/2',
            'https://fluxer.com/api/webhooks/1/fixture?next=example',
        ):
            self.assertIsNone(validate_community_webhook_url(url, 'fluxer'))
        send = MagicMock(return_value=SimpleNamespace(status_code=307))
        with self.assertRaises(HTTPError):
            request_community_webhook(send, 'https://fluxer.com/api/webhooks/1/fixture')
        send.assert_called_once_with('https://fluxer.com/api/webhooks/1/fixture', allow_redirects=False)

    def test_create_no_longer_implicitly_fans_out_to_the_network(self):
        create_start = self.discovery.index('def api_lfg_list(request):')
        list_start = self.discovery.index('    # GET - list groups;', create_start)
        create_operation = self.discovery[create_start:list_start]
        self.assertIn('deliver_community_lfg(group.id)', create_operation)
        self.assertNotIn('_fluxer_lfg_post(', create_operation)
        self.assertIn("network_requested = bool(data.pop('broadcast_network', False))", create_operation)
        self.assertIn('if network_requested:', create_operation)

    def test_platform_voice_and_communication_are_distinct(self):
        experience = _group_experience_payload({
            'gaming_platform': 'cross-platform',
            'voice_service': 'Discord',
            'communication_preference': 'voice_optional',
        })
        self.assertEqual(experience['gaming_platform'], 'cross-platform')
        self.assertEqual(experience['voice_service'], 'Discord')
        self.assertEqual(
            experience['communication_preference'], 'voice_optional',
        )
        group = SimpleNamespace(voice_platform='Discord')
        stored = group_experience(group, {
            'group_values': {'_questlog_play_together': experience},
        })
        self.assertEqual(stored['gaming_platform_label'], 'Cross-platform')
        self.assertEqual(stored['communication_label'], 'Voice optional')

    def test_required_voice_requires_a_service(self):
        with self.assertRaises(LFGError) as raised:
            _group_experience_payload({
                'gaming_platform': 'pc',
                'communication_preference': 'voice_required',
            })
        self.assertEqual(raised.exception.details['field'], 'voice_service')

    def test_action_needed_has_concrete_creator_reasons(self):
        group = SimpleNamespace(
            status='open',
            scheduled_time=10_000,
            duration_hours=2,
            group_size=4,
            current_size=2,
            started_at=None,
        )
        reasons = _lfg_attention_reasons(group, 9_000)
        self.assertIn('Group starts within two hours', reasons)
        self.assertIn('2 open seats before start', reasons)

        flexible = SimpleNamespace(
            status='open',
            scheduled_time=None,
            duration_hours=2,
            group_size=4,
            current_size=1,
            started_at=None,
        )
        self.assertEqual(_lfg_attention_reasons(flexible, 9_000), [])

    def test_community_create_flow_carries_canonical_community_id(self):
        self.assertIn(
            "community_id:   lockedCommunityId || document.getElementById('communityId')?.value || null",
            self.create,
        )
        self.assertIn('community_id={{ community_id }}', self.community)
        self.assertIn('community_id=community.id if community else None', self.service)

    def test_home_community_and_network_broadcast_are_independent(self):
        self.assertIn('broadcast_network: broadcastChecked', self.create)
        self.assertNotIn(
            'csrfFetch(`/api/lfg/${newLfgId}/broadcast-network/`',
            self.create,
        )
        self.assertIn(
            "network_requested = bool(data.pop('broadcast_network', False))",
            self.discovery,
        )
        self.assertIn(
            "network_delivery = _broadcast_lfg_to_network(",
            self.discovery,
        )
        self.assertIn('Home community', self.create)
        self.assertIn('Also broadcast to QuestLog Network', self.create)

    def test_delivery_is_bot_first_with_webhook_fallback(self):
        bot_choice = 'if config.channel_id and _bot_is_installed(db, platform, config.guild_id):'
        webhook_choice = 'elif validate_community_webhook_url(url, platform):'
        self.assertIn(bot_choice, self.delivery)
        self.assertIn(webhook_choice, self.delivery)
        self.assertLess(self.delivery.index(bot_choice), self.delivery.index(webhook_choice))
        self.assertIn('def enqueue_webhook_fallback(', self.delivery)
        self.assertIn('webhook_fallback_queued', self.api_v1)
        self.assertIn('result in {"permission_missing", "destination_missing"}', self.api_v1)

    def test_network_uses_shared_outbox_and_excludes_home_community(self):
        self.assertIn('def enqueue_lfg_network_delivery(', self.delivery)
        self.assertIn('if destination_key in home_keys:', self.delivery)
        start = self.discovery.index('def _broadcast_lfg_to_network(')
        end = self.discovery.index('def api_lfg_broadcast_network(', start)
        broadcast_flow = self.discovery[start:end]
        self.assertIn('deliver_network_lfg(group_id)', broadcast_flow)
        self.assertNotIn('INSERT INTO discord_pending_broadcasts', broadcast_flow)
        self.assertIn('network_member', self.delivery)
        self.assertIn('network_status != "approved"', self.delivery)

    def test_bot_presence_comes_from_synced_provider_state(self):
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (1,)
        self.assertTrue(_bot_is_installed(db, 'discord', '12345'))
        sql = str(db.execute.call_args.args[0])
        self.assertIn('bot_present', sql)
        self.assertIn('guilds', sql)

    def test_survival_lfg_role_defaults_exist_before_form_submission(self):
        self.assertIn(
            'survival: {tank: 2, healer: 1, dps: 2, support: 1}',
            self.create,
        )
        self.assertIn('const canonicalSlots = currentCanonicalSchema', self.create)
        self.assertIn("slot: slot.legacy_slot || slot.slot", self.create)
        self.assertIn('? SCHEMA_SLOT_DEFAULTS.survival', self.create)
        self.assertNotIn(
            'const SCHEMA_SLOT_DEFAULTS = {tank: 1, healer: 1, dps: 3, support: 1}',
            self.create,
        )

    def test_webhook_delivery_has_forum_thread_and_text_channel_fallback(self):
        self.assertIn('"thread_name": embed_data["thread_name"]', self.delivery)
        self.assertIn('payload.pop("thread_name", None)', self.delivery)
        self.assertIn('refresh_community_webhook_lfg', self.delivery)

    def test_community_webhook_secrets_are_encrypted_at_rest(self):
        self.assertIn('store_webhook_secret(event_discord_url)', self.discovery)
        self.assertIn('store_webhook_secret(url)', self.discovery)
        self.assertIn("'event_discord_webhook_url': '' if is_owner else None", self.discovery)
        self.assertIn("'event_discord_webhook_configured':", self.discovery)
        self.assertIn('url = read_webhook_secret(stored)', self.discovery)
        self.assertIn('_ENCRYPTED_PREFIX = "fernet:"', self.delivery)

    def test_owner_can_find_lfg_delivery_from_both_community_surfaces(self):
        self.assertIn('id="ownerDeliveryBtn"', self.community)
        self.assertIn('>Delivery</button>', self.community)
        self.assertIn('id="editLfgDeliveryDiscordWebhook"', self.communities)
        self.assertIn('id="editEventDeliveryDiscordWebhook"', self.communities)
        self.assertIn('data-save-community-delivery', self.communities)

    def test_lfg_and_scheduled_event_destinations_are_not_shared(self):
        self.assertIn('event_type == "lfg_announce"', self.delivery)
        self.assertNotIn('(\"discord\", \"discord_webhook_url\")', self.delivery)
        self.assertIn('event_discord_webhook_url', self.discovery)
        self.assertIn('lfg_discord_webhook_url', self.discovery)

    def test_community_event_form_supports_non_game_activities_and_native_discord(self):
        self.assertIn('value="movie_night"', self.community)
        self.assertIn('value="watch_party"', self.community)
        self.assertIn('id="evDiscordNative"', self.community)
        self.assertIn('create_discord_event: discordNative', self.community)
        self.assertIn('retryDiscordEvent(', self.community)
        self.assertIn('Retry Discord', self.community)

    def test_discord_native_event_payload_is_external_and_recurring(self):
        community = SimpleNamespace(name='Casual Heroes')
        event = SimpleNamespace(
            id=393,
            title='The Bonfire Sessions',
            description='Chill together.',
            game_tag_name='Space Marine 2',
            activity_type='game_night',
            location='Community Discord',
            starts_at=1787000400,
            duration_mins=120,
            recurrence='weekly',
        )
        payload = _discord_event_payload(community, event)
        link = 'https://questlog.casual-heroes.com/communities/casual-heroes/events/393/'
        self.assertTrue(payload['description'].endswith(link))
        event.description = 'x' * 1500
        long_description = _discord_event_payload(community, event)['description']
        self.assertLessEqual(len(long_description), 1000)
        self.assertTrue(long_description.endswith(link))
        self.assertEqual(payload['entity_type'], 3)
        self.assertIsNone(payload['channel_id'])
        self.assertEqual(payload['entity_metadata']['location'], 'Community Discord')
        self.assertEqual(payload['recurrence_rule']['frequency'], 1)
        self.assertEqual(payload['recurrence_rule']['interval'], 1)
        self.assertNotIn('end', payload['recurrence_rule'])
        self.assertNotIn('count', payload['recurrence_rule'])
        self.assertNotIn('by_year_day', payload['recurrence_rule'])

    def test_community_event_is_in_progress_until_its_duration_ends(self):
        event = SimpleNamespace(starts_at=1_000, duration_mins=120)
        self.assertFalse(_community_event_has_ended(event, now=1_001))
        self.assertFalse(_community_event_has_ended(event, now=8_199))
        self.assertTrue(_community_event_has_ended(event, now=8_200))

    def test_discord_form_error_does_not_expose_upstream_body(self):
        response = MagicMock(status_code=400)
        response.json.return_value = {
            'message': 'Invalid Form Body',
            'errors': {
                'scheduled_start_time': {
                    '_errors': [{'message': 'Scheduled event cannot start in the past.'}],
                },
            },
        }
        detail = _discord_api_error(response)
        self.assertIn('Check its start time', detail)
        self.assertNotIn('Invalid Form Body', detail)
        response.json.assert_not_called()

    @patch.dict('os.environ', {'DISCORD_BOT_TOKEN': 'test-token'})
    @patch('requests.delete')
    @patch('requests.get')
    def test_cancel_recovers_a_missing_discord_binding_before_delete(
        self, mock_get, mock_delete
    ):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = [{
            'id': '9988776655',
            'name': 'Community Test',
            'scheduled_start_time': '2026-08-15T00:00:00+00:00',
        }]
        mock_delete.return_value.status_code = 204
        event = SimpleNamespace(
            title='Community Test',
            starts_at=1786752000,
            discord_guild_id='248806476150210571',
            discord_scheduled_event_id=None,
            discord_sync_status=None,
            discord_sync_error=None,
        )

        result = _sync_native_discord_event(
            MagicMock(), SimpleNamespace(name='Casual Heroes'), event, action='delete'
        )

        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(event.discord_scheduled_event_id, '9988776655')
        self.assertIn('/9988776655', mock_delete.call_args.args[0])

    @patch.dict('os.environ', {'DISCORD_BOT_TOKEN': 'test-token'})
    @patch('requests.get')
    def test_cancel_does_not_hide_a_discord_permission_failure(self, mock_get):
        mock_get.return_value.status_code = 403
        mock_get.return_value.json.return_value = {'message': 'Missing Access'}
        event = SimpleNamespace(
            title='Community Test',
            starts_at=1786752000,
            discord_guild_id='248806476150210571',
            discord_scheduled_event_id=None,
            discord_sync_status=None,
            discord_sync_error=None,
        )

        result = _sync_native_discord_event(
            MagicMock(), SimpleNamespace(name='Casual Heroes'), event, action='delete'
        )

        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Missing Access', result['error'])

    def test_event_webhook_reuses_the_request_session(self):
        self.assertIn('_fire_event_webhook(db, community, event)', self.discovery)
        self.assertNotIn('_fire_event_webhook(community, event)', self.discovery)

    def test_completion_is_distinct_from_cancellation(self):
        self.assertIn("path('api/lfg/<int:group_id>/status/'", self.urls)
        self.assertIn('def api_lfg_status(request, group_id):', self.discovery)
        self.assertIn("group.completed_at = now", self.service)
        self.assertIn("'lfg_completed'", self.discovery)
        delete_start = self.pages.index('def lfg_delete(request, group_id):')
        delete_end = self.pages.index('def lfg_kick(request, group_id, user_id):', delete_start)
        self.assertNotIn("award_legacy", self.pages[delete_start:delete_end])
        self.assertIn('data-csp-click="completeGroup()"', self.detail)

    def test_explicit_delete_removes_the_bound_platform_thread(self):
        delete_start = self.pages.index('def lfg_delete(request, group_id):')
        delete_end = self.pages.index('def lfg_kick(request, group_id, user_id):', delete_start)
        delete_flow = self.pages[delete_start:delete_end]
        self.assertIn("action='delete'", delete_flow)
        self.assertIn('"delete": "delete"', self.delivery)
        self.assertIn('{"create", "update", "delete"}', self.delivery)

    def test_v1_contract_is_versioned_scoped_and_idempotent(self):
        self.assertIn("path('api/v1/lfg/'", self.urls)
        self.assertIn('"lfg:read"', self.api_auth)
        self.assertIn('"lfg:write"', self.api_auth)
        self.assertIn('"lfg:act-as"', self.api_auth)
        self.assertIn('idempotency_key_required', self.api_auth)
        self.assertIn('next_cursor', self.api_v1)
        self.assertIn('Idempotent-Replay', self.api_auth)
        self.assertIn('@require_http_methods(["GET", "PATCH", "DELETE"])', self.api_v1)
        self.assertIn('action="delete"', self.api_v1)

    def test_bot_embeds_carry_canonical_management_metadata(self):
        webhook_builder = (
            Path(__file__).resolve().parents[2]
            / 'fluxer_guild' / 'webhooks.py'
        ).read_text(encoding='utf-8')
        self.assertIn('embed_data["lfg_controls"]', webhook_builder)
        self.assertIn('"role_schema": role_schema or []', webhook_builder)

    def test_delivery_outbox_has_retry_dead_letter_and_stale_claim_recovery(self):
        self.assertIn('web_lfg_delivery_jobs', self.schema)
        self.assertIn("status = \"dead_letter\"", self.delivery)
        self.assertIn("status='retrying'", self.delivery)
        self.assertIn("last_error_code='worker_interrupted'", self.delivery)
        self.assertIn("last_error_code='bot_ack_timeout'", self.delivery)
        self.assertIn('lfg-delivery-status', self.urls)
        self.assertIn('Recent LFG delivery', self.community)

    def test_bot_delivery_is_acknowledged_before_it_is_called_delivered(self):
        self.assertIn('"delivery_job_id"', self.delivery)
        self.assertIn('"delivery_callback_url"', self.delivery)
        self.assertIn('"queued": True', self.delivery)
        self.assertIn("status = \"queued\" if outcome.get(\"queued\") else \"delivered\"", self.delivery)
        self.assertIn("path('api/v1/lfg/deliveries/<int:job_id>/'", self.urls)
        self.assertIn('def api_v1_lfg_delivery_result(request, job_id):', self.api_v1)
        self.assertIn('Delivery acknowledgement requires the lfg:act-as scope', self.api_v1)
        self.assertIn('delivery_already_completed', self.api_v1)

    def test_late_proven_bot_delivery_can_recover_an_ack_timeout(self):
        self.assertTrue(_delivery_ack_is_acceptable(
            'dead_letter', 'bot_ack_timeout', 'delivered'
        ))
        self.assertTrue(_delivery_ack_is_acceptable(
            'retrying', 'bot_ack_timeout', 'delivered'
        ))
        self.assertFalse(_delivery_ack_is_acceptable(
            'dead_letter', 'permission_missing', 'delivered'
        ))
        self.assertFalse(_delivery_ack_is_acceptable(
            'delivered', None, 'failed'
        ))

    def test_fluxer_dashboard_creation_writes_one_canonical_group(self):
        start = self.bot_dashboard.index('def api_fluxer_guild_lfg_groups(request, guild_id):')
        end = self.bot_dashboard.index('def api_fluxer_guild_lfg_group_detail(', start)
        create_flow = self.bot_dashboard[start:end]
        self.assertIn('create_canonical_lfg(', create_flow)
        self.assertIn("'platform': 'fluxer_guild'", create_flow)
        self.assertIn("'canonical_group_id': web_group.id", create_flow)
        self.assertNotIn('web_group = WebLFGGroup(', create_flow)

    def test_stale_group_archiving_uses_the_canonical_service(self):
        command = (
            Path(__file__).resolve().parents[1]
            / 'management' / 'commands' / 'archive_stale_lfg.py'
        ).read_text(encoding='utf-8')
        self.assertIn('archive_stale_groups(', command)
        self.assertNotIn('UPDATE web_lfg_groups', command)

    def test_archive_timer_and_owner_archive_controls_are_shipped(self):
        root = Path(__file__).resolve().parents[3]
        timer = root / 'deploy/systemd/questlog-lfg-archive.timer'
        service = root / 'deploy/systemd/questlog-lfg-archive.service'
        command = root / 'app/management/commands/archive_stale_lfg.py'
        delivery_command = (
            root / 'app/lfg/management/commands/process_lfg_delivery_jobs.py'
        ).read_text(encoding='utf-8')
        activity = (
            root / 'app/lfg/templates/questlog_web/lfg_my_groups.html'
        ).read_text(encoding='utf-8')
        self.assertTrue(timer.exists())
        self.assertTrue(service.exists())
        self.assertTrue(command.exists())
        self.assertIn('OnUnitActiveSec=1h', timer.read_text(encoding='utf-8'))
        self.assertIn('manage.py archive_stale_lfg', service.read_text(encoding='utf-8'))
        self.assertIn('_run_archive_maintenance_if_due()', delivery_command)
        self.assertIn('ARCHIVE_INTERVAL_SECONDS = 3600', delivery_command)
        self.assertIn("data-activity-lane=\"archived\"", activity)
        self.assertIn('repostArchivedGroup(groupId)', activity)
        self.assertIn('deleteArchivedGroup(groupId)', activity)

    def test_schedule_remains_calendar_data_not_an_archive_deadline(self):
        self.assertIn('type="datetime-local" id="scheduledTime"', self.create)
        self.assertIn('Group &amp; Raid Planner calendar', self.create)
        self.assertIn('formData.scheduled_time =', self.create)
        archive_start = self.service.index('def archive_stale_groups(')
        archive_end = self.service.index('\n\ndef list_groups(', archive_start)
        archive_flow = self.service[archive_start:archive_end]
        self.assertNotIn('scheduled_has_ended', archive_flow)
        self.assertIn('group_archive_window_days(', archive_flow)

    def test_root_is_deferred_without_porting_domain_logic(self):
        self.assertIn('Root is explicitly deferred', self.phase_review)
        self.assertIn('future TypeScript client will call this API', self.phase_review)
        self.assertNotIn('Build the smallest Root proof', self.phase_review)


class LFGDomainServiceTests(SimpleTestCase):
    def setUp(self):
        self.actor = SimpleNamespace(id=7, is_admin=False, is_mod=False)

    def _group(self, **changes):
        values = {
            'id': 44,
            'creator_id': 7,
            'status': 'open',
            'current_size': 2,
            'group_size': 4,
            'updated_at': 0,
            'started_at': None,
            'completed_at': None,
        }
        values.update(changes)
        return SimpleNamespace(**values)

    def test_completion_records_lifecycle_and_reward_eligibility(self):
        group = self._group(status='started', started_at=100)
        with patch('app.questlog_web.lfg_service.get_group', return_value=group):
            result = transition_group(MagicMock(), self.actor, group.id, 'completed')
        self.assertEqual(group.status, 'completed')
        self.assertIsNotNone(group.completed_at)
        self.assertTrue(result.completion_reward_eligible)

    def test_cancellation_never_becomes_completion(self):
        group = self._group(status='full')
        with patch('app.questlog_web.lfg_service.get_group', return_value=group):
            result = transition_group(MagicMock(), self.actor, group.id, 'cancelled')
        self.assertEqual(group.status, 'cancelled')
        self.assertFalse(result.completion_reward_eligible)
        self.assertIsNone(group.completed_at)

    def test_group_cannot_shrink_below_current_roster(self):
        group = self._group(current_size=4, group_size=6)
        with patch('app.questlog_web.lfg_service.get_group', return_value=group):
            with self.assertRaises(LFGError) as raised:
                update_group(MagicMock(), self.actor, group.id, {'group_size': 3})
        self.assertEqual(raised.exception.code, 'group_size_too_small')

    def test_open_group_archives_after_seven_days(self):
        now = 1_800_000_000
        group = self._group(
            created_at=now - (7 * 86400),
            feed_published_at=None,
            duration_hours=2,
            scheduled_time=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [group]
        with patch('app.questlog_web.lfg_service.hide_group_activity_posts') as hide:
            archived = archive_stale_groups(db, now=now)
        self.assertEqual(archived, [group])
        self.assertEqual(group.status, 'archived')
        self.assertEqual(group.updated_at, now)
        hide.assert_called_once_with(db, group.id, now=now)

    def test_long_session_uses_fourteen_day_archive_window(self):
        now = 1_800_000_000
        group = self._group(
            created_at=now - (7 * 86400),
            feed_published_at=None,
            duration_hours=6,
            scheduled_time=now - 86400,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [group]
        with patch('app.questlog_web.lfg_service.hide_group_activity_posts') as hide:
            archived = archive_stale_groups(db, now=now)
        self.assertEqual(group_archive_window_days(group), 14)
        self.assertEqual(archived, [])
        self.assertEqual(group.status, 'open')
        hide.assert_not_called()

        group.created_at = now - (14 * 86400)
        with patch('app.questlog_web.lfg_service.hide_group_activity_posts') as hide:
            archived = archive_stale_groups(db, now=now)
        self.assertEqual(archived, [group])
        self.assertEqual(group.status, 'archived')
        hide.assert_called_once_with(db, group.id, now=now)

    def test_archived_group_repost_reactivates_and_restarts_window(self):
        now = 1_800_000_000
        group = self._group(
            status='archived',
            current_size=2,
            group_size=4,
            created_at=1_700_000_000,
            feed_published_at=1_700_000_000,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.update.return_value = 1
        with patch('app.questlog_web.lfg_service.get_group', return_value=group), patch(
            'app.questlog_web.lfg_service.build_group_post_payload', return_value={}
        ):
            result = repost_group_to_feed(db, self.actor, group.id, now=now)
        self.assertIs(result, group)
        self.assertEqual(group.status, 'open')
        self.assertEqual(group.feed_published_at, now)
        self.assertEqual(group.created_at, 1_700_000_000)


class LFGStatusApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.view = api_lfg_status
        while hasattr(self.view, '__wrapped__'):
            self.view = self.view.__wrapped__

    def _request(self, status):
        request = self.factory.post(
            '/api/lfg/44/status/',
            data=json.dumps({'status': status}),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(
            id=7,
            is_admin=False,
            is_mod=False,
            email_verified=True,
        )
        return request

    def test_complete_records_lifecycle_and_awards_only_a_real_group(self):
        group = SimpleNamespace(
            id=44,
            creator_id=7,
            status='full',
            current_size=4,
            started_at=None,
            completed_at=None,
            updated_at=0,
        )
        db = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = db

        with patch(
            'app.questlog_web.views_discovery.get_db_session',
            return_value=context,
        ), patch(
            'app.questlog_web.views_discovery.transition_canonical_lfg',
            return_value=LFGMutation(
                group,
                previous_status='full',
                completion_reward_eligible=True,
            ),
        ), patch(
            'app.questlog_web.fluxer_webhooks.queue_lfg_embed_edit_for_group',
        ) as queue_edit, patch(
            'app.questlog_web.helpers.award_legacy',
        ) as award:
            response = self.view(self._request('completed'), 44)

        self.assertEqual(response.status_code, 200)
        db.commit.assert_called_once()
        queue_edit.assert_called_once_with(44, 'web', pin_state='unpin')
        award.assert_called_once_with(
            7,
            'lfg_completed',
            source='web',
            ref_id='lfg_done_44',
        )

    def test_cancel_never_awards_completion(self):
        group = SimpleNamespace(
            id=44,
            creator_id=7,
            status='open',
            current_size=4,
            started_at=None,
            completed_at=None,
            updated_at=0,
        )
        db = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = db

        with patch(
            'app.questlog_web.views_discovery.get_db_session',
            return_value=context,
        ), patch(
            'app.questlog_web.views_discovery.transition_canonical_lfg',
            return_value=LFGMutation(group, previous_status='open'),
        ), patch(
            'app.questlog_web.fluxer_webhooks.queue_lfg_embed_edit_for_group',
        ), patch(
            'app.questlog_web.helpers.award_legacy',
        ) as award:
            response = self.view(self._request('cancelled'), 44)

        self.assertEqual(response.status_code, 200)
        award.assert_not_called()


class LFGV1DeleteApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.view = api_v1_lfg_detail
        while hasattr(self.view, '__wrapped__'):
            self.view = self.view.__wrapped__

    def test_creator_delete_cancels_group_and_removes_platform_copies(self):
        request = self.factory.delete(
            '/api/v1/lfg/44/',
            data=json.dumps({}),
            content_type='application/json',
        )
        actor = SimpleNamespace(id=7, is_admin=False, email_verified=True)
        principal = SimpleNamespace(actor=actor)
        group = SimpleNamespace(
            id=44,
            creator_id=7,
            status='open',
        )
        db = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = db

        with patch(
            'app.questlog_web.api_v1_lfg._write_context',
            return_value=(principal, actor, 'key', 'fingerprint', None),
        ), patch(
            'app.questlog_web.api_v1_lfg.get_db_session',
            return_value=context,
        ), patch(
            'app.questlog_web.api_v1_lfg.get_group',
            return_value=group,
        ), patch(
            'app.questlog_web.api_v1_lfg.transition_group',
            return_value=LFGMutation(group, previous_status='open'),
        ) as transition, patch(
            'app.questlog_web.api_v1_lfg.serialize_group',
            return_value={'id': 44, 'status': 'cancelled'},
        ), patch(
            'app.questlog_web.api_v1_lfg._queue_embed_refresh',
        ) as queue_refresh, patch(
            'app.questlog_web.api_v1_lfg._remember',
            side_effect=lambda _request, _principal, _key, _fingerprint, response: response,
        ):
            response = self.view(request, '44')

        self.assertEqual(response.status_code, 200)
        transition.assert_called_once_with(db, actor, '44', 'cancelled')
        db.commit.assert_called_once()
        queue_refresh.assert_called_once_with(
            44,
            pin_state='unpin',
            action='delete',
        )
