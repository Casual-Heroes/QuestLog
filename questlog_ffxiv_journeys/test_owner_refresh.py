"""Owner equipment snapshot regressions."""
from unittest import TestCase
from unittest.mock import patch

from app.ffxiv import item_catalog
from . import companion_tracking as tracking
from . import milestones, presentation, service, workspace


class GearSnapshot(TestCase):
    def test_goal_revision_ignores_heartbeats_but_tracks_changes(self):
        canonical = dict(id=2, user_id=1, ended_at=None, is_paused=False, session_start_ts=1)
        source = dict(self.row, active_snapshot="a", selected="[]",
                      state='{"generation":1,"status":"tracking"}')
        key = workspace._goal_revision(canonical, source)
        self.assertEqual(key, workspace._goal_revision(canonical, dict(source, revision=6)))
        for changes in (dict(active_snapshot="b"), dict(selected="[1]"), dict(grant_id=None)):
            self.assertNotEqual(key, workspace._goal_revision(canonical, dict(source, **changes)))
        self.assertNotEqual(key, workspace._goal_revision(dict(canonical, is_paused=True), source))

    def setUp(self):
        self.row = dict(id='fixture', owner_id=1, source_id=2, character_commitment='fixture',
                        grant_id='grant', revision=4, character_label='Fixture')
        self.auth = self.enterContext(patch.object(milestones, 'authorized', return_value=self.row))
        self.enterContext(patch.object(milestones, 'contract', return_value=({}, None)))
        self.enterContext(patch.object(service, 'source_authorized', return_value=True))
        for name, result in [('available', True), ('approved', True), ('registered_rows', []), ('opted_in', True)]:
            self.enterContext(patch.object(tracking, name, return_value=result))
        self.project = self.enterContext(patch.object(tracking, 'project_gear', side_effect=lambda *_: {
            'job_id': 35, 'job_epoch': 1, 'observed_at': 100, 'valid_until': 110,
            'slots': dict(dict.fromkeys(tracking.SLOTS), main_hand=1)}))

    def test_single_observation_and_legacy_names(self):
        with patch.object(presentation, 'open_catalog', return_value=object()), \
                patch.object(item_catalog, 'get_item', return_value={'name': 'Test blade'}), \
                patch.object(presentation, 'asset_href', return_value='/ffxiv/companion/assets/item/1/'):
            gear = tracking.browser_projection(None, self.row, 101, owner=1)['gear']
        self.project.assert_called_once()
        self.auth.assert_called_once_with(None, 1, 'fixture', 101)
        self.assertEqual(gear['slots'], {'main_hand': 'Test blade'})
        self.assertEqual(gear['character_label'], 'Fixture')
        details = gear['display_slots']
        self.assertEqual(tuple(x['slot'] for x in details), tracking.SLOTS)
        self.assertEqual(details[1], {'slot': 'off_hand', 'label': 'Off hand', 'item': None})
        self.assertEqual(details[0]['item']['icon_href'], '/ffxiv/companion/assets/item/1/')
        self.assertEqual(details[0]['item']['detail_href'], '/ffxiv/items/1/')

    def test_missing_catalog(self):
        with patch.object(item_catalog, 'open_catalog', side_effect=item_catalog.CatalogUnavailable):
            gear = tracking.browser_projection(None, self.row, 101, owner=1)['gear']
        self.assertEqual(gear['slots'], {'main_hand': 'Item name unavailable'})
        self.assertIsNone(gear['display_slots'][0]['item']['icon_href'])

    def test_catalog_read_failure(self):
        with patch.object(presentation, 'open_catalog', return_value=object()), \
                patch.object(item_catalog, 'get_item', side_effect=item_catalog.CatalogUnavailable):
            gear = tracking.browser_projection(None, self.row, 101, owner=1)['gear']
        self.assertEqual(gear['slots'], {'main_hand': 'Item name unavailable'})
        self.assertNotIn('id', gear['display_slots'][0]['item'])

    def test_denied_or_changed_binding(self):
        with patch.object(presentation, 'gear_slots') as render:
            for field in ('owner_id', 'source_id', 'grant_id', 'character_commitment', 'revision'):
                self.auth.return_value = dict(self.row, **{field: None})
                self.assertIsNone(tracking.browser_projection(None, self.row, 101, owner=1))
            self.auth.side_effect = service.TrackerError('not_found', status=404)
            self.assertIsNone(tracking.browser_projection(None, self.row, 101, owner=2))
            render.assert_not_called()
