"""Actual independent AI grant tests, fixed public references; no production calls."""
from contextlib import contextmanager
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase
from jsonschema import Draft202012Validator
from sqlalchemy import select,update
from app.alfador_ai import test_research_authorization as auth_fixture,schema as auth,research_schema as research
from app.alfador_ai.protocol import AUDIENCE,Denied
from . import broker as b,broker_schema as s,broker_wire as wire,broker_wsgi as w,release
from .test_mappings import MappingTests


class BrokerTests(SimpleTestCase):
    db=auth_fixture.ResearchAuthorizationTests.db
    request_data=auth_fixture.ResearchAuthorizationTests.request_data
    v3_pending=auth_fixture.ResearchAuthorizationTests.v3_pending
    v3_exchange=auth_fixture.ResearchAuthorizationTests.v3_exchange
    v3_issued=auth_fixture.ResearchAuthorizationTests.v3_issued

    def setUp(self):
        auth_fixture.ResearchAuthorizationTests.setUp(self)
        s.metadata.create_all(self.engine)
        data=MappingTests();data.setUp();self.addCleanup(data.doCleanups)
        data.compile();self.root=data.root
        live_root=release.ROOT
        for name in release.CODE:
            path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((live_root/name).read_bytes())
        directory=self.root/release.DATA_ROOT/'fixture';directory.mkdir(parents=True)
        for name in ('catalog','mappings'):
            (directory/(name+'.sqlite')).write_bytes((self.root/(name+'.sqlite')).read_bytes())
        from .index import digest
        self.document={'schema':'questlog.ffxiv-world-broker-release.v1','game_version':'synthetic','language':'English',
            'code':{name:digest(self.root/name) for name in release.CODE},
            **{name:{'path':release.DATA_ROOT+'fixture/'+name+'.sqlite','sha256':digest(directory/(name+'.sqlite'))}
                for name in ('catalog','mappings')}}
        self.enterContext(patch.object(release,'ROOT',self.root))
        release._load.cache_clear();self.addCleanup(release._load.cache_clear)
        self.enterContext(patch.object(b,'session',self.db));self.enterContext(patch.object(w,'session',self.db))
        self.enterContext(patch.object(b,'hub_authorize'))
        with self.db() as db:
            db.execute(update(research.policy).values(owner_ids='[1,2]'))
            db.execute(s.policy.insert().values(id='reference',enabled=True,owner_ids='[1,2]',release_json=json.dumps(self.document),updated_at=self.now))
        self.token=self.v3_issued()
        self.authorization={'token':self.token['access_token'],'device_id':'synthetic-device-1','audience':AUDIENCE}

    def begin(self,data=None,authorization=None):
        with self.db() as db:
            return b.start(db,authorization or self.authorization,data or {'request_key':str(uuid4()),'expected_release':release.fingerprint(self.document)},self.now)

    def call(self,started=None,query=None,request_key=None,authorization=None):
        started=started or self.begin()
        return b.execute(authorization or self.authorization,{'session_id':started['session_id'],
            'request_key':request_key or str(uuid4()),'release_digest':started['release_digest'],
            'query':query or {'operation':'record','kind':'quest','row_id':65537}})

    def validate(self,name,value):
        doc=wire.document();Draft202012Validator({**doc,'$ref':'#/components/schemas/'+name}).validate(value)

    def test_owned_public_read_without_private_resource_review(self):
        started=self.begin();self.validate('Session',started)
        value=self.call(started);self.validate('Reply',value)
        self.assertEqual(value['data']['record']['title'],'Synthetic Quest 65537')
        self.assertFalse(value['native_live_mapping_verified'])

    def test_static_mapping_reply_is_explicit(self):
        value=self.call(query={'operation':'quest-work-reference','work_id':1});self.validate('Reply',value)
        self.assertEqual(value['data']['status'],'static_candidate')

    def test_ambiguous_gathering_no_first_candidate_selection(self):
        value=self.call(query={'operation':'target-reference','kind':'gathering_point','base_id':20});self.validate('Reply',value)
        self.assertEqual(value['data']['status'],'ambiguous')

    def test_search_closed_and_bounded(self):
        value=self.call(query={'operation':'search','kind':'quest','query':'Synthetic','limit':25,'offset':0});self.validate('Reply',value)
        self.assertEqual(value['data']['count'],1)
        with self.assertRaises(Denied):self.call(query={'operation':'search','kind':'quest','query':'','limit':26,'offset':0})

    def test_schedule_is_not_live_spawn(self):
        value=self.call(query={'operation':'next-start','utc_milliseconds':100,'hhmm':65535});self.validate('Reply',value)
        self.assertEqual(value['data']['availability'],'unknown');self.assertIsNone(value['data']['currently_spawned'])

    def test_cross_owner_read_denied(self):
        started=self.begin();other=self.v3_issued(owner=2)
        with self.assertRaises(Denied) as error:self.call(started,authorization={**self.authorization,'token':other['access_token']})
        self.assertEqual(error.exception.status,404)

    def test_wrong_device_and_wrong_audience_denied(self):
        for field,value in (('device_id','other-device'),('audience','tracker')):
            with self.subTest(field=field),self.assertRaises(Denied):self.begin(authorization={**self.authorization,field:value})

    def test_conversation_only_grant_is_not_research(self):
        token=self.v3_issued(research=False)
        with self.assertRaises(Denied):self.begin(authorization={**self.authorization,'token':token['access_token']})

    def test_tracker_or_unknown_token_has_no_authority(self):
        with self.assertRaises(Denied):self.begin(authorization={**self.authorization,'token':'A'*43})

    def test_public_reference_gate_does_not_enable_other_ffxiv_research(self):
        self.begin()
        self.assertNotIn('ffxiv',b.research_policy.PILOT_GAMES)
        with self.db() as db:
            db.execute(update(s.policy).values(enabled=False))
        with self.assertRaises(Denied):self.begin()

    def test_start_replay_returns_original_session(self):
        data={'request_key':str(uuid4()),'expected_release':release.fingerprint(self.document)}
        self.assertEqual(self.begin(data),self.begin(data))

    def test_reply_replay_does_not_spend_second_call(self):
        started=self.begin();key=str(uuid4())
        first=self.call(started,request_key=key);self.assertEqual(first,self.call(started,request_key=key))
        with self.db() as db:self.assertEqual(db.execute(select(s.sessions.c.calls)).scalar_one(),1)

    def test_same_key_different_query_conflicts(self):
        started=self.begin();key=str(uuid4());self.call(started,request_key=key)
        with self.assertRaises(Denied) as error:self.call(started,request_key=key,query={'operation':'record','kind':'quest','row_id':99})
        self.assertEqual(error.exception.code,'idempotency_conflict')

    def test_revoked_grant_denies_cached_reply(self):
        started=self.begin();key=str(uuid4());self.call(started,request_key=key)
        with self.db() as db:db.execute(update(auth.grants).values(revoked_at=self.now))
        with self.assertRaises(Denied):self.call(started,request_key=key)

    def test_revoke_during_execution_never_releases_data(self):
        started=self.begin();read=b.read_reference
        def revoke(*args):
            with self.db() as db:db.execute(update(auth.grants).values(revoked_at=self.now))
            return read(*args)
        with patch.object(b,'read_reference',side_effect=revoke),self.assertRaises(Denied):self.call(started)
        with self.db() as db:self.assertIsNone(db.execute(select(s.calls.c.reply_json)).scalar_one())

    def test_end_during_execution_never_releases_data(self):
        started=self.begin();read=b.read_reference
        def end(*args):
            with self.db() as db:b.status_or_end(db,self.authorization,{'session_id':started['session_id']},True)
            return read(*args)
        with patch.object(b,'read_reference',side_effect=end),self.assertRaises(Denied):self.call(started)

    def test_release_change_during_execution_discards_result(self):
        started=self.begin();read=b.read_reference
        def change(*args):
            changed={**self.document,'game_version':'new-build'}
            with self.db() as db:db.execute(update(s.policy).values(release_json=json.dumps(changed)))
            return read(*args)
        with patch.object(b,'read_reference',side_effect=change),self.assertRaises(Denied):self.call(started)

    def test_end_available_after_reference_gate_off(self):
        started=self.begin()
        with self.db() as db:
            db.execute(update(s.policy).values(enabled=False))
            ended=b.status_or_end(db,self.authorization,{'session_id':started['session_id']},True)
        self.assertEqual(ended['status'],'ended')

    def test_expired_session_does_not_reactivate(self):
        started=self.begin()
        with self.db() as db:db.execute(update(s.sessions).values(absolute_expires_at=self.now-1))
        with self.assertRaises(Denied):self.call(started)

    def test_oversized_reply_not_saved(self):
        started=self.begin()
        with patch.object(b,'read_reference',return_value={'large':'x'*65536}),self.assertRaises(Denied):self.call(started)
        with self.db() as db:self.assertIsNone(db.execute(select(s.calls.c.reply_json)).scalar_one())

    def test_private_journal_owner_and_arbitrary_url_fields_rejected(self):
        for key in ('owner_id','journal','url','path'):
            with self.subTest(key=key),self.assertRaises(Denied):self.call(query={'operation':'record','kind':'quest','row_id':65537,key:'rejected'})

    def test_retention_scrubs_closed_responses(self):
        started=self.begin();self.call(started)
        with self.db() as db:
            b.status_or_end(db,self.authorization,{'session_id':started['session_id']},True)
            b.prune(db,self.now)
            self.assertIsNone(db.execute(select(s.calls.c.reply_json)).scalar_one())

    def test_manifest_matches_schema_and_hides_paths(self):
        with self.db() as db:value=w.descriptor(db)
        self.validate('Manifest',value)
        self.assertNotIn('/srv/',json.dumps(value));self.assertFalse(value['private_journal_ingestion'])

    def http(self,path,data=None,method='POST',control=True,headers=None):
        raw=json.dumps(data).encode() if data is not None else b''
        environ={'REQUEST_METHOD':method,'PATH_INFO':b.ROOT+path+'/', 'CONTENT_TYPE':'application/json',
            'CONTENT_LENGTH':str(len(raw)),'wsgi.input':BytesIO(raw),'QUERY_STRING':'',**(headers or {})}
        observed={}
        def response(status,headers):observed.update(status=int(status.split()[0]),headers=dict(headers))
        result=(w.control_application if control else w.application)(environ,response)
        return observed,json.loads(b''.join(result))

    def test_public_or_forged_transport_denied(self):
        response,_=self.http('manifest',method='GET')
        self.assertEqual(response['status'],403)

    def test_private_transport_start_and_execute(self):
        with patch.object(w,'verify_workload'):
            response,started=self.http('start',{'authorization':self.authorization,'request':{
                'request_key':str(uuid4()),'expected_release':release.fingerprint(self.document)}})
            self.assertEqual(response['status'],200)
            response,value=self.http('execute',{'authorization':self.authorization,'request':{
                'session_id':started['session_id'],'request_key':str(uuid4()),'release_digest':started['release_digest'],
                'query':{'operation':'record','kind':'quest','row_id':65537}}},control=False)
        self.assertEqual(response['status'],200);self.validate('Reply',value)
        self.assertIn('no-store',response['headers']['Cache-Control'])

    def test_forbidden_headers_and_listener_mismatch(self):
        with patch.object(w,'verify_workload'):
            for header in ('HTTP_COOKIE','HTTP_AUTHORIZATION','HTTP_X_OWNER_USER','HTTP_ORIGIN'):
                response,_=self.http('manifest',method='GET',headers={header:'not accepted'})
                self.assertEqual(response['status'],400)
            response,_=self.http('manifest',method='GET',control=False)
            self.assertEqual(response['status'],403)
