import hashlib,json,os,socket,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from . import trusted_installer as module
from .state import Halt,file_sha

class TypedInstallerTransportTests(unittest.TestCase):
    def setUp(self):
        self.runtime=Path(__file__).resolve().parents[1]
        self.step={'transport':'protected-installer-v1','product':'core','socket':module.ENDPOINTS['core'],
            'operation':'install','cwd':'/tmp','pins':{str(self.runtime/'questlog_executor'/n):file_sha(self.runtime/'questlog_executor'/n) for n in module.MODULES},
            'timeout_seconds':10,'public_result':'product-installation-v1'}
    def test_only_fixed_operation_endpoint_and_complete_code_pins_are_allowed(self):
        module.validate(self.step,self.runtime,recipe=True)
        for change in [{'socket':'/tmp/untrusted.sock'},{'operation':'restart'},{'argv':['arbitrary']},{'pins':{}},{'product':'arbitrary'}]:
            with self.subTest(change=change),self.assertRaises(Halt):module.validate({**self.step,**change},self.runtime,recipe=True)
        with self.assertRaises(Halt):module.validate(self.step,self.runtime,recipe=False)
    def test_unprivileged_or_non_socket_endpoint_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='qt-') as d:
            p=Path(d)/'fake';p.write_text('not a socket')
            with self.assertRaises(Halt):module.endpoint(p)
    def test_real_local_ipc_preserves_exact_identity_and_heartbeats(self):
        # An unprivileged protocol fixture, not an installed/root-service proof.
        with tempfile.TemporaryDirectory(prefix='qt-') as d:
            path=str(Path(d)/'test.sock');listener=socket.socket(socket.AF_UNIX);listener.bind(path);listener.listen(1)
            seen=[];ticks=[]
            def server():
                conn,_=listener.accept()
                with conn:
                    raw=b''
                    while not raw.endswith(b'\n'):raw+=conn.recv(1)
                    seen.append(json.loads(raw));value={'status':'installed_bytes_verified','product':'core','task_id':'public-test-task','archive_sha256':'a'*64,'restart_performed':False}
                    conn.sendall(json.dumps({'ok':True,'result':value}).encode()+b'\n')
            thread=threading.Thread(target=server);thread.start()
            step={**self.step,'socket':path};task={'id':'public-test-task','dispatch_id':'public-test-dispatch','artifact_sha256':'a'*64}
            try:
                with patch.dict(module.ENDPOINTS,{'core':path}),patch.object(module,'endpoint'):
                    result=module.execute({'runtime_dir':str(self.runtime)},step,task,Path('/public/exact.zip'),lambda:ticks.append(True))
                self.assertEqual(result['exitCode'],0);self.assertTrue(ticks)
                self.assertEqual(seen,[{'operation':'install','task_id':task['id'],'dispatch_id':task['dispatch_id'],'artifact_path':'/public/exact.zip'}])
                self.assertFalse(json.loads(result['stdout'])['restart_performed'])
            finally:thread.join(timeout=2);listener.close()
