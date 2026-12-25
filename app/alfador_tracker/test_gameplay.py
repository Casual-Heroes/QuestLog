"""Native gameplay fixture acceptance, no production data or settings."""
from copy import deepcopy
import json
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase
from sqlalchemy import text, update, select

from . import test_enrollment as enrollment_fixtures
from . import gameplay as core, gameplay_schema as s, gameplay_views as views, schema as auth, reads
from .protocol import SCOPES, ENROLLMENT_SCOPE, GAMEPLAY_SCOPES, JOURNEY_LIFECYCLE_SCOPE, TrackerError


class GameplayTests(SimpleTestCase):
    db=enrollment_fixtures.EnrollmentTests.db
    authorization=enrollment_fixtures.EnrollmentTests.authorization
    issue=enrollment_fixtures.EnrollmentTests.issue
    principal_for=enrollment_fixtures.EnrollmentTests.principal_for
    begin=enrollment_fixtures.EnrollmentTests.begin
    approve=enrollment_fixtures.EnrollmentTests.approve
    approved_data=enrollment_fixtures.EnrollmentTests.approved_data
    consume=enrollment_fixtures.EnrollmentTests.consume

    def setUp(self):
        enrollment_fixtures.EnrollmentTests.setUp(self)
        s.metadata.create_all(self.engine)
        with self.engine.begin() as db:
            for field in ('session_death_count','lifetime_playtime_sec','app_streak_sec','app_longest_sec',
                'longest_life_sec','rage_pct','hollow_streak','listener_last_ping','listener_game_running',
                'session_start_ts','current_life_start','time_in_hollow_sec','hollow_entered_at','total_survival_sec'):
                db.execute(text(f'ALTER TABLE sl_collection_sessions ADD COLUMN {field} INTEGER DEFAULT 0'))
            for field in ('last_attempted_boss_key','last_attempted_boss','rage_name'):
                db.execute(text(f'ALTER TABLE sl_collection_sessions ADD COLUMN {field} TEXT'))
            db.execute(text('ALTER TABLE sl_collection_sessions ADD COLUMN leaderboard_submitted_at INTEGER'))
            db.execute(text('ALTER TABLE sl_collection_sessions ADD COLUMN session_token TEXT'))
            db.execute(text('ALTER TABLE sl_collection_sessions ADD COLUMN last_death_boss TEXT'))
            db.execute(text("UPDATE sl_collection_sessions SET session_token='synthetic-owned-journey' WHERE id=1"))
            db.execute(text('UPDATE sl_collection_sessions SET lifetime_playtime_sec=600,listener_game_running=0'))
            db.execute(text('ALTER TABLE sl_session_bosses ADD COLUMN defeated_at INTEGER'))
            db.execute(text("ALTER TABLE sl_session_bosses ADD COLUMN tier TEXT DEFAULT 'enemy'"))
            db.execute(text('UPDATE sl_session_bosses SET is_defeated=0'))
            db.execute(text('CREATE TABLE sl_death_events (id INTEGER PRIMARY KEY,session_id INTEGER,boss_name TEXT,boss_key TEXT,area_name TEXT,died_at INTEGER,life_duration_sec INTEGER)'))
            db.execute(text('CREATE TABLE sl_collection_item_status (id INTEGER PRIMARY KEY,session_id INTEGER,item_name TEXT,item_type TEXT,is_collected INTEGER,collected_at INTEGER,collection_method TEXT)'))
            db.execute(text("INSERT INTO sl_collection_item_status VALUES (1,1,'Synthetic weapon','weapon',NULL,NULL,NULL),(2,2,'Foreign item','weapon',0,NULL,NULL)"))
            db.execute(s.policy.insert().values(id='gameplay',enabled=True,stream_verified_at=None))
            permissions=' '.join((*SCOPES,ENROLLMENT_SCOPE,*GAMEPLAY_SCOPES,JOURNEY_LIFECYCLE_SCOPE))
            db.execute(update(auth.clients).values(scopes=permissions))
        with self.db() as db:
            self.token,_=self.issue(db,scope=permissions)
        self.principal=self.principal_for(self.token)
        request=self.begin(); self.approve(request)
        self.binding=self.consume(request)
        self.ms=self.now*1000

    def read(self,now=None):
        with self.db() as db:
            return core.read(db,self.principal,self.public,now=self.ms if now is None else now)

    def context(self,now=None):
        frame=self.read(now)
        return {key:frame[key] for key in ('game','release','binding_id','binding_revision')} | {'expected_revision':frame['progress_revision']}

    def action(self,action,now=None,key=None,data=None):
        now=self.ms if now is None else now
        data=data or {**self.context(now),'action':action}
        with self.db() as db:
            return core.control(db,self.principal,self.public,data,key or str(uuid4()),now=now)

    def pulse(self,sequence=1,running=True,now=None):
        now=self.ms if now is None else now
        frame=self.read(now)
        data={key:frame[key] for key in ('game','release','binding_id','binding_revision','epoch')}
        data.update(sequence=sequence,game_running=running)
        with self.db() as db:
            return core.heartbeat(db,self.principal,self.public,data,now=now)

    def event(self,kind,now=None,**fields):
        now=self.ms if now is None else now
        return {'kind':kind,'event_id':str(uuid4()),'observed_at':reads.timestamp(now/1000),**fields}

    def ingest(self,events,now=None,data=None,key=None):
        now=self.ms if now is None else now
        data=data or {**self.context(now),'events':events}
        with self.db() as db:
            return core.ingest(db,self.principal,self.public,data,key or str(uuid4()),now=now)

    def arm(self):
        self.action('start'); return self.pulse()

    def test_reads_do_not_activate_and_policy_does_not_claim_live_transport(self):
        first=self.read()
        self.assertEqual(first['state'],'not_started')
        self.assertIsNone(first['epoch'])
        self.assertEqual(first['timer_command'],'hold')
        with self.db() as db:
            self.assertEqual(db.execute(select(s.state)).all(),[])
            self.assertFalse(core.descriptor(db)['updates']['enabled'])

    def test_exact_published_schemas_cover_real_fixture_outputs(self):
        from jsonschema import Draft202012Validator
        from .openapi_gameplay import document
        spec=document(); Draft202012Validator.check_schema(spec)
        root={'$ref':'#/components/schemas/GameplayState',**{'components':spec['components']}}
        Draft202012Validator(root).validate(self.read())
        Draft202012Validator(root).validate(self.arm())
        reply=self.ingest([self.event('death',boss_key=None)])
        Draft202012Validator({'$ref':'#/components/schemas/GameplayEventReply','components':spec['components']}).validate(reply)
        with self.db() as db:
            result=core.items(db,self.principal,self.public,{})
        Draft202012Validator({'$ref':'#/components/schemas/GameplayItems','components':spec['components']}).validate(result)

    def test_legacy_writes_block_only_while_native_controls_this_owned_journey(self):
        from .gameplay_bridge import legacy_write_conflict
        with self.db() as db:
            token=db.execute(text('SELECT session_token FROM sl_collection_sessions WHERE id=1')).scalar_one()
            self.assertIsNone(legacy_write_conflict(db,token,1))
        self.arm()
        with self.db() as db:
            self.assertEqual(legacy_write_conflict(db,token,1).status_code,409)
            self.assertIsNone(legacy_write_conflict(db,token,2))
        self.action('disarm')
        with self.db() as db:
            self.assertIsNone(legacy_write_conflict(db,token,1))

    def test_browser_controls_remain_owned_after_heartbeat_expiry_and_pause(self):
        from .gameplay_bridge import native_clocks

        self.arm()
        with self.db() as db:
            self.assertIsNone(native_clocks(db, 2, 1, self.ms / 1000))
            stale = native_clocks(db, 1, 1, (self.ms + 900_000) / 1000)
            self.assertFalse(stale['listener_connected'])
            self.assertEqual(stale['timer_command'], 'hold')
        self.action('pause', self.ms + 901_000)
        with self.db() as db:
            self.assertEqual(native_clocks(db, 1, 1, (self.ms + 902_000) / 1000)['state'], 'paused')
        self.action('disarm', self.ms + 903_000)
        with self.db() as db:
            self.assertIsNone(native_clocks(db, 1, 1, (self.ms + 904_000) / 1000))

    def test_native_status_bridge_caps_at_same_lease_and_preserves_rates(self):
        from .gameplay_bridge import native_clocks
        from .status import clocks
        self.arm()
        with self.db() as db:
            actual=native_clocks(db,1,1,(self.ms+9000)/1000)
        self.assertEqual(actual['session_sec'],6)
        self.assertEqual(actual['timer_command'],'hold')
        result=clocks({'_native_clocks':actual,'ended_at':None,'session_paused_at':None,'death_count':3},self.ms//1000+9)
        self.assertEqual(result['run_deaths_per_hour'],round(3*3600/606,1))
        self.assertEqual(result['session_sec'],6)

    def test_independent_active_clocks_lease_pause_and_explicit_resume(self):
        self.arm()
        self.assertEqual(self.read(self.ms+3000)['session_sec'],3)
        self.assertEqual(self.read(self.ms+9000)['session_sec'],6)
        self.assertEqual(self.read(self.ms+9000)['timer_command'],'hold')
        pulse=self.pulse(2,now=self.ms+11000)
        self.assertEqual(pulse['session_sec'],6)
        paused=self.action('pause',self.ms+14000)
        self.assertEqual(paused['session_sec'],9)
        self.pulse(3,now=self.ms+15000)
        self.assertEqual(self.read(self.ms+16000)['timer_command'],'hold')
        self.assertEqual(self.read(self.ms+16000)['session_sec'],9)
        resumed=self.action('resume',self.ms+17000)
        self.assertNotEqual(resumed['epoch'],pulse['epoch'])
        self.assertEqual(resumed['session_sec'],9)
        self.assertEqual(resumed['timer_command'],'hold')

    def test_death_is_exactly_once_and_uses_server_life_and_rate_clocks(self):
        self.arm()
        death=self.event('death',now=self.ms+3000,boss_key=None)
        before=self.context(self.ms+3000)
        data={**before,'events':[death]}; key=str(uuid4())
        first=self.ingest([death],self.ms+3000,data,key)
        self.assertEqual(first['total_deaths'],4)
        self.assertEqual(first['session_deaths'],1)
        self.assertEqual(first['session_deaths_per_hour'],1200.0)
        self.assertEqual(first,self.ingest([death],self.ms+3000,data,key))
        second=self.ingest([death],self.ms+3000)
        self.assertEqual(second['total_deaths'],4)
        self.assertEqual(second['event_results'][0]['reason'],'already_recorded')
        with self.db() as db:
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_death_events')).scalar_one(),1)
            self.assertEqual(db.execute(text('SELECT life_duration_sec FROM sl_death_events')).scalar_one(),3)

    def test_collection_focus_boss_clear_and_reversal_preserve_history(self):
        self.arm()
        frame=self.read()
        item_id=next(iter(frame['collections']['flags']))
        self.ingest([self.event('collection',item_id=item_id,collected=True),self.event('encounter',boss_key='boss')])
        self.assertTrue(self.read()['collections']['flags'][item_id])
        death=self.ingest([self.event('death',now=self.ms+1000,boss_key='boss')],self.ms+1000)
        self.assertEqual(death['fury']['percentage'],25)
        cleared=self.ingest([self.event('boss',now=self.ms+2000,boss_key='boss',defeated=True)],self.ms+2000)
        self.assertEqual(cleared['fury']['percentage'],0)
        self.assertEqual(cleared['defeated_bosses'],1)
        reversed_=self.ingest([self.event('boss',now=self.ms+3000,boss_key='boss',defeated=False)],self.ms+3000)
        self.assertEqual(reversed_['fury']['percentage'],25)
        self.assertFalse(reversed_['bosses']['boss'])

    def test_batch_validation_rolls_back_earlier_items(self):
        self.arm(); item=next(iter(self.read()['collections']['flags']))
        with self.assertRaises(TrackerError):
            self.ingest([self.event('collection',item_id=item,collected=True),self.event('boss',boss_key='foreign',defeated=True)])
        self.assertIsNone(self.read()['collections']['flags'][item])
        with self.db() as db:
            self.assertEqual(db.execute(select(s.events)).all(),[])

    def test_stale_revision_reused_event_payload_and_offline_observations_rejected(self):
        self.arm(); before=self.context()
        self.action('pause')
        with self.assertRaises(TrackerError):
            self.action('resume',data={**before,'action':'resume'})
        self.action('resume'); self.pulse()
        event=self.event('death',boss_key=None)
        self.ingest([event])
        with self.assertRaises(TrackerError):
            self.ingest([{**event,'observed_at':reads.timestamp((self.ms+1)/1000)}])
        with self.assertRaises(TrackerError):
            self.ingest([self.event('death',now=self.ms-31000,boss_key=None)])

    def test_end_and_disarm_stop_writes_and_end_receipt_is_reconcilable(self):
        self.arm(); self.action('disarm')
        with self.assertRaises(TrackerError):self.pulse()
        self.action('resume'); self.pulse()
        data={**self.context(),'action':'end'}; key=str(uuid4())
        ended=self.action('end',data=data,key=key)
        self.assertEqual(ended['state'],'ended')
        with self.db() as db:
            result=core.operation(db,self.principal,self.public,key,now=self.ms)
        self.assertEqual(result['status'],'committed')
        self.assertFalse(result['safe_to_retry'])

    def test_read_grant_does_not_gain_writes_other_owner_or_device_cannot_control(self):
        with self.db() as db:
            from . import service
            token,_=self.issue(db,scope=SCOPES[2])
            principal=service.authenticate(db,token['access_token'],SCOPES[2],'1.0.23','1')
            with self.assertRaises(TrackerError):core.read(db,principal,self.public,now=self.ms)
            with self.assertRaises(TrackerError):core.read(db,self.principal,self.foreign,now=self.ms)

    def test_scopes_each_event_and_liveness_are_required(self):
        self.arm()
        from dataclasses import replace
        from .protocol import PLAY_DEATH_SCOPE
        principal=replace(self.principal,scopes=self.principal.scopes-{PLAY_DEATH_SCOPE})
        with self.db() as db, self.assertRaises(TrackerError):
            core.ingest(db,principal,self.public,{**self.context(),'events':[self.event('death',boss_key=None)]},str(uuid4()),now=self.ms)
        with self.assertRaises(TrackerError):
            self.ingest([self.event('death',now=self.ms+7000,boss_key=None)],self.ms+7000)
