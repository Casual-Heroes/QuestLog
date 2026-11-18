#!/usr/bin/env python3
"""Publishable one-command Windows preparation bundle; never an installer."""
import argparse,hashlib,json,sys,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from scripts.security.check_staged_secrets import scan_lines

def raw(value):return (json.dumps(value,sort_keys=True,indent=2)+'\n').encode()
def sha(value):return hashlib.sha256(value).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--runtime',required=True,type=Path);p.add_argument('--output',required=True,type=Path);a=p.parse_args()
    if a.runtime.name!='questlog-native-operator-wait-20261116-candidate11.zip' or sha(a.runtime.read_bytes())!='2970f858338586201aba649b26e6d6d1774514e31c7c60c053404facb85dfc89':
        raise RuntimeError('Exact verified candidate11 runtime required.')
    a.output.mkdir(parents=True,exist_ok=True)
    if any(a.output.iterdir()):raise RuntimeError('New output directory required.')
    files={'prepare_windows_native_workers.py':(ROOT/'scripts/prepare_windows_native_workers.py').read_bytes(),
        a.runtime.name:a.runtime.read_bytes(),
        'WINDOWS-PREPARATION-INPUT.json':raw({'schema':'questlog.windows-preparation-input.v1','archive':a.runtime.name,'sha256':sha(a.runtime.read_bytes())}),
        'START-HERE.md':b'''# One local Windows preparation pass

From: Server A / QuestLog. For: the registered MYTHIC development PC, user Tom.
Do not run on the Thoma laptop, Linux, or in Administrator PowerShell.

Run: py -3 -B prepare_windows_native_workers.py --prepare

This does not install or activate an application or worker, change permissions,
copy keys, stop existing tasks, edit game saves or modify source tests.
It verifies/stages the exact supplied native runtime separately, carries the
two supplied FFXIV/WoW configurations into new private state, and runs actual
Windows sandbox/cancellation probes. Old configuration/check hashes must match.
It returns only public registration/proof evidence and configuration hashes.

Desktop has not supplied a native configuration: this captures its public
profile and real project check-map metadata rather than pretending it is ready.
The reported FFXIV pipe collision needs its exact test code: only bounded test/
pipe source references are captured for Server A review. Possible secret-like
source is withheld. No private configurations, journals, keys or player data are
sent. Everything returns directly over the existing approved Windows->A SSH
bridge; the owner need not relay the resulting ZIP.

Successful sandbox proof is not successful project tests or installation.
Server A must finish exact local setup and return precise separate installation
requests. WoW's original profile is read-only; this script does not widen it.
Keep the prepared state/evidence for retries and review. No active installation
exists to roll back. Installed apps and original workers remain untouched.
'''}
    for name,value in files.items():
        if name.endswith('.zip'):continue
        if scan_lines((name,i,line) for i,line in enumerate(value.decode().splitlines(),1)):raise RuntimeError('secret_scan_failed:'+name)
    files['MANIFEST.sha256']=''.join(sha(value)+'  '+name+'\n' for name,value in sorted(files.items())).encode()
    target=a.output/'questlog-windows-native-preparation-20261117-candidate11.zip'
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as archive:
        for name,value in files.items():archive.writestr(name,value)
    pin=sha(target.read_bytes());target.with_name(target.name+'.sha256').write_text(pin+'  '+target.name+'\n')
    description={'schema':'questlog.handoff-review-description.v1','artifact_sha256':pin,'handoff_id':'windows-native-preparation-20261117-candidate11',
        'title':'Windows native preparation — one local command, no installation','summary':'Prepare public proofs for the two supplied configurations; return Desktop check-map and bounded FFXIV pipe-test evidence directly. No apps, workers, permissions or keys change.',
        'publisher':'Server A / QuestLog','recipients':['server-b-core','windows-desktop','ffxiv-addon','wow-addon'],
        'kind':'documentation','requested_action':'review_only','target':'desktop','install_location':'No installation; new per-role private preparation under Tom LocalAppData.',
        'changes':['Separate native runtime staging and real local sandbox probes.','Bounded public evidence returned directly; no owner file relay.'],
        'prerequisites':['Registered MYTHIC/Tom PC; existing named configurations and SSH client/key bridge.','Normal non-Administrator terminal; existing addon worker Python environment.'],
        'restart_impact':'None. Existing apps and tasks remain untouched.','rollback':'No activation occurred; preserve prepared evidence and old state.',
        'reported_status':'local_preparation_pending_not_installed','related':[{'artifact_sha256':sha(a.runtime.read_bytes()),'label':'Exact candidate11 native runtime'}],
        'proposed_command':'On the registered Windows PC as Tom, extract this exact hash-verified bundle and run: py -3 -B prepare_windows_native_workers.py --prepare. It returns evidence directly; it does not install workers.'}
    import os
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
    import django;django.setup()
    from questlog_handoff_reviews.context import validate_descriptor
    validate_descriptor(description,pin);target.with_name(target.name+'.review.json').write_bytes(raw(description))
    print(json.dumps({'status':'windows_preparation_bundle_built','path':str(target),'sha256':pin,'installation':False}))

if __name__=='__main__':main()
