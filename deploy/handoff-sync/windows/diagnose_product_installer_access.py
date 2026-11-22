"""Read-only classification of the installer sandbox denial; no install retry."""
import ctypes,hashlib,json,os,re,subprocess,sys,uuid,zipfile
from pathlib import Path
from prepare_product_installers import ROLES,sha,powershell,scheduled_task_command,task_config,validate_old_action
from collect_native_worker_status import send,DESTINATIONS

CHECK=r'''
import sys,json,re
from pathlib import Path
p=Path(sys.argv[1]);c=json.loads(p.read_text());sys.path.insert(0,c['runtime_dir'])
from questlog_executor.policy import permissions
from questlog_executor.rpc import RPC,RPCRejected
runtime=Path(c['runtime_dir']);parent=Path(sys.argv[2]);fs=permissions(c,[str(parent)],False,deployment=True);fs[str(runtime)]='read'
files={'entry':str(runtime/'questlog_executor/product_release_entry.py'),'module':str(runtime/'questlog_executor/product_release.py'),'state':str(runtime/'questlog_executor/state.py')}
results={}
r=RPC(c['codex_binary'],c['codex_sha256'],fs)
try:
 for label,code in [('runtime_files','from pathlib import Path;'+ ';'.join('Path('+repr(v)+').read_bytes()' for v in files.values())),
                    ('stdlib_sqlite','import sqlite3; assert sqlite3.sqlite_version'),
                    ('installer_import','import sys;sys.path.insert(0,'+repr(str(runtime))+');import questlog_executor.product_release')]:
  try:
   result=r.command([sys.executable,'-I','-B','-c',code],str(parent),seconds=10)
   if result['exitCode']==0:results[label]={'passed':True};continue
   detail=result.get('stderr','')
  except RPCRejected as error:detail=error.detail
  denied=[]
  for name,path in files.items():
   if path in detail or repr(path)[1:-1] in detail:denied.append(name)
  # Fixed known module names and exception categories only, no raw paths/logs.
  frames=re.findall(r'File ["\'][^\r\n]*?([^\\/"\']+\.py)["\'], line ([0-9]+)',detail)
  results[label]={'passed':False,'permission_denied':'PermissionError' in detail or 'Permission denied' in detail,'known_runtime_files':denied,
     'frames':[{'module':n,'line':int(line)} for n,line in frames if n in ('product_release_entry.py','product_release.py','state.py','file_deploy.py','pathlib.py','__init__.py','<string>')][-8:]}
finally:r.close()
print(json.dumps({'checks':results,'installation_attempted':False,'files_changed':False}))
'''

def main():
 if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('normal_tom_windows_terminal_required')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261121-product-install03';report={'schema':'questlog.installer-access.readonly.v1','roles':{},'installation_attempted':False,'product_files_changed':False}
 for role,(worker,pin,product,target,storage) in ROLES.items():
  try:
   action=json.loads(powershell(scheduled_task_command(worker)));oldpath,_,old=task_config(action,worker,{pin});validate_old_action(action,old,oldpath,pin)
   config=base/role/'config/config.json';python=Path(old['windowless_python']).with_name('python.exe')
   result=subprocess.run([str(python),'-I','-B','-c',CHECK,str(config),str(Path(target).parent)],capture_output=True,text=True,timeout=90)
   report['roles'][role]=json.loads(result.stdout) if result.returncode==0 else {'state':'diagnostic_stopped','exit_code':result.returncode}
  except Exception as error:report['roles'][role]={'state':'diagnostic_stopped','reason':type(error).__name__}
 path=base/('WINDOWS-INSTALLER-ACCESS-20261121-'+uuid.uuid4().hex+'.json');path.write_text(json.dumps(report,indent=2)+'\n')
 report['deliveries']={team:send(path,Path(os.environ['USERPROFILE'])/'.ssh/config',host,destination) for team,(host,destination) in DESTINATIONS.items()}
 print(json.dumps(report))
if __name__=='__main__':main()
