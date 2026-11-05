"""No implicit effect zero: human-only, narrow legacy build repair."""
from copy import deepcopy
from types import SimpleNamespace
from urllib.parse import urlencode
from pathlib import Path
import json
from unittest.mock import patch

from django.test import SimpleTestCase,Client,override_settings
from django.core import signing
from sqlalchemy import text,update
from . import repair,repair_views,editing,views,service,schema as s
from .test_editing import BuildEditingTests
from .protocol import SCOPES,BUILD_WRITE_SCOPE,TrackerError


class LegacyRepairTests(SimpleTestCase):
    db=BuildEditingTests.db
    own=BuildEditingTests.own
    authorization=BuildEditingTests.authorization
    issue=BuildEditingTests.issue
    authenticated=BuildEditingTests.authenticated

    def setUp(self):
        BuildEditingTests.setUp(self)
        self.catalog_patch.stop()
        self.choices=[{'name':'Ancient fixture','description':'Adds fixture poise.'},
                      {'name':'Hidden fixture','description':'Creates fixture mist.'},
                      {'name':'Sharp fixture','description':'Adds fixture counter damage.'}]
        self.records=[{'selection_value':'Dragonscale','name':'Dragonscale','category':'curios',
            'id':'fixture-curio','slot':None,'icon_url':None,'details':{'choices':self.choices}}]
        mock=patch.object(editing,'_records',side_effect=lambda db,game,category:self.records if category=='curios' else [])
        mock.start();self.addCleanup(mock.stop)
        with self.db() as db:
            db.execute(text('ALTER TABLE sl_err_builds ADD COLUMN share_token TEXT'))
            db.execute(text("UPDATE sl_err_builds SET curio_selections=:value,share_token='synthetic-unchanged-share',description='Original &amp; description' WHERE id=1"),
                {'value':json.dumps({'Dragonscale':{'active':True,'collapsed':False}})})
            self.public=self.own(db)
            db.execute(update(s.clients).values(scopes=' '.join((*SCOPES,BUILD_WRITE_SCOPE))))

    def row(self,db):return dict(db.execute(text('SELECT * FROM sl_err_builds WHERE id=1')).mappings().one())

    def request_data(self,db,index=2):
        state=repair.describe(db,1,self.public)
        return {'game':'err','expected_revision':state['revision'],'selections':{'Dragonscale':index}}

    def preview_data(self,db,index=2):
        data=self.request_data(db,index)
        return {**data,'preview_token':repair.preview(db,1,self.public,data)['preview_token']}

    def native(self,raw,data=None,method='post'):
        request=getattr(self.factory,method)('/',json.dumps(data) if data is not None else '',content_type='application/json',
            HTTP_AUTHORIZATION='Bearer '+raw,HTTP_X_APP_VERSION='1.0.24',HTTP_X_QUESTLOG_PROTOCOL='1')
        with patch.object(views,'session',self.db):
            return repair_views.dispatch(request,self.public)

    def test_descriptor_and_preview_never_choose_or_save_default(self):
        with self.db() as db:
            before=self.row(db)
            state=repair.describe(db,1,self.public)
            self.assertEqual(state['status'],'repair_required')
            self.assertEqual([c['index'] for c in state['issues'][0]['choices']],[0,1,2])
            self.assertNotIn('selected_index',state['issues'][0])
            preview=repair.preview(db,1,self.public,self.request_data(db,2))
            self.assertEqual(preview['changes'][0]['selected_index'],2)
            self.assertFalse(preview['saved'])
            self.assertEqual(self.row(db),before)
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_er_build_history')).scalar(),0)
            with self.assertRaises(TrackerError) as caught:editing.editor(db,1,self.public)
            self.assertEqual(caught.exception.code,'legacy_build_requires_review')

    def test_explicit_save_changes_only_missing_effect_and_records_original_revision(self):
        with self.db() as db:
            before=self.row(db)
            result=repair.save(db,1,self.public,self.preview_data(db,2))
            after=self.row(db)
            self.assertTrue(result['saved'])
            self.assertEqual({k for k in before if before[k]!=after[k]}, {'curio_selections','updated_at'})
            self.assertEqual(json.loads(after['curio_selections']),{'Dragonscale':{'active':True,'collapsed':False,'effectIndex':2}})
            rows=db.execute(text('SELECT payload_json,change_reason FROM sl_er_build_history ORDER BY version_number')).all()
            self.assertEqual(len(rows),2)
            self.assertNotIn('effectIndex',json.loads(rows[0][0])['curio_selections']['Dragonscale'])
            self.assertEqual(rows[1][1],'tracker_legacy_repair')
            self.assertEqual(repair.describe(db,1,self.public)['revision'],result['revision'])
            self.assertEqual(editing.editor(db,1,self.public)['build']['curio_selections']['Dragonscale']['effectIndex'],2)

    def test_missing_bool_unknown_out_of_range_and_extra_repair_fields_rejected(self):
        with self.db() as db:
            base=self.request_data(db)
            for selections in ({},{'Dragonscale':True},{'Dragonscale':-1},{'Dragonscale':3},{'Other':0}):
                with self.subTest(selections=selections),self.assertRaises(TrackerError):
                    repair.preview(db,1,self.public,{**base,'selections':selections})
            with self.assertRaises(TrackerError):repair.preview(db,1,self.public,{**base,'owner':2})
            with self.assertRaises(TrackerError):repair.save(db,1,self.public,base)

    def test_preview_tampering_expiry_wrong_owner_foreign_and_replay(self):
        with self.db() as db:
            payload=self.preview_data(db)
            for changed in ({**payload,'selections':{'Dragonscale':0}},{**payload,'preview_token':'invalid'}):
                with self.assertRaises(TrackerError):repair.save(db,1,self.public,changed)
            foreign=self.own(db,2,2)
            with self.assertRaises(TrackerError):repair.describe(db,1,foreign)
            with self.assertRaises(TrackerError):repair.save(db,2,self.public,payload)
            with patch('django.core.signing.time.time',return_value=4_000_000_000):
                with self.assertRaises(TrackerError):repair.save(db,1,self.public,payload)
            repair.save(db,1,self.public,payload)
            with self.assertRaises(TrackerError):repair.save(db,1,self.public,payload)
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_er_build_history')).scalar(),2)

    def test_newer_build_or_catalog_changes_require_fresh_preview(self):
        with self.db() as db:
            payload=self.preview_data(db)
            db.execute(text("UPDATE sl_err_builds SET description='Newer owner edit' WHERE id=1"))
            with self.assertRaises(TrackerError) as caught:repair.save(db,1,self.public,payload)
            self.assertEqual(caught.exception.code,'revision_conflict')
            payload=self.preview_data(db)
            self.choices[2]['description']='Changed catalog meaning'
            with self.assertRaises(TrackerError) as caught:repair.save(db,1,self.public,payload)
            self.assertEqual(caught.exception.code,'invalid_preview')
            self.assertNotIn('effectIndex',json.loads(self.row(db)['curio_selections'])['Dragonscale'])

    def test_unsupported_legacy_shapes_are_not_silently_discarded(self):
        for value in ('not-json','{"Dragonscale":{"active":true},"Dragonscale":{"active":false}}',
                      json.dumps({'Dragonscale':{'collapsed':True}})):
            with self.db() as db:
                db.execute(text('UPDATE sl_err_builds SET curio_selections=:value WHERE id=1'),{'value':value})
                with self.assertRaises(TrackerError):repair.describe(db,1,self.public)
                self.assertEqual(self.row(db)['curio_selections'],value)

    def test_native_read_only_denied_writes_and_final_revoke_rolls_back_history(self):
        with self.db() as db:
            read,_=self.issue(db);write,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
            payload=self.preview_data(db)
        self.assertEqual(self.native(read['access_token'],method='get').status_code,200)
        self.assertEqual(self.native(read['access_token'],{'action':'save',**payload}).status_code,403)
        real=service.authenticate
        def final_denial(*args,**kwargs):
            if kwargs.get('final'):raise TrackerError('invalid_token',status=401)
            return real(*args,**kwargs)
        with patch.object(service,'authenticate',side_effect=final_denial):
            result=self.native(write['access_token'],{'action':'save',**payload})
        self.assertEqual(result.status_code,401)
        with self.db() as db:
            self.assertNotIn('effectIndex',json.loads(self.row(db)['curio_selections'])['Dragonscale'])
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_er_build_history')).scalar(),0)

    def browser_request(self,fields=None):
        request=self.factory.get('/') if fields is None else self.factory.post('/',urlencode(fields),content_type='application/x-www-form-urlencoded')
        request.session={};request._dont_enforce_csrf_checks=True
        with patch.object(repair_views,'session',self.db),patch.object(repair_views,'get_web_user',return_value=SimpleNamespace(id=1,username='Fixture')):
            return repair_views.browser(request,self.public)

    def test_browser_blank_selection_preview_and_explicit_save(self):
        page=self.browser_request()
        self.assertEqual(page.status_code,200)
        self.assertIn('Choose an effect — no default selected',page.content.decode())
        with self.db() as db:
            data=self.request_data(db)
        fields={'action':'preview','game':'err','expected_revision':data['expected_revision'],'curio_0':''}
        self.assertEqual(self.browser_request(fields).status_code,400)
        fields['curio_0']='2'
        page=self.browser_request(fields)
        self.assertIn('Save this repair',page.content.decode())
        with self.db() as db:
            self.assertNotIn('effectIndex',json.loads(self.row(db)['curio_selections'])['Dragonscale'])
            permit=repair.preview(db,1,self.public,data)['preview_token']
        page=self.browser_request({**fields,'action':'save','preview_token':permit})
        self.assertEqual(page.status_code,200,page.content)
        self.assertIn('Repair saved as revision',page.content.decode())

    def test_browser_csrf_and_foreign_isolation(self):
        request=self.factory.post('/','action=save',content_type='application/x-www-form-urlencoded')
        request.session={}
        with patch.object(repair_views,'get_web_user',return_value=SimpleNamespace(id=1)):
            self.assertEqual(repair_views.browser(request,self.public).status_code,403)
        with self.db() as db:foreign=self.own(db,2,2)
        request=self.factory.get('/');request.session={}
        with patch.object(repair_views,'session',self.db),patch.object(repair_views,'get_web_user',return_value=SimpleNamespace(id=1)):
            self.assertEqual(repair_views.browser(request,foreign).status_code,404)

    def test_api_contracts_include_real_repair_preview_and_result_shapes(self):
        from jsonschema import Draft202012Validator
        spec=json.loads(Path(views.__file__).with_name('openapi.json').read_text())
        def check(name,value):
            Draft202012Validator({'$ref':'#/components/schemas/'+name,'components':spec['components']}).validate(value)
        with self.db() as db:
            check('BuildRepair',repair.describe(db,1,self.public))
            data=self.request_data(db);preview=repair.preview(db,1,self.public,data)
            check('RepairPreview',preview)
            check('RepairPreviewRequest',{'action':'preview',**data})
            saved={**data,'preview_token':preview['preview_token']}
            check('RepairSaveRequest',{'action':'save',**saved})
            check('RepairResult',repair.save(db,1,self.public,saved))
            check('BuildEditor',editing.editor(db,1,self.public))

    def test_literal_choice_text_is_escaped_and_no_browser_auto_save(self):
        self.choices[0]['description']='<script>untrusted game text</script>'
        response=self.browser_request()
        self.assertIn('&lt;script&gt;untrusted game text&lt;/script&gt;',response.content.decode())
        self.assertNotIn('<script>untrusted game text</script>',response.content.decode())
        self.assertNotIn('name="preview_token"',response.content.decode())
        with self.db() as db:self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_er_build_history')).scalar(),0)

    def test_native_final_policy_rejection_after_preview_preserves_original(self):
        with self.db() as db:
            write,_=self.issue(db,scope=SCOPES[1]+' '+BUILD_WRITE_SCOPE)
            data=self.request_data(db)
        response=self.native(write['access_token'],{'action':'preview',**data})
        self.assertEqual(response.status_code,200)
        preview=json.loads(response.content)
        with self.db() as db:db.execute(update(s.clients).values(scopes=' '.join(SCOPES)))
        self.assertEqual(self.native(write['access_token'],{'action':'save',**data,'preview_token':preview['preview_token']}).status_code,401)
        with self.db() as db:
            self.assertNotIn('effectIndex',json.loads(self.row(db)['curio_selections'])['Dragonscale'])

    @override_settings(SESSION_ENGINE='django.contrib.sessions.backends.cache')
    def test_browser_real_csrf_cookie_and_manual_preview_save_round_trip(self):
        client=Client(enforce_csrf_checks=True)
        url=f'/alfador-tracker/build-repair/{self.public}/'
        headers={'secure':True,'HTTP_HOST':'questlog.casual-heroes.com'}
        with patch.object(repair_views,'session',self.db),patch.object(repair_views,'get_web_user',return_value=SimpleNamespace(id=1,username='Fixture')):
            response=client.get(url,**headers)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response['Cache-Control'],'no-store')
            with self.db() as db:data=self.request_data(db)
            fields={'action':'preview','game':'err','expected_revision':data['expected_revision'],'curio_0':'2'}
            self.assertEqual(client.post(url,urlencode(fields),content_type='application/x-www-form-urlencoded',**headers).status_code,403)
            csrf=client.cookies['csrftoken'].value
            fields['csrfmiddlewaretoken']=csrf
            response=client.post(url,urlencode(fields),content_type='application/x-www-form-urlencoded',HTTP_ORIGIN='https://questlog.casual-heroes.com',**headers)
            self.assertEqual(response.status_code,200)
            import re,html
            token=html.unescape(re.search(r'name="preview_token" value="([^"]+)"',response.content.decode()).group(1))
            response=client.post(url,urlencode({**fields,'action':'save','preview_token':token}),content_type='application/x-www-form-urlencoded',HTTP_ORIGIN='https://questlog.casual-heroes.com',**headers)
            self.assertEqual(response.status_code,200,response.content)
            self.assertIn('Repair saved as revision',response.content.decode())
