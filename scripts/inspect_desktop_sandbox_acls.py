"""Read the effective Desktop deny-path ACL metadata; never alter permissions."""
import base64,hashlib,json,os,subprocess,sys,uuid
from pathlib import Path

def main():
 if os.name!='nt':raise RuntimeError('Windows required')
 import ctypes
 if ctypes.windll.shell32.IsUserAnAdmin():raise RuntimeError('Normal non-Administrator PowerShell required')
 base=Path(os.environ['LOCALAPPDATA'])/'QuestLogNativePreparation/20261117-candidate12'
 config=base/'desktop/config/config.json';c=json.loads(config.read_text())
 if c['profile']['worker_id']!='dc35a511-4fd2-44a8-bc44-982e1ac947ff':raise RuntimeError('Desktop identity mismatch')
 sys.path.insert(0,str(base/'ffxiv/runtime'))
 from questlog_executor.policy import permissions,check_config
 check_config(c,config)
 denied=[p for p,access in permissions(c,c['source_roots'],True).items() if access=='deny']
 encoded=base64.b64encode(json.dumps(denied).encode()).decode()
 script=r'''
$ErrorActionPreference='Stop'
$paths=([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PATHS__')) | ConvertFrom-Json)
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$rows=@(foreach($path in $paths){
 try {
  $item=Get-Item -Force -LiteralPath $path -ErrorAction Stop
  $acl=Get-Acl -LiteralPath $path -ErrorAction Stop
  [pscustomobject]@{path=$path;exists=$true;owner=$acl.Owner;protected=$acl.AreAccessRulesProtected;
   attributes=[string]$item.Attributes;is_container=[bool]$item.PSIsContainer;
   rules=@($acl.Access | ForEach-Object { [pscustomobject]@{identity=[string]$_.IdentityReference;
    rights=[string]$_.FileSystemRights;type=[string]$_.AccessControlType;inherited=$_.IsInherited;
    inheritance=[string]$_.InheritanceFlags;propagation=[string]$_.PropagationFlags} })}
 } catch {
  [pscustomobject]@{path=$path;inspection_failed=$true;category=[string]$_.CategoryInfo.Category;hresult=$_.Exception.HResult}
 }
})
[pscustomobject]@{user_sid=$identity.User.Value;group_sids=@($identity.Groups | ForEach-Object {$_.Value});paths=$rows} | ConvertTo-Json -Depth 6 -Compress
'''.replace('__PATHS__',encoded)
 result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',base64.b64encode(script.encode('utf-16le')).decode()],capture_output=True,text=True,timeout=60)
 if result.returncode:raise RuntimeError('ACL metadata inspection failed; no permissions changed')
 report={'schema':'questlog.desktop-acl-diagnostic.v1','config_sha256':hashlib.sha256(config.read_bytes()).hexdigest(),
  'permissions_changed':False,'metadata':json.loads(result.stdout)}
 out=base/'outbox';out.mkdir(exist_ok=True,parents=True)
 name='WINDOWS-DESKTOP-ACL-'+uuid.uuid4().hex+'.json';path=out/name
 with path.open('x',encoding='utf-8') as f:json.dump(report,f,sort_keys=True,indent=2)
 subprocess.run(['scp','-F',str(Path.home()/'.ssh/config'),str(path),'chcmty:/home/fulldata/ServerHandoffs/inbox/'+name],check=True,timeout=60)
 pin=hashlib.sha256(path.read_bytes()).hexdigest()
 remote=subprocess.run(['ssh','-F',str(Path.home()/'.ssh/config'),'chcmty','sha256sum -- /home/fulldata/ServerHandoffs/inbox/'+name],capture_output=True,text=True,check=True,timeout=30)
 if remote.stdout.split()[0]!=pin:raise RuntimeError('ACL metadata delivery checksum mismatch')
 print(json.dumps({'status':'desktop_acl_diagnostic_delivered','artifact':name,'sha256':pin,'permissions_changed':False}))

if __name__=='__main__':main()
