"""Operator batch fixtures: no live registrations, code execution or restarts."""
import time
from uuid import uuid4
from unittest.mock import patch
from django.test import SimpleTestCase
from django.core.management import call_command
from django.core.management.base import CommandError
from questlog_handoff_reviews import tests as fixtures,store as h
from . import pilot,state as s,service as d


class PilotTests(SimpleTestCase):
    setUp=fixtures.ReviewTests.setUp
    db=fixtures.ReviewTests.db

    def plan(self):
        workers=[]
        for index,team in enumerate(('server_b','desktop','addon')):
            identity=str(uuid4())
            profile={'worker_id':identity,'device_id':str(uuid4()),'team':team,'repository':'synthetic/'+team,
                'worktree':'/tmp/synthetic-'+team,'lock_id':str(uuid4()),'chat_id':'synthetic-'+team,
                'public_key':str(index+1)*64,'allowed_actions':['review'],'recipes':{},'enabled':True,'verification_sha256':None}
            task={'worker_id':identity,'action':'review','artifact_sha256':'b'*64,'instructions':'Read-only synthetic canary. No changes.',
                'checks':['synthetic_binding'],'dependencies':[],'timeout_seconds':120,'recipe_id':None,'recipe_sha256':None,'deployment':None}
            workers.append({'registration':profile,'evidence_archive_sha256':'c'*64,'tasks':[task,dict(task)]})
        now=int(time.time())
        return {'schema':pilot.SCHEMA,'owner_id':1,'prepared_at':now,'expires_at':now+3600,'contract_digest':'d'*64,
            'source_manifest':{'questlog_dispatcher/pilot.py':'e'*64},'workers':workers}

    def test_three_exact_workers_six_readonly_tasks_with_dependencies(self):
        value=self.plan()
        with patch.object(d,'owner_active',return_value=True),self.db() as db:
            result=pilot.apply(db,value,'a'*64)
            workers=s.all_latest(db,'dispatcher_worker');tasks=s.all_latest(db,'dispatcher_task')
            self.assertEqual(len(workers),3);self.assertEqual(len(tasks),6)
            self.assertTrue(all(task['action']=='review' for task in tasks))
            self.assertTrue(all(worker['verification_sha256'] is None and worker['recipes']=={} for worker in workers))
            for pair in result['tasks']:
                self.assertEqual(s.latest(db,'dispatcher_task',pair['second'])['dependencies'],[pair['first']])
            self.assertFalse(result['historical_approvals_reexecuted'])

    def test_replay_does_not_duplicate_tasks_or_undo_disabled_policy(self):
        value=self.plan()
        with patch.object(d,'owner_active',return_value=True),self.db() as db:
            pilot.apply(db,value,'a'*64)
            s.bump(db,'dispatcher_policy',s.policy(db),enabled=False)
            replay=pilot.apply(db,value,'a'*64)
            self.assertTrue(replay['replayed']);self.assertFalse(replay['enabled'])
            self.assertEqual(len(s.all_latest(db,'dispatcher_task')),6)

    def test_no_privileged_actions_or_fake_verification(self):
        for key,value in (('allowed_actions',['review','install']),('verification_sha256','a'*64),('recipes',{'install':'a'*64})):
            plan=self.plan();plan['workers'][0]['registration'][key]=value
            with self.subTest(key=key),self.assertRaises(h.Rejected):pilot.validate(plan)

    def test_initial_setup_refuses_existing_queue_or_rebinding(self):
        with patch.object(d,'owner_active',return_value=True),self.db() as db:
            pilot.apply(db,self.plan(),'a'*64)
            with self.assertRaises(h.Rejected):pilot.apply(db,self.plan(),'b'*64)

    def test_root_boundary_blocks_mutation_before_reading_plan(self):
        with patch('os.geteuid',return_value=1000),patch.object(pilot,'read_plan') as reader,self.assertRaises(CommandError):
            call_command('manage_questlog_dispatcher','review-pilot',plan='/tmp/synthetic.json',plan_sha256='a'*64)
        reader.assert_not_called()
