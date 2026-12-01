"""Typed host-side local installer IPC. Never execute task/artifact commands.

The native controller already signs requests outside the model sandbox. This
fixed transport reaches a separately approved protected installer, which checks
live task authority itself. Model command/network permissions do not change.
"""
import json,os,socket,stat
from pathlib import Path
from .state import Halt,file_sha,regular

ENDPOINTS={'core':'/run/questlog-installer-core/installer.sock',
           'questlog-source':'/run/questlog-installer-server-a/installer.sock'}
FIELDS={'transport','product','socket','operation','cwd','pins','timeout_seconds','public_result'}
MODULES=('__init__.py','state.py','install_gate_client.py','trusted_installer.py')

def validate(step,runtime,recipe=False):
    if os.name=='nt' or set(step)!=FIELDS or step['transport']!='protected-installer-v1':raise Halt('closed_protected_installer_step_required')
    if step['product'] not in ENDPOINTS or step['socket']!=ENDPOINTS[step['product']]:raise Halt('fixed_protected_installer_endpoint_required')
    if step['operation']!=('install' if recipe else 'verify') or step['public_result']!='product-installation-v1':raise Halt('protected_installer_operation_mismatch')
    if type(step['timeout_seconds']) is not int or not 1<=step['timeout_seconds']<=285:raise Halt('protected_installer_timeout_required')
    expected={str(Path(runtime)/'questlog_executor'/n) for n in MODULES}
    if set(step['pins'])!=expected:raise Halt('complete_protected_transport_pins_required')
    for name,pin in step['pins'].items():
        if file_sha(regular(name))!=pin:raise Halt('protected_transport_code_changed')
    return step

def endpoint(path):
    path=Path(path)
    info=path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o007:raise Halt('root_protected_installer_socket_required')
    for parent in path.parents:
        info=parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o022:raise Halt('root_protected_installer_socket_required')

def execute(config,step,task,artifact,tick):
    validate(step,config['runtime_dir'],recipe=step['operation']=='install');endpoint(step['socket'])
    from .install_gate_client import run
    result=run(step['socket'],{'operation':step['operation'],'task_id':task['id'],
        'dispatch_id':task['dispatch_id'],'artifact_path':str(artifact)},seconds=step['timeout_seconds'],tick=tick)
    # The same closed public result validator and normal signed step/result
    # receipts apply. No raw root output, argv, service name or target is accepted.
    from .installation_result import parse
    stdout=json.dumps(result);parse(stdout,task)
    return {'exitCode':0,'stdout':stdout,'stderr':''}
