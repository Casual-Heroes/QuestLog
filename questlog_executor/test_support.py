import json,tempfile,time,unittest
from pathlib import Path
from .state import Journal,Halt,file_sha
from .delivery import Delivery
from .transport import decode,model_schema
from .install_launcher import windows_script
from .engine import Engine

class SupportTests(unittest.TestCase):
    def test_windows_negative_probe_accepts_only_explicit_synthetic_denial(self):
        from unittest.mock import Mock
        from .rpc import RPCRejected
        from .preflight import expected_negative_command
        rpc=Mock()
        denied=RPCRejected({'code':-32603,'message':'sandbox denied exec error, exit code: 1 PermissionError: Permission denied'})
        rpc.command.side_effect=denied
        self.assertEqual(expected_negative_command(rpc,['fixture'],'fixture','private_read')['exitCode'],1)
        for kind in ('positive','unknown'):
            with self.assertRaises(RPCRejected):expected_negative_command(rpc,['fixture'],'fixture',kind)
        rpc.command.side_effect=RPCRejected({'code':-32603,'message':'unrelated internal error'})
        with self.assertRaises(RPCRejected):expected_negative_command(rpc,['fixture'],'fixture','private_read')
        self.assertEqual(str(denied),'rpc_rejected_-32603')

    def test_windows_root_read_is_explicit_and_retains_all_denials(self):
        from unittest.mock import patch
        from pathlib import PosixPath
        from . import policy
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'source';source.mkdir()
            config={'codex_binary':str(root/'bin/codex'),'source_roots':[str(source)],
                'state_dir':str(root/'state'),'runtime_dir':str(root/'runtime'),'denied_paths':[str(root/'private')]}
            original=policy.permissions(config,[source],True)
            self.assertNotIn(':root',original)
            config['windows_root_read']=True
            with self.assertRaisesRegex(Halt,'requires_windows'):policy.permissions(config,[source],True)
            with patch.object(policy.os,'name','nt'),patch.object(policy,'Path',PosixPath):
                profile=policy.permissions(config,[source],True)
            self.assertEqual(profile[':root'],'read')
            for name,mode in original.items():self.assertEqual(profile[name],mode)

    def test_model_schema_excludes_unsupported_constraints_without_mutating_contract(self):
        original={'type':'object','additionalProperties':False,'required':['next_request'],
            'properties':{'next_request':{'anyOf':[{'type':'object','additionalProperties':False,'required':['checks'],
                'properties':{'checks':{'type':'array','uniqueItems':True,'minItems':1,'items':{'type':'string','maxLength':200}}}},
                {'type':'null'}]}}}
        before=json.dumps(original,sort_keys=True);projected=model_schema(original)
        self.assertEqual(json.dumps(original,sort_keys=True),before)
        self.assertNotIn('uniqueItems',json.dumps(projected));self.assertNotIn('maxLength',json.dumps(projected))
        self.assertFalse(projected['additionalProperties'])
        self.assertEqual(projected['required'],['next_request'])
        from jsonschema import Draft202012Validator,ValidationError
        duplicate={'next_request':{'checks':['same','same']}}
        Draft202012Validator(projected).validate(duplicate)
        with self.assertRaises(ValidationError):Draft202012Validator(original).validate(duplicate)

    def test_const_is_model_enum_not_unconstrained_value(self):
        self.assertEqual(model_schema({'type':'string','const':'fixed','pattern':'ignored'}),{'type':'string','enum':['fixed']})

    def test_upgrade_preserves_protected_installer_input_spool(self):
        from unittest.mock import patch
        from . import upgrade_config

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / 'runtime'
            scripts = runtime / 'scripts'
            scripts.mkdir(parents=True)
            for entry in ('run_questlog_executor.py', 'supervise_questlog_executor.py'):
                (scripts / entry).touch()
            old = root / 'old.json'
            old_spool = root / 'old-state' / 'outbox'
            config = {
                'runtime_dir': str(root / 'old-runtime'), 'state_dir': str(old_spool.parent),
                'delivery': {'spool': str(old_spool)}, 'contracts': {}, 'checks': {},
                'denied_paths': [], 'deployment_denied_paths': [], 'signer': {},
                'profile': {'worker_id': 'worker', 'recipes': {}},
            }
            for protected in (True, False):
                with self.subTest(protected=protected):
                    config['recipes'] = {'install': {'steps': [
                        {'transport': 'protected-installer-v1', 'pins': {}},
                    ]}} if protected else {}
                    old.write_text(json.dumps(config))
                    output, state = root / f'config-{protected}', root / f'state-{protected}'
                    with patch.object(upgrade_config, '__file__', str(runtime / 'questlog_executor/upgrade_config.py')), patch.object(
                        upgrade_config, 'check_config'
                    ):
                        upgrade_config.upgrade(old, file_sha(old), output, state)
                    result = json.loads((output / 'config.json').read_text())
                    expected = old_spool if protected else state / 'outbox'
                    self.assertEqual(result['delivery']['spool'], str(expected))
                    self.assertEqual(result['state_dir'], str(state))

    def test_upgrade_carries_only_hash_bound_inputs_and_preserves_collision(self):
        from .upgrade_config import carry_artifacts
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);old=root/'old';new=root/'new';old.mkdir();new.mkdir()
            source=old/'source-input.json';source.write_text('{"public":"canary"}')
            pin=file_sha(source);target=new/'source-input.json'
            before={'artifacts':{pin:str(source)}};after={'artifacts':{pin:str(target)}}
            carry_artifacts(before,after,old,new)
            self.assertEqual(file_sha(target),pin)
            carry_artifacts(before,after,old,new)
            target.write_text('preserve changed target')
            with self.assertRaisesRegex(Halt,'collision'):carry_artifacts(before,after,old,new)
            self.assertEqual(target.read_text(),'preserve changed target')

    def test_upgrade_cannot_copy_input_over_runner_code(self):
        from .upgrade_config import carry_artifacts
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);old=root/'old';new=root/'new';old.mkdir();new.mkdir()
            source=old/'input.json';source.write_text('data');pin=file_sha(source)
            with self.assertRaisesRegex(Halt,'overwrite_executor_code'):
                carry_artifacts({'artifacts':{pin:str(source)}},{'artifacts':{pin:str(new/'questlog_executor/engine.py')}},old,new)

    def test_upgrade_carries_missing_role_pinned_input(self):
        from .upgrade_config import refresh_runtime_pins
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);old=root/'old';new=root/'new';old.mkdir();new.mkdir()
            source=old/'checks/contracts/signature-vector.json';source.parent.mkdir(parents=True)
            source.write_text('{"fixture":"public"}');pin=file_sha(source)
            target=new/'checks/contracts/signature-vector.json'
            before={'checks':{'signature':{'steps':[{'pins':{str(source):pin}}]}},'recipes':{}}
            after={'checks':{'signature':{'steps':[{'pins':{str(target):pin}}]}},'recipes':{}}
            # Regression: the remapped target does not exist until the carry;
            # refresh must copy it before attempting file_sha(regular(target)).
            refresh_runtime_pins(before,after,old,new)
            self.assertEqual(file_sha(target),pin)
            self.assertEqual(after['checks']['signature']['steps'][0]['pins'][str(target)],pin)

    def test_upgrade_pinned_input_cannot_restore_old_runner_code(self):
        from .upgrade_config import carry_pinned_inputs
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);old=root/'old';new=root/'new';old.mkdir();new.mkdir()
            source=old/'questlog_executor/engine.py';source.parent.mkdir(parents=True)
            source.write_text('old runner');pin=file_sha(source)
            target=new/'questlog_executor/engine.py'
            before={'checks':{'runner':{'steps':[{'pins':{str(source):pin}}]}},'recipes':{}}
            after={'checks':{'runner':{'steps':[{'pins':{str(target):pin}}]}},'recipes':{}}
            with self.assertRaisesRegex(Halt,'overwrite_executor_code'):
                carry_pinned_inputs(before,after,old,new)

    def test_signed_receipt_delivery_does_not_call_ssh_and_checks_identity(self):
        from .delivery import AuthenticatedReceipts
        from .state import canonical
        from unittest.mock import Mock
        client=Mock();files=Mock();value={'task_id':'owned-task'};raw=canonical(value)
        import hashlib
        pin=hashlib.sha256(raw).hexdigest()
        client.call.return_value=({'received':True,'execution_authorized':False,'name':'executor-result-owned.json','sha256':pin,'task_id':'owned-task'},None)
        delivery=AuthenticatedReceipts(client,files)
        self.assertEqual(delivery('executor-result-owned.json',raw),pin)
        files.assert_not_called();files.publish.assert_not_called()
        client.call.return_value=({'received':True,'execution_authorized':False,'name':'other','sha256':pin,'task_id':'owned-task'},None)
        with self.assertRaisesRegex(Halt,'not_confirmed'):delivery('executor-result-owned.json',raw)

    def test_core_candidate_mirror_uses_existing_exchange_not_ssh_or_result_ack(self):
        from unittest.mock import patch
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);mapping={'/home/ryven/ServerHandoffs/outbox':root/'outbox','/home/ryven/ServerHandoffs/inbox':root/'inbox'}
            def mapped(value):return mapping.get(str(value),Path(value))
            delivery=Delivery({'spool':str(root/'spool'),'peer_local_inbox':'/home/ryven/ServerHandoffs/inbox'})
            name='executor-candidate-'+'a'*24+'.zip';data=b'public candidate test bytes'
            with patch('questlog_executor.delivery.Path',side_effect=mapped),patch('subprocess.run') as network:
                self.assertEqual(delivery.publish(name,data),hashlib.sha256(data).hexdigest())
                inode=(root/'inbox'/name).stat().st_ino
                delivery.publish(name,data)
                self.assertEqual((root/'inbox'/name).stat().st_ino,inode);network.assert_not_called()
                with self.assertRaisesRegex(Halt,'candidate_only'):delivery.publish_local_candidate('executor-result-not-a-candidate.json',b'{}')
            self.assertEqual((root/'inbox'/name).read_bytes(),data);self.assertEqual((root/'outbox'/name).read_bytes(),data)
            self.assertEqual(list((root/'inbox').glob('*.partial')),[])
    def test_windows_job_is_unnamed_no_breakaway_and_closes_only_own_handle(self):
        import ctypes
        from unittest.mock import patch
        from types import SimpleNamespace
        from .windows_job import Job,Extended
        calls=[]
        class Function:
            def __init__(self,fn):self.fn=fn
            def __call__(self,*args):return self.fn(*args)
        def configure(handle,kind,ptr,size):
            flags=ctypes.cast(ptr,ctypes.POINTER(Extended)).contents.BasicLimitInformation.LimitFlags
            calls.append(('limits',handle,kind,flags));return 1
        api=SimpleNamespace(CreateJobObjectW=Function(lambda security,name:(calls.append(('create',name)) or 123)),
            SetInformationJobObject=Function(configure),AssignProcessToJobObject=Function(lambda handle,process:1),
            CloseHandle=Function(lambda handle:(calls.append(('close',handle)) or 1)))
        with patch('ctypes.WinDLL',return_value=api,create=True):job=Job(456)
        job.close();job.close()
        self.assertEqual(calls,[('create',None),('limits',123,9,0x2000),('close',123)])
    def test_windows_command_keeps_sandbox_and_omits_unsupported_custom_cap(self):
        from unittest.mock import patch
        from .rpc import RPC
        instance=object.__new__(RPC);instance.profile='exact-named-profile';requests=[]
        def call(method,params,**kwargs):requests.append((method,params));return {'exitCode':0,'stdout':'x'*40000,'stderr':''}
        instance.call=call
        with patch('questlog_executor.rpc.os.name','nt'):
            result=instance.command(['fixture.exe'],'fixture',seconds=5,process_id='exact-process')
        self.assertNotIn('outputBytesCap',requests[0][1]);self.assertNotIn('disableOutputCap',requests[0][1])
        self.assertEqual(requests[0][1]['permissionProfile'],'exact-named-profile')
        self.assertEqual(requests[0][1]['processId'],'exact-process');self.assertEqual(requests[0][1]['timeoutMs'],5000)
        self.assertEqual(len(result['stdout']),32768);self.assertTrue(result['stdout_truncated'])
    def test_duplicate_fields_and_nonfinite_wire_values_rejected(self):
        for text in ('{"a":1,"a":2}','{"value":NaN}'):
            with self.assertRaises(Halt):decode(text)
    def test_local_peer_candidate_requires_exact_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);inputs=root/'inputs';inputs.mkdir()
            path=inputs/('executor-candidate-'+'a'*24+'.zip');path.write_bytes(b'changed')
            with self.assertRaisesRegex(Halt,'downloaded_artifact_changed'):
                Delivery({'spool':directory}).fetch_candidate('a'*64)
    def test_journal_survives_process_instance_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'state.sqlite';first=Journal(p)
            first.put('active',{'phase':'launch_intent','process_id':'exact-process'})
            body=first.operation('op',lambda:{'id':'original'});first.close()
            second=Journal(p)
            try:
                self.assertEqual(second.get('active')['phase'],'launch_intent')
                self.assertEqual(second.operation('op',lambda:{'id':'wrong'}),body)
            finally:second.close()
    def test_authority_watchdog_stops_only_exact_command_without_http(self):
        calls=[]
        class LocalRPC:
            def call(self,method,params,**kwargs):calls.append((method,params))
        runner=object.__new__(Engine);runner.expiry=time.monotonic()+.05
        with self.assertRaisesRegex(Halt,'deadline_expired'):
            with runner.watchdog(LocalRPC(),process_id='exact-process'):time.sleep(.3)
        self.assertEqual(calls,[('command/exec/terminate',{'processId':'exact-process'})])
    def test_windows_launcher_uses_current_user_and_preserves_existing_task(self):
        script=windows_script(r'C:\Python\python.exe',r'C:\Trusted\supervise.py',r'C:\Private\config.json','a'*64,'Exact Worker')
        self.assertIn('-LogonType Interactive -RunLevel Limited',script)
        self.assertIn('Existing executor task preserved',script)
        self.assertNotIn('-Force',script);self.assertNotIn('-RunLevel Highest',script)
