from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from app.questlog_web.activity_catalog import (
    activity_definition,
    present_activity_event,
)
from app.questlog_web.helpers import XP_ACTIONS
from app.questlog_web.legacy_rewards import (
    LEGACY_MILESTONE_HP,
    XP_LEVEL_MILESTONE_HP,
    community_slot_limit,
    crossed_xp_milestone_rewards,
    legacy_reward_tier,
    post_character_limit,
    post_image_limit,
)
from app.questlog_web.management.commands.audit_activity_events import (
    _duplicate_summary,
    _literal_award_calls,
)
from app.questlog_web.views_admin import (
    _audit_details,
    _format_admin_audit_entry,
)
from app.management.commands.repair_duplicate_activity_events import (
    _duplicate_plan,
)


class ActivityCatalogTests(SimpleTestCase):
    def test_known_historical_action_has_canonical_event_and_human_reason(self):
        definition = activity_definition('xp', 'sl_run_complete')

        self.assertEqual(definition['canonical_event'], 'run.completed')
        self.assertEqual(definition['label'], 'Completed a Remnant 2 run')
        self.assertIn('finished', definition['reason'].lower())

    def test_presented_event_never_exposes_an_internal_reference(self):
        event = present_activity_event(
            'legacy', 'lfg_completed', 15, 'fluxer', 1_700_000_000
        )

        self.assertEqual(event['source'], 'Fluxer')
        self.assertEqual(event['amount'], 15)
        self.assertNotIn('ref_id', event)

    def test_unknown_historical_action_has_a_safe_fallback(self):
        definition = activity_definition('legacy', 'older_imported_signal')

        self.assertEqual(
            definition['canonical_event'],
            'progress.older_imported_signal',
        )
        self.assertEqual(definition['icon'], 'circle')

    def test_discord_activity_has_human_reasons_without_message_content(self):
        definition = activity_definition('xp', 'discord_voice')

        self.assertEqual(definition['canonical_event'], 'community.discord_voice')
        self.assertEqual(definition['label'], 'Spent time together in voice')
        self.assertNotIn('content', definition['reason'].lower())


