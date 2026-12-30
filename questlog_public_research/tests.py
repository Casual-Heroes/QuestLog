"""Synthetic grant/database fixtures; never real owner resources or providers."""
import hashlib
import io
import json
from uuid import uuid4
from unittest.mock import Mock,patch

from django.test import SimpleTestCase
from jsonschema import Draft202012Validator
from sqlalchemy import select,update,func

from app.alfador_ai.test_research_broker import ResearchBrokerTests
from app.alfador_ai import research_broker as broker,research_sessions_schema as s,schema as auth
from app.alfador_ai.protocol import Denied
from app.alfador_ai.research_policy import FFXIV_QUEST_OPERATIONS, FFXIV_QUEST_RELEASE
from . import admission,wire,schema


class PublicAdmissionTests(ResearchBrokerTests):
    def setUp(self):
        super().setUp()
        schema.metadata.create_all(self.engine)
        p=patch.object(admission,'configuration',return_value={'enabled':True,'owner_ids':[1]})
        p.start();self.addCleanup(p.stop)

    def auto(self,data=None,authorization=None,now=None):
        with self.db() as db:
            return admission.begin(db,authorization or self.authorization,
                data or {'game':'err','request_key':str(uuid4())},self.now if now is None else now)

    def test_public_starts_active_without_browser_or_resources(self):
        row=self.auto()
        self.assertEqual((row['mode'],row['status'],row['resources']),('public','active',[]))
        self.assertEqual(row['absolute_expires_at'],self.now+broker.ABSOLUTE)
        with self.db() as db:self.assertEqual(db.execute(select(func.count()).select_from(s.slots)).scalar(),0)

    def test_legacy_public_start_still_requires_review(self):
        row=self.begin_session(mode='public')
        self.assertEqual(row['status'],'pending')

    def test_selected_session_not_replaced_or_approved(self):
        selected=self.begin_session()
        auto=self.auto()
        self.assertNotEqual(auto['session_id'],selected['session_id'])
        self.assertEqual(self.row(selected['session_id'])['status'],'pending')
        with self.db() as db:self.assertEqual(db.execute(select(s.slots.c.session_id)).scalar(),selected['session_id'])

    def test_public_cannot_access_selected_record(self):
        row=self.auto()
        with self.assertRaises(Denied) as caught:self.execute(row,'selected-record',{'handle':'x'*43})
        self.assertEqual(caught.exception.code,'selected_context_required')

    def test_public_cannot_compare_private_handles(self):
        row=self.auto()
        with self.assertRaises(Denied) as caught:self.execute(row,'selected-compare',{'handles':['x'*43,'y'*43],'calculation':'compare'})
        self.assertEqual(caught.exception.code,'selected_context_required')

    def test_public_search_uses_existing_execute_budget(self):
        row=self.auto()
        with patch.object(broker,'compute',return_value={'results':[]}) as compute:
            value=self.execute(row,'search',{'query':'Greatsword'})
        compute.assert_called_once()
        self.assertEqual(self.row(row['session_id'])['call_count'],1)
        self.assertEqual(value['operation'],'search')

    def test_same_key_is_idempotent(self):
        data={'game':'err','request_key':str(uuid4())}
        self.assertEqual(self.auto(data),self.auto(data))

    def test_old_pending_request_key_cannot_be_promoted(self):
        data={'game':'err','mode':'public','request_key':str(uuid4())}
        row=self.begin_session(data=data)
        with self.assertRaises(Denied) as caught:self.auto({k:v for k,v in data.items() if k!='mode'})
        self.assertEqual(caught.exception.code,'idempotency_conflict')
        self.assertEqual(self.row(row['session_id'])['status'],'pending')

    def test_new_key_reuses_same_active_public_session_without_renewal(self):
        first=self.auto();second=self.auto(now=self.now+20)
        self.assertEqual(first['session_id'],second['session_id'])
        self.assertEqual(first['idle_expires_at'],second['idle_expires_at'])
        self.assertEqual(first['absolute_expires_at'],second['absolute_expires_at'])

    def test_reused_session_nonce_remains_bound_to_exact_request(self):
        self.auto();request={'game':'err','request_key':str(uuid4())};result=self.auto(request)
        self.assertEqual(result,self.auto(request))
        with self.assertRaises(Denied) as caught:self.auto({**request,'game':'elden_ring'})
        self.assertEqual(caught.exception.code,'idempotency_conflict')

    def test_stale_request_key_does_not_revive_session(self):
        data={'game':'err','request_key':str(uuid4())};row=self.auto(data)
        with self.db() as db:broker.end(db,self.authorization,row['session_id'],self.now)
        with self.assertRaises(Denied) as caught:self.auto(data)
        self.assertEqual(caught.exception.code,'public_start_request_expired')

    def test_unknown_game_or_overrides_denied(self):
        for data in ({'game':'another-game','request_key':str(uuid4())},
                {'game':'err','request_key':str(uuid4()),'mode':'selected'},
                {'game':'err','request_key':str(uuid4()),'owner_id':2}):
            with self.subTest(data=data),self.assertRaises(Denied):self.auto(data)

    def test_wrong_device_denied(self):
        with self.assertRaises(Denied):self.auto(authorization={**self.authorization,'device_id':'another-device'})

    def test_revoked_grant_denied(self):
        with self.db() as db:db.execute(update(auth.grants).values(revoked_at=self.now))
        with self.assertRaises(Denied):self.auto()

    def test_declined_research_denied(self):
        token=self.v3_issued(research=False)
        with self.assertRaises(Denied):self.auto(authorization={**self.authorization,'token':token['access_token']})

    def test_release_failure_does_not_create_pending_review(self):
        with patch.object(admission.adapters,'release',side_effect=Denied('native_dependency_changed',409)):
            with self.assertRaises(Denied) as caught:self.auto()
        self.assertEqual(caught.exception.code,'native_dependency_changed')
        with self.db() as db:self.assertEqual(db.execute(select(func.count()).select_from(s.sessions)).scalar(),0)

    def register_ffxiv_fixture(self, version=FFXIV_QUEST_RELEASE):
        with self.db() as db:
            db.execute(s.releases.insert().values(game='ffxiv', document_json=json.dumps({'version': version})))

    def test_ffxiv_legacy_pin_and_legacy_start_cannot_admit_quests(self):
        self.register_ffxiv_fixture('questlog-ffxiv-local-catalog-v1')
        with self.assertRaises(Denied) as old:
            self.auto({'game': 'ffxiv', 'request_key': str(uuid4())})
        self.assertEqual(old.exception.code, 'game_not_enabled_for_research_pilot')
        with self.db() as db:
            db.execute(update(s.releases).where(s.releases.c.game == 'ffxiv').values(
                document_json=json.dumps({'version': FFXIV_QUEST_RELEASE}),
            ))
        for mode in ('public', 'selected'):
            with self.subTest(mode=mode), self.assertRaises(Denied):
                self.begin_session(data={'game': 'ffxiv', 'mode': mode, 'request_key': str(uuid4())})

    def test_ffxiv_advertises_and_executes_only_quest_operations(self):
        self.register_ffxiv_fixture()
        self.release.update(game='ffxiv', version=FFXIV_QUEST_RELEASE)
        with self.db() as db:
            manifest = admission.descriptor(db)
            self.assertEqual(manifest['public_operation_matrix']['ffxiv'], {
                'operations': list(FFXIV_QUEST_OPERATIONS), 'calculations': [],
            })
            self.assertEqual(broker.descriptor(db)['games']['ffxiv']['selected'], [])
            for descriptor in (manifest, broker.descriptor(db)):
                self.assertEqual({op for op in descriptor["operations"] if op.startswith("ffxiv-")},
                                 set(FFXIV_QUEST_OPERATIONS))
        row = self.auto({'game': 'ffxiv', 'request_key': str(uuid4())})
        with patch('app.alfador_ai.ffxiv_research.read_public', return_value={'fixture': True}) as reader:
            for operation, args in (
                ("ffxiv-game-search", {"kind": "quest", "query": "Beastmaster", "limit": 3}),
                ("ffxiv-game-record", {"kind": "quest", "row_id": 71026}),
            ):
                reply = self.execute(row, operation, args)
                self.assertEqual(reply['operation'], operation)
                self.assertTrue(reply['data']['fixture'])
            self.assertEqual(reader.call_count, 2)
            for operation, args in (
                ("ffxiv-game-search", {"kind": "item", "query": "Beastmaster"}),
                ("ffxiv-game-record", {"kind": "item", "row_id": 71026}),
                ('ffxiv-gathering', {}),
                ('search', {'query': 'Strangers in the Wood'}),
            ):
                with self.subTest(operation=operation), self.assertRaises(Denied) as blocked:
                    self.execute(row, operation, args)
                self.assertEqual(blocked.exception.code, 'unsupported_operation')
            self.assertEqual(reader.call_count, 2)
        self.assertEqual(self.row(row['session_id'])['call_count'], 2)
        with patch.object(admission, 'configuration', return_value={'enabled': True, 'owner_ids': [2]}):
            with self.assertRaises(Denied) as removed:
                self.execute(row, 'ffxiv-quest-record', {'quest_id': 71026})
        self.assertEqual(removed.exception.code, 'public_start_not_enabled')

    def test_canonical_quest_calls_use_local_catalog_and_follow_up(self):
        self.register_ffxiv_fixture()
        self.release.update(game="ffxiv", version=FFXIV_QUEST_RELEASE)
        row = self.auto({"game": "ffxiv", "request_key": str(uuid4())})
        with patch("app.alfador_ai.ffxiv_public_sources._fetch") as external:
            result = self.execute(row, "ffxiv-game-search", {
                "kind": "quest", "query": "Beastmaster", "limit": 1,
            })["data"]
            self.assertEqual(result["operation"], "ffxiv-game-search")
            found, = result["data"]["results"]
            self.assertEqual((found["kind"], found["row_id"]), ("quest", 71026))
            self.assertEqual(found["verified_job_unlock"]["job"], "BST")
            by_title = self.execute(row, "ffxiv-game-search", {
                "kind": "quest", "query": "Strangers in the Wood",
            })["data"]
            self.assertEqual(by_title["operation"], "ffxiv-game-search")
            match = by_title["data"]["results"][0]
            self.assertEqual((match["kind"], match["row_id"]), ("quest", 71026))
            self.assertEqual(match["verified_job_unlock"]["job"], "BST")
            first = self.execute(row, "ffxiv-game-record", {
                "kind": "quest", "row_id": found["row_id"], "fields": ["Name"],
            })["data"]
            self.assertEqual(first["operation"], "ffxiv-game-record")
            self.assertEqual(first["data"]["fields"], {"Name": "Strangers in the Wood"})
            self.assertEqual(first["data"]["prerequisites"][0]["id"], 70058)
            follow_up = first["data"]["next_quests"][0]["id"]
            next_record = self.execute(row, "ffxiv-game-record", {
                "kind": "quest", "row_id": follow_up,
            })["data"]
            self.assertEqual((next_record["data"]["row_id"], next_record["data"]["name"]),
                             (71027, "The Wilds Call"))
            alias = self.execute(row, "ffxiv-quest-record", {"quest_id": 71026})["data"]
            self.assertEqual(alias["data"]["name"], "Strangers in the Wood")
            external.assert_not_called()

    def test_reforged_exact_greatsword_search_opens_weapon_record(self):
        row = self.auto()
        # Search also reads public player builds. Keep that source offline
        # while exercising the real weapon catalog and record resolution.
        self.enterContext(patch("app.corvus_gateway.public_builds.public_build_rows", return_value=()))
        candidates = self.execute(row, "search", {
            "query": "Greatsword", "category": "weapons", "limit": 5,
        })["data"]["results"]
        named = [candidate for candidate in candidates if candidate["name"] == "Greatsword"]
        self.assertEqual(len(named), 1)
        candidate = named[0]
        self.assertTrue(candidate["canonical_url"].endswith(
            "/elden-ring-reforged/weapons/weapon-4000000-greatsword/",
        ))
        record = self.execute(row, "record", {"record_id": candidate["record_id"]})["data"]["record"]
        self.assertEqual(record["name"], "Greatsword")
        self.assertEqual(record["canonical_url"], candidate["canonical_url"])

    def test_stale_ffxiv_quest_pin_is_not_advertised_or_admitted(self):
        self.register_ffxiv_fixture()
        with patch.object(admission.adapters, 'release', side_effect=Denied('native_dependency_changed', 409)):
            with self.db() as db:
                self.assertNotIn('ffxiv', admission.descriptor(db)['games'])
            with self.assertRaises(Denied) as blocked:
                self.auto({'game': 'ffxiv', 'request_key': str(uuid4())})
        self.assertEqual(blocked.exception.code, 'native_dependency_changed')

    def test_call_budget_not_reset_by_start(self):
        row=self.auto()
        with self.db() as db:db.execute(update(s.sessions).where(s.sessions.c.id==row['session_id']).values(call_count=broker.MAX_CALLS))
        with self.assertRaises(Denied) as caught:self.auto()
        self.assertEqual(caught.exception.code,'session_budget_exhausted')

    def test_expired_idle_starts_new_session_not_old_replay(self):
        first=self.auto()
        with self.db() as db:db.execute(update(s.sessions).where(s.sessions.c.id==first['session_id']).values(last_activity_at=self.now-broker.IDLE-1))
        next_one=self.auto()
        self.assertNotEqual(first['session_id'],next_one['session_id'])

    def test_gate_off_preserves_old_grant(self):
        with patch.object(admission,'configuration',return_value={'enabled':False,'owner_ids':[1]}),self.assertRaises(Denied):self.auto()
        with self.db() as db:self.assertEqual(db.execute(select(func.count()).select_from(s.sessions)).scalar(),0)

    def test_advertised_response_validates_against_closed_schema(self):
        result=self.auto();doc=wire.document()
        Draft202012Validator({**doc,'$ref':'#/components/schemas/PublicResearchSession'}).validate(result)

    def test_complete_new_transport_returns_active_without_browser_review(self):
        from . import wsgi
        raw=json.dumps({'authorization':self.authorization,'request':{'game':'err','request_key':str(uuid4())}}).encode()
        env={'REQUEST_METHOD':'POST','PATH_INFO':broker.ROOT+'public-start/','CONTENT_LENGTH':str(len(raw)),
            'CONTENT_TYPE':'application/json','wsgi.input':io.BytesIO(raw)}
        with patch.object(wsgi,'session',self.db),patch.object(wsgi.legacy,'verify_workload'),patch.object(broker,'review') as review:
            start=Mock();body=json.loads(b''.join(wsgi.control_application(env,start)))
        self.assertEqual((body['status'],body['mode'],body['resources']),('active','public',[]))
        self.assertEqual(start.call_args.args[0],'200 OK')
        review.assert_not_called();self.assertNotIn(self.authorization['token'],json.dumps(body))

    def test_enabled_and_disabled_discovery_match_closed_schema(self):
        doc=wire.document();validator=Draft202012Validator({**doc,'$ref':'#/components/schemas/PublicStartManifest'})
        for enabled in (False,True):
            with patch.object(admission,'configuration',return_value={'enabled':enabled,'owner_ids':[1]}),self.db() as db:
                result=admission.descriptor(db)
            validator.validate(result);self.assertEqual(result['enabled'],enabled)

    def test_retention_prunes_only_old_public_receipts_not_sessions_or_private_slot(self):
        from .cleanup import prune
        private=self.begin_session();public=self.auto()
        with self.db() as db:
            db.execute(update(schema.starts).values(created_at=self.now-180*86400-1))
            report=prune(db,self.now)
            self.assertEqual(report['public_start_receipts_pruned'],1)
            self.assertEqual(db.execute(select(func.count()).select_from(s.sessions)).scalar(),2)
            self.assertEqual(db.execute(select(s.slots.c.session_id)).scalar(),private['session_id'])
        self.assertEqual(self.row(public['session_id'])['status'],'active')


