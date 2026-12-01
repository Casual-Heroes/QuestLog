import json
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from django.test import SimpleTestCase, override_settings
from sqlalchemy import create_engine, text, select
from sqlalchemy.orm import Session

from app.questlog_web import desktop_presence as p
from app.alfador_tracker import schema as auth_schema, consent_ui
from app.alfador_tracker.protocol import TrackerError


@override_settings(DESKTOP_GAME_PRESENCE_ENABLED=True,
                   DESKTOP_GAME_PRESENCE_GUILDS={'fluxer': ['100']})
class DesktopPresenceTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        p.metadata.create_all(self.engine)
        auth_schema.grants.create(self.engine)
        self.db = Session(self.engine)
        for sql in (
            'CREATE TABLE web_users (id INTEGER PRIMARY KEY,username TEXT,display_name TEXT,discord_id TEXT,fluxer_id TEXT,is_banned INTEGER,is_disabled INTEGER,email_verified INTEGER)',
            "INSERT INTO web_users VALUES (42,'ryven','Ryven',NULL,'900',0,0,1)",
            'CREATE TABLE web_fluxer_members (guild_id TEXT,user_id TEXT,left_at INTEGER)',
            "INSERT INTO web_fluxer_members VALUES ('100','900',NULL)",
            'CREATE TABLE fluxer_pending_broadcasts (id INTEGER PRIMARY KEY,guild_id TEXT,channel_id TEXT,payload TEXT,created_at INTEGER)',
            'CREATE TABLE discord_pending_broadcasts (id INTEGER PRIMARY KEY,guild_id TEXT,channel_id TEXT,payload TEXT,created_at INTEGER)',
        ):
            self.db.execute(text(sql))
        self.db.execute(p.consent.insert().values(grant_id='device-grant',owner_id=42,enabled=True,updated_at=1))
        self.principal = SimpleNamespace(owner=42, grant='device-grant', scopes={p.SCOPE})
        self.configs = [SimpleNamespace(platform='fluxer',guild_id='100',channel_id='200')]
        self.channel_exists = True
        def query(model):
            from app.questlog_web.models import WebCommunityBotConfig
            result = MagicMock()
            result.filter_by.return_value = result
            result.all.return_value = self.configs if model is WebCommunityBotConfig else []
            result.first.return_value = object() if self.channel_exists else None
            return result
        self.query_patch = patch.object(self.db,'query',side_effect=query)
        self.query_patch.start()

    def tearDown(self):
        self.query_patch.stop()
        self.db.close()
        self.engine.dispose()

    def event(self, sequence=1, **changes):
        return dict(schema=p.SCHEMA,game_key='wow_forever',process_instance='a'*32,
                    sequence=sequence,running=True,**changes)

    def cards(self):
        return [json.loads(row[0]) for row in self.db.execute(text('SELECT payload FROM fluxer_pending_broadcasts ORDER BY id'))]

    def row(self):
        return self.db.execute(select(p.state)).mappings().one()

    def ingest(self, sequence=1, now=1000, **changes):
        data=self.event(sequence)
        data.update(changes)
        return p.ingest(self.db,self.principal,data,now=now)

    def test_start_reuses_card_without_steam_or_private_fields(self):
        self.assertEqual(self.ingest()['queued'],1)
        card=self.cards()[0]
        self.assertIn('Ryven started playing World of Warcraft',card['title'])
        self.assertIn('Forever',card['title'])
        self.assertIn(':desktop:wow_forever:',card['message_key'])
        self.assertNotIn('Steam',str(card))
        self.assertNotIn('Play Together',[field['name'] for field in card['fields']])
        self.assertNotIn('Active Journey',[field['name'] for field in card['fields']])

    def test_heartbeat_refresh_is_throttled_and_uses_same_card(self):
        self.ingest()
        self.assertEqual(self.ingest(2,1030)['queued'],0)
        self.assertEqual(self.ingest(3,1060)['queued'],1)
        self.assertEqual(self.cards()[0]['message_key'],self.cards()[1]['message_key'])
        self.assertEqual(self.row()['elapsed_seconds'],60)

    def test_stop_finishes_matching_session(self):
        self.ingest()
        self.ingest(2,1060,running=False)
        self.assertIn('finished playing',self.cards()[-1]['title'])
        self.assertFalse(self.row()['running'])
        self.assertEqual(self.row()['elapsed_seconds'],60)

    def test_unknown_stop_cannot_create_presence(self):
        with self.assertRaisesRegex(TrackerError,'no_matching_session'):
            self.ingest(running=False)
        self.assertEqual(self.cards(),[])

    def test_duplicate_and_reordered_events_cannot_reset_or_extend_session(self):
        self.ingest()
        result=self.ingest(now=1040)
        self.assertTrue(result['duplicate'])
        self.assertEqual(self.row()['last_seen_at'],1000)
        self.ingest(2,1060)
        with self.assertRaisesRegex(TrackerError,'stale_presence'):
            self.ingest(1,1080)
        with self.assertRaisesRegex(TrackerError,'presence_sequence_conflict'):
            self.ingest(2,1080,game_key='wow_retail')

    def test_game_switch_finishes_old_game_and_starts_correct_variant(self):
        self.ingest()
        self.ingest(2,1030,game_key='wow_classic',process_instance='b'*32)
        self.assertEqual(len(self.cards()),3)
        self.assertIn('Forever',self.cards()[1]['title'])
        self.assertIn('finished playing',self.cards()[1]['title'])
        self.assertIn('Classic',self.cards()[2]['title'])
        self.assertNotEqual(self.cards()[0]['message_key'],self.cards()[2]['message_key'])

    def test_reconnect_does_not_count_unknown_offline_time(self):
        self.ingest()
        self.ingest(2,1030)
        self.db.execute(p.state.update().values(running=False,stop_reason='lease'))
        self.ingest(3,1200)
        self.assertEqual(self.row()['started_at'],1000)
        self.assertEqual(self.row()['elapsed_seconds'],30)
        self.assertTrue(self.row()['running'])

    def test_resume_after_grace_starts_new_sitting(self):
        self.ingest()
        self.ingest(2,1400)
        self.assertEqual(self.row()['started_at'],1400)
        self.assertEqual(self.row()['elapsed_seconds'],0)

    def test_another_live_device_cannot_overwrite_member_presence(self):
        self.ingest()
        other=SimpleNamespace(owner=42,grant='other-grant',scopes={p.SCOPE})
        self.db.execute(p.consent.insert().values(grant_id='other-grant',owner_id=42,enabled=True,updated_at=1))
        with self.assertRaisesRegex(TrackerError,'another_device_is_sharing'):
            p.ingest(self.db,other,self.event(),now=1040)

    def test_only_approved_guilds_current_members_and_owned_channels_receive(self):
        for changed in ('guild','member','channel'):
            with self.subTest(changed=changed):
                self.configs[0].guild_id='999' if changed=='guild' else '100'
                self.channel_exists=changed!='channel'
                self.db.execute(text('DELETE FROM web_fluxer_members'))
                if changed!='member':
                    self.db.execute(text("INSERT INTO web_fluxer_members VALUES ('100','900',NULL)"))
                self.ingest(sequence=self.row()['sequence']+1 if self.db.execute(select(p.state.c.owner_id)).first() else 1,now=1200+len(changed)*60)
        self.assertEqual(self.cards(),[])

    @override_settings(DESKTOP_GAME_PRESENCE_GUILDS={})
    def test_empty_operator_allowlist_fails_closed(self):
        self.assertEqual(self.ingest()['queued'],0)

    @override_settings(DESKTOP_GAME_PRESENCE_ENABLED=False)
    def test_global_switch_disables_ingress(self):
        with self.assertRaisesRegex(TrackerError,'presence_disabled'):
            self.ingest()

    def test_private_ai_or_profile_scope_is_not_publishing_consent(self):
        self.principal.scopes={'ai:observations'}
        with self.assertRaisesRegex(TrackerError,'insufficient_scope'):
            self.ingest()

    def test_client_cannot_select_owner_destination_or_extra_private_data(self):
        for key in ('owner_id','guild_id','channel_id','zone','character','path','observed_at'):
            data=self.event();data[key]='untrusted'
            with self.subTest(key=key),self.assertRaises(TrackerError):
                p.ingest(self.db,self.principal,data,now=1000)

    def test_ambiguous_flavor_and_non_integer_sequences_fail_closed(self):
        for key,value in (('game_key','wow'),('sequence',True),('sequence',0),('running',1)):
            data=self.event();data[key]=value
            with self.subTest(key=key),self.assertRaises(TrackerError):p.validate(data)

    def test_profile_scope_alone_is_not_publishing_permission(self):
        self.db.execute(p.consent.delete())
        with self.assertRaisesRegex(TrackerError,'presence_consent_required'):
            self.ingest()
        self.assertEqual(self.cards(),[])

    def test_expiry_freezes_session_without_sending_after_revocation(self):
        self.ingest()
        with patch.object(p.tracker_service,'_valid_grant',side_effect=TrackerError('invalid_grant')):
            self.assertEqual(p.expire(self.db,now=1100),0)
        self.assertFalse(self.row()['running'])
        self.assertEqual(self.row()['elapsed_seconds'],0)

