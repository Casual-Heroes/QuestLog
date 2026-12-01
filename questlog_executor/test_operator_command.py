"""Actual subprocess/pipe cancellation; never uses sudo or production services."""
import hashlib,io,json,os,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
from . import operator_command as helper

@unittest.skipUnless(os.name=='posix','Linux root-helper process control')
class OperatorCommandTests(unittest.TestCase):
    def test_actual_command_receipt_contains_hashes_not_output(self):
        with tempfile.TemporaryDirectory() as directory:
            script=Path(directory)/'command.py';script.write_text('print("private diagnostic must not escape")')
            exe=str(Path(sys.executable).resolve())
            spec={'argv':[exe,'-I','-B',str(script)],'cwd':directory,'timeout_seconds':3,
                  'pins':{exe:hashlib.sha256(Path(exe).read_bytes()).hexdigest(),str(script):hashlib.sha256(script.read_bytes()).hexdigest()}}
            read,write=os.pipe();os.write(write,b'live\n');out=io.StringIO()
            try:
                with os.fdopen(read,'rb',buffering=0) as stream,patch.object(helper,'protected',side_effect=lambda p,pin=None:Path(p)):
                    result=helper.run(spec,stream,out)
            finally:os.close(write)
            self.assertEqual(result['exitCode'],0);self.assertEqual(result['reason'],'exited')
            self.assertNotIn('private diagnostic',out.getvalue());self.assertGreater(result['stdout_bytes'],0)

    def test_lost_live_parent_kills_real_command_and_descendant(self):
        with tempfile.TemporaryDirectory() as directory:
            marker=Path(directory)/'forbidden-late-write'
            script=Path(directory)/'command.py'
            script.write_text('import subprocess,sys,time\nsubprocess.Popen([sys.executable,"-c",'+repr('import time;from pathlib import Path;time.sleep(1);Path('+repr(str(marker))+').write_text("bad")')+'])\ntime.sleep(10)\n')
            exe=str(Path(sys.executable).resolve());read,write=os.pipe()
            def disconnect():time.sleep(.2);os.close(write)
            thread=threading.Thread(target=disconnect);thread.start()
            spec={'argv':[exe,'-I','-B',str(script)],'cwd':directory,'timeout_seconds':3,'pins':{exe:'a'*64,str(script):'b'*64}}
            with os.fdopen(read,'rb',buffering=0) as stream,patch.object(helper,'protected',side_effect=lambda p,pin=None:Path(p)):
                result=helper.run(spec,stream,io.StringIO())
            thread.join();time.sleep(1.1)
            self.assertEqual(result['reason'],'authority_heartbeat_lost');self.assertFalse(marker.exists())

    def test_unprotected_code_and_shells_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'code.py';path.write_text('pass')
            with self.assertRaises(ValueError):helper.protected(str(path),'a'*64)
        spec={'argv':['/bin/sh','-c','true'],'cwd':'/tmp','timeout_seconds':1,'pins':{'/bin/sh':'a'*64}}
        with patch.object(helper,'protected'):
            with self.assertRaises(ValueError):helper.run(spec,None,None)