class PublicTransportTests(SimpleTestCase):
    def test_protected_openapi_matches_core_v1_pin(self):
        from . import wsgi

        env = {'PATH_INFO': broker.ROOT + 'public-openapi/', 'REQUEST_METHOD': 'GET'}
        start = Mock()
        with patch.object(wsgi.legacy, 'verify_workload') as verify:
            body = b''.join(wsgi.control_application(env, start))
        verify.assert_called_once_with(env)
        self.assertEqual(start.call_args.args[0], '200 OK')
        # Core compares the complete parsed document, not HTTP formatting.
        pinned_encoding = (json.dumps(json.loads(body), indent=2) + '\n').encode()
        self.assertEqual(
            hashlib.sha256(pinned_encoding).hexdigest(),
            '2a22fdb1875f60e7fc1b3ed06dc007602df04d86063aee501dcd21758f1deebb',
        )

    def test_unknown_route_delegates_without_mutating_legacy(self):
        from . import wsgi
        env={'PATH_INFO':broker.ROOT+'session-request/'}
        with patch.object(wsgi.legacy,'control_application',return_value=[b'legacy']) as old:
            self.assertEqual(wsgi.control_application(env,Mock()),[b'legacy']);old.assert_called_once()

    def test_real_parser_rejects_cookie_before_start(self):
        from . import wsgi
        raw=json.dumps({'authorization':{},'request':{'game':'err','request_key':str(uuid4())}}).encode()
        env={'REQUEST_METHOD':'POST','PATH_INFO':broker.ROOT+'public-start/','CONTENT_LENGTH':str(len(raw)),
            'CONTENT_TYPE':'application/json','wsgi.input':io.BytesIO(raw),'HTTP_COOKIE':'synthetic'}
        with patch.object(wsgi.admission,'begin') as begin:
            body=json.loads(b''.join(wsgi.control_application(env,Mock())))
        begin.assert_not_called();self.assertIn('error',body)

    def test_failure_does_not_claim_pending_or_return_review_action(self):
        from . import wsgi
        env={'PATH_INFO':broker.ROOT+'public-start/','CONTENT_LENGTH':'5'}
        with patch.object(wsgi.legacy,'parse',side_effect=Denied('invalid_token',401)):
            start=Mock();body=json.loads(b''.join(wsgi.control_application(env,start)))
        self.assertEqual(body['error'],'invalid_token');self.assertNotIn('review_url',body)
        self.assertEqual(dict(start.call_args.args[1])['Cache-Control'],'private, no-store')
