"""Grouped first-party connection consent does not broaden actual authority."""
import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit,urlencode

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from sqlalchemy import update,select
from . import consent_ui as ui,service,schema,views,tests as fixtures
from .protocol import ALLOWED_SCOPES,SCOPES,BUILD_WRITE_SCOPE,TrackerError,CLIENT,GAMEPLAY_SCOPES,ENROLLMENT_SCOPE,JOURNEY_LIFECYCLE_SCOPE,RECOVERY_SCOPE


class ConsentUITests(SimpleTestCase):
    db=fixtures.TrackerTests.db
    authorization=fixtures.TrackerTests.authorization

    def setUp(self):
        fixtures.TrackerTests.setUp(self)
        with self.engine.begin() as db:
            db.execute(update(schema.clients).values(scopes=' '.join(ALLOWED_SCOPES)))

    def test_three_unchecked_choices_no_blank_bullets_or_ai_checkbox(self):
        html=render_to_string('alfador_tracker/consent.html',{
            'web_user':SimpleNamespace(display_name='<script>unsafe</script>',username='Test1'),
            'scopes':ALLOWED_SCOPES,'scope_value':' '.join(ALLOWED_SCOPES),
            'connection_notices':ui.notices(ALLOWED_SCOPES),'consent_version':ui.VERSION,
            'connection_choices':ui.choices(ALLOWED_SCOPES),
            'device_app_version':'1.0.25'})
        form=html.split('<form method="post" action="/alfador-tracker/authorize/"',1)[1].split('</form>',1)[0]
        self.assertEqual(form.count('type="checkbox"'),3)
        self.assertNotRegex(form,r'\schecked(?:\s|>)')
        self.assertIn('Track my Journeys',form);self.assertIn('Edit my saved builds',form)
        self.assertIn('Manage my Journeys',form);self.assertNotIn('name="approve_recovery"',form)
        self.assertNotRegex(html,r'<li>\s*</li>')
        self.assertIn('Connect Tracker',html)
        self.assertIn('Your account in Desktop',html)
        self.assertIn('This connects Tracker only. Alfador AI is separate and optional.',html)
        self.assertNotIn('Allow this',html)
        self.assertIn('&lt;script&gt;unsafe&lt;/script&gt;',html)
        self.assertNotIn('<script>unsafe</script>',html)
        self.assertNotIn('name="approve_gameplay_',html)
        read=render_to_string('alfador_tracker/consent.html',{'scopes':SCOPES,
            'connection_notices':ui.notices(SCOPES),'web_user':SimpleNamespace(username='Test1')})
        read_form=read.split('<form method="post" action="/alfador-tracker/authorize/"',1)[1].split('</form>',1)[0]
        self.assertNotIn('type="checkbox"',read_form)

    def test_connect_grants_base_reads_and_only_explicit_optional_groups(self):
        data={'consent_version':ui.VERSION,'scope':' '.join(ALLOWED_SCOPES)}
        selected=ui.grouped_selection(data)
        self.assertEqual(set(selected.split()),set(SCOPES)|{'tracker:data:read','tracker:data:calculate'})
        all_selected=ui.grouped_selection({**data,'approve_build_write':'yes','approve_journey_tracking':'yes','approve_journey_lifecycle':'yes','approve_recovery':'yes'})
        self.assertEqual(set(all_selected.split()),set(ALLOWED_SCOPES)-{RECOVERY_SCOPE})
        for field,expected in (('approve_build_write',{BUILD_WRITE_SCOPE}),
            ('approve_journey_lifecycle',{JOURNEY_LIFECYCLE_SCOPE}),
            ('approve_journey_tracking',{*GAMEPLAY_SCOPES,ENROLLMENT_SCOPE})):
            result=set(ui.grouped_selection({**data,field:'yes'}).split())
            self.assertEqual(result-set(selected.split()),expected)
        read=' '.join(SCOPES)
        self.assertEqual(ui.grouped_selection({**data,'scope':read,'approve_build_write':'yes'}),read)
        for changed in ({'consent_version':'unknown'},{'approve_build_write':'true'},{'scope':read+' admin:write'}):
            with self.assertRaises(TrackerError):ui.grouped_selection({**data,**changed})

    def test_notices_describe_only_requested_features(self):
        self.assertFalse(any('Sync' in v for v in ui.notices(SCOPES)))
        self.assertTrue(all(v.strip() for v in ui.notices(ALLOWED_SCOPES)))
        self.assertNotIn('timers', ' '.join(ui.notices(ALLOWED_SCOPES)))

    def test_recovery_is_contextual_and_dependencies_are_not_guessed(self):
        requested=[*SCOPES,RECOVERY_SCOPE]
        self.assertTrue(ui.recovery_request(requested))
        self.assertEqual([c['field'] for c in ui.choices(requested)],['approve_recovery'])
        data={'scope':' '.join(requested),'consent_version':ui.VERSION}
        self.assertNotIn(RECOVERY_SCOPE,ui.grouped_selection(data).split())
        self.assertIn(RECOVERY_SCOPE,ui.grouped_selection({**data,'approve_recovery':'yes'}).split())
        data={'scope':SCOPES[0]+' '+GAMEPLAY_SCOPES[1],'consent_version':ui.VERSION,'approve_journey_tracking':'yes'}
        self.assertEqual(ui.grouped_selection(data),SCOPES[0])
        with self.assertRaises(TrackerError):ui.grouped_selection({**data,'consent_version':'tracker-connect-v2'})

    def test_actual_browser_post_grants_group_but_not_optional_build_write(self):
        with self.db() as db:
            tx,data,_=self.authorization(db,scope=' '.join(ALLOWED_SCOPES))
        request=self.factory.post('/alfador-tracker/authorize/',data=urlencode({
            'authorization_request_id':tx,'decision':'approve','scope':data['scope'],
            'consent_version':ui.VERSION}),content_type='application/x-www-form-urlencoded')
        request.session={'alfador_tracker_browser_binding':'browser'}
        # Decorator CSRF behavior is covered by the enforced-CSRF suite; this
        # focuses on the actual native browser view and persisted consent.
        request._dont_enforce_csrf_checks=True
        with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=SimpleNamespace(id=1)):
            response=views.authorize(request)
        self.assertEqual(response.status_code,303)
        with self.db() as db:
            row=db.execute(select(schema.authorizations).where(schema.authorizations.c.id==tx)).mappings().one()
        self.assertEqual(set(row['scopes'].split()),set(SCOPES)|{'tracker:data:read','tracker:data:calculate'})
        with self.db() as db:
            reasons=db.execute(select(schema.audits.c.reason).where(schema.audits.c.event=='tracker_consent_choice')).scalars().all()
        self.assertEqual(len(reasons),3)
        self.assertTrue(all(ui.VERSION in reason and 'not_granted' in reason for reason in reasons))

    def test_group_cannot_elevate_transaction_requested_subset_or_cancel(self):
        for decision in ('approve','deny'):
            with self.db() as db:tx,data,_=self.authorization(db,scope=' '.join(SCOPES))
            request=self.factory.post('/alfador-tracker/authorize/',data=urlencode({
                'authorization_request_id':tx,'decision':decision,'scope':' '.join(ALLOWED_SCOPES),
                'consent_version':ui.VERSION,'approve_build_write':'yes'}),content_type='application/x-www-form-urlencoded')
            request.session={'alfador_tracker_browser_binding':'browser'};request._dont_enforce_csrf_checks=True
            with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=SimpleNamespace(id=1)):
                response=views.authorize(request)
            if decision=='approve':self.assertEqual(response.status_code,400)
            else:
                self.assertEqual(response.status_code,303)
                self.assertEqual(parse_qs(urlsplit(response['Location']).query)['error'],['access_denied'])
            with self.db() as db:
                self.assertEqual(db.execute(select(schema.grants)).all(),[])

    def test_actual_post_persists_selected_groups_and_contextual_recovery_only(self):
        for requested,flags,expected in (
            (ALLOWED_SCOPES,{'approve_journey_tracking':'yes','approve_build_write':'yes','approve_journey_lifecycle':'yes','approve_recovery':'yes'},set(ALLOWED_SCOPES)-{RECOVERY_SCOPE}),
            ((*SCOPES,RECOVERY_SCOPE),{'approve_recovery':'yes'},set((*SCOPES,RECOVERY_SCOPE)))):
            with self.db() as db:tx,data,_=self.authorization(db,scope=' '.join(requested))
            request=self.factory.post('/alfador-tracker/authorize/',data=urlencode({
                'authorization_request_id':tx,'decision':'approve','scope':data['scope'],
                'consent_version':ui.VERSION,**flags}),content_type='application/x-www-form-urlencoded')
            request.session={'alfador_tracker_browser_binding':'browser'};request._dont_enforce_csrf_checks=True
            with patch.object(views,'session',self.db),patch.object(views,'get_web_user',return_value=SimpleNamespace(id=1)):
                response=views.authorize(request)
            self.assertEqual(response.status_code,303)
            with self.db() as db:
                actual=db.execute(select(schema.authorizations.c.scopes).where(schema.authorizations.c.id==tx)).scalar_one()
            self.assertEqual(set(actual.split()),expected)
