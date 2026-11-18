#!/usr/bin/env python3
"""Scratch-only actual OS probe. Does not use keys, model turns or real threads."""
import argparse,json,sys,tempfile,zipfile,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from questlog_executor.preflight import probe
from questlog_executor.state import digest,file_sha
from questlog_executor.policy import permissions
from questlog_executor.rpc import RPC

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--binary',required=True);parser.add_argument('--sha256',required=True)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='questlog-executor-native-') as directory:
        root=Path(directory);(root/'source').mkdir();(root/'private').mkdir()
        config={'codex_binary':args.binary,'codex_sha256':args.sha256,'source_roots':[str(root/'source')],
            'state_dir':str(root/'private'),'runtime_dir':str(Path(__file__).resolve().parents[1]/'questlog_executor'),
            'denied_paths':[],'probe_python':sys.executable}
        config['_sha256']=digest(config)
        result=probe(config)
        product=root/'disposable-product';product.mkdir();artifact=root/'disposable-candidate.zip'
        content=b'disposable installation fixture'
        with zipfile.ZipFile(artifact,'x') as archive:
            archive.writestr('DEPLOYMENT.json',json.dumps({'schema':'questlog.file-deployment.v1','files':[
                {'path':'fixture.txt','sha256':hashlib.sha256(content).hexdigest(),'expected_before':None,'mode':0o644}]}))
            archive.writestr('files/fixture.txt',content)
        policy=permissions(config,[str(product)],True,deployment=True)
        runtime=Path(__file__).resolve().parents[1]/'questlog_executor'
        policy[str(runtime)]='read';policy[str(artifact)]='read'
        rpc=RPC(args.binary,args.sha256,policy)
        try:
            for action in ('install','verify','rollback'):
                response=rpc.command([str(Path(sys.executable).resolve()),'-I','-B',str(runtime/'file_deploy_entry.py'),
                    action,'--artifact',str(artifact),'--target',str(product)],str(product),20)
                if response['exitCode']!=0:raise RuntimeError('sandboxed_disposable_'+action+'_failed')
            if (product/'fixture.txt').exists():raise RuntimeError('rollback_failed')
            preserved=product/'.questlog-backups'/file_sha(artifact)/'rolled-back/fixture.txt'
            if preserved.read_bytes()!=content:raise RuntimeError('rollback_quarantine_missing')
        finally:rpc.close()
        print(json.dumps({**result,'scratch_only':True,'production_worker_or_thread_changed':False,
            'actual_sandboxed_installer_verifier_rollback':'passed','displaced_bytes_preserved':True}))

if __name__=='__main__':main()
