"""Prove phase ordering and failure stops without Windows process changes."""
import contextlib
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import activate_product_installer_workers as activation


class InstallerActivationTests(unittest.TestCase):
    def exercise(self,root,failure=None):
        events=[];plan={'roles':{}};staged={};observed={}
        for role in ('desktop','ffxiv','wow'):
            worker='test-'+role;state=root/role;state.mkdir()
            new={'state_dir':str(state),'runtime_dir':str(root/role/'runtime'),
                'windowless_python':str(root/'pythonw.exe')}
            spec={'worker_id':worker,'config_path':str(root/role/'config.json'),'config_sha256':'a'*64}
            action={'TaskPath':'\\','TaskName':'QuestLog Native Executor '+worker,
                'Execute':new['windowless_python'],'Arguments':'old action'}
            plan['roles'][role]=spec;staged[role]=(action,new,new)
            observed[worker]={**action,'Arguments':'-I -B "'+str(Path(new['runtime_dir'])/
                'scripts/supervise_questlog_executor.py')+'" --config "'+spec['config_path']+'" --sha256 '+spec['config_sha256']}
        def remote(phase):
            events.append(phase)
            if phase==failure:raise RuntimeError('test_remote_stop')
        def shell(code):
            if code.startswith('Stop-ScheduledTask'):events.append('stop');return ''
            if code.startswith('$a=New-ScheduledTaskAction'):events.append('start');return ''
            return json.dumps(next(v for k,v in observed.items() if k in code))
        marker=root/'activation.json'
        with patch.object(activation,'powershell',side_effect=shell),patch.object(activation,'idle'):
            if failure:
                with self.assertRaisesRegex(RuntimeError,'test_remote_stop'):
                    activation.transition(plan,staged,remote,marker,'b'*64)
            else:activation.transition(plan,staged,remote,marker,'b'*64)
        return events,json.loads(marker.read_text()),staged

    def test_suspend_before_any_stop_promote_before_any_start(self):
        with tempfile.TemporaryDirectory() as d:
            events,result,staged=self.exercise(Path(d))
            self.assertEqual(events,['suspend','stop','stop','stop','promote','start','start','start'])
            self.assertEqual(result['plan_sha256'],'b'*64)
            self.assertEqual(result['phase'],'installer_workers_started_acceptance_pending')
            self.assertFalse(result['product_changes'])
            for action,_,new in staged.values():
                backup=Path(new['state_dir'])/'startup-before-product-install01.json'
                self.assertEqual(json.loads(backup.read_text()),action)

    def test_failed_suspend_never_stops_a_worker(self):
        with tempfile.TemporaryDirectory() as d:
            events,result,_=self.exercise(Path(d),'suspend')
            self.assertEqual(events,['suspend'])
            self.assertEqual(result['phase'],'preflight_verified')

    def test_failed_promotion_preserves_stopped_workers_and_marker(self):
        with tempfile.TemporaryDirectory() as d:
            events,result,_=self.exercise(Path(d),'promote')
            self.assertEqual(events,['suspend','stop','stop','stop','promote'])
            self.assertEqual(result['phase'],'claims_suspended')
            self.assertTrue(all(v['state']=='old_worker_stopped' for v in result['roles'].values()))

    def test_linux_execution_stops_before_local_device_access(self):
        with patch.object(sys,'argv',['activate.py','--apply','--plan-sha256','a'*64]),\
             patch.object(sys,'platform','linux'),patch.object(activation,'powershell') as shell:
            with self.assertRaisesRegex(RuntimeError,'normal_tom_owner_terminal_required'):activation.main()
            shell.assert_not_called()

    def test_candidate_cannot_expand_to_restart_or_another_worker(self):
        profile={k:k for k in ('worker_id','device_id','chat_id','repository','worktree','lock_id','public_key','team')}
        profile.update(allowed_actions=['review'],recipes={})
        old={'profile':profile};spec={'worker_id':profile['worker_id'],'recipes':{}}
        new=copy.deepcopy(old);new['profile']['allowed_actions']=['review','install','rollback','restart']
        with self.assertRaisesRegex(RuntimeError,'only_pinned_installer_actions_allowed'):
            activation.validate_candidate(spec,old,new)
        new['profile']['worker_id']='another-worker'
        with self.assertRaisesRegex(RuntimeError,'worker_identity_changed'):
            activation.validate_candidate(spec,old,new)

    def test_exact_prepared_candidate_accepts_but_changed_private_boundary_stops(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);launcher=root/'pythonw.exe';launcher.write_bytes(b'fixture launcher')
            proof=root/'proof.json';proof.write_text('{}')
            profile={k:k for k in ('worker_id','device_id','chat_id','repository','worktree','lock_id','public_key','team')}
            profile.update(recipes={'desktop-install':'a'*64},allowed_actions=['review','install','rollback'])
            new={'profile':profile,'source_roots':['source'],'signer':{'path':'private-key'},
                'private_roots':['private'],'sandbox_proof':str(proof),'windowless_python':str(launcher),
                'windowless_python_sha256':hashlib.sha256(launcher.read_bytes()).hexdigest()}
            old=copy.deepcopy(new);old['profile']['allowed_actions']=['review']
            registration=root/'registration.proposed.json';registration.write_text(json.dumps(profile))
            spec={'worker_id':'worker_id','recipes':profile['recipes'],'config_path':str(root/'config.json'),
                'proof_sha256':hashlib.sha256(proof.read_bytes()).hexdigest(),
                'registration_sha256':hashlib.sha256(registration.read_bytes()).hexdigest()}
            activation.validate_candidate(spec,old,new)
            new['private_roots']=['broader-access']
            with self.assertRaisesRegex(RuntimeError,'existing_private_or_source_boundary_changed'):
                activation.validate_candidate(spec,old,new)