class RewardPolicyTests(SimpleTestCase):
    @staticmethod
    def user(score=0, **overrides):
        values = {
            'legacy_score': score,
            'is_admin': False,
            'is_mod': False,
            'is_hero': False,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_legacy_unlocks_real_community_capacity(self):
        self.assertEqual(community_slot_limit(self.user(0)), 0)
        self.assertEqual(community_slot_limit(self.user(100)), 1)
        self.assertEqual(community_slot_limit(self.user(500)), 1)
        self.assertEqual(community_slot_limit(self.user(2000)), 1)
        self.assertEqual(community_slot_limit(self.user(7500)), 1)
        self.assertEqual(community_slot_limit(self.user(25000)), 1)

    def test_post_length_grows_with_legacy_without_buying_progression(self):
        self.assertEqual(post_character_limit(self.user(0)), 1000)
        self.assertEqual(post_character_limit(self.user(500)), 1500)
        self.assertEqual(post_character_limit(self.user(25000)), 6000)
        self.assertEqual(post_character_limit(self.user(0, is_hero=True)), 4000)

    def test_post_image_limit_preserves_champion_and_admin_perk(self):
        self.assertEqual(post_image_limit(self.user()), 4)
        self.assertEqual(post_image_limit(self.user(is_hero=True)), 8)
        self.assertEqual(post_image_limit(self.user(is_admin=True)), 8)

    def test_level_milestones_pay_each_crossed_bonus_once(self):
        self.assertEqual(
            crossed_xp_milestone_rewards(4, 10),
            [(5, 25), (10, 50)],
        )
        self.assertEqual(crossed_xp_milestone_rewards(10, 10), [])
        self.assertEqual(XP_LEVEL_MILESTONE_HP[99], 1500)

    def test_legacy_milestones_pay_spendable_hero_points(self):
        self.assertEqual(LEGACY_MILESTONE_HP[100], 100)
        self.assertEqual(LEGACY_MILESTONE_HP[500], 500)
        self.assertEqual(LEGACY_MILESTONE_HP[2000], 1500)
        self.assertEqual(LEGACY_MILESTONE_HP[7500], 5000)
        self.assertEqual(LEGACY_MILESTONE_HP[25000], 15000)

    def test_legacy_rewards_name_community_building_plainly(self):
        reward = legacy_reward_tier(100)

        self.assertEqual(reward['name'], 'Community Builder')
        self.assertTrue(any('run' in item for item in reward['rewards']))

    def test_ranger_and_higher_receive_legacy_hall_recognition(self):
        for score in (500, 2000, 7500, 25000):
            reward = legacy_reward_tier(score)
            self.assertTrue(
                any('Legacy Hall' in item for item in reward['rewards'])
            )

    def test_reward_tier_does_not_change_flair(self):
        reward = legacy_reward_tier(7500)

        self.assertEqual(reward['name'], 'Champion')
        self.assertNotIn('flair', reward)


class AdminAuditPresentationTests(SimpleTestCase):
    def test_duplicate_repair_is_presented_as_readable_facts(self):
        details = {
            'reason': 'Reverse a proven duplicate while preserving the original.',
            'action_type': 'daily_visit',
            'kept_event_id': 2439,
            'result': {
                'already_reversed': False,
                'user_id': 1,
                'xp_reversed': 2,
                'hero_points_reversed': 0,
                'new_xp': 12997,
                'new_level': 28,
            },
        }

        display = _format_admin_audit_entry(
            'repair_duplicate_xp_event', 'xp_event', 2440, details,
            {1: 'Ryven'},
        )

        self.assertEqual(display['action_label'], 'Duplicate XP repaired')
        self.assertEqual(display['target_label'], 'XP event #2440')
        self.assertIn('Ryven', display['summary'])
        self.assertIn(
            {'label': 'Hero Points', 'value': 'Unchanged', 'tone': 'neutral'},
            display['facts'],
        )
        self.assertEqual(display['reason'], details['reason'])

    def test_discord_progress_restore_is_presented_without_raw_json(self):
        display = _format_admin_audit_entry(
            'restore_discord_progress',
            'user',
            65,
            {
                'target_username': 'ItYourFemboy',
                'reason': 'Restore progress skipped during SSO.',
                'result': {
                    'web_xp': 8025,
                    'web_level': 23,
                    'hero_points': 540,
                },
            },
        )

        self.assertEqual(
            display['summary'],
            'Restored ItYourFemboy from their verified Discord balance.',
        )
        self.assertEqual(
            [fact['value'] for fact in display['facts']],
            ['8,025', '23', '540'],
        )

    def test_malformed_historical_details_do_not_break_the_log(self):
        self.assertEqual(
            _audit_details('{not-json'),
            {'recorded_value': '{not-json'},
        )


class ActivityIntegritySourceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.app_root = Path(__file__).resolve().parent / 'questlog_web'
        cls.helpers = (cls.app_root / 'helpers.py').read_text(encoding='utf-8')
        cls.legacy_template = (
            cls.app_root / 'templates' / 'questlog_web' / 'legacy.html'
        ).read_text(encoding='utf-8')
        cls.page_views = (cls.app_root / 'views_pages.py').read_text(
            encoding='utf-8'
        )

    def test_recovered_live_actions_are_configured(self):
        for action in (
            'sl_build_create',
            'sl_run_complete',
            'post_create',
            'comment_create',
        ):
            self.assertIn(action, XP_ACTIONS)

    def test_activity_ledger_is_last_and_server_paginated(self):
        self.assertGreater(
            self.legacy_template.index('id="activity-ledger"'),
            self.legacy_template.index('How to Earn Rank Points'),
        )
        self.assertIn("request.GET.get('ledger_page', 1)", self.page_views)
        self.assertIn('LIMIT :page_size OFFSET :offset', self.page_views)
        self.assertIn('page_size = 10', self.page_views)

    def test_subscriptions_do_not_buy_or_multiply_xp(self):
        self.assertEqual(XP_ACTIONS['champion_sub']['xp'], 0)
        self.assertNotIn('1.25', self.helpers)

    def test_awards_lock_the_member_before_duplicate_checks(self):
        award_start = self.helpers.index('def award_xp(')
        award_end = self.helpers.index('def _backwrite_xp_to_guild', award_start)
        award_source = self.helpers[award_start:award_end]

        self.assertLess(
            award_source.index('.with_for_update()'),
            award_source.index('# If a ref_id is provided'),
        )

    def test_reversal_ledger_cancels_full_award_even_at_zero_balance(self):
        reverse_start = self.helpers.index('def reverse_xp_award(')
        reverse_end = self.helpers.index('def reverse_legacy_award(', reverse_start)
        reverse_source = self.helpers[reverse_start:reverse_end]

        self.assertIn('xp=-reversal_needed', reverse_source)
        self.assertIn('balance_xp_reversed = min(reversal_needed, old_xp)', reverse_source)

    def test_member_can_see_why_each_reward_was_earned(self):
        self.assertIn('Why you earned it', self.legacy_template)
        self.assertIn('{{ event.reason }}', self.legacy_template)
        self.assertNotIn('event.ref_id', self.legacy_template)
        self.assertIn('Hero Points for reaching this milestone', self.legacy_template)

    def test_literal_award_call_inventory_has_no_unknown_actions(self):
        calls = _literal_award_calls(self.app_root.parent)
        unknown_xp = {
            call['action']
            for call in calls
            if call['ledger'] == 'xp' and call['action'] not in XP_ACTIONS
        }

        self.assertEqual(unknown_xp, set())

    def test_literal_award_calls_have_idempotency_evidence(self):
        calls = _literal_award_calls(self.app_root.parent)

        self.assertEqual(
            [call for call in calls if not call['has_ref']],
            [],
        )

    def test_duplicate_audit_is_actionable_without_exposing_member_evidence(self):
        rows = [
            (4, 'like', 'post:1', 2, 2, 1, 'web', 'web', 100, 101),
            (9, 'like', 'post:2', 3, 3, 1, 'web', 'web', 102, 104),
            (7, 'steam_hours', 'total-hour:8', 2, 2, 1, 'steam', 'steam', 90, 95),
        ]

        summary = _duplicate_summary(rows)

        self.assertEqual(summary[0]['action'], 'like')
        self.assertEqual(summary[0]['groups'], 2)
        self.assertEqual(summary[0]['excess_events'], 3)
        self.assertEqual(summary[0]['potential_excess_amount'], 3)
        self.assertNotIn('user_id', summary[0])
        self.assertNotIn('ref_id', summary[0])

    def test_duplicate_repair_keeps_earliest_and_ignores_already_reversed(self):
        def event(event_id, created_at, action='daily_visit', ref='2026-08-01', xp=2):
            return SimpleNamespace(
                id=event_id,
                user_id=8,
                action_type=action,
                ref_id=ref,
                xp=xp,
                created_at=created_at,
            )

        events = [
            event(10, 100),
            event(11, 101),
            event(12, 102),
            event(13, 103, action='xp_reversal', ref='event:11', xp=-2),
        ]

        plan = _duplicate_plan(events, 'xp_reversal')

        self.assertEqual([item['event_id'] for item in plan], [12])
        self.assertEqual(plan[0]['keep_event_id'], 10)
