"""Saved gear lookup tests use disposable catalogs, never player data."""
import json
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import create_engine, text

from app.questlog_web import soulslike_saved_equipment as gear
from app.questlog_web.soulslike_build_history import (
    compare_snapshots, refresh_history_changes, snapshot_detail,
)


class SavedEquipmentTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.db = self.engine.connect()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        for table in ('sl_armor', 'sl_talismans'):
            self.db.execute(text(f'CREATE TABLE {table} (id INTEGER, game TEXT, name TEXT)'))
        self.db.execute(text("INSERT INTO sl_armor VALUES (255,'elden_ring','Fingerprint Helm')"))
        self.db.execute(text("INSERT INTO sl_talismans VALUES (503,'err','Aged One')"))
        self.db.execute(text("INSERT INTO sl_talismans VALUES (504,'elden_ring','Vanilla only')"))
        self.rows = {
            ('err', 'armor'): [{'regulation_id':950000,'name':'Fingerprint Helm','weight':4.6,'poise':7,'type':'helm'}],
            ('err', 'talismans'): [{'regulation_id':8060,'name':'Aged One','effect':'ERR effect'}],
            ('elden_ring', 'armor'): [{'regulation_id':950000,'name':'Fingerprint Helm','weight':4.6,'poise':6,'type':'helm'}],
            ('elden_ring', 'talismans'): [{'regulation_id':8060,'name':'Vanilla only','effect':'ER effect'}],
        }
        gear._catalog.cache_clear()
        self.addCleanup(gear._catalog.cache_clear)
        self.patch = patch('app.questlog_web.views_er_err_catalog.catalog_rows',
                           side_effect=lambda game, category: self.rows[(game, category)])
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_old_and_current_ids_resolve_identically_without_rewriting_data(self):
        for category, old, current in (('armor',255,950000),('talismans',503,8060)):
            self.assertEqual(gear.saved_equipment(self.db,'err',category,old),
                             gear.saved_equipment(self.db,'err',category,current))
        self.assertEqual(self.db.execute(text('SELECT id FROM sl_armor')).scalar_one(),255)
        self.assertEqual(gear.saved_equipment(self.db,'err','armor',950000)['poise'],7)
        self.assertEqual(gear.saved_equipment(self.db,'elden_ring','armor',950000)['poise'],6)

    def test_foreign_game_unknown_and_ambiguous_ids_are_not_guessed(self):
        self.assertIsNone(gear.saved_equipment(self.db,'err','talismans',504))
        self.assertIsNone(gear.saved_equipment(self.db,'err','armor',987654))
        self.db.execute(text("INSERT INTO sl_armor VALUES (950000,'elden_ring','Other helm')"))
        self.rows[('err','armor')].append({'regulation_id':960000,'name':'Other helm'})
        gear._catalog.cache_clear()
        self.assertIsNone(gear.saved_equipment(self.db,'err','armor',950000))

    def test_history_hides_namespace_only_changes_but_keeps_real_changes(self):
        before={'helm_id':255,'talisman_1_id':503,'vigor':40}
        after={'helm_id':950000,'talisman_1_id':8060,'vigor':45}
        changes=compare_snapshots(self.db,'err',before,after)
        self.assertEqual(changes,[{'category':'Stats','label':'Vigor','before':'40','after':'45'}])
        details=snapshot_detail(self.db,after,'err')
        self.assertEqual(details['armor'][0]['name'],'Fingerprint Helm')
        self.assertEqual(details['talismans'][0]['name'],'Aged One')

    def test_read_projection_refreshes_old_labels_without_mutating_ledger(self):
        before={'helm_id':None};after={'helm_id':950000}
        rows=[{'version_number':2,'payload_json':json.dumps(after)},
              {'version_number':1,'payload_json':json.dumps(before)}]
        original=json.dumps(rows)
        entries=[{'changes':[{'category':'Armor','before':'Empty','after':'Item #950000'}]},{'changes':[]}]
        refresh_history_changes(self.db,'err',rows,entries)
        self.assertEqual(entries[0]['changes'][0]['after'],'Fingerprint Helm')
        self.assertEqual(json.dumps(rows),original)
        rows[0]['version_number']=3
        entries[0]['changes']=['keep original across retention gap']
        refresh_history_changes(self.db,'err',rows,entries)
        self.assertEqual(entries[0]['changes'],['keep original across retention gap'])

    def test_curio_and_rune_changes_show_names_and_selection_state(self):
        changes=compare_snapshots(self.db,'err',{}, {
            'curio_selections':{'Dragonscale':{'effectIndex':2,'active':True}},
            'rune_inventory':[{'name':'Example Rune'}]})
        self.assertIn({'category':'Curios','label':'Dragonscale','before':'Empty',
                       'after':'Effect 3 · Active'},changes)
        self.assertIn({'category':'Runes','label':'Rune inventory','before':'Empty',
                       'after':'Example Rune'},changes)

    def test_both_site_and_legacy_desktop_loaders_use_shared_resolution(self):
        from pathlib import Path
        source=Path('app/questlog_web/views_pages.py').read_text()
        self.assertEqual(source.count("return saved_equipment(db, game, 'armor', aid)"),2)
        self.assertEqual(source.count("return saved_equipment(db, game, 'talismans', tid)"),2)

    def test_unresolved_occupied_slots_cannot_be_returned_as_empty_loadout(self):
        row={'helm_id':950000,'talisman_1_id':8060}
        payload={'armor':{'helm':None},'talismans':[None,None,None,None]}
        self.assertEqual(gear.unresolved_equipment_fields(row,payload),['helm_id','talisman_1_id'])
        payload['armor']['helm']={'id':950000,'name':'Fingerprint Helm'}
        payload['talismans'][0]={'id':8060,'name':'Aged One'}
        self.assertEqual(gear.unresolved_equipment_fields(row,payload),[])