from contextlib import contextmanager
from django.test import Client
from django.http import HttpResponse
from urllib.parse import urlencode
from app.alfador_tracker import tests as fixtures, presence_views, service


@override_settings(DESKTOP_GAME_PRESENCE_ENABLED=True)
class DesktopPresenceHTTPTests(SimpleTestCase):
    db=fixtures.TrackerTests.db
    authorization=fixtures.TrackerTests.authorization
    issue=fixtures.TrackerTests.issue

    def setUp(self):
        fixtures.TrackerTests.setUp(self)
        p.metadata.create_all(self.engine)
        with self.engine.begin() as db:
            for definition in ('display_name TEXT','discord_id TEXT','fluxer_id TEXT','email_verified INTEGER DEFAULT 1'):
                db.execute(text('ALTER TABLE web_users ADD COLUMN '+definition))
        with self.db() as db:
            self.tokens,_=self.issue(db)
            self.actor=service.authenticate(db,self.tokens['access_token'],p.SCOPE,'1.0.15','1')
        self.headers={'HTTP_AUTHORIZATION':'Bearer '+self.tokens['access_token'],
                      'HTTP_X_APP_VERSION':'1.0.15','HTTP_X_QUESTLOG_PROTOCOL':'1'}

    def test_existing_profile_token_requires_separate_publishing_consent(self):
        request=self.factory.post('/api/v1/alfador-tracker/me/presence/',
            json.dumps(dict(schema=p.SCHEMA,game_key='wow_forever',process_instance='a'*32,sequence=1,running=True)),
            content_type='application/json',**self.headers)
        with patch('app.alfador_tracker.views.session',self.db):
            response=presence_views.dispatch(request)
        self.assertEqual(response.status_code,403)
        self.assertIn('presence_consent_required',response.content.decode())

    def test_browser_consent_is_bound_to_the_grant_owner(self):
        request=self.factory.get('/alfador-tracker/presence/'+self.actor.grant+'/')
        with patch.object(presence_views,'session',self.db), \
             patch.object(presence_views,'get_web_user',return_value=SimpleNamespace(id=2)):
            response=presence_views.consent(request,self.actor.grant)
        self.assertEqual(response.status_code,404)

    def test_browser_enable_and_disable_do_not_elevate_tracker_scopes(self):
        for value in ('on','off'):
            request=self.factory.post('/alfador-tracker/presence/'+self.actor.grant+'/',
                urlencode({'sharing':value}),content_type='application/x-www-form-urlencoded')
            request._dont_enforce_csrf_checks=True
            with patch.object(presence_views,'session',self.db), \
                 patch.object(presence_views,'get_web_user',return_value=SimpleNamespace(id=1)):
                response=presence_views.consent(request,self.actor.grant)
            self.assertEqual(response.status_code,302)
            with self.db() as db:
                self.assertEqual(p.consent_enabled(db,1,self.actor.grant),value=='on')
                grant=db.execute(select(auth_schema.grants).where(auth_schema.grants.c.id==self.actor.grant)).mappings().one()
                self.assertEqual(set(grant['scopes'].split()),set(self.actor.scopes))

    def test_http_ingress_requires_current_token_and_rejects_cookie_authority(self):
        payload=dict(schema=p.SCHEMA,game_key='wow_forever',process_instance='a'*32,sequence=1,running=True)
        request=self.factory.post('/api/v1/alfador-tracker/me/presence/',json.dumps(payload),content_type='application/json')
        with patch('app.alfador_tracker.views.session',self.db):
            response=presence_views.dispatch(request)
        self.assertEqual(response.status_code,401)
        request=self.factory.post('/api/v1/alfador-tracker/me/presence/',json.dumps(payload),content_type='application/json',**self.headers)
        request.COOKIES={'sessionid':'not-authority'}
        self.assertEqual(presence_views.dispatch(request).status_code,400)

    def test_valid_consented_ingress_uses_authenticated_owner(self):
        with self.db() as db:
            db.execute(p.consent.insert().values(grant_id=self.actor.grant,owner_id=1,enabled=True,updated_at=self.now))
        payload=dict(schema=p.SCHEMA,game_key='wow_forever',process_instance='a'*32,sequence=1,running=True)
        request=self.factory.post('/api/v1/alfador-tracker/me/presence/',json.dumps(payload),content_type='application/json',**self.headers)
        with patch('app.alfador_tracker.views.session',self.db),patch.object(p,'queue',return_value=0):
            response=presence_views.dispatch(request)
        self.assertEqual(response.status_code,200,response.content)
        with self.db() as db:
            row=db.execute(select(p.state)).mappings().one()
            self.assertEqual(row['owner_id'],1)
            self.assertEqual(row['grant_id'],self.actor.grant)

    def test_browser_consent_has_csrf_protection(self):
        response=Client(enforce_csrf_checks=True).post('/alfador-tracker/presence/'+self.actor.grant+'/',{'sharing':'on'},secure=True)
        self.assertEqual(response.status_code,403)
