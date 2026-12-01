"""Synthetic public projections only; no game files, player journal or providers."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from jsonschema import Draft202012Validator
from .contracts import KINDS, record_schema, contract
from .index import WorldError, build, Catalog, decode
from .schedule import hhmm_minute, minute_of_day, next_start
from .service import execute


def fixture(kind, identity=1):
    result = {}
    for key, spec in record_schema(kind)['properties'].items():
        if 'const' in spec:
            result[key] = spec['const']
        elif spec.get('type') == 'integer':
            result[key] = spec['minimum']
        elif spec.get('type') == 'array':
            result[key] = []
        elif spec.get('type') == 'boolean':
            result[key] = False
        else:
            result[key] = None
    result.update(row_id=identity, language='English')
    if kind == 'quest':
        result['title'] = 'Synthetic Quest '+str(identity)
    elif kind in ('area','event_npc'):
        result['name'] = 'Synthetic Reference '+str(identity)
    return result


class ReferenceTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def compile(self, rows=None, raw=None, expected=None, destination='index.sqlite', **kwargs):
        source = self.root/'source.jsonl'
        source.write_bytes(raw if raw is not None else b''.join((json.dumps({'kind':kind,'record':record})+'\n').encode()
            for kind,record in (rows if rows is not None else [(kind,fixture(kind)) for kind in KINDS])))
        return build(source,self.root/destination,expected_sha256=expected or hashlib.sha256(source.read_bytes()).hexdigest(),
            release='synthetic-r1',game_version=kwargs.get('game_version','synthetic'),language=kwargs.get('language','English'))

    def catalog(self, **kwargs):
        result = self.compile(**kwargs)
        return Catalog(result['path'],result['index_sha256'],game_version='synthetic',language='English')

    def test_all_four_fixed_reference_kinds_round_trip(self):
        catalog = self.catalog()
        for kind in KINDS:
            value = catalog.record(kind,1)
            self.assertEqual(value['availability'],'available')
            self.assertEqual(value['evidence_kind'],'static_reference')
            self.assertIsNone(value['personal_progress'])
            self.assertFalse(value['observed_live'])

    def test_missing_reference_is_unknown_not_an_empty_verified_record(self):
        value = self.catalog().record('quest',999)
        self.assertEqual(value['availability'],'missing')
        self.assertIsNone(value['record'])

    def test_work_id_never_uses_arithmetic_fallback(self):
        catalog = self.catalog(rows=[('quest',fixture('quest',65578))])
        result = catalog.resolve_quest_work(42)
        self.assertEqual(result['status'],'unverified_mapping')
        self.assertIsNone(result['quest_row_id'])

    def test_target_kind_base_id_never_assumed_a_sheet_row(self):
        catalog = self.catalog()
        for kind in ('event_npc','battle_npc','gathering_point'):
            self.assertIsNone(catalog.resolve_target(kind,1)['record'])

    def test_static_quest_record_cannot_claim_acceptance_or_completion(self):
        for field in ('quest_accepted','quest_completed'):
            row = fixture('quest')
            row[field] = True
            with self.subTest(field=field), self.assertRaises(WorldError):
                self.compile([('quest',row)])

    def test_static_npc_cannot_claim_seen_dialogue_or_verified_target(self):
        for field in ('dialogue_seen','target_mapping_verified'):
            row = fixture('event_npc')
            row[field] = True
            with self.subTest(field=field), self.assertRaises(WorldError):
                self.compile([('event_npc',row)])

    def test_area_lore_is_not_fabricated_from_name(self):
        row = fixture('area')
        row['narrative_lore'] = 'invented story'
        with self.assertRaises(WorldError):
            self.compile([('area',row)])

    def test_schedule_record_cannot_assert_spawn_or_access(self):
        for field in ('currently_spawned','personal_access','rare_duration_units_verified'):
            row = fixture('gathering')
            row[field] = True
            with self.subTest(field=field), self.assertRaises(WorldError):
                self.compile([('gathering',row)])

    def test_duplicate_field_rejected_before_schema(self):
        with self.assertRaises(WorldError):
            decode('{"kind":"quest","kind":"area"}')

    def test_duplicate_identity_does_not_publish_partial_index(self):
        with self.assertRaises(WorldError):
            self.compile([('quest',fixture('quest')),('quest',fixture('quest'))])
        self.assertFalse((self.root/'index.sqlite').exists())

    def test_wrong_checksum_does_not_publish_index(self):
        with self.assertRaises(WorldError):
            self.compile(expected='0'*64)
        self.assertFalse((self.root/'index.sqlite').exists())

    def test_existing_index_never_overwritten(self):
        result = self.compile()
        before = (self.root/'index.sqlite').read_bytes()
        with self.assertRaises(WorldError):
            self.compile()
        self.assertEqual((self.root/'index.sqlite').read_bytes(),before)

    def test_private_journal_or_extra_field_rejected(self):
        row = fixture('quest')
        row['character_ref'] = 'synthetic'
        with self.assertRaises(WorldError):
            self.compile([('quest',row)])
        with self.assertRaises(WorldError):
            self.compile(raw=b'{"kind":"journal","record":{}}\n')

    def test_languages_never_silently_mixed(self):
        with self.assertRaises(WorldError):
            self.compile(language='Japanese')

    def test_release_language_and_hash_pinned_at_read(self):
        result = self.compile()
        for kwargs in ({'game_version':'wrong','language':'English'}, {'game_version':'synthetic','language':'Japanese'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(WorldError):
                Catalog(result['path'],result['index_sha256'],**kwargs)
        with self.assertRaises(WorldError):
            Catalog(result['path'],'0'*64,game_version='synthetic',language='English')

    def test_changed_index_invalidates_existing_reader(self):
        catalog = self.catalog()
        with catalog.path.open('ab') as target:
            target.write(b'changed')
        with self.assertRaises(WorldError):
            catalog.record('quest',1)

    def test_sql_payload_and_like_metacharacters_are_not_commands(self):
        catalog = self.catalog()
        for query in ("' OR 1=1 --", '%', '_'):
            self.assertEqual(catalog.search('quest',query)['count'],0)
        self.assertEqual(catalog.search('quest','synthetic')['count'],1)

    def test_bounded_pagination(self):
        catalog = self.catalog(rows=[('quest',fixture('quest',i)) for i in range(1,121)])
        self.assertEqual(len(catalog.search('quest',limit=100)['results']),100)
        self.assertEqual(len(catalog.search('quest',limit=100,offset=100)['results']),20)
        for limit in (0,101,True):
            with self.assertRaises(WorldError):
                catalog.search('quest',limit=limit)

    def test_only_four_types_not_arbitrary_sheets_files_or_urls(self):
        catalog = self.catalog()
        for kind in ('../private','https://example.invalid','QuestManager','journal'):
            with self.assertRaises(WorldError):
                catalog.record(kind,1)

    def test_cross_thread_readers_do_not_share_sqlite_connection(self):
        catalog = self.catalog()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:catalog.record('quest',1)['availability'],range(8)))
        self.assertEqual(results,['available']*8)

    def test_schema_contracts_are_valid_json_schemas(self):
        for kind in KINDS:
            Draft202012Validator.check_schema(record_schema(kind))
        self.assertFalse(contract()['private_journal_ingestion'])
        for schema in contract()['request_schemas'].values():
            Draft202012Validator.check_schema(schema)

    def test_no_full_table_or_network_scan_in_record_lookup(self):
        catalog = self.catalog()
        self.assertIsNone(catalog.record('event_npc',1)['record']['biography'])

    def test_closed_dispatch_forbids_actor_url_and_file_overrides(self):
        catalog = self.catalog()
        request = {'operation':'record','kind':'quest','row_id':1}
        self.assertEqual(execute(catalog,request)['availability'],'available')
        for key in ('owner_id','url','path','token','journal','spoiler_override'):
            with self.subTest(key=key), self.assertRaises(WorldError):
                execute(catalog,{**request,key:'untrusted'})

    def test_unavailable_mappings_are_not_browser_approval_requests(self):
        catalog = self.catalog()
        result = execute(catalog,{'operation':'quest-work-reference','work_id':42})
        self.assertEqual(result['status'],'unverified_mapping')
        self.assertNotIn('review_url',result)

    def test_raw_work_sequence_and_variables_are_not_reference_progress(self):
        catalog = self.catalog()
        result = execute(catalog,{'operation':'record','kind':'quest','row_id':1})
        self.assertIsNone(result['record']['quest_completed'])
        self.assertNotIn('current_objective',result)


class ScheduleTests(TestCase):
    def test_unknown_sentinel_not_midnight(self):
        self.assertIsNone(hhmm_minute(65535))
        self.assertEqual(next_start(0,65535)['availability'],'unknown')

    def test_invalid_hhmm_unknown(self):
        for value in (1260,2400,9999):
            self.assertIsNone(hhmm_minute(value))

    def test_midnight_and_one_hour_match_delivered_integer_helper(self):
        self.assertEqual(hhmm_minute(0),0)
        self.assertEqual(minute_of_day(175000),60)
        self.assertEqual(minute_of_day(4200000),0)

    def test_next_start_today_and_next_day(self):
        self.assertEqual(next_start(0,100)['next_start_utc_milliseconds'],175000)
        self.assertEqual(next_start(175001,100)['next_start_utc_milliseconds'],4375000)

    def test_next_start_exact_boundary_not_forced_to_tomorrow(self):
        self.assertEqual(next_start(175000,100)['next_start_utc_milliseconds'],175000)

    def test_no_duration_spawn_or_access_inference(self):
        result = next_start(0,100)
        self.assertIsNone(result['currently_spawned'])
        self.assertIsNone(result['personal_access'])
        self.assertNotIn('duration',result)

    def test_invalid_time_types_and_negative_timestamps_rejected(self):
        for value in (-1,True,1.5):
            with self.assertRaises(WorldError):
                minute_of_day(value)
