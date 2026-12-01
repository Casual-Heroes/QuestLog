"""Build Windows-only preparation artifact from pinned candidate11 plus reviewed fixes."""
import ast,hashlib,json,zipfile
from pathlib import Path
from scripts.security.check_staged_secrets import scan_lines
ROOT=Path('/srv/ch-webserver')
BASE=Path('/tmp/questlog-operator-wait-candidate11.cjFk2s/questlog-native-operator-wait-20261116-candidate11.zip')
TARGET=Path('/tmp/questlog-windows-candidate12-20261117.zip')
def sha(raw):return hashlib.sha256(raw).hexdigest()
def main():
 if sha(BASE.read_bytes())!='2970f858338586201aba649b26e6d6d1774514e31c7c60c053404facb85dfc89':raise RuntimeError('Base runtime changed')
 with zipfile.ZipFile(BASE) as z:members={n:z.read(n) for n in z.namelist() if n.startswith('native-runtime/')}
 for name in ('policy.py','rpc.py','preflight.py','upgrade_config.py'):
  members['native-runtime/questlog_executor/'+name]=(ROOT/'questlog_executor'/name).read_bytes()
 members['prepare_windows_candidate12.py']=(ROOT/'scripts/prepare_windows_candidate12.py').read_bytes()
 for name,raw in members.items():
  if name.endswith('.py'):ast.parse(raw,filename=name)
  if scan_lines((name,i,line) for i,line in enumerate(raw.decode().splitlines(),1)):raise RuntimeError('Secret scan failed')
 members['SOURCE-STATE.json']=(json.dumps({'schema':'questlog.windows-profile-candidate.v1','candidate':'windows-candidate12',
  'base_candidate11_sha256':sha(BASE.read_bytes()),'tests_passed':447,'windows_native_acceptance':'pending exact candidate12 preparation',
  'diagnostic_evidence_sha256':'71ef2faf7dbe1695531cca6813a1b8af22b9ae865497517700051278d3f2fd98',
  'registration_changed':False,'installed':False,'core_upgrade_required':False},sort_keys=True,indent=2)+'\n').encode()
 members['MANIFEST.sha256']=''.join(sha(raw)+'  '+name+'\n' for name,raw in sorted(members.items())).encode()
 with zipfile.ZipFile(TARGET,'x',zipfile.ZIP_DEFLATED) as z:
  for name,raw in members.items():z.writestr(name,raw)
 print(json.dumps({'path':str(TARGET),'sha256':sha(TARGET.read_bytes()),'members':len(members),'secret_scan':'passed'}))
if __name__=='__main__':main()
